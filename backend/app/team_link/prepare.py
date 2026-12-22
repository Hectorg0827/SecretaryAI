"""Prepare a Team Link answer ONLY from data the responder's role may see.

Preparation runs as the responder: their database role (never the
requester's, never a JWT claim) selects the read-only Lola tools through
VeteranToolRuntime, which fails closed. No model writes the answer: the draft
is the verified tool output, so nothing is invented. If no permitted tool
covers the topic, or the source is unavailable, there is no draft and the
responder writes the answer by hand (Edit) or declines.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from app.team_link.topics import get_topic

log = logging.getLogger(__name__)
MAX_DRAFT_CHARS = 8000
_FAIL_PREFIXES = ("[ACCESS DENIED]", "[SOURCE UNAVAILABLE]", "[UNKNOWN TOOL]")


@dataclass
class PreparedAnswer:
    draft: Optional[str]
    sources: list[dict] = field(default_factory=list)


async def prepare_answer(
    *, responder: dict, topic: str, question: str, adapter: Any, db: Any,
) -> PreparedAnswer:
    from app.ai.veteran_intelligence import VeteranToolRuntime

    t = get_topic(topic)
    if t.hard_private or not t.tool:
        return PreparedAnswer(None, [{"status": "no_automatic_source"}])
    identity = {
        "sub": responder["id"],
        "company_id": responder["company_id"],
        "role": responder["role"],
    }
    runtime = VeteranToolRuntime(user=identity, adapter=adapter, db=db)
    if t.tool not in runtime.authorized_tool_names():
        return PreparedAnswer(None, [{"tool": t.tool, "status": "not_permitted_for_responder"}])
    params = dict(t.tool_input)
    if t.tool == "inspect_logistics_shipments":
        # The question is untrusted data; the tool treats it as a lookup string.
        params["question"] = question[:500]
    try:
        output = await runtime.execute(t.tool, params)
    except Exception as exc:  # pragma: no cover - runtime already fails closed
        log.warning("Team Link preparation failed: %s", type(exc).__name__)
        output = "[SOURCE UNAVAILABLE]"
    if not isinstance(output, str) or not output.strip() or output.startswith(_FAIL_PREFIXES):
        return PreparedAnswer(None, [{"tool": t.tool, "status": "unavailable"}])
    header = f"From verified records ({t.label}):\n"
    body = output.strip()
    room = MAX_DRAFT_CHARS - len(header)
    truncated = len(body) > room
    if truncated:
        body = body[: room - 40].rstrip() + "\n[shortened — ask for details]"
    return PreparedAnswer(header + body, [{"tool": t.tool, "status": "ok", "truncated": truncated}])
