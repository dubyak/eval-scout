"""Lightweight zero-dependency TypeScript and JavaScript scanner for AI sites."""

from __future__ import annotations

import re
from pathlib import Path

from eval_scout.types import AISite, CodeLoc, site_id

TS_EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".mts", ".cjs"}
TS_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".next",
    ".nuxt",
    ".turbo",
    ".vercel",
    ".eval-scout",
    ".build",
    "node_modules",
    "dist",
    "build",
    "out",
    "coverage",
    "__pycache__",
    ".venv",
    "venv",
}

_FUNC_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s+([A-Za-z_$][\w$]*)\s*\(|"
    r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)"
)
_METHOD_DEF_RE = re.compile(
    r"^\s*(?:async\s+)?\*?\s*([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*(?::\s*[^{]+)?\{"
)
_SKIP_METHOD_NAMES = {"if", "for", "while", "switch", "catch", "try", "else", "return", "new"}

_MODEL_CONST_RE = re.compile(
    r"""(?:const|let|var)\s+([A-Z0-9_]*MODEL[A-Z0-9_]*)\s*=\s*["'`]([^"'`]+)["'`]"""
)
_MODEL_PROP_RE = re.compile(
    r"""\bmodel\s*:\s*(?:["'`]([^"'`]+)["'`]|([A-Za-z_$][\w$.()]*))"""
)
_PROMPT_CONST_RE = re.compile(
    r"""^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*PROMPT[\w$]*)\s*=\s*(?:["'`]|\[)""",
    re.IGNORECASE,
)
_PROMPT_FN_RE = re.compile(
    r"""^\s*(?:export\s+)?(?:async\s+)?function\s+((?:build|make|create|get)[A-Za-z0-9_]*Prompt[A-Za-z0-9_]*)\s*\(""",
    re.IGNORECASE,
)


def is_ts_test_or_eval(path: Path, repo: Path) -> tuple[bool, bool]:
    """Return (is_test, is_eval) for a TS/JS file."""
    rel = path.relative_to(repo)
    parts = {p.lower() for p in rel.parts[:-1]}
    name = path.name.lower()
    is_eval = (
        "evals" in parts
        or "eval" in parts
        or "eval" in name
        or "promptfoo" in name
    )
    is_test = (
        "__tests__" in parts
        or "tests" in parts
        or "test" in parts
        or ".test." in name
        or ".spec." in name
        or name.startswith("test_")
    )
    return is_test, is_eval


def iter_ts_files(repo: Path, include_tests: bool = False) -> list[Path]:
    files: list[Path] = []
    for path in repo.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in TS_EXTENSIONS:
            continue
        if path.name.endswith(".d.ts"):
            continue
        rel = path.relative_to(repo)
        if any(part in TS_SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        is_test, is_eval = is_ts_test_or_eval(path, repo)
        if not include_tests and (is_test or is_eval):
            continue
        files.append(path)
    return sorted(files)


def _strip_comments_preserve_lines(source: str) -> list[str]:
    """Remove /* ... */ and // ... comments while preserving exact 1-based line alignment."""
    # Replace block comments with equivalent newlines
    def _keep_newlines(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    cleaned = re.sub(r"/\*[\s\S]*?\*/", _keep_newlines, source)
    out: list[str] = []
    for line in cleaned.splitlines():
        # Strip // comments only when not inside a simple URL like http:// or https://
        idx = line.find("//")
        while idx != -1:
            if idx > 0 and line[idx - 1] == ":":
                idx = line.find("//", idx + 2)
                continue
            # Rough quote balance check before //
            prefix = line[:idx]
            if prefix.count('"') % 2 == 0 and prefix.count("'") % 2 == 0 and prefix.count("`") % 2 == 0:
                line = prefix
                break
            idx = line.find("//", idx + 2)
        out.append(line)
    return out


def _enclosing_symbol(lines: list[str], line_idx: int) -> str | None:
    """Walk backwards from 0-based line_idx tracking brace depth to find the open enclosing function."""
    depth = 0
    min_depth = 0
    for idx in range(line_idx, -1, -1):
        line = lines[idx]
        if idx < line_idx:
            depth += line.count("}") - line.count("{")
            if depth >= min_depth:
                continue
            min_depth = depth
        m = _FUNC_DEF_RE.match(line)
        if m:
            return m.group(1) or m.group(2)
        m2 = _METHOD_DEF_RE.match(line)
        if m2 and m2.group(1) not in _SKIP_METHOD_NAMES:
            method = m2.group(1)
            outer_depth = depth
            outer_min = min_depth
            for outer in range(idx - 1, max(-1, idx - 60), -1):
                outer_depth += lines[outer].count("}") - lines[outer].count("{")
                if outer_depth >= outer_min:
                    continue
                outer_min = outer_depth
                om = _FUNC_DEF_RE.match(lines[outer])
                if om:
                    return f"{om.group(1) or om.group(2)}.{method}"
            return method
    return None


def _extract_model_near(lines: list[str], line_idx: int, model_consts: dict[str, str]) -> str | None:
    window_lines = lines[line_idx : min(len(lines), line_idx + 12)]
    for raw_line in window_lines:
        if not re.search(r"\bmodel\s*:", raw_line):
            continue
        for name, val in model_consts.items():
            if re.search(rf"\b{re.escape(name)}\b", raw_line):
                return val
        literal = re.search(r"""\bmodel\s*:\s*["'`]([^"'`]+)["'`]""", raw_line)
        if literal:
            return literal.group(1)
        inner_literal = re.search(r"""\.(?:chat|model|languageModel)\s*\(\s*["'`]([^"'`]+)["'`]""", raw_line)
        if inner_literal:
            return inner_literal.group(1)
        if model_consts:
            return next(iter(model_consts.values()))
        ref = _MODEL_PROP_RE.search(raw_line)
        if ref and ref.group(2):
            return ref.group(2).rstrip("(")
    if model_consts:
        return next(iter(model_consts.values()))
    return None


def _imports_for(source: str) -> set[str]:
    found: set[str] = set()
    for m in re.finditer(r"""(?:from|import\s*\(|require\s*\()\s*["']([^"']+)["']""", source):
        found.add(m.group(1))
    return found


def scan_ts(repo: str | Path, linked_eval_fn=None) -> list[AISite]:
    """Scan TypeScript and JavaScript files in repo for AI sites."""
    root = Path(repo).resolve()
    sites: list[AISite] = []
    files = iter_ts_files(root, include_tests=False)

    def has_eval(symbol: str | None, prompt_name: str | None = None) -> bool:
        if linked_eval_fn is None:
            return False
        return bool(linked_eval_fn(symbol, prompt_name))

    # First pass: collect exported wrapper functions that directly invoke an LLM or CLI model
    file_cache: dict[str, tuple[str, list[str], set[str]]] = {}
    wrapper_symbols: dict[str, tuple[str, str]] = {}

    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        lines = _strip_comments_preserve_lines(raw)
        imports = _imports_for(raw)
        file_cache[rel] = (raw, lines, imports)

        for idx, line in enumerate(lines):
            if re.search(r"""\bspawn\s*\(\s*["']codex["']""", line) or re.search(
                r"""\bexecFile\s*\(\s*["']codex["']""", line
            ):
                for j, l2 in enumerate(lines):
                    em = re.match(r"^\s*export\s+(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", l2)
                    if em and any(tok in em.group(1).lower() for tok in ("generate", "complete", "chat", "ask")):
                        wrapper_symbols[em.group(1)] = ("codex-cli", rel)
            if re.search(r"""\bspawn\s*\(\s*["']claude["']""", line):
                for j, l2 in enumerate(lines):
                    em = re.match(r"^\s*export\s+(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", l2)
                    if em and any(tok in em.group(1).lower() for tok in ("generate", "complete", "chat", "ask")):
                        wrapper_symbols[em.group(1)] = ("claude-cli", rel)

    # Second pass: detect sites per file
    for rel, (raw, lines, imports) in file_cache.items():
        has_vercel_ai = "ai" in imports or any(imp.startswith("@ai-sdk/") for imp in imports)
        has_langchain = any("langchain" in imp for imp in imports)
        has_openrouter = any("openrouter" in imp for imp in imports)
        has_google = any("google" in imp or "genai" in imp for imp in imports)

        model_consts: dict[str, str] = {}
        prompts: dict[str, CodeLoc] = {}
        file_has_llm = False

        for idx, line in enumerate(lines):
            lineno = idx + 1
            mc = _MODEL_CONST_RE.search(line)
            if mc:
                model_consts[mc.group(1)] = mc.group(2)

            pm = _PROMPT_CONST_RE.match(line) or _PROMPT_FN_RE.match(line)
            if pm:
                pname = pm.group(1)
                if pname:
                    loc = CodeLoc(path=rel, line=lineno, symbol=pname)
                    prompts[pname] = loc
                    sites.append(
                        AISite(
                            id=site_id(rel, pname, "prompt"),
                            kind="prompt",
                            loc=loc,
                            sdk=None,
                            prompt_ref=loc,
                            has_eval=has_eval(None, pname),
                            evidence=[f"prompt definition `{pname}`"],
                        )
                    )

        for idx, line in enumerate(lines):
            lineno = idx + 1
            symbol = _enclosing_symbol(lines, idx)
            llm_match: tuple[str, str] | None = None

            if has_vercel_ai:
                vm = re.search(r"\b(streamText|generateText|generateObject|streamObject)\s*\(", line)
                if vm:
                    sdk = "vercel-ai-openrouter" if has_openrouter else "vercel-ai"
                    llm_match = (sdk, vm.group(1))

            if llm_match is None and re.search(r"\bchat\.completions\.create\s*\(|\bresponses\.create\s*\(", line):
                llm_match = ("openai", "chat.completions.create" if "completions" in line else "responses.create")

            if llm_match is None and re.search(r"\bmessages\.create\s*\(", line):
                llm_match = ("anthropic", "messages.create")

            if llm_match is None and has_google and re.search(r"\bgenerateContent(?:Stream)?\s*\(", line):
                llm_match = ("google-genai", "generateContent")

            if llm_match is None and has_langchain and re.search(r"\.\s*invoke\s*\(", line):
                llm_match = ("langchain-js", "invoke")

            if llm_match is None and re.search(r"""\bspawn\s*\(\s*["'](codex|claude)["']""", line):
                cli_name = re.search(r"""["'](codex|claude)["']""", line)
                cli_label = cli_name.group(1) if cli_name else "cli"
                llm_match = (f"{cli_label}-cli", f"spawn({cli_label})")

            if llm_match is None:
                for wname, (wsdk, wpath) in wrapper_symbols.items():
                    if wpath != rel and re.search(rf"\b{re.escape(wname)}\s*\(", line):
                        llm_match = (wsdk, f"wrapper `{wname}`")
                        break

            if llm_match:
                file_has_llm = True
                sdk, call_label = llm_match
                model = _extract_model_near(lines, idx, model_consts)
                window = "\n".join(lines[idx : min(len(lines), idx + 16)])
                prompt_ref = None
                evidence = [f"{sdk} call `{call_label}`"]
                if model:
                    evidence.append(f"model `{model}`")
                for pname, ploc in prompts.items():
                    if pname in window:
                        prompt_ref = ploc
                        evidence.append(f"uses prompt `{pname}`")
                        break
                if prompt_ref is None:
                    sys_call = re.search(r"\bsystem\s*:\s*([A-Za-z_$][\w$]*)\s*\(", window)
                    if sys_call:
                        evidence.append(f"system prompt builder `{sys_call.group(1)}`")

                llm_key = f"{symbol or ''}:{sdk}" if sdk else symbol
                sites.append(
                    AISite(
                        id=site_id(rel, llm_key, "llm_call"),
                        kind="llm_call",
                        loc=CodeLoc(path=rel, line=lineno, symbol=symbol),
                        sdk=sdk,
                        prompt_ref=prompt_ref,
                        has_eval=has_eval(symbol, prompt_ref.symbol if prompt_ref else None),
                        evidence=evidence,
                        model=model,
                    )
                )
                if re.search(r"\btools\s*:", window):
                    sites.append(
                        AISite(
                            id=site_id(rel, symbol, "tool"),
                            kind="tool",
                            loc=CodeLoc(path=rel, line=lineno, symbol=symbol),
                            sdk=sdk,
                            has_eval=has_eval(symbol, None),
                            evidence=["call passes a `tools:` map"],
                        )
                    )

            # Standalone tool definitions (Vercel AI SDK tool({ ... }) or MCP server.tool(...))
            if has_vercel_ai and re.search(r"\btool\s*\(\s*\{", line):
                sites.append(
                    AISite(
                        id=site_id(rel, symbol, "tool"),
                        kind="tool",
                        loc=CodeLoc(path=rel, line=lineno, symbol=symbol),
                        sdk="vercel-ai",
                        has_eval=has_eval(symbol, None),
                        evidence=["Vercel AI SDK `tool({...})` definition"],
                    )
                )
            elif re.search(r"\b(?:server|mcp)\.tool\s*\(", line):
                sites.append(
                    AISite(
                        id=site_id(rel, symbol, "tool"),
                        kind="tool",
                        loc=CodeLoc(path=rel, line=lineno, symbol=symbol),
                        sdk="mcp",
                        has_eval=has_eval(symbol, None),
                        evidence=["MCP `.tool(...)` registration"],
                    )
                )

            # Retrieval sites (OpenInference span or retriever calls)
            if re.search(
                r"""openinference\.span\.kind["']\s*:\s*["']RETRIEVER["']|\bsimilaritySearch\s*\(|\basRetriever\s*\(|\bretrieveForTurn\s*\(""",
                line,
            ):
                sites.append(
                    AISite(
                        id=site_id(rel, symbol, "retrieval"),
                        kind="retrieval",
                        loc=CodeLoc(path=rel, line=lineno, symbol=symbol),
                        sdk="openinference" if "openinference" in line else None,
                        has_eval=has_eval(symbol, None),
                        evidence=["retrieval span or retriever call"],
                    )
                )

        # Output parsers / post-processors in files that invoke an LLM
        if file_has_llm:
            for idx, line in enumerate(lines):
                lineno = idx + 1
                pm = re.search(r"\b(JSON\.parse|\.safeParse|\.parse|finalizeSources|finalizeAnswer)\s*\(", line)
                if pm:
                    symbol = _enclosing_symbol(lines, idx)
                    sites.append(
                        AISite(
                            id=site_id(rel, symbol, "parser"),
                            kind="parser",
                            loc=CodeLoc(path=rel, line=lineno, symbol=symbol),
                            sdk=None,
                            has_eval=has_eval(symbol, None),
                            evidence=[f"parses or post-processes output with `{pm.group(1)}`"],
                        )
                    )

    unique: dict[str, AISite] = {}
    for site in sites:
        current = unique.get(site.id)
        if current is None or site.loc.line < current.loc.line:
            unique[site.id] = site
    return sorted(unique.values(), key=lambda s: (s.loc.path, s.loc.line, s.kind))
