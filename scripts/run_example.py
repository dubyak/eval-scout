#!/usr/bin/env python3
"""Run the Pineton Parks example end to end, offline and deterministically."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from eval_scout.rank import rank
from eval_scout.report import write_report
from eval_scout.sample import sample_traces
from eval_scout.scan import scan
from eval_scout.types import EvalSpec, FailureMode, Hypothesis, Label, Trace, from_dict
from eval_scout.validate import validate
from eval_scout.workspace import Workspace


EXAMPLE = ROOT / "examples" / "pineton-parks"


def _load_jsonl(path: Path, model):
    import json

    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(from_dict(model, json.loads(line)))
    return rows


def _load_json(path: Path, model):
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    return [from_dict(model, row) for row in data]


def main() -> int:
    if not EXAMPLE.is_dir():
        print("Missing examples/pineton-parks", file=sys.stderr)
        return 1

    ws = Workspace(EXAMPLE)
    sites = scan(EXAMPLE)
    llm_sites = [site for site in sites if site.kind == "llm_call"]
    if not llm_sites:
        print("Scan found no llm_call sites", file=sys.stderr)
        return 1
    ws.write("sites.json", sites)
    print(f"Scanned {len(sites)} sites ({len(llm_sites)} llm_call).")

    ranked = rank(sites, EXAMPLE)
    if not ranked:
        print("Rank produced no sites", file=sys.stderr)
        return 1
    ws.write("ranked.json", ranked)
    print("Top sites:")
    for item in ranked[:6]:
        symbol = item.site.loc.symbol or "(module)"
        print(f"  {item.score:.1f} {symbol} ({item.site.kind}): {item.reason}")

    traces = _load_jsonl(EXAMPLE / "traces.jsonl", Trace)
    sample = sample_traces(traces, ranked, n=24, seed=42)
    ws.write("sample.jsonl", sample)
    print(f"Sampled {len(sample)} of {len(traces)} traces.")

    labels = _load_jsonl(EXAMPLE / "labels.jsonl", Label)
    hypotheses = _load_json(EXAMPLE / "hypotheses.json", Hypothesis)
    modes = _load_json(EXAMPLE / "failure_modes.json", FailureMode)
    specs = _load_json(EXAMPLE / "evals.json", EvalSpec)
    ws.write("labels.jsonl", labels)
    ws.write("hypotheses.json", hypotheses)
    ws.write("failure_modes.json", modes)
    ws.write("evals.json", specs)

    results = validate(specs, labels, traces, EXAMPLE)
    if not results or any(
        item.tpr is None or item.tnr is None for item in results  # type: ignore[comparison-overlap]
    ):
        print("Validation did not produce TPR and TNR", file=sys.stderr)
        return 1
    ws.write("judge_validation.json", results)
    for item in results:
        bar = "clears bar" if item.passes_bar else "below bar"
        print(
            f"  {item.eval_id}: TPR={item.tpr:.1%} TNR={item.tnr:.1%} n={item.n} ({bar})"
        )
        if item.note:
            print(f"    {item.note}")

    text = write_report(ws, sites, ranked, hypotheses, modes, specs, results, labels, traces=traces)
    print(f"Wrote {ws.path('EVALS.md')}")
    if "invented hours" not in text.lower() and "invented_hours" not in text:
        print("EVALS.md is missing invented hours", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
