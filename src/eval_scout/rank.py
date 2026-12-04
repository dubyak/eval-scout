"""Rank AI sites by cheap static blast-radius signals (Python + TypeScript)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from eval_scout.scan import iter_python_files
from eval_scout.scan_ts import iter_ts_files
from eval_scout.types import AISite, RankedSite, RiskSignals

WEIGHTS = {
    "writes_state": 3.0,
    "user_facing": 2.0,
    "output_parsed": 2.0,
    "untested": 2.0,
    "unpinned_model": 1.0,
    "fan_in": 0.5,
}
FAN_IN_CAP = 8

WRITE_NAMES = {
    "send",
    "write",
    "book",
    "cancel",
    "confirm",
    "save",
    "persist",
    "insert",
    "update",
    "delete",
    "charge",
    "refund",
    "issue",
    "assign",
}
USER_PREFIXES = ("handle_", "reply_", "draft_", "respond_", "route_", "createLiveAgent")
USER_EXACT = {"respond", "chat", "main", "cli"}
USER_ENTRY_HINTS = {"argparse", "click", "fastapi", "flask", "streamlit", "typer", "chatkit"}
TS_ROUTE_NAMES = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_PINNED_MODEL_RE = re.compile(r"(?:20\d{2}[-_]?\d{2}[-_]?\d{2}|@\d+|:[0-9a-f]{6,}|-v\d+\.\d+)")
_UNPINNED_ALIASES = {"latest", "auto", "default", "gpt-4o", "gpt-4o-mini", "claude-3-5-sonnet"}


def _parse(path: Path) -> ast.AST | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError):
        return None


def _name_count(tree: ast.AST, symbol: str) -> int:
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == symbol:
            continue
        if isinstance(node, ast.Name) and node.id == symbol:
            count += 1
        if isinstance(node, ast.Attribute) and node.attr == symbol:
            count += 1
    return count


def _function(tree: ast.AST, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _names_in(node: ast.AST) -> set[str]:
    found = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
        elif isinstance(child, ast.Attribute):
            found.add(child.attr)
    return found


def _file_is_user_facing(tree: ast.AST, source: str) -> bool:
    lowered = source.lower()
    if "if __name__" in source:
        return True
    if any(hint in lowered for hint in USER_ENTRY_HINTS):
        return True
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                text = ast.dump(dec)
                if any(token in text for token in ("app.get", "app.post", "route", "command")):
                    return True
    return False


def _is_unpinned_model(site: AISite) -> bool:
    if site.kind != "llm_call" or not site.model:
        return False
    model = site.model.strip()
    lowered = model.lower()
    if any(alias == lowered or lowered.endswith(f"-{alias}") for alias in _UNPINNED_ALIASES):
        return True
    if _PINNED_MODEL_RE.search(model):
        return False
    # Dynamic variable/env ref or un-dated model slug like "google/gemini-3.5-flash-lite"
    return True


def _signals_for_py(
    site: AISite,
    trees: dict[str, tuple[Path, ast.AST, str]],
    ts_sources: dict[str, str],
) -> RiskSignals:
    fan_in = 0
    symbol = site.loc.symbol
    if symbol:
        for _rel, (_path, tree, _src) in trees.items():
            fan_in += _name_count(tree, symbol)
    fan_in = max(0, fan_in)

    user_facing = False
    writes_state = False
    output_parsed = site.kind == "parser"
    untested = not site.has_eval
    unpinned_model = _is_unpinned_model(site)

    source_entry = trees.get(site.loc.path)
    if source_entry:
        _path, tree, source = source_entry
        if symbol and (symbol.startswith(USER_PREFIXES) or symbol in USER_EXACT):
            user_facing = True
        if _file_is_user_facing(tree, source):
            if symbol and (
                symbol in USER_EXACT
                or symbol.startswith(USER_PREFIXES)
                or f"{symbol}(" in source.split("if __name__")[-1]
            ):
                user_facing = True
        # Check if a web/server entrypoint file imports or references this symbol
        if not user_facing and symbol:
            for other_rel, (_op, other_tree, other_src) in trees.items():
                if other_rel != site.loc.path and _file_is_user_facing(other_tree, other_src):
                    if _name_count(other_tree, symbol) > 0:
                        user_facing = True
                        break
        fn = _function(tree, symbol) if symbol else None
        assign_node = None
        if fn is None and symbol:
            for node in tree.body if isinstance(tree, ast.Module) else []:
                if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == symbol for t in node.targets
                ):
                    assign_node = node
                    break
        target_node = fn or assign_node
        if target_node is not None:
            names = _names_in(target_node)
            if (
                (symbol and any(tok in symbol.lower() for tok in ("cancel", "book", "update", "issue", "assign", "write", "refund", "delete", "charge")))
                or names & WRITE_NAMES
                or any(
                    token in n for n in names for token in ("write", "confirm", "book", "cancel", "issue", "update", "send", "save", "refund")
                )
            ):
                writes_state = True
            if {"loads", "load", "model_validate", "parse_obj", "response_format", "output_type", "final_output_as"} & names:
                output_parsed = True

    return RiskSignals(
        fan_in=fan_in,
        user_facing=user_facing,
        writes_state=writes_state,
        output_parsed=output_parsed,
        untested=untested,
        unpinned_model=unpinned_model,
    )


def _signals_for_ts(
    site: AISite,
    ts_sources: dict[str, str],
) -> RiskSignals:
    symbol = site.loc.symbol
    base_symbol = symbol.split(".")[0] if symbol else None
    fan_in = 0
    if base_symbol:
        pattern = re.compile(rf"\b{re.escape(base_symbol)}\b")
        for rel, src in ts_sources.items():
            count = len(pattern.findall(src))
            if rel == site.loc.path:
                count = max(0, count - 1)
            fan_in += count

    src = ts_sources.get(site.loc.path, "")
    rel_lower = site.loc.path.lower()
    user_facing = False
    if (
        "/api/" in rel_lower
        or rel_lower.endswith("route.ts")
        or rel_lower.endswith("route.js")
        or "agent" in rel_lower
        or (base_symbol in TS_ROUTE_NAMES)
        or (base_symbol is not None and base_symbol.startswith(USER_PREFIXES))
        or "streamText(" in src
        or "NextResponse" in src
    ):
        user_facing = True
    # Check if an API route file imports or calls this symbol
    if not user_facing and base_symbol:
        for rel, other in ts_sources.items():
            if ("/api/" in rel.lower() or rel.lower().endswith("route.ts")) and re.search(
                rf"\b{re.escape(base_symbol)}\b", other
            ):
                user_facing = True
                break

    writes_state = bool(
        re.search(
            r"\b(writeFile|writeFileSync|prisma\.|db\.(?:insert|update|delete)|sendEmail|stripe\.|createCheckout|book_|write_confirmation)\b",
            src,
        )
    )
    output_parsed = site.kind == "parser" or bool(
        re.search(r"\b(JSON\.parse|generateObject|streamObject|\.safeParse|\.parse\(|finalizeSources|finalizeAnswer)\b", src)
    )
    untested = not site.has_eval
    unpinned_model = _is_unpinned_model(site)

    return RiskSignals(
        fan_in=fan_in,
        user_facing=user_facing,
        writes_state=writes_state,
        output_parsed=output_parsed,
        untested=untested,
        unpinned_model=unpinned_model,
    )


def _reason(signals: RiskSignals) -> str:
    parts = []
    if signals.user_facing:
        parts.append("user-facing")
    if signals.output_parsed:
        parts.append("output parsed")
    if signals.writes_state:
        parts.append("writes state")
    if signals.unpinned_model:
        parts.append("unpinned model")
    if signals.untested:
        parts.append("no eval")
    if signals.fan_in:
        parts.append(f"{signals.fan_in} caller reference{'s' if signals.fan_in != 1 else ''}")
    return ", ".join(parts) if parts else "low static risk"


def _score(signals: RiskSignals) -> float:
    return (
        WEIGHTS["writes_state"] * (1 if signals.writes_state else 0)
        + WEIGHTS["user_facing"] * (1 if signals.user_facing else 0)
        + WEIGHTS["output_parsed"] * (1 if signals.output_parsed else 0)
        + WEIGHTS["untested"] * (1 if signals.untested else 0)
        + WEIGHTS["unpinned_model"] * (1 if signals.unpinned_model else 0)
        + WEIGHTS["fan_in"] * min(signals.fan_in, FAN_IN_CAP)
    )


def rank(sites: list[AISite], repo: str | Path) -> list[RankedSite]:
    root = Path(repo).resolve()
    trees: dict[str, tuple[Path, ast.AST, str]] = {}
    for path in iter_python_files(root):
        tree = _parse(path)
        if tree is None:
            continue
        rel = path.relative_to(root).as_posix()
        trees[rel] = (path, tree, path.read_text(encoding="utf-8"))

    ts_sources: dict[str, str] = {}
    for path in iter_ts_files(root, include_tests=False):
        try:
            ts_sources[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
        except OSError:
            continue

    ranked = []
    for site in sites:
        if site.loc.path in ts_sources or not site.loc.path.endswith(".py"):
            signals = _signals_for_ts(site, ts_sources)
        else:
            signals = _signals_for_py(site, trees, ts_sources)
        ranked.append(
            RankedSite(
                site=site,
                score=_score(signals),
                signals=signals,
                reason=_reason(signals),
            )
        )
    ranked.sort(key=lambda item: (-item.score, item.site.loc.path, item.site.loc.line, item.site.kind))
    return ranked
