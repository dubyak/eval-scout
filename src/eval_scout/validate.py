"""Validate failure detectors against holdout labels."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from eval_scout.types import EvalSpec, JudgeValidation, Label, Trace

BAR = 0.8
MIN_CLASS_N = 20


def load_detector(assert_code: str, repo: Path):
    if ":" not in assert_code:
        raise ValueError("assert_code must be path:function, for example evals/invented_hours.py:detects_invented_hours")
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


def validate(
    specs: list[EvalSpec],
    labels: list[Label],
    traces: list[Trace],
    repo: str | Path,
    min_class_n: int = MIN_CLASS_N,
    bar: float = BAR,
) -> list[JudgeValidation]:
    root = Path(repo).resolve()
    traces_by_id = {trace.id: trace for trace in traces}
    labels_by_id = {label.trace_id: label for label in labels}
    results: list[JudgeValidation] = []

    for spec in specs:
        holdout_ids = []
        case_set = set(spec.cases) if spec.cases else set(labels_by_id)
        for label in labels:
            if label.split != "holdout":
                continue
            if label.trace_id not in case_set:
                continue
            if label.trace_id not in traces_by_id:
                continue
            holdout_ids.append(label.trace_id)

        if spec.kind not in {"code_assert", "llm_judge"}:
            raise ValueError(f"Unknown eval kind: {spec.kind}")
        if not spec.assert_code:
            results.append(
                JudgeValidation(
                    eval_id=spec.id,
                    n=len(holdout_ids),
                    tpr=0.0,
                    tnr=0.0,
                    passes_bar=False,
                    note="No assert_code implementation. v1 only runs local Python detectors.",
                )
            )
            continue

        detect = load_detector(spec.assert_code, root)
        true_pos = false_neg = true_neg = false_pos = 0
        for trace_id in holdout_ids:
            label = labels_by_id[trace_id]
            trace = traces_by_id[trace_id]
            payload = {
                "id": trace.id,
                "site_id": trace.site_id,
                "input": trace.input,
                "output": trace.output,
                "meta": trace.meta,
            }
            predicted = bool(detect(payload))
            # label.passed True means the app output was fine (failure absent)
            failure_present = not label.passed
            if failure_present and predicted:
                true_pos += 1
            elif failure_present and not predicted:
                false_neg += 1
            elif not failure_present and not predicted:
                true_neg += 1
            else:
                false_pos += 1

        n_pos = true_pos + false_neg
        n_neg = true_neg + false_pos
        tpr, tnr = _rates(true_pos, false_neg, true_neg, false_pos)
        below_n = n_pos < min_class_n or n_neg < min_class_n
        passes = (tpr >= bar and tnr >= bar) and not below_n
        note = ""
        if below_n:
            note = (
                f"Sample too small to clear the bar "
                f"(need {min_class_n} per class; got {n_pos} failures and {n_neg} passes)."
            )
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
                note=note,
            )
        )
    return results
