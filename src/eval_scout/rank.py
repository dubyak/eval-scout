"""Rank AI sites by cheap static blast-radius signals."""

from __future__ import annotations

import ast
from pathlib import Path

from eval_scout.scan import iter_python_files
from eval_scout.types import AISite, RankedSite, RiskSignals

WEIGHTS = {
    "writes_state": 3.0,
    "user_facing": 2.0,
    "output_parsed": 2.0,
    "untested": 2.0,
    "fan_in": 0.5,
}
FAN_IN_CAP = 8

WRITE_NAMES = {
    "send",
    "write",
    "book",
    "cancel",
    "confirm",
    "write_confirmation",
    "book_shelter",
    "send_email",
    "save",
    "persist",
}
USER_PREFIXES = ("handle_", "reply_", "draft_", "respond_", "route_")
USER_ENTRY_HINTS = {"argparse", "click", "fastapi", "flask", "streamlit", "typer"}


def _parse(path: Path) -> ast.AST | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError):
        return None


def _name_count(tree: ast.AST, symbol: str, ignore_fn: str | None = None) -> int:
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == symbol:
            # do not count the definition itself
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
    if "if __name__" in source or 'if __name__ == "__main__"' in source:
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


def _signals_for(site: AISite, repo: Path, trees: dict[str, tuple[Path, ast.AST, str]]) -> RiskSignals:
    fan_in = 0
    symbol = site.loc.symbol
    if symbol:
        for rel, (_path, tree, _src) in trees.items():
            fan_in += _name_count(tree, symbol)
        # subtract one if the defining file also referenced it in the definition context already skipped
    fan_in = max(0, fan_in)

    user_facing = False
    writes_state = False
    output_parsed = site.kind == "parser"
    untested = not site.has_eval

    source_entry = trees.get(site.loc.path)
    if source_entry:
        path, tree, source = source_entry
        if symbol and symbol.startswith(USER_PREFIXES):
            user_facing = True
        if _file_is_user_facing(tree, source):
            # only treat the site as user-facing if it is reached from main or is itself a handler
            if symbol and (
                symbol in {"main", "cli"}
                or symbol.startswith(USER_PREFIXES)
                or f"{symbol}(" in source.split("if __name__")[-1]
            ):
                user_facing = True
            elif site.kind in {"llm_call", "parser"} and symbol and symbol.startswith(USER_PREFIXES):
                user_facing = True
        fn = _function(tree, symbol) if symbol else None
        if fn:
            names = _names_in(fn)
            if names & WRITE_NAMES or any("write" in n or "confirm" in n or "book" in n for n in names):
                writes_state = True
            if {"loads", "load", "model_validate", "parse_obj"} & names:
                output_parsed = True
        # module-level tool / prompt sites inherit little unless clearly wired

    return RiskSignals(
        fan_in=fan_in,
        user_facing=user_facing,
        writes_state=writes_state,
        output_parsed=output_parsed,
        untested=untested,
    )


def _reason(signals: RiskSignals) -> str:
    parts = []
    if signals.user_facing:
        parts.append("user-facing")
    if signals.output_parsed:
        parts.append("output parsed as JSON")
    if signals.writes_state:
        parts.append("writes a confirmation")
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

    ranked = []
    for site in sites:
        signals = _signals_for(site, root, trees)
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
