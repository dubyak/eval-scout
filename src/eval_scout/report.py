"""Write EVALS.md from workspace artifacts."""

from __future__ import annotations

from eval_scout.types import (
    AISite,
    EvalSpec,
    FailureMode,
    Hypothesis,
    JudgeValidation,
    Label,
    RankedSite,
)
from eval_scout.workspace import Workspace


def _pct(value: float, num: int, den: int) -> str:
    return f"{value:.1%} ({num}/{den})" if den else f"{value:.1%} (0/0)"


def render(
    sites: list[AISite],
    ranked: list[RankedSite],
    hypotheses: list[Hypothesis],
    modes: list[FailureMode],
    specs: list[EvalSpec],
    validations: list[JudgeValidation],
    labels: list[Label],
) -> str:
    lines = ["# EVALS.md", ""]
    lines.append("This report was written by Eval Scout v1. Traces in the example are synthetic.")
    lines.append("")

    lines.append("## Scanned sites")
    lines.append("")
    if not sites:
        lines.append("No AI sites were found.")
        lines.append("")
    else:
        lines.append(f"Found {len(sites)} sites.")
        lines.append("")
        for site in sites:
            symbol = site.loc.symbol or "(module)"
            eval_flag = "has eval" if site.has_eval else "no eval"
            sdk = f", {site.sdk}" if site.sdk else ""
            lines.append(
                f"- `{site.id}` {site.kind}{sdk} at `{site.loc.path}:{site.loc.line}` in `{symbol}` ({eval_flag})"
            )
            for ev in site.evidence:
                lines.append(f"  - {ev}")
        lines.append("")

    lines.append("## Ranked sites")
    lines.append("")
    for item in ranked[:8]:
        symbol = item.site.loc.symbol or "(module)"
        lines.append(
            f"- {item.score:.1f} `{symbol}` ({item.site.kind}) at `{item.site.loc.path}:{item.site.loc.line}`: {item.reason}"
        )
    if not ranked:
        lines.append("No ranked sites.")
    lines.append("")

    lines.append("## Hypotheses")
    lines.append("")
    if not hypotheses:
        lines.append("No hypotheses on file. Mark any guesses as unconfirmed until a trace supports them.")
        lines.append("")
    else:
        for hyp in hypotheses:
            state = "confirmed" if hyp.confirmed else "guess"
            lines.append(f"- ({state}, {hyp.check_kind}) `{hyp.site_id}`: {hyp.failure}")
        lines.append("")

    lines.append("## Failure modes")
    lines.append("")
    if not modes:
        lines.append("No failure modes on file.")
        lines.append("")
    else:
        for mode in modes:
            chosen = "chosen" if mode.chosen else "not chosen"
            lines.append(
                f"- `{mode.id}` ({mode.horizon}, {chosen}, n={mode.count}): {mode.definition}"
            )
        lines.append("")

    lines.append("## Evals and validation")
    lines.append("")
    specs_by_id = {spec.id: spec for spec in specs}
    if not validations:
        lines.append("No validation results.")
        lines.append("")
    for result in validations:
        spec = specs_by_id.get(result.eval_id)
        title = result.eval_id
        if spec:
            title = f"{spec.id} ({spec.kind}, failure mode `{spec.failure_mode_id}`)"
        bar = "clears bar" if result.passes_bar else "below bar"
        lines.append(f"- `{title}`: {bar}")
        fail_word = "failure" if result.n_positive == 1 else "failures"
        pass_word = "pass" if result.n_negative == 1 else "passes"
        lines.append(
            f"  TPR {result.tpr:.1%} ({result.n_positive} labeled {fail_word}), "
            f"TNR {result.tnr:.1%} ({result.n_negative} labeled {pass_word}), n={result.n}."
        )
        if result.note:
            lines.append(f"  {result.note}")
        if spec and spec.kind == "llm_judge" and spec.judge_prompt:
            lines.append("  This implementation is a local stand-in, not a model call.")
    lines.append("")

    labeled = {label.trace_id for label in labels}
    lines.append("## Gaps")
    lines.append("")
    unevaluated = [site for site in sites if not site.has_eval and site.kind == "llm_call"]
    if unevaluated:
        for site in unevaluated:
            symbol = site.loc.symbol or "(module)"
            lines.append(f"- LLM site `{symbol}` at `{site.loc.path}:{site.loc.line}` has no linked eval.")
    else:
        lines.append("- Every scanned LLM site is mentioned by an eval or test file.")
    below = [item for item in validations if not item.passes_bar]
    if below:
        for item in below:
            lines.append(f"- Eval `{item.eval_id}` is below the validation bar.")
    if not labels:
        lines.append("- No labels yet. Do not draft judges without a labeled holdout split.")
    lines.append("")
    lines.append(f"Labeled traces: {len(labeled)}.")
    lines.append("")
    return "\n".join(lines) + "\n"


def write_report(
    ws: Workspace,
    sites: list[AISite],
    ranked: list[RankedSite],
    hypotheses: list[Hypothesis],
    modes: list[FailureMode],
    specs: list[EvalSpec],
    validations: list[JudgeValidation],
    labels: list[Label],
) -> str:
    text = render(sites, ranked, hypotheses, modes, specs, validations, labels)
    ws.write_text("EVALS.md", text)
    return text
