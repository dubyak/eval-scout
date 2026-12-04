"""Generate unconfirmed failure hypotheses for top ranked AI sites."""

from __future__ import annotations

from pathlib import Path

from eval_scout.llm import LLM
from eval_scout.types import Hypothesis, RankedSite


def _snippet(repo: Path, rel_path: str, line: int, radius: int = 18) -> str:
    target = repo / rel_path
    if not target.exists():
        return ""
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    start = max(0, line - radius - 1)
    end = min(len(lines), line + radius)
    return "\n".join(f"{idx + 1}: {lines[idx]}" for idx in range(start, end))


def hypothesize(
    ranked: list[RankedSite],
    llm: LLM,
    repo: str | Path,
    top_n: int = 5,
) -> list[Hypothesis]:
    """Generate 3 to 6 concrete failure guesses per top site. All start unconfirmed."""
    root = Path(repo).resolve()
    # Prefer llm_call sites first, then fill with remaining top sites
    selected: list[RankedSite] = []
    seen_ids: set[str] = set()
    for item in ranked:
        if item.site.kind == "llm_call" and item.site.id not in seen_ids:
            selected.append(item)
            seen_ids.add(item.site.id)
        if len(selected) >= top_n:
            break
    for item in ranked:
        if len(selected) >= top_n:
            break
        if item.site.id not in seen_ids:
            selected.append(item)
            seen_ids.add(item.site.id)

    hypotheses: list[Hypothesis] = []
    for item in selected:
        site = item.site
        code = _snippet(root, site.loc.path, site.loc.line)
        prompt_text = ""
        if site.prompt_ref:
            prompt_text = _snippet(root, site.prompt_ref.path, site.prompt_ref.line, radius=10)

        prompt = (
            "Stage: hypothesize\n"
            "You are helping start eval work using error-analysis-first discipline.\n"
            "Given one AI site in a codebase, list 3 to 5 concrete, observable ways it could fail.\n"
            "Do NOT suggest generic scores like helpfulness or coherence.\n"
            "Tag each hypothesis check_kind as `code` if a deterministic rule can check it, else `judge`.\n"
            'Return JSON: {"hypotheses": [{"failure": "one sentence", "check_kind": "code"|"judge"}]}.\n\n'
            f"Site ID: {site.id}\n"
            f"Kind: {site.kind}\n"
            f"Location: {site.loc.path}:{site.loc.line} ({site.loc.symbol or 'module'})\n"
            f"Risk reason: {item.reason}\n"
            f"Evidence: {', '.join(site.evidence)}\n\n"
            f"Code snippet:\n{code}\n"
        )
        if prompt_text:
            prompt += f"\nPrompt reference:\n{prompt_text}\n"

        raw = llm.complete_json(prompt)
        entries = raw.get("hypotheses", []) if isinstance(raw, dict) else raw
        if not isinstance(entries, list):
            continue
        for entry in entries[:6]:
            if not isinstance(entry, dict):
                continue
            failure = str(entry.get("failure", "")).strip()
            if not failure:
                continue
            check_kind = str(entry.get("check_kind", "judge")).strip().lower()
            if check_kind not in {"code", "judge"}:
                check_kind = "judge"
            hypotheses.append(
                Hypothesis(
                    site_id=site.id,
                    failure=failure,
                    check_kind=check_kind,
                    confirmed=False,
                )
            )
    return hypotheses
