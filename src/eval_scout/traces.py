"""Trace importers (JSONL and Phoenix/OpenInference) and print-only instrument snippets."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from eval_scout.types import RankedSite, Trace


def _as_dict(value: Any, key: str) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    return parsed
                return {key: parsed}
            except json.JSONDecodeError:
                pass
        return {key: value}
    if value is None:
        return {}
    return {key: value}


def _normalize_span(row: dict, idx: int, default_site_id: str | None = None) -> Trace | None:
    """Normalize an OpenInference / Phoenix span record into a Trace."""
    attrs = row.get("attributes") if isinstance(row.get("attributes"), dict) else {}
    # Flatten dotted Phoenix attributes if present at top level
    if not attrs:
        attrs = {k: v for k, v in row.items() if "." in k}

    span_kind = str(
        attrs.get("openinference.span.kind")
        or row.get("span_kind")
        or ""
    ).upper()
    if span_kind and span_kind not in {"LLM", "CHAIN", "AGENT", "RETRIEVER"}:
        return None

    context = row.get("context") if isinstance(row.get("context"), dict) else {}
    trace_id = str(
        row.get("id")
        or context.get("span_id")
        or context.get("trace_id")
        or row.get("span_id")
        or row.get("trace_id")
        or f"phx_{idx + 1:04d}"
    )
    site_id = (
        row.get("site_id")
        or attrs.get("eval_scout.site_id")
        or row.get("name")
        or default_site_id
    )
    raw_input = (
        attrs.get("input.value")
        if "input.value" in attrs
        else row.get("input") or attrs.get("llm.input_messages")
    )
    raw_output = (
        attrs.get("output.value")
        if "output.value" in attrs
        else row.get("output") or attrs.get("llm.output_messages")
    )
    status = str(row.get("status_code") or row.get("status") or "").upper()
    meta: dict[str, Any] = {
        "source": "phoenix",
        "span_kind": span_kind or "UNKNOWN",
    }
    if attrs.get("llm.model_name"):
        meta["model"] = attrs["llm.model_name"]
    if status == "ERROR":
        meta["error"] = True
    if row.get("latency_ms") is not None:
        meta["latency_ms"] = row["latency_ms"]
        if float(row["latency_ms"]) >= 8000:
            meta["long"] = True
    if isinstance(raw_output, str) and len(raw_output) >= 1200:
        meta["long"] = True

    return Trace(
        id=trace_id,
        site_id=str(site_id) if site_id is not None else None,
        input=_as_dict(raw_input, "text"),
        output=_as_dict(raw_output, "text"),
        meta=meta,
    )


def normalize_trace_row(row: dict, idx: int, default_site_id: str | None = None) -> Trace | None:
    """Normalize native Eval Scout JSONL, generic chat JSONL, or OpenInference span rows."""
    if not isinstance(row, dict):
        return None
    if "attributes" in row or "span_kind" in row or any(k.startswith("openinference.") for k in row):
        return _normalize_span(row, idx, default_site_id=default_site_id)

    trace_id = str(row.get("id") or row.get("trace_id") or f"t{idx + 1:04d}")
    site_id = row.get("site_id") or row.get("site") or default_site_id

    if "input" in row:
        inp = _as_dict(row["input"], "text")
    elif "messages" in row:
        inp = {"messages": row["messages"]}
    elif "prompt" in row or "message" in row:
        inp = {"message": row.get("prompt") or row.get("message")}
    else:
        inp = {k: v for k, v in row.items() if k not in {"id", "trace_id", "site_id", "output", "response", "answer", "meta"}}

    if "output" in row:
        out = _as_dict(row["output"], "text")
    elif "response" in row:
        out = _as_dict(row["response"], "text")
    elif "answer" in row:
        out = _as_dict(row["answer"], "text")
    elif "completion" in row:
        out = _as_dict(row["completion"], "text")
    else:
        out = {}

    meta = dict(row.get("meta") or {}) if isinstance(row.get("meta"), dict) else {}
    if row.get("error"):
        meta["error"] = True
    if row.get("model") and "model" not in meta:
        meta["model"] = row["model"]

    return Trace(
        id=trace_id,
        site_id=str(site_id) if site_id is not None else None,
        input=inp,
        output=out,
        meta=meta,
    )


def import_traces_file(path: str | Path, default_site_id: str | None = None) -> list[Trace]:
    """Import traces from a JSONL or JSON file (native, generic, or Phoenix/OpenInference export)."""
    src = Path(path).resolve()
    raw_text = src.read_text(encoding="utf-8").strip()
    if not raw_text:
        return []

    rows: list[dict] = []
    if src.suffix.lower() == ".json" or raw_text.startswith("[") or (
        raw_text.startswith("{") and "\n{" not in raw_text
    ):
        parsed = json.loads(raw_text)
        if isinstance(parsed, list):
            rows = [r for r in parsed if isinstance(r, dict)]
        elif isinstance(parsed, dict):
            if isinstance(parsed.get("data"), list):
                rows = [r for r in parsed["data"] if isinstance(r, dict)]
            elif isinstance(parsed.get("spans"), list):
                rows = [r for r in parsed["spans"] if isinstance(r, dict)]
            elif isinstance(parsed.get("traces"), list):
                rows = [r for r in parsed["traces"] if isinstance(r, dict)]
            else:
                rows = [parsed]
    else:
        for line in raw_text.splitlines():
            if line.strip():
                obj = json.loads(line)
                if isinstance(obj, dict):
                    rows.append(obj)

    traces: list[Trace] = []
    seen: set[str] = set()
    for idx, row in enumerate(rows):
        trace = normalize_trace_row(row, idx, default_site_id=default_site_id)
        if trace is None or trace.id in seen:
            continue
        seen.add(trace.id)
        traces.append(trace)
    return traces


def import_phoenix_url(
    base_url: str = "http://localhost:6006",
    project: str = "default",
    limit: int = 200,
    timeout: int = 10,
) -> list[Trace]:
    """Pull spans directly from a running Arize Phoenix REST endpoint."""
    base = base_url.rstrip("/")
    encoded = urllib.parse.quote(project, safe="")
    url = f"{base}/v1/projects/{encoded}/spans?limit={int(limit)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach Phoenix at {url}: {exc}") from exc

    rows = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    traces: list[Trace] = []
    seen: set[str] = set()
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        trace = _normalize_span(row, idx)
        if trace is None or trace.id in seen:
            continue
        seen.add(trace.id)
        traces.append(trace)
    return traces


def instrument_snippet(ranked: list[RankedSite], lang: str = "auto") -> str:
    """Return a print-only tracing snippet for the top site. Never edits user code."""
    top = next((r for r in ranked if r.site.kind == "llm_call"), ranked[0] if ranked else None)
    site_id_val = top.site.id if top else "site_id_here"
    symbol = (top.site.loc.symbol or "ai_call") if top else "ai_call"
    path = top.site.loc.path if top else "app.py"

    chosen_lang = lang.lower().strip()
    if chosen_lang == "auto":
        chosen_lang = "ts" if path.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs")) else "python"

    if chosen_lang in {"ts", "typescript", "js"}:
        return (
            f"// Print-only snippet for {path} ({symbol}, site_id={site_id_val})\n"
            "// Append traces to .eval-scout/traces.jsonl without altering production responses.\n"
            'import { appendFileSync, mkdirSync } from "node:fs";\n'
            'import { randomUUID } from "node:crypto";\n\n'
            "export function logEvalTrace(input: Record<string, unknown>, output: Record<string, unknown>, meta: Record<string, unknown> = {}) {\n"
            '  mkdirSync(".eval-scout", { recursive: true });\n'
            "  const row = {\n"
            "    id: randomUUID().slice(0, 12),\n"
            f'    site_id: "{site_id_val}",\n'
            "    input,\n"
            "    output,\n"
            "    meta,\n"
            "  };\n"
            '  appendFileSync(".eval-scout/traces.jsonl", JSON.stringify(row) + "\\n");\n'
            "}\n"
        )

    return (
        f"# Print-only snippet for {path} ({symbol}, site_id={site_id_val})\n"
        "# Wrap your LLM call to append traces to .eval-scout/traces.jsonl.\n"
        "import json, uuid\n"
        "from functools import wraps\n"
        "from pathlib import Path\n\n"
        f'def trace_eval_scout(site_id: str = "{site_id_val}", out: str = ".eval-scout/traces.jsonl"):\n'
        "    def decorator(fn):\n"
        "        @wraps(fn)\n"
        "        def wrapped(*args, **kwargs):\n"
        "            err = None\n"
        "            try:\n"
        "                result = fn(*args, **kwargs)\n"
        "            except Exception as exc:\n"
        "                err = str(exc)\n"
        "                raise\n"
        "            finally:\n"
        "                path = Path(out)\n"
        "                path.parent.mkdir(parents=True, exist_ok=True)\n"
        "                row = {\n"
        '                    "id": uuid.uuid4().hex[:12],\n'
        '                    "site_id": site_id,\n'
        '                    "input": {"args": list(args), "kwargs": kwargs},\n'
        '                    "output": {} if err else (result if isinstance(result, dict) else {"text": str(result)}),\n'
        '                    "meta": {"error": bool(err)},\n'
        "                }\n"
        '                with path.open("a", encoding="utf-8") as fh:\n'
        '                    fh.write(json.dumps(row, default=str) + "\\n")\n'
        "            return result\n"
        "        return wrapped\n"
        "    return decorator\n"
    )
