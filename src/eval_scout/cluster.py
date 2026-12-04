"""Cluster dev-only failed trace notes into named binary failure modes."""

from __future__ import annotations

import json
import re

from eval_scout.llm import LLM
from eval_scout.types import FailureMode, Hypothesis, Label, Trace


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return cleaned or "failure_mode"


def cluster(
    labels: list[Label],
    hypotheses: list[Hypothesis],
    llm: LLM,
    traces: list[Trace] | None = None,
    choose_top: int = 0,
) -> list[FailureMode]:
    """Cluster failed DEV labels only into binary FailureModes. Never reads holdout labels."""
    dev_failed = [label for label in labels if label.split == "dev" and not label.passed]
    if not dev_failed:
        return []

    traces_by_id = {trace.id: trace for trace in (traces or [])}
    valid_ids = {label.trace_id for label in dev_failed}

    payload = [
        {
            "trace_id": label.trace_id,
            "site_id": traces_by_id[label.trace_id].site_id if label.trace_id in traces_by_id else None,
            "note": label.note,
            "tags": label.tags,
        }
        for label in dev_failed
    ]
    hyp_lines = [
        {"site_id": h.site_id, "failure": h.failure, "check_kind": h.check_kind}
        for h in hypotheses
    ]

    prompt = (
        "Stage: cluster\n"
        "Group these failed DEV trace notes into distinct, named binary failure modes.\n"
        "Rules:\n"
        "- Each failure mode must describe ONE concrete failure (never bundle unrelated failures).\n"
        "- Each definition must be ONE binary sentence (pass/fail, no 1-5 scales).\n"
        "- Only include trace_ids from the input list.\n"
        'Return JSON: {"failure_modes": [{"id": "snake_case", "name": "Short title", '
        '"definition": "One binary sentence.", "trace_ids": ["t1", ...]}]}.\n\n'
        f"Unconfirmed hypotheses (hints only):\n{json.dumps(hyp_lines, indent=2)}\n\n"
        f"Failed DEV labels:\n{json.dumps(payload, indent=2)}\n"
    )

    raw = llm.complete_json(prompt)
    items = raw.get("failure_modes", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []

    modes: list[FailureMode] = []
    seen_slugs: set[str] = set()
    for entry in items:
        if not isinstance(entry, dict):
            continue
        raw_id = str(entry.get("id") or entry.get("name") or "").strip()
        mode_id = _slug(raw_id)
        if mode_id in seen_slugs:
            suffix = 2
            while f"{mode_id}_{suffix}" in seen_slugs:
                suffix += 1
            mode_id = f"{mode_id}_{suffix}"
        seen_slugs.add(mode_id)

        name = str(entry.get("name") or mode_id.replace("_", " ").title()).strip()
        definition = str(entry.get("definition") or "").strip()
        if not definition:
            continue
        raw_tids = entry.get("trace_ids") or []
        tids = [str(tid) for tid in raw_tids if str(tid) in valid_ids]
        site_ids = sorted(
            {
                traces_by_id[tid].site_id
                for tid in tids
                if tid in traces_by_id and traces_by_id[tid].site_id
            }
        )
        modes.append(
            FailureMode(
                id=mode_id,
                name=name,
                definition=definition,
                site_ids=site_ids,
                trace_ids=sorted(set(tids)),
                count=len(set(tids)),
                horizon="regression",
                chosen=False,
            )
        )

    modes.sort(key=lambda m: (-m.count, m.id))
    for idx in range(min(choose_top, len(modes))):
        modes[idx].chosen = True
    return modes


def update_confirmed_hypotheses(
    hypotheses: list[Hypothesis],
    labels: list[Label],
    modes: list[FailureMode],
) -> list[Hypothesis]:
    """Mark hypotheses confirmed if matching dev tags or mode IDs appear in failed dev labels."""
    dev_tags: set[str] = set()
    for label in labels:
        if label.split == "dev" and not label.passed:
            dev_tags.update(t.lower() for t in label.tags)
    mode_words = {m.id.lower() for m in modes if m.count > 0}

    updated: list[Hypothesis] = []
    for hyp in hypotheses:
        lower = hyp.failure.lower()
        confirmed = hyp.confirmed
        for tag in dev_tags | mode_words:
            tokens = [tok for tok in tag.split("_") if len(tok) > 3]
            if tokens and all(tok in lower for tok in tokens):
                confirmed = True
                break
        updated.append(
            Hypothesis(
                site_id=hyp.site_id,
                failure=hyp.failure,
                check_kind=hyp.check_kind,
                confirmed=confirmed,
            )
        )
    return updated
