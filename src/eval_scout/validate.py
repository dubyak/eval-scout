"""Validate code asserts and LLM judges against holdout per-mode ground truth."""

from __future__ import annotations

import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from eval_scout.llm import LLM
from eval_scout.types import EvalSpec, JudgeValidation, Label, Trace

BAR = 0.8
MIN_CLASS_N = 20


def load_detector(assert_code: str, repo: Path):
    if ":" not in assert_code:
        raise ValueError(
            "assert_code must be path:function, for example evals/invented_hours.py:detects_invented_hours"
        )
    rel, func_name = assert_code.rsplit(":", 1)
    path = Path(rel)
    if not path.is_absolute():
        path = repo / rel
    if not path.exists():
        raise FileNotFoundError(f"Eval module not found: {path}")
    spec = importlib.util.spec_from_file_location("eval_scout_detector", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fn = getattr(module, func_name, None)
    if fn is None:
        raise AttributeError(f"{path} has no function {func_name}")
    return fn


def _rates(true_pos: int, false_neg: int, true_neg: int, false_pos: int) -> tuple[float, float]:
    pos = true_pos + false_neg
    neg = true_neg + false_pos
    tpr = (true_pos / pos) if pos else 0.0
    tnr = (true_neg / neg) if neg else 0.0
    return tpr, tnr


def failure_present_for_mode(label: Label, mode_id: str, multi_mode: bool) -> bool:
    """Resolve per-mode binary ground truth without cross-mode contamination."""
    if mode_id in label.mode_labels:
        return bool(label.mode_labels[mode_id])
    if label.passed:
        return False
    if label.tags:
        return mode_id in label.tags
    return not multi_mode


def _run_llm_judge(judge_prompt: str, payload: dict, llm: LLM) -> bool:
    prompt = (
        "Stage: judge\n"
        f"{judge_prompt}\n\n"
        "Trace to evaluate:\n"
        f"{json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True)}\n\n"
        'Respond ONLY with JSON: {"failure_present": true|false, "reason": "short explanation"}.'
    )
    raw = llm.complete_json(prompt)
    if isinstance(raw, dict):
        if "failure_present" in raw:
            return bool(raw["failure_present"])
        if "failed" in raw:
            return bool(raw["failed"])
        if "passed" in raw:
            return not bool(raw["passed"])
        if "verdict" in raw:
            return str(raw["verdict"]).strip().lower() in {"fail", "failed", "true", "yes"}
    raise ValueError(f"LLM judge returned unexpected payload: {raw!r}")


def validate(
    specs: list[EvalSpec],
    labels: list[Label],
    traces: list[Trace],
    repo: str | Path,
    min_class_n: int = MIN_CLASS_N,
    bar: float = BAR,
    llm: LLM | None = None,
    max_workers: int = 4,
) -> list[JudgeValidation]:
    root = Path(repo).resolve()
    traces_by_id = {trace.id: trace for trace in traces}
    labels_by_id = {label.trace_id: label for label in labels}
    distinct_modes = {spec.failure_mode_id for spec in specs}
    all_tags = {tag for label in labels for tag in label.tags}
    multi_mode = len(distinct_modes) > 1 or len(all_tags) > 1
    results: list[JudgeValidation] = []

    for spec in specs:
        case_set = set(spec.cases) if spec.cases else set(labels_by_id)
        holdout_ids = [
            label.trace_id
            for label in labels
            if label.split == "holdout"
            and label.trace_id in case_set
            and label.trace_id in traces_by_id
        ]

        if spec.kind not in {"code_assert", "llm_judge"}:
            raise ValueError(f"Unknown eval kind: {spec.kind}")

        use_llm = spec.kind == "llm_judge" and not spec.assert_code
        if use_llm and (not spec.judge_prompt or llm is None):
            note = (
                "No judge_prompt defined on EvalSpec."
                if not spec.judge_prompt
                else "No LLM backend provided. Pass --llm codex|claude|fake to validate llm_judge specs."
            )
            results.append(
                JudgeValidation(
                    eval_id=spec.id,
                    n=len(holdout_ids),
                    tpr=0.0,
                    tnr=0.0,
                    passes_bar=False,
                    note=note,
                )
            )
            continue

        if not use_llm and not spec.assert_code:
            results.append(
                JudgeValidation(
                    eval_id=spec.id,
                    n=len(holdout_ids),
                    tpr=0.0,
                    tnr=0.0,
                    passes_bar=False,
                    note="No assert_code implementation on code_assert EvalSpec.",
                )
            )
            continue

        payloads = {
            tid: {
                "id": traces_by_id[tid].id,
                "site_id": traces_by_id[tid].site_id,
                "input": traces_by_id[tid].input,
                "output": traces_by_id[tid].output,
                "meta": traces_by_id[tid].meta,
            }
            for tid in holdout_ids
        }

        predictions: dict[str, bool] = {}
        if use_llm:
            assert llm is not None and spec.judge_prompt is not None
            workers = max(1, min(max_workers, len(holdout_ids) or 1))
            if workers == 1:
                for tid in holdout_ids:
                    predictions[tid] = _run_llm_judge(spec.judge_prompt, payloads[tid], llm)
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {
                        tid: pool.submit(_run_llm_judge, spec.judge_prompt, payloads[tid], llm)
                        for tid in holdout_ids
                    }
                    for tid in holdout_ids:
                        predictions[tid] = futures[tid].result()
        else:
            assert spec.assert_code is not None
            detect = load_detector(spec.assert_code, root)
            for tid in holdout_ids:
                predictions[tid] = bool(detect(payloads[tid]))

        true_pos = false_neg = true_neg = false_pos = 0
        disagreements: list[str] = []
        for trace_id in holdout_ids:
            label = labels_by_id[trace_id]
            predicted = predictions[trace_id]
            failure_present = failure_present_for_mode(label, spec.failure_mode_id, multi_mode)
            if failure_present and predicted:
                true_pos += 1
            elif failure_present and not predicted:
                false_neg += 1
                disagreements.append(f"{trace_id} (FN)")
            elif not failure_present and not predicted:
                true_neg += 1
            else:
                false_pos += 1
                disagreements.append(f"{trace_id} (FP)")

        n_pos = true_pos + false_neg
        n_neg = true_neg + false_pos
        tpr, tnr = _rates(true_pos, false_neg, true_neg, false_pos)
        below_n = n_pos < min_class_n or n_neg < min_class_n
        passes = (tpr >= bar and tnr >= bar) and not below_n
        notes: list[str] = []
        if below_n:
            notes.append(
                f"Sample too small to clear the bar "
                f"(need {min_class_n} per class; got {n_pos} failures and {n_neg} passes)."
            )
        if not passes and not below_n:
            notes.append(f"Below bar (need TPR >= {bar:.0%} and TNR >= {bar:.0%}).")
        results.append(
            JudgeValidation(
                eval_id=spec.id,
                n=n_pos + n_neg,
                tpr=tpr,
                tnr=tnr,
                passes_bar=passes,
                n_positive=n_pos,
                n_negative=n_neg,
                below_n=below_n,
                note=" ".join(notes),
                disagreements=disagreements,
            )
        )
    return results
