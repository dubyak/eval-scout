"""AST scan for AI call sites in a Python repo."""

from __future__ import annotations

import ast
from pathlib import Path

from eval_scout.types import AISite, CodeLoc, site_id

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    ".eval-scout",
    ".build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    "dist",
    "build",
}


def iter_python_files(repo: Path) -> list[Path]:
    files = []
    for path in repo.rglob("*.py"):
        rel = path.relative_to(repo)
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        files.append(path)
    return sorted(files)


def _attr_chain(node: ast.AST) -> list[str]:
    names: list[str] = []
    current: ast.AST | None = node
    while isinstance(current, ast.Attribute):
        names.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        names.append(current.id)
    names.reverse()
    return names


def _call_name(node: ast.Call) -> str:
    return ".".join(_attr_chain(node.func))


def _string_value(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append("{...}")
        return "".join(parts)
    return None


def _function_for_line(tree: ast.AST, line: int) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    found = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            if node.lineno <= line <= end:
                if found is None or node.lineno >= found.lineno:
                    found = node
    return found


def _collect_prompts(tree: ast.AST, rel: str) -> dict[str, CodeLoc]:
    prompts: dict[str, CodeLoc] = {}
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if not isinstance(node, ast.Assign):
            continue
        value = _string_value(node.value)
        if not value:
            continue
        lowered = value.lower()
        looks_like_prompt = "you " in lowered or "return json" in lowered or "classify" in lowered
        for target in node.targets:
            if isinstance(target, ast.Name) and (
                "prompt" in target.id.lower() or looks_like_prompt
            ):
                prompts[target.id] = CodeLoc(path=rel, line=node.lineno, symbol=target.id)
    return prompts


def _looks_like_tool_schema(node: ast.AST) -> bool:
    if not isinstance(node, ast.Dict):
        return False
    keys = set()
    for key in node.keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            keys.add(key.value)
    return "name" in keys and "parameters" in keys


def _decorator_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    names = []
    for dec in node.decorator_list:
        names.append(".".join(_attr_chain(dec)) or (dec.id if isinstance(dec, ast.Name) else ""))
    return names


def _classify_call(node: ast.Call) -> tuple[str, str] | None:
    """Return (kind, sdk) or None."""
    chain = _attr_chain(node.func)
    name = ".".join(chain)
    if not chain:
        return None
    if chain[-1] == "create" and "completions" in chain:
        return "llm_call", "openai"
    if chain[-1] == "create" and "messages" in chain:
        return "llm_call", "anthropic"
    if name.endswith("litellm.completion") or (chain[-1] == "completion" and "litellm" in chain):
        return "llm_call", "litellm"
    if chain[-1] in {"invoke", "ainvoke"} and any(
        part.lower() in {"llm", "chatopenai", "chatanthropic", "chatmodel"} or "Chat" in part
        for part in chain
    ):
        return "llm_call", "langchain"
    return None


def _has_tools_kwarg(node: ast.Call) -> bool:
    return any(kw.arg == "tools" for kw in node.keywords if kw.arg)


def _mentions_in_source(path: Path, symbol: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return symbol in text


def _eval_files(repo: Path) -> list[Path]:
    files = []
    for path in iter_python_files(repo):
        rel = path.relative_to(repo)
        parts = {p.lower() for p in rel.parts}
        name = path.name.lower()
        if "test" in parts or name.startswith("test_") or name.endswith("_test.py") or "evals" in parts:
            files.append(path)
    return files


def scan(repo: str | Path) -> list[AISite]:
    root = Path(repo).resolve()
    sites: list[AISite] = []
    eval_files = _eval_files(root)

    def linked_eval(symbol: str | None, prompt_name: str | None) -> bool:
        needles = [item for item in (symbol, prompt_name) if item]
        if not needles:
            return False
        for path in eval_files:
            for needle in needles:
                if _mentions_in_source(path, needle):
                    return True
        return False

    for path in iter_python_files(root):
        rel = path.relative_to(root).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel)
        except (OSError, SyntaxError):
            continue
        prompts = _collect_prompts(tree, rel)

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                classified = _classify_call(node)
                if classified:
                    kind, sdk = classified
                    fn = _function_for_line(tree, node.lineno)
                    symbol = fn.name if fn else None
                    prompt_ref = None
                    evidence = [f"{sdk} call `{_call_name(node)}`"]
                    for child in ast.walk(node):
                        if isinstance(child, ast.Name) and child.id in prompts:
                            prompt_ref = prompts[child.id]
                            evidence.append(f"uses prompt `{child.id}`")
                    sid = site_id(rel, symbol, kind)
                    sites.append(
                        AISite(
                            id=sid,
                            kind=kind,
                            loc=CodeLoc(path=rel, line=node.lineno, symbol=symbol),
                            sdk=sdk,
                            prompt_ref=prompt_ref,
                            has_eval=linked_eval(symbol, prompt_ref.symbol if prompt_ref else None),
                            evidence=evidence,
                        )
                    )
                    if _has_tools_kwarg(node) and symbol:
                        tool_id = site_id(rel, symbol, "tool")
                        sites.append(
                            AISite(
                                id=tool_id,
                                kind="tool",
                                loc=CodeLoc(path=rel, line=node.lineno, symbol=symbol),
                                sdk=sdk,
                                prompt_ref=None,
                                has_eval=linked_eval(symbol, None),
                                evidence=["call passes a tools= argument"],
                            )
                        )
                for kw in node.keywords:
                    if kw.arg == "tools":
                        # already handled when this is an LLM call; skip bare
                        pass

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(name == "tool" or name.endswith(".tool") for name in _decorator_names(node)):
                    sid = site_id(rel, node.name, "tool")
                    sites.append(
                        AISite(
                            id=sid,
                            kind="tool",
                            loc=CodeLoc(path=rel, line=node.lineno, symbol=node.name),
                            sdk=None,
                            has_eval=linked_eval(node.name, None),
                            evidence=["@tool decorator"],
                        )
                    )

            if isinstance(node, ast.Assign):
                if _looks_like_tool_schema(node.value) or (
                    isinstance(node.value, ast.List)
                    and any(_looks_like_tool_schema(elt) for elt in node.value.elts)
                ):
                    target = node.targets[0]
                    symbol = target.id if isinstance(target, ast.Name) else None
                    sid = site_id(rel, symbol, "tool")
                    sites.append(
                        AISite(
                            id=sid,
                            kind="tool",
                            loc=CodeLoc(path=rel, line=node.lineno, symbol=symbol),
                            sdk=None,
                            has_eval=linked_eval(symbol, None),
                            evidence=["tool schema dict with name and parameters"],
                        )
                    )

            if isinstance(node, ast.Call) and _call_name(node) in {
                "json.loads",
                "json.load",
                "model_validate",
                "parse_obj",
            } or (
                isinstance(node, ast.Call)
                and _attr_chain(node.func)[-1:]
                in (["loads"], ["load"], ["model_validate"], ["parse_obj"])
            ):
                fn = _function_for_line(tree, node.lineno)
                # only record parser sites inside functions that also have an LLM call
                if fn is None:
                    continue
                has_llm = False
                for child in ast.walk(fn):
                    if isinstance(child, ast.Call) and _classify_call(child):
                        has_llm = True
                        break
                if not has_llm:
                    continue
                symbol = fn.name
                sid = site_id(rel, symbol, "parser")
                sites.append(
                    AISite(
                        id=sid,
                        kind="parser",
                        loc=CodeLoc(path=rel, line=node.lineno, symbol=symbol),
                        sdk=None,
                        has_eval=linked_eval(symbol, None),
                        evidence=[f"parses model output with `{_call_name(node)}`"],
                    )
                )

            if isinstance(node, ast.Call):
                name = _call_name(node)
                if any(
                    token in name
                    for token in ("similarity_search", "as_retriever", "query_engine")
                ):
                    fn = _function_for_line(tree, node.lineno)
                    symbol = fn.name if fn else None
                    sid = site_id(rel, symbol, "retrieval")
                    sites.append(
                        AISite(
                            id=sid,
                            kind="retrieval",
                            loc=CodeLoc(path=rel, line=node.lineno, symbol=symbol),
                            sdk=None,
                            has_eval=linked_eval(symbol, None),
                            evidence=[f"retrieval call `{name}`"],
                        )
                    )

        for name, loc in prompts.items():
            sid = site_id(rel, name, "prompt")
            sites.append(
                AISite(
                    id=sid,
                    kind="prompt",
                    loc=loc,
                    sdk=None,
                    prompt_ref=loc,
                    has_eval=linked_eval(None, name),
                    evidence=[f"prompt template `{name}`"],
                )
            )

    # Deduplicate by id, keep earliest line
    unique: dict[str, AISite] = {}
    for site in sites:
        current = unique.get(site.id)
        if current is None or site.loc.line < current.loc.line:
            unique[site.id] = site
    return sorted(unique.values(), key=lambda s: (s.loc.path, s.loc.line, s.kind))
