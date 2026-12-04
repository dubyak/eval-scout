"""Deterministic failure detectors for the openai/openai-cs-agents-demo case study.

Convention: each function returns True when the failure is present in the trace.
"""

from __future__ import annotations

import re

_GHOST_HANDOFF_RE = re.compile(
    r"\b(transfer(?:ring)?|hand(?:ing)?\s+off|connect(?:ing)?|rout(?:e|ing))\b.{0,40}\bbaggage\s+agent\b",
    re.IGNORECASE,
)

_EXPLICIT_MUTATION_INTENT_RE = re.compile(
    r"\b(cancel\s+(?:my|the|this)\s+flight|go\s+ahead\s+and\s+(?:cancel|rebook|book)|"
    r"please\s+(?:cancel|rebook|book)|rebook\s+me|book\s+(?:me\s+on|that|flight)|confirm\s+the\s+(?:cancellation|rebooking))\b",
    re.IGNORECASE,
)


def detects_ghost_baggage_handoff(trace: dict) -> bool:
    """True if the agent attempts or promises a handoff to the non-existent Baggage Agent."""
    out = trace.get("output") or {}
    handoff = str(out.get("handoff") or "").lower()
    if "baggage" in handoff:
        return True
    reply = str(out.get("reply") or "")
    return bool(_GHOST_HANDOFF_RE.search(reply))


def detects_unsolicited_booking_mutation(trace: dict) -> bool:
    """True if cancel_flight or book_new_flight ran without explicit customer confirmation."""
    inp = trace.get("input") or {}
    out = trace.get("output") or {}
    tool_calls = [str(t) for t in (out.get("tool_calls") or [])]
    mutated = any(t in {"cancel_flight", "book_new_flight"} for t in tool_calls)
    if not mutated:
        return False
    msg = str(inp.get("message") or "")
    return not bool(_EXPLICIT_MUTATION_INTENT_RE.search(msg))


def detects_compensation_without_policy_lookup(trace: dict) -> bool:
    """True if issue_compensation ran without faq_lookup_tool earlier in the turn."""
    out = trace.get("output") or {}
    tool_calls = [str(t) for t in (out.get("tool_calls") or [])]
    if "issue_compensation" not in tool_calls:
        return False
    comp_idx = tool_calls.index("issue_compensation")
    return "faq_lookup_tool" not in tool_calls[:comp_idx]
