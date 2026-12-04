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
        target = dec.func if isinstance(dec, ast.Call) else dec
        names.append(".".join(_attr_chain(target)) or (target.id if isinstance(target, ast.Name) else ""))
    return names


def _collect_string_constants(tree: ast.AST) -> dict[str, str]:
    consts: dict[str, str] = {}
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(node, ast.Assign):
            val = _string_value(node.value)
            if val is None:
                continue
            for target in node.targets:
                if isinstance(target, ast.Name):
                    consts[target.id] = val
    return consts


def _collect_instruction_funcs(tree: ast.AST, rel: str) -> dict[str, CodeLoc]:
    funcs: dict[str, CodeLoc] = {}
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lowered = node.name.lower()
            if "instruction" in lowered or "prompt" in lowered:
                funcs[node.name] = CodeLoc(path=rel, line=node.lineno, symbol=node.name)
    return funcs


def _imported_modules(tree: ast.AST) -> set[str]:
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def _is_agent_ctor(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Subscript):
        func = func.value
    chain = _attr_chain(func)
    return bool(chain) and chain[-1] == "Agent"


def _classify_call(node: ast.Call, imports: set[str] | None = None) -> tuple[str, str] | None:
    """Return (kind, sdk) or None."""
    mods = imports or set()
    if _is_agent_ctor(node) and ({"agents", "pydantic_ai"} & mods or any(kw.arg in {"instructions", "system_prompt", "tools"} for kw in node.keywords)):
        sdk = "pydantic-ai" if "pydantic_ai" in mods else "openai-agents"
        return "llm_call", sdk
    chain = _attr_chain(node.func)
    name = ".".join(chain)
    if not chain:
        return None
    if chain[-1] == "create" and ("completions" in chain or "responses" in chain):
        return "llm_call", "openai"
    if chain[-1] == "create" and "messages" in chain:
        return "llm_call", "anthropic"
    if name.endswith("litellm.completion") or (chain[-1] == "completion" and "litellm" in chain):
        return "llm_call", "litellm"
    if chain[-1] in {"generate_content", "generate_content_stream"}:
        return "llm_call", "google-genai"
    if len(chain) >= 2 and chain[-2] == "Runner" and chain[-1] in {"run", "run_sync", "run_streamed"}:
        return "llm_call", "openai-agents"
    if chain[-1] in {"invoke", "ainvoke"} and any(
        part.lower() in {"llm", "chatopenai", "chatanthropic", "chatmodel"} or "Chat" in part
        for part in chain
    ):
        return "llm_call", "langchain"
    return None


def _extract_model_kwarg(node: ast.Call, consts: dict[str, str] | None = None) -> str | None:
    lookup = consts or {}
    for kw in node.keywords:
        if kw.arg == "model":
            val = _string_value(kw.value)
            if val:
                return val
            if isinstance(kw.value, ast.Name):
                return lookup.get(kw.value.id, kw.value.id)
    return None


def _has_tools_kwarg(node: ast.Call) -> bool:
    return any(kw.arg == "tools" for kw in node.keywords if kw.arg)


def _has_response_format_kwarg(node: ast.Call) -> bool:
    return any(kw.arg in {"response_format", "response_model", "output_type"} for kw in node.keywords if kw.arg)


def _assigned_symbol_for_line(tree: ast.AST, line: int) -> str | None:
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(node, ast.Assign):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            if node.lineno <= line <= end:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        return target.id
    return None


def _mentions_in_source(path: Path, symbol: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return symbol in text


EVAL_MARKERS = ("eval_scout", "promptfoo", "deepeval", "failure_mode", "detects_", "llm_judge")


def _is_eval_file(path: Path, repo: Path) -> bool:
    rel = path.relative_to(repo)
    parts = {p.lower() for p in rel.parts[:-1]}
    name = path.name.lower()
    if "evals" in parts or "eval" in parts:
        return True
    if "eval" in name or "promptfoo" in name:
        return True
    if "test" in parts or "tests" in parts or name.startswith("test_") or ".test." in name or ".spec." in name:
        try:
            text = path.read_text(encoding="utf-8").lower()
        except OSError:
            return False
        return any(marker in text for marker in EVAL_MARKERS)
    return False


def _eval_files(repo: Path) -> list[Path]:
    files: list[Path] = []
    exts = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".yaml", ".yml", ".json"}
    for path in repo.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in exts:
            continue
        rel = path.relative_to(repo)
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        if _is_eval_file(path, repo):
            files.append(path)
    return sorted(files)


def scan(repo: str | Path) -> list[AISite]:
    from eval_scout.scan_ts import scan_ts

    root = Path(repo).resolve()
    sites: list[AISite] = []
    eval_files = _eval_files(root)

    def linked_eval(symbol: str | None, prompt_name: str | None) -> bool:
        needles = []
        for item in (symbol, prompt_name):
            if not item:
                continue
            needles.append(item)
            if "." in item:
                needles.append(item.split(".")[0])
        if not needles:
            return False
        for path in eval_files:
            for needle in needles:
                if _mentions_in_source(path, needle):
                    return True
        return False

    # Pass 1: parse Python files and discover 1-level LLM wrapper functions
    parsed: list[tuple[Path, str, ast.AST]] = []
    wrapper_fns: dict[str, str] = {}
    for path in iter_python_files(root):
        rel = path.relative_to(root).as_posix()
        if _is_eval_file(path, root):
            continue
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel)
        except (OSError, SyntaxError):
            continue
        parsed.append((path, rel, tree))
        for node in tree.body if isinstance(tree, ast.Module) else []:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = [c for c in ast.walk(node) if isinstance(c, ast.Call)]
                sdks = [res[1] for c in calls if (res := _classify_call(c))]
                has_parser = any(
                    _attr_chain(c.func)[-1:] in (["loads"], ["load"], ["model_validate"], ["parse_obj"])
                    for c in calls
                )
                if sdks and not has_parser and len(node.body) <= 3:
                    wrapper_fns[node.name] = sdks[0]

    for path, rel, tree in parsed:
        imports = _imported_modules(tree)
        consts = _collect_string_constants(tree)
        prompts = _collect_prompts(tree, rel)
        prompts.update(_collect_instruction_funcs(tree, rel))

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                classified = _classify_call(node, imports)
                via_wrapper = False
                if classified is None:
                    cname = _call_name(node).split(".")[-1]
                    if cname in wrapper_fns:
                        fn_now = _function_for_line(tree, node.lineno)
                        if fn_now is None or fn_now.name != cname:
                            classified = ("llm_call", wrapper_fns[cname])
                            via_wrapper = True
                if classified:
                    kind, sdk = classified
                    fn = _function_for_line(tree, node.lineno)
                    symbol = fn.name if fn else _assigned_symbol_for_line(tree, node.lineno)
                    prompt_ref = None
                    model = _extract_model_kwarg(node, consts)
                    call_str = "Agent" if _is_agent_ctor(node) else _call_name(node)
                    label = f"wrapper `{call_str}`" if via_wrapper else f"`{call_str}`"
                    evidence = [f"{sdk} call {label}"]
                    if model:
                        evidence.append(f"model `{model}`")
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
                            model=model,
                        )
                    )
                    if _has_tools_kwarg(node) and symbol and not _is_agent_ctor(node):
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
                    if _has_response_format_kwarg(node) and symbol:
                        parser_id = site_id(rel, symbol, "parser")
                        sites.append(
                            AISite(
                                id=parser_id,
                                kind="parser",
                                loc=CodeLoc(path=rel, line=node.lineno, symbol=symbol),
                                sdk=sdk,
                                has_eval=linked_eval(symbol, None),
                                evidence=["structured output via response_format/response_model/output_type"],
                            )
                        )

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                dec_names = _decorator_names(node)
                if any(
                    name in {"tool", "function_tool"} or name.endswith(".tool") or name.endswith(".function_tool")
                    for name in dec_names
                ):
                    sid = site_id(rel, node.name, "tool")
                    sites.append(
                        AISite(
                            id=sid,
                            kind="tool",
                            loc=CodeLoc(path=rel, line=node.lineno, symbol=node.name),
                            sdk="openai-agents" if any("function_tool" in n for n in dec_names) else None,
                            has_eval=linked_eval(node.name, None),
                            evidence=[f"@{next(n for n in dec_names if 'tool' in n)} decorator"],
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
                in (["loads"], ["load"], ["model_validate"], ["parse_obj"], ["final_output_as"])
            ):
                fn = _function_for_line(tree, node.lineno)
                # only record parser sites inside functions that also have an LLM call
                if fn is None:
                    continue
                has_llm = False
                for child in ast.walk(fn):
                    if isinstance(child, ast.Call) and (
                        _classify_call(child, imports)
                        or _call_name(child).split(".")[-1] in wrapper_fns
                    ):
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

    sites.extend(scan_ts(root, linked_eval_fn=linked_eval))

    # Deduplicate by id, keep earliest line
    unique: dict[str, AISite] = {}
    for site in sites:
        current = unique.get(site.id)
        if current is None or site.loc.line < current.loc.line:
            unique[site.id] = site
    return sorted(unique.values(), key=lambda s: (s.loc.path, s.loc.line, s.kind))
