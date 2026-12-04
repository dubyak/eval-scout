"""LLM port for Eval Scout: Codex CLI, Claude Code CLI, cache wrapper, and FakeLLM."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Protocol

from eval_scout.workspace import Workspace

COMMON_BIN_DIRS = (
    Path.home() / ".local" / "bin",
    Path("/opt/homebrew/bin"),
    Path("/usr/local/bin"),
    Path.home() / ".npm-global" / "bin",
    Path.home() / ".volta" / "bin",
)


class LLMError(RuntimeError):
    """Raised when an LLM backend cannot run or returns invalid structured output."""


class LLM(Protocol):
    name: str

    def complete_json(self, prompt: str) -> Any: ...


def find_cli_binary(binary: str, override: str | None = None) -> str | None:
    if override:
        p = Path(override).expanduser()
        if p.exists():
            return str(p)
        found = shutil.which(override)
        if found:
            return found
    found = shutil.which(binary)
    if found:
        return found
    for directory in COMMON_BIN_DIRS:
        candidate = directory / binary
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def extract_json(text: str) -> Any:
    """Extract a JSON object or array from raw model text or fenced code blocks."""
    cleaned = text.strip()
    if not cleaned:
        raise LLMError("LLM returned empty output.")

    # Direct JSON
    try:
        parsed = json.loads(cleaned)
        # Unwrap Claude CLI --output-format json envelope if present
        if isinstance(parsed, dict) and "result" in parsed and isinstance(parsed["result"], str):
            inner = parsed["result"].strip()
            if inner:
                try:
                    return extract_json(inner)
                except LLMError:
                    pass
        return parsed
    except json.JSONDecodeError:
        pass

    # Fenced ```json ... ``` or ``` ... ``` block
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    for block in fenced:
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            continue

    # Outermost {...} or [...]
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = cleaned.find(open_ch)
        end = cleaned.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue

    raise LLMError(f"Could not parse JSON from LLM output: {cleaned[:200]!r}")


class CodexCLI:
    """Invoke local `codex exec` in read-only ephemeral mode."""

    def __init__(self, model: str | None = None, binary: str | None = None, timeout: int = 120):
        resolved = find_cli_binary("codex", override=binary)
        if not resolved:
            raise LLMError("`codex` CLI was not found on PATH or standard bin directories.")
        self.binary = resolved
        self.model = model
        self.timeout = timeout
        self.name = f"codex:{model or 'default'}"

    def _run_once(self, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="eval-scout-codex-") as tmp:
            out_file = Path(tmp) / "last.txt"
            cmd = [
                self.binary,
                "exec",
                "-s",
                "read-only",
                "-C",
                tmp,
                "--skip-git-repo-check",
                "--ephemeral",
                "-o",
                str(out_file),
            ]
            if self.model:
                cmd.extend(["-m", self.model])
            cmd.append("-")
            proc = subprocess.run(
                cmd,
                input=prompt,
                text=True,
                capture_output=True,
                timeout=self.timeout,
                check=False,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip()[:300]
                raise LLMError(f"codex exec failed (exit {proc.returncode}): {detail}")
            if out_file.exists():
                return out_file.read_text(encoding="utf-8").strip()
            return proc.stdout.strip()

    def complete_json(self, prompt: str) -> Any:
        raw = self._run_once(prompt)
        try:
            return extract_json(raw)
        except LLMError:
            retry_prompt = (
                prompt
                + "\n\nYour previous reply was not valid JSON. Return ONLY valid JSON with no markdown or extra text."
            )
            return extract_json(self._run_once(retry_prompt))


class ClaudeCodeCLI:
    """Invoke local `claude -p` in non-interactive print mode."""

    def __init__(self, model: str | None = None, binary: str | None = None, timeout: int = 120):
        resolved = find_cli_binary("claude", override=binary)
        if not resolved:
            raise LLMError("`claude` CLI was not found on PATH or standard bin directories.")
        self.binary = resolved
        self.model = model
        self.timeout = timeout
        self.name = f"claude:{model or 'default'}"

    def _run_once(self, prompt: str) -> str:
        cmd = [self.binary, "-p", "--output-format", "json"]
        if self.model:
            cmd.extend(["--model", self.model])
        proc = subprocess.run(
            cmd,
            input=prompt,
            text=True,
            capture_output=True,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[:300]
            raise LLMError(f"claude -p failed (exit {proc.returncode}): {detail}")
        return proc.stdout.strip()

    def complete_json(self, prompt: str) -> Any:
        raw = self._run_once(prompt)
        try:
            return extract_json(raw)
        except LLMError:
            retry_prompt = (
                prompt
                + "\n\nReturn ONLY a single valid JSON object or array, with no prose."
            )
            return extract_json(self._run_once(retry_prompt))


class CachedLLM:
    """Disk-cached wrapper around any LLM using sha256(name + prompt)."""

    def __init__(self, inner: LLM, ws: Workspace):
        self.inner = inner
        self.ws = ws
        self.name = inner.name

    def _key(self, prompt: str) -> str:
        digest = hashlib.sha256(f"{self.name}\n{prompt}".encode("utf-8")).hexdigest()[:24]
        return f"llm_{digest}"

    def complete_json(self, prompt: str) -> Any:
        key = self._key(prompt)
        cached = self.ws.cache_get(key)
        if cached is not None:
            return cached
        result = self.inner.complete_json(prompt)
        self.ws.cache_set(key, result)
        return result


class FakeLLM:
    """Deterministic offline LLM for tests and dry-runs."""

    def __init__(self, responder=None):
        self.name = "fake"
        self.calls: list[str] = []
        self._responder = responder

    def complete_json(self, prompt: str) -> Any:
        self.calls.append(prompt)
        if self._responder is not None:
            return self._responder(prompt)

        lower = prompt.lower()
        if "stage: hypothesize" in lower:
            return {
                "hypotheses": [
                    {
                        "failure": "Output invents details that contradict tool or retrieval context.",
                        "check_kind": "judge",
                    },
                    {
                        "failure": "Structured output misses a required field or fails JSON parsing.",
                        "check_kind": "code",
                    },
                    {
                        "failure": "Reply omits a required policy or constraint from the input.",
                        "check_kind": "judge",
                    },
                ]
            }

        if "stage: cluster" in lower:
            # Extract trace IDs mentioned in the prompt so clustering is realistic
            ids = re.findall(r'"trace_id"\s*:\s*"([^"]+)"', prompt)
            tags = re.findall(r'"tags"\s*:\s*\[([^\]]*)\]', prompt)
            tag_groups: dict[str, list[str]] = {}
            for idx, tid in enumerate(ids):
                raw_tags = tags[idx] if idx < len(tags) else ""
                found = re.findall(r'"([^"]+)"', raw_tags)
                bucket = found[0] if found else "unclustered_failure"
                tag_groups.setdefault(bucket, []).append(tid)
            modes = []
            for slug, tids in sorted(tag_groups.items()):
                modes.append(
                    {
                        "id": slug,
                        "name": slug.replace("_", " ").title(),
                        "definition": f"The output exhibits the `{slug}` failure described in the labeled traces.",
                        "trace_ids": tids,
                    }
                )
            return {"failure_modes": modes}

        if "stage: draft" in lower:
            if "check_kind_hint: code" in lower or "json" in lower and "schema" in lower:
                return {
                    "kind": "code_assert",
                    "assert_code_body": "def detects(trace):\n    return not bool(trace.get('output'))\n",
                    "judge_prompt": None,
                }
            return {
                "kind": "llm_judge",
                "assert_code_body": None,
                "judge_prompt": (
                    "Decide whether the trace output exhibits the named failure mode. "
                    'Return JSON {"failure_present": true|false, "reason": "..."}.'
                ),
            }

        if "stage: judge" in lower:
            # Deterministic stand-in: looks for explicit failure clues in trace JSON
            failure = any(
                token in lower
                for token in ('"bad": true', '"invented"', "9pm", "10pm", "11pm", "without permit", "missed_permit")
            )
            return {"failure_present": failure, "reason": "FakeLLM deterministic check."}

        return {}


def resolve_llm(
    backend: str = "auto",
    ws: Workspace | None = None,
    model: str | None = None,
    use_cache: bool = True,
) -> LLM:
    choice = backend.lower().strip()
    llm: LLM
    if choice == "fake":
        llm = FakeLLM()
    elif choice == "codex":
        llm = CodexCLI(model=model)
    elif choice == "claude":
        llm = ClaudeCodeCLI(model=model)
    elif choice == "auto":
        if find_cli_binary("codex"):
            llm = CodexCLI(model=model)
        elif find_cli_binary("claude"):
            llm = ClaudeCodeCLI(model=model)
        else:
            raise LLMError(
                "Neither `codex` nor `claude` CLI was found. Install one, or pass `--llm fake` for offline dry-runs."
            )
    else:
        raise ValueError(f"Unknown LLM backend: {backend}")

    if use_cache and ws is not None and choice != "fake":
        return CachedLLM(llm, ws)
    return llm
