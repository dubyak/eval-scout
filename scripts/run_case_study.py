#!/usr/bin/env python3
"""Run the openai/openai-cs-agents-demo case study end to end offline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from eval_scout.export import export_all
from eval_scout.rank import rank
from eval_scout.report import write_report
from eval_scout.sample import sample_traces
from eval_scout.scan import scan
from eval_scout.types import (
    AISite,
    EvalSpec,
    FailureMode,
    Hypothesis,
    Label,
    RankedSite,
    Trace,
    from_dict,
)
from eval_scout.validate import validate
from eval_scout.workspace import Workspace

CASE_STUDY = ROOT / "case-studies" / "openai-cs-agents-demo"


def _load_jsonl(path: Path, model):
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(from_dict(model, json.loads(line)))
    return rows


def _load_json(path: Path, model):
    data = json.loads(path.read_text(encoding="utf-8"))
    return [from_dict(model, row) for row in data]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the openai-cs-agents-demo case study.")
    parser.add_argument(
        "--source",
        default=None,
        help="Optional path to a local clone of openai/openai-cs-agents-demo to re-scan live.",
    )
    args = parser.parse_args(argv)

    if not CASE_STUDY.is_dir():
        print("Missing case-studies/openai-cs-agents-demo", file=sys.stderr)
        return 1

    ws = Workspace(CASE_STUDY)
    if args.source:
        src_path = Path(args.source).resolve()
        sites = scan(src_path)
        ranked = rank(sites, src_path)
        ws.write("sites.json", sites)
        ws.write("ranked.json", ranked)
        print(f"Re-scanned {src_path.name}: {len(sites)} sites.")
    else:
        sites = ws.load("sites.json", AISite)
        ranked = ws.load("ranked.json", RankedSite)
        print(f"Loaded committed scan snapshot: {len(sites)} sites.")

    print("Top 5 ranked sites:")
    for item in ranked[:5]:
        symbol = item.site.loc.symbol or "(module)"
        print(f"  {item.score:4.1f} {symbol} ({item.site.kind}): {item.reason}")

    traces = _load_jsonl(CASE_STUDY / "traces.jsonl", Trace)
    sample = sample_traces(traces, ranked, n=len(traces), seed=42)
    ws.write("sample.jsonl", sample)

    labels = _load_jsonl(CASE_STUDY / "labels.jsonl", Label)
    hypotheses = _load_json(CASE_STUDY / "hypotheses.json", Hypothesis)
    modes = _load_json(CASE_STUDY / "failure_modes.json", FailureMode)
    specs = _load_json(CASE_STUDY / "evals.json", EvalSpec)
    ws.write("labels.jsonl", labels)
    ws.write("hypotheses.json", hypotheses)
    ws.write("failure_modes.json", modes)
    ws.write("evals.json", specs)

    results = validate(specs, labels, traces, CASE_STUDY)
    ws.write("judge_validation.json", results)
    print("Holdout validation:")
    for item in results:
        bar = "clears bar" if item.passes_bar else "below bar"
        print(
            f"  {item.eval_id}: TPR={item.tpr:.1%} ({item.n_positive} fail) "
            f"TNR={item.tnr:.1%} ({item.n_negative} pass) n={item.n} ({bar})"
        )
        if item.disagreements:
            print(f"    Disagreements: {', '.join(item.disagreements)}")
        if item.note:
            print(f"    {item.note}")

    exported = export_all(
        specs=specs,
        validations=results,
        traces=traces,
        labels=labels,
        targets=["pytest", "promptfoo"],
        out_dir=CASE_STUDY / "evals",
    )
    for path in exported:
        print(f"Exported {path.relative_to(ROOT)}")

    write_report(ws, sites, ranked, hypotheses, modes, specs, results, labels, traces=traces)
    print(f"Wrote {ws.path('EVALS.md').relative_to(ROOT)} and {ws.path('report.html').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
