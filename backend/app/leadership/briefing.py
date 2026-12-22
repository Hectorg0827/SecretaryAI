"""Morning-briefing additions: goal tags on alerts and confirmed research.

Only person-confirmed research findings are included, as data-only text with
their source link. Any failure here leaves the briefing unchanged.
"""
from __future__ import annotations

import logging

from app.leadership import goals as goal_store
from app.leadership import research

log = logging.getLogger(__name__)


def leadership_briefing_additions(db, company_id: str, data_summary: str) -> tuple[str, list[str]]:
    """Return (new data_summary, confirmed finding ids to mark as briefed)."""
    try:
        goals = goal_store.list_goals(db, company_id)
        if goals:
            data_summary = "\n".join(goal_store.tag_lines_with_goals(data_summary.split("\n"), goals))
    except Exception:
        log.warning("Briefing goal tags skipped")
    finding_ids: list[str] = []
    try:
        findings = research.confirmed_findings_for_briefing(db, company_id)
        block = research.findings_briefing_text(findings)
        if block:
            data_summary = f"{data_summary}\n\n{block}"
            finding_ids = [f["id"] for f in findings if f.get("id")]
    except Exception:
        log.warning("Briefing research section skipped")
    return data_summary, finding_ids
