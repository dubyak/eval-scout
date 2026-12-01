"""Thin CLI for Eval Scout helpers."""

from __future__ import annotations

import argparse
from pathlib import Path

from eval_scout.rank import rank
from eval_scout.report import write_report
from eval_scout.sample import sample_traces
from eval_scout.scan import scan
from eval_scout.types import (
    AISite,
    EvalSpec,
    FailureMode,
    Hypothesis,
    JudgeValidation,
    Label,
    RankedSite,
    Trace,
)
from eval_scout.validate import validate
from eval_scout.workspace import Workspace


def _repo(args) -> Path:
    return Path(args.repo).resolve()


def cmd_scan(args) -> int:
    repo = _repo(args)
    sites = scan(repo)
    Workspace(repo).write("sites.json", sites)
    print(f"Found {len(sites)} sites. Wrote .eval-scout/sites.json")
    return 0 if sites else 1


def cmd_rank(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    sites = ws.load("sites.json", AISite)
    ranked = rank(sites, repo)
    ws.write("ranked.json", ranked)
    print(f"Ranked {len(ranked)} sites. Wrote .eval-scout/ranked.json")
    for item in ranked[:5]:
        symbol = item.site.loc.symbol or "(module)"
        print(f"  {item.score:.1f} {symbol} ({item.site.kind}): {item.reason}")
    return 0 if ranked else 1


def _load_traces(path: Path) -> list[Trace]:
    import json

    from eval_scout.types import from_dict

    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(from_dict(Trace, json.loads(line)))
    return rows


def _load_labels(path: Path) -> list[Label]:
    import json

    from eval_scout.types import from_dict

    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(from_dict(Label, json.loads(line)))
    return rows


def cmd_sample(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    traces = _load_traces(Path(args.traces).resolve())
    ranked = ws.optional("ranked.json", RankedSite)
    sample = sample_traces(traces, ranked, n=args.n, seed=args.seed)
    ws.write("sample.jsonl", sample)
    print(f"Sampled {len(sample)} traces from {len(traces)}. Wrote .eval-scout/sample.jsonl")
    return 0 if sample else 1


def cmd_validate(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    labels = _load_labels(Path(args.labels).resolve())
    specs = ws.optional("evals.json", EvalSpec)
    traces = ws.optional("sample.jsonl", Trace)
    if not traces:
        traces_path = Path(args.traces) if getattr(args, "traces", None) else repo / "traces.jsonl"
        if traces_path.exists():
            traces = _load_traces(traces_path)
    results = validate(specs, labels, traces, repo)
    ws.write("judge_validation.json", results)
    ws.write("labels.jsonl", labels)
    for item in results:
        bar = "clears bar" if item.passes_bar else "below bar"
        print(
            f"{item.eval_id}: TPR={item.tpr:.1%} TNR={item.tnr:.1%} n={item.n} ({bar})"
        )
        if item.note:
            print(f"  {item.note}")
    return 0 if results else 1


def cmd_report(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    sites = ws.optional("sites.json", AISite)
    ranked = ws.optional("ranked.json", RankedSite)
    hypotheses = ws.optional("hypotheses.json", Hypothesis)
    modes = ws.optional("failure_modes.json", FailureMode)
    specs = ws.optional("evals.json", EvalSpec)
    validations = ws.optional("judge_validation.json", JudgeValidation)
    labels = ws.optional("labels.jsonl", Label)
    write_report(ws, sites, ranked, hypotheses, modes, specs, validations, labels)
    print("Wrote .eval-scout/EVALS.md")
    return 0


def cmd_run(args) -> int:
    # Chain the example path. Extra artifact copies are handled by scripts/run_example.py
    if cmd_scan(args) != 0:
        return 1
    if cmd_rank(args) != 0:
        return 1
    if cmd_sample(args) != 0:
        return 1
    if cmd_validate(args) != 0:
        return 1
    return cmd_report(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eval_scout", description="Eval Scout v1 helpers")
    parser.add_argument("--repo", default=".", help="Repository to scan or write artifacts into")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("scan", help="Scan Python files for AI sites")
    sub.add_parser("rank", help="Rank sites by static blast radius")

    sample = sub.add_parser("sample", help="Stratified sample of traces")
    sample.add_argument("--traces", required=True, help="Path to traces.jsonl")
    sample.add_argument("--n", type=int, default=60)
    sample.add_argument("--seed", type=int, default=42)

    validate_p = sub.add_parser("validate", help="Validate detectors against holdout labels")
    validate_p.add_argument("--labels", required=True, help="Path to labels.jsonl")
    validate_p.add_argument("--traces", default=None, help="Fallback traces.jsonl if no sample is stored")

    sub.add_parser("report", help="Write EVALS.md")

    run = sub.add_parser("run", help="Scan, rank, sample, validate, and report")
    run.add_argument("--traces", required=True)
    run.add_argument("--labels", required=True)
    run.add_argument("--n", type=int, default=60)
    run.add_argument("--seed", type=int, default=42)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    commands = {
        "scan": cmd_scan,
        "rank": cmd_rank,
        "sample": cmd_sample,
        "validate": cmd_validate,
        "report": cmd_report,
        "run": cmd_run,
    }
    return commands[args.command](args)
