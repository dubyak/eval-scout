"""CLI for Eval Scout v1 pipeline stages."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from eval_scout.annotate import serve_annotator
from eval_scout.cluster import cluster, update_confirmed_hypotheses
from eval_scout.draft import draft_all
from eval_scout.export import export_all
from eval_scout.hypothesize import hypothesize
from eval_scout.llm import resolve_llm
from eval_scout.rank import rank
from eval_scout.report import write_report
from eval_scout.sample import sample_traces
from eval_scout.scan import scan
from eval_scout.traces import import_phoenix_url, import_traces_file, instrument_snippet
from eval_scout.types import (
    AISite,
    EvalSpec,
    FailureMode,
    Hypothesis,
    JudgeValidation,
    Label,
    RankedSite,
    Trace,
    from_dict,
)
from eval_scout.validate import BAR, MIN_CLASS_N, validate
from eval_scout.workspace import Workspace


def _repo(args) -> Path:
    return Path(args.repo).resolve()


def _load_labels(path: Path) -> list[Label]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(from_dict(Label, json.loads(line)))
    return rows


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


def cmd_hypothesize(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    ranked = ws.load("ranked.json", RankedSite)
    llm = resolve_llm(args.llm, ws=ws, model=args.model, use_cache=not args.no_cache)
    hyps = hypothesize(ranked, llm=llm, repo=repo, top_n=args.top)
    ws.write("hypotheses.json", hyps)
    print(f"Wrote {len(hyps)} unconfirmed hypotheses to .eval-scout/hypotheses.json")
    return 0 if hyps else 1


def cmd_instrument(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    ranked = ws.optional("ranked.json", RankedSite)
    print(instrument_snippet(ranked, lang=args.lang))
    return 0


def cmd_import(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    if args.phoenix_url:
        traces = import_phoenix_url(
            base_url=args.phoenix_url,
            project=args.project,
            limit=args.limit,
        )
    elif args.file:
        traces = import_traces_file(args.file, default_site_id=args.site_id)
    else:
        raise ValueError("Provide either --file PATH or --phoenix-url URL")
    ws.write("traces.jsonl", traces)
    print(f"Imported {len(traces)} traces to .eval-scout/traces.jsonl")
    return 0 if traces else 1


def cmd_sample(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    if args.traces:
        traces = import_traces_file(args.traces)
    elif ws.exists("traces.jsonl"):
        traces = ws.load("traces.jsonl", Trace)
    else:
        raise FileNotFoundError("No --traces provided and .eval-scout/traces.jsonl does not exist.")
    ranked = ws.optional("ranked.json", RankedSite)
    sample = sample_traces(traces, ranked, n=args.n, seed=args.seed)
    ws.write("sample.jsonl", sample)
    print(f"Sampled {len(sample)} traces from {len(traces)}. Wrote .eval-scout/sample.jsonl")
    return 0 if sample else 1


def cmd_annotate(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    traces_path = Path(args.traces).resolve() if args.traces else None
    serve_annotator(
        ws=ws,
        host=args.host,
        port=args.port,
        annotator=args.annotator,
        traces_path=traces_path,
        open_browser=not args.no_open,
    )
    return 0


def cmd_cluster(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    labels = ws.load("labels.jsonl", Label)
    hypotheses = ws.optional("hypotheses.json", Hypothesis)
    traces = ws.optional("sample.jsonl", Trace) or ws.optional("traces.jsonl", Trace)
    llm = resolve_llm(args.llm, ws=ws, model=args.model, use_cache=not args.no_cache)
    modes = cluster(labels, hypotheses, llm=llm, traces=traces, choose_top=args.choose_top)
    ws.write("failure_modes.json", modes)
    if hypotheses:
        updated = update_confirmed_hypotheses(hypotheses, labels, modes)
        ws.write("hypotheses.json", updated)
    print(f"Clustered {len(modes)} failure modes from DEV labels. Wrote .eval-scout/failure_modes.json")
    for mode in modes:
        mark = "*" if mode.chosen else " "
        print(f"  [{mark}] {mode.id} (n={mode.count}): {mode.definition}")
    return 0 if modes else 1


def cmd_draft(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    modes = ws.load("failure_modes.json", FailureMode)
    sites = ws.optional("sites.json", AISite)
    labels = ws.optional("labels.jsonl", Label)
    traces = ws.optional("sample.jsonl", Trace) or ws.optional("traces.jsonl", Trace)
    llm = resolve_llm(args.llm, ws=ws, model=args.model, use_cache=not args.no_cache)
    specs = draft_all(
        modes=modes,
        sites=sites,
        labels=labels,
        traces=traces,
        llm=llm,
        repo=repo,
        write_assert_files=args.write_asserts,
    )
    ws.write("evals.json", specs)
    print(f"Drafted {len(specs)} eval specs to .eval-scout/evals.json")
    for spec in specs:
        print(f"  {spec.id} ({spec.kind}, {spec.horizon}) -> mode `{spec.failure_mode_id}`")
    return 0 if specs else 1


def cmd_validate(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    if args.labels:
        labels = _load_labels(Path(args.labels).resolve())
        ws.write("labels.jsonl", labels)
    else:
        labels = ws.load("labels.jsonl", Label)
    specs = ws.optional("evals.json", EvalSpec)
    traces: list[Trace] = []
    if getattr(args, "traces", None):
        traces = import_traces_file(args.traces)
    else:
        traces = ws.optional("sample.jsonl", Trace) or ws.optional("traces.jsonl", Trace)
        if not traces and (repo / "traces.jsonl").exists():
            traces = import_traces_file(repo / "traces.jsonl")

    llm = None
    needs_llm = any(s.kind == "llm_judge" and not s.assert_code for s in specs)
    if needs_llm and getattr(args, "llm", None):
        llm = resolve_llm(args.llm, ws=ws, model=getattr(args, "model", None), use_cache=not getattr(args, "no_cache", False))
    elif needs_llm:
        try:
            llm = resolve_llm("auto", ws=ws)
        except Exception:
            llm = None

    results = validate(
        specs=specs,
        labels=labels,
        traces=traces,
        repo=repo,
        min_class_n=getattr(args, "min_n", MIN_CLASS_N),
        bar=getattr(args, "bar", BAR),
        llm=llm,
        max_workers=getattr(args, "workers", 4),
    )
    ws.write("judge_validation.json", results)
    for item in results:
        bar = "clears bar" if item.passes_bar else "below bar"
        print(f"{item.eval_id}: TPR={item.tpr:.1%} TNR={item.tnr:.1%} n={item.n} ({bar})")
        if item.note:
            print(f"  {item.note}")
        if item.disagreements:
            print(f"  Disagreements: {', '.join(item.disagreements)}")
    return 0 if results else 1


def cmd_export(args) -> int:
    repo = _repo(args)
    ws = Workspace(repo)
    specs = ws.optional("evals.json", EvalSpec)
    validations = ws.optional("judge_validation.json", JudgeValidation)
    traces = ws.optional("sample.jsonl", Trace) or ws.optional("traces.jsonl", Trace)
    if not traces and (repo / "traces.jsonl").exists():
        traces = import_traces_file(repo / "traces.jsonl")
    labels = ws.optional("labels.jsonl", Label)
    targets = [item.strip() for item in args.to.split(",") if item.strip()]
    out_dir = Path(args.out).resolve() if args.out else (repo / "evals")
    written = export_all(specs, validations, traces, labels, targets, out_dir)
    for path in written:
        print(f"Exported {path}")
    return 0 if written else 1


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
    traces = ws.optional("sample.jsonl", Trace) or ws.optional("traces.jsonl", Trace)
    write_report(ws, sites, ranked, hypotheses, modes, specs, validations, labels, traces=traces)
    print("Wrote .eval-scout/EVALS.md and .eval-scout/report.html")
    return 0


def cmd_run(args) -> int:
    if cmd_scan(args) != 0:
        return 1
    if cmd_rank(args) != 0:
        return 1
    if cmd_sample(args) != 0:
        return 1
    if cmd_validate(args) != 0:
        return 1
    return cmd_report(args)


def _add_llm_flags(parser: argparse.ArgumentParser, default_llm: str = "auto") -> None:
    parser.add_argument("--llm", default=default_llm, help="LLM backend: auto, codex, claude, or fake")
    parser.add_argument("--model", default=None, help="Optional model name override for the CLI backend")
    parser.add_argument("--no-cache", action="store_true", help="Disable prompt-hash disk cache")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eval_scout", description="Eval Scout v1 CLI")
    parser.add_argument("--repo", default=".", help="Repository to scan or write artifacts into")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("scan", help="Scan Python and TypeScript/JS files for AI sites")
    sub.add_parser("rank", help="Rank sites by static blast radius")

    hyp = sub.add_parser("hypothesize", help="Generate unconfirmed failure hypotheses for top sites")
    hyp.add_argument("--top", type=int, default=5, help="Number of top sites to hypothesize for")
    _add_llm_flags(hyp)

    inst = sub.add_parser("instrument", help="Print a copy-paste trace snippet (never edits user files)")
    inst.add_argument("--lang", default="auto", choices=["auto", "python", "ts"])

    imp = sub.add_parser("import", help="Import traces from JSONL/JSON or Arize Phoenix")
    imp.add_argument("--file", default=None, help="Path to JSONL or Phoenix JSON export")
    imp.add_argument("--phoenix-url", default=None, help="Phoenix base URL (e.g. http://localhost:6006)")
    imp.add_argument("--project", default="default", help="Phoenix project name")
    imp.add_argument("--site-id", default=None, help="Fallback site_id for imported traces")
    imp.add_argument("--limit", type=int, default=200, help="Max spans to pull from Phoenix")

    sample = sub.add_parser("sample", help="Stratified sample of traces")
    sample.add_argument("--traces", default=None, help="Path to traces file (defaults to .eval-scout/traces.jsonl)")
    sample.add_argument("--n", type=int, default=60)
    sample.add_argument("--seed", type=int, default=42)

    ann = sub.add_parser("annotate", help="Launch local keyboard-driven trace annotator web UI")
    ann.add_argument("--host", default="127.0.0.1")
    ann.add_argument("--port", type=int, default=8765)
    ann.add_argument("--annotator", default="reviewer")
    ann.add_argument("--traces", default=None, help="Optional traces file override")
    ann.add_argument("--no-open", action="store_true", help="Do not open the browser automatically")

    cl = sub.add_parser("cluster", help="Cluster failed DEV labels into binary failure modes")
    cl.add_argument("--choose-top", type=int, default=0, help="Auto-mark the top K modes as chosen")
    _add_llm_flags(cl)

    dr = sub.add_parser("draft", help="Draft one EvalSpec per chosen failure mode")
    dr.add_argument("--write-asserts", action="store_true", help="Write starter code_assert Python files under evals/")
    _add_llm_flags(dr)

    val = sub.add_parser("validate", help="Validate detectors and LLM judges against holdout labels")
    val.add_argument("--labels", default=None, help="Path to labels.jsonl (defaults to .eval-scout/labels.jsonl)")
    val.add_argument("--traces", default=None, help="Fallback traces path")
    val.add_argument("--workers", type=int, default=4, help="Max parallel judge workers")
    val.add_argument("--bar", type=float, default=BAR, help="Minimum TPR and TNR bar (default 0.8)")
    val.add_argument("--min-n", type=int, default=MIN_CLASS_N, help="Minimum holdout count per class (default 20)")
    _add_llm_flags(val, default_llm="auto")

    exp = sub.add_parser("export", help="Export evals to runnable pytest and/or Promptfoo config")
    exp.add_argument("--to", default="pytest,promptfoo", help="Comma-separated targets: pytest,promptfoo")
    exp.add_argument("--out", default=None, help="Output directory (defaults to <repo>/evals)")

    sub.add_parser("report", help="Write EVALS.md and report.html")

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
        "hypothesize": cmd_hypothesize,
        "instrument": cmd_instrument,
        "import": cmd_import,
        "sample": cmd_sample,
        "annotate": cmd_annotate,
        "cluster": cmd_cluster,
        "draft": cmd_draft,
        "validate": cmd_validate,
        "export": cmd_export,
        "report": cmd_report,
        "run": cmd_run,
    }
    return commands[args.command](args)
