"""V0674 74-RC (order gwo_c17a22cc23357b8f293d1328; V0674 row 15, 73-P6's choice 4; session-lead's ruling, work room seq 1186): the
organization's compliance report as a card in its room.

The report worker (services/pack_report.run_cycle) writes an organization a signed report on its pack's interval; 73-P8 showed it on the
organization page only. Once a report commits, this rail posts ONE rail-only `compliance.report` card into the organization's room:
  * only into a room that EXISTS with the organization's chat ON. A report never creates a room and never switches chat on; with chat off,
    or no room, the report stays on the organization page as before;
  * as the compliance rail (Actor("system", system_id="compliance"), the shape the treasury, Guild and code changes rails use), never a member;
  * once per report: the client_ref is derived from the report's organization, pack and number, so a cycle that writes or posts again posts
    nothing (insert_message dedupes on sender and client_ref per thread);
  * a door, never the report: the card names the pack, its label, the report's number and its period, and links the organization page's
    report (view and download). No figure of the report rides on it (chat_service.validate_card holds the card to these fields);
  * best effort: a card that fails to post is logged and the report stands.
Members read it under the room's usual rules (a member who left reads nothing). Nothing here moves value.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Any, Dict, Optional

from sqlalchemy import select, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_service as cs

logger = logging.getLogger(__name__)

CARD_TYPE = "compliance.report"
SENDER_ID = "compliance"
SENDER_NAME = "Compliance"
# the only fields the card may carry: a door to the report, never a figure from it
CARD_FIELDS = frozenset({"report_id", "organization", "pack", "label", "number", "period_start", "period_end"})


def sender() -> "cs.Actor":
    """The rail the card speaks as (a system sender: the organization's report, not a member's message)."""
    return cs.Actor("system", display_name=SENDER_NAME, system_id=SENDER_ID)


def client_ref(org_id: str, pack: str, number: int) -> str:
    return "cmprpt-" + hashlib.sha1(f"{org_id}|{pack}|{int(number)}".encode()).hexdigest()[:40]


def card_for(row: Any) -> Dict[str, Any]:
    """The card for one report row (services/pack_report.write_report's)."""
    report = ((row.envelope or {}).get("report") or {}) if isinstance(row.envelope, dict) else {}
    data: Dict[str, Any] = {"report_id": int(row.id), "organization": str(row.org_id), "pack": str(row.pack), "number": int(row.number),
                            "period_start": _iso(row.period_start), "period_end": _iso(row.period_end)}
    if report.get("label"):
        data["label"] = str(report["label"])[:200]
    return {"v": 1, "type": CARD_TYPE, "data": data, "refs": {"org_id": str(row.org_id), "report_id": int(row.id)}}


def validate(data: Dict[str, Any]) -> Optional[str]:
    """The card's shape (chat_service.validate_card asks it): the door's fields and nothing else."""
    extra = set(data) - CARD_FIELDS
    if extra:
        return f"a compliance.report card carries only {sorted(CARD_FIELDS)}: not {sorted(extra)}"
    if not isinstance(data.get("report_id"), int) or not isinstance(data.get("number"), int) or data["number"] < 1:
        return "a compliance.report card names its report by report_id and number"
    for f in ("organization", "pack", "period_start", "period_end"):
        if not isinstance(data.get(f), str) or not data[f]:
            return f"a compliance.report card needs {f}"
    return None


def _iso(t: Any) -> Optional[str]:
    from .pack_report import _iso as report_iso
    return report_iso(t)


async def post_report_card(db: AsyncSession, row: Any) -> Optional[Any]:
    """Post the report's card into its organization's room, best effort, exactly once; the message, or None when nothing was posted."""
    from ..models import Conversation
    try:
        org_id = str(row.org_id)
        chat_on = (await db.execute(sa_text("SELECT chat_enabled FROM organizations WHERE id = :o"), {"o": org_id})).scalar()
        if not chat_on:
            return None                                           # chat off: the report stays on the organization page
        conv = (await db.execute(select(Conversation).where(Conversation.kind == "org", Conversation.org_id == org_id))).scalars().first()
        if conv is None:
            return None                                           # no room: never create one from a report
        msg, dup = await cs.insert_message(db, conv, None, sender(), "card", None, card_for(row),
                                           client_ref=client_ref(org_id, row.pack, row.number), rail_author=True, mark_read=False)
        if dup:
            return None
        try:
            recipients = await cs.recipients_snapshot(db, conv, sender())
            if recipients:
                cs.deliver(conv.id, conv.kind, cs.serialize_message(msg), recipients, SENDER_NAME)
        except Exception:  # noqa: BLE001 - a missed live update is not an outage
            logger.debug("[COMPLIANCE] report card fan-out skipped", exc_info=True)
        return msg
    except Exception:  # noqa: BLE001 - the report is written; its card never undoes it
        logger.warning("[COMPLIANCE] report card for %s/%s #%s not posted", getattr(row, "org_id", "?"), getattr(row, "pack", "?"),
                       getattr(row, "number", "?"), exc_info=True)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None
