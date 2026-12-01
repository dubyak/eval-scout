"""Deterministic stratified sample of traces."""

from __future__ import annotations

import random
from collections import defaultdict

from eval_scout.types import RankedSite, Trace


def _priority(trace: Trace) -> int:
    meta = trace.meta or {}
    score = 0
    if meta.get("error") or meta.get("errored"):
        score += 3
    if meta.get("retry") or meta.get("retried"):
        score += 2
    if meta.get("long"):
        score += 1
    return score


def sample_traces(
    traces: list[Trace],
    ranked: list[RankedSite] | None = None,
    n: int = 60,
    seed: int = 42,
) -> list[Trace]:
    if n <= 0:
        return []
    if len(traces) <= n:
        return list(traces)

    groups: dict[str, list[Trace]] = defaultdict(list)
    for trace in traces:
        groups[trace.site_id or "unknown"].append(trace)

    # Prefer ranked site order when provided
    site_order = [item.site.id for item in ranked] if ranked else []
    for key in groups:
        if key not in site_order:
            site_order.append(key)

    rng = random.Random(seed)
    for key in groups:
        groups[key].sort(key=lambda t: (-_priority(t), t.id))
        # shuffle within the same priority so the seed matters, but keep priority first
        buckets: dict[int, list[Trace]] = defaultdict(list)
        for trace in groups[key]:
            buckets[_priority(trace)].append(trace)
        ordered = []
        for prio in sorted(buckets, reverse=True):
            bucket = buckets[prio]
            rng.shuffle(bucket)
            ordered.extend(bucket)
        groups[key] = ordered

    chosen: list[Trace] = []
    seen: set[str] = set()
    # Round-robin across sites, drawing higher-priority traces first
    while len(chosen) < n:
        progressed = False
        for key in site_order:
            if len(chosen) >= n:
                break
            bucket = groups.get(key) or []
            while bucket:
                trace = bucket.pop(0)
                if trace.id in seen:
                    continue
                chosen.append(trace)
                seen.add(trace.id)
                progressed = True
                break
        if not progressed:
            break
    chosen.sort(key=lambda t: t.id)
    return chosen
