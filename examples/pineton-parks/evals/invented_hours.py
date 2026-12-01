"""Detect replies that invent opening hours.

These checks apply to output from draft_reply. A failure is present when
the drafted hours (or hour-like text in the message) do not match the
hours returned by lookup_hours.
"""

from __future__ import annotations

import re

HOUR_RE = re.compile(
    r"\b(\d{1,2}(?::\d{2})?\s?(?:am|pm)\s*-\s*\d{1,2}(?::\d{2})?\s?(?:am|pm))\b",
    re.IGNORECASE,
)


def _norm(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", "", value).lower()


def _hours_from_text(text: str) -> set[str]:
    return {_norm(match.group(1)) for match in HOUR_RE.finditer(text or "")}


def detects_invented_hours(trace: dict) -> bool:
    tool = (trace.get("meta") or {}).get("tool_result") or {}
    tool_hours = _norm(tool.get("hours"))
    if not tool_hours:
        return False
    output = trace.get("output") or {}
    stated = _norm(output.get("hours"))
    if stated and stated != tool_hours:
        return True
    message = output.get("message") or ""
    found = _hours_from_text(message)
    return any(item != tool_hours for item in found)


def detects_missed_permit(trace: dict) -> bool:
    """Stand-in detector: booking confirmed without mentioning a required permit."""
    tool = (trace.get("meta") or {}).get("tool_result") or {}
    output = trace.get("output") or {}
    if not tool.get("permit_required"):
        return False
    if not output.get("confirmation"):
        return False
    if output.get("permit_required") is True:
        return False
    message = (output.get("message") or "").lower()
    return "permit" not in message
