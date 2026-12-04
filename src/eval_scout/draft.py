"""Draft one scoped EvalSpec per chosen failure mode using DEV labels only."""

from __future__ import annotations

import json
from pathlib import Path

from eval_scout.llm import LLM
from eval_scout.types import AISite, EvalSpec, FailureMode, Label, Trace


def _select_dev_examples(
    mode: FailureMode,
    labels: list[Label],
    traces: list[Trace],
    max_per_class: int = 2,
) -> tuple[list[dict], list[dict]]:
    traces_by_id = {t.id: t for t in traces}
    fail_examples: list[dict] = []
    pass_examples: list[dict] = []
    mode_tids = set(mode.trace_ids)

    for label in labels:
        if label.split != "dev":
            continue
        trace = traces_by_id.get(label.trace_id)
        if trace is None:
            continue
        is_mode_fail = (
            label.mode_labels.get(mode.id) is True
            or (not label.passed and (mode.id in label.tags or label.trace_id in mode_tids))
        )
        if is_mode_fail and len(fail_examples) < max_per_class:
            fail_examples.append(
                {
                    "trace_id": trace.id,
                    "input": trace.input,
                    "output": trace.output,
                    "note": label.note,
                }
            )
        elif label.passed and len(pass_examples) < max_per_class:
            pass_examples.append(
                {
                    "trace_id": trace.id,
                    "input": trace.input,
                    "output": trace.output,
                    "note": label.note,
                }
            )
    return fail_examples, pass_examples


def draft(
    mode: FailureMode,
    site: AISite | None,
    labels: list[Label],
    traces: list[Trace],
    llm: LLM,
    repo: str | Path | None = None,
    write_assert_files: bool = False,
) -> EvalSpec:
    """Draft one EvalSpec for a single FailureMode. Refuses count == 0 unless frontier."""
    if mode.count == 0 and mode.horizon != "frontier":
        raise ValueError(
            f"Refusing to draft eval for failure mode `{mode.id}` with count == 0 "
            "(only horizon == 'frontier' is allowed without trace evidence)."
        )

    fail_examples, pass_examples = _select_dev_examples(mode, labels, traces)
    site_desc = (
        f"{site.kind} at {site.loc.path}:{site.loc.line} ({site.loc.symbol or 'module'})"
        if site
        else "unknown site"
    )

    prompt = (
        "Stage: draft\n"
        "Draft ONE binary eval for ONE failure mode.\n"
        "Prefer `code_assert` when a deterministic Python rule on `trace` can decide cleanly "
        "(schema, missing field, regex, value mismatch). Otherwise return `llm_judge` with a "
        "crisp binary judge prompt grounded ONLY in the provided DEV examples.\n"
        'Return JSON: {"kind": "code_assert"|"llm_judge", '
        '"assert_code_body": "python def detects(trace): ... or null", '
        '"judge_prompt": "binary judge instructions or null"}.\n\n'
        f"Failure mode id: {mode.id}\n"
        f"Name: {mode.name}\n"
        f"Binary definition: {mode.definition}\n"
        f"Horizon: {mode.horizon}\n"
        f"Site: {site_desc}\n\n"
        f"DEV failing examples:\n{json.dumps(fail_examples, indent=2)}\n\n"
        f"DEV passing examples:\n{json.dumps(pass_examples, indent=2)}\n"
    )

    raw = llm.complete_json(prompt)
    if not isinstance(raw, dict):
        raise ValueError("LLM draft output must be a JSON object")

    kind = str(raw.get("kind", "llm_judge")).strip()
    if kind not in {"code_assert", "llm_judge"}:
        kind = "llm_judge"

    assert_code: str | None = None
    judge_prompt: str | None = None

    if kind == "code_assert":
        body = str(raw.get("assert_code_body") or "").strip()
        if not body:
            body = f"def detects_{mode.id}(trace):\n    return False\n"
        func_name = f"detects_{mode.id}"
        if "def detects(" in body and f"def {func_name}(" not in body:
            body = body.replace("def detects(", f"def {func_name}(", 1)
        rel_path = f"evals/{mode.id}.py"
        if write_assert_files and repo is not None:
            out = Path(repo).resolve() / rel_path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(body.rstrip() + "\n", encoding="utf-8")
        assert_code = f"{rel_path}:{func_name}"
        eval_id = f"{mode.id}_assert"
    else:
        base_prompt = str(raw.get("judge_prompt") or "").strip()
        if not base_prompt:
            base_prompt = (
                f"Evaluate whether the trace exhibits failure mode `{mode.id}`: {mode.definition}\n"
                'Return JSON {"failure_present": true|false, "reason": "short explanation"}.'
            )
        # Append DEV-only examples explicitly so judges stay anchored without touching holdout
        example_lines = [base_prompt, "", f"Failure definition: {mode.definition}"]
        if fail_examples:
            example_lines.append("")
            example_lines.append("DEV FAIL examples (failure_present = true):")
            for ex in fail_examples:
                example_lines.append(json.dumps(ex, ensure_ascii=True))
        if pass_examples:
            example_lines.append("")
            example_lines.append("DEV PASS examples (failure_present = false):")
            for ex in pass_examples:
                example_lines.append(json.dumps(ex, ensure_ascii=True))
        judge_prompt = "\n".join(example_lines)
        eval_id = f"{mode.id}_judge"

    return EvalSpec(
        id=eval_id,
        failure_mode_id=mode.id,
        kind=kind,
        horizon=mode.horizon,
        assert_code=assert_code,
        judge_prompt=judge_prompt,
        cases=sorted(set(mode.trace_ids)),
    )


def draft_all(
    modes: list[FailureMode],
    sites: list[AISite],
    labels: list[Label],
    traces: list[Trace],
    llm: LLM,
    repo: str | Path | None = None,
    write_assert_files: bool = False,
) -> list[EvalSpec]:
    sites_by_id = {s.id: s for s in sites}
    specs: list[EvalSpec] = []
    for mode in modes:
        if not mode.chosen:
            continue
        site = sites_by_id.get(mode.site_ids[0]) if mode.site_ids else None
        specs.append(
            draft(
                mode=mode,
                site=site,
                labels=labels,
                traces=traces,
                llm=llm,
                repo=repo,
                write_assert_files=write_assert_files,
            )
        )
    return specs
