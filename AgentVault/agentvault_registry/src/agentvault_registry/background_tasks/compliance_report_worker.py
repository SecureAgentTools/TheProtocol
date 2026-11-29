"""V0673 73-P6 (design 2 section 3.5): the report worker, the one writer of org_compliance_reports (services/pack_report.write_report).

Each cycle (COMPLIANCE_REPORT_CYCLE_SECONDS, default 3600) the leader writes every report that is due: a pack's reporting rule in enforce gets
its signed report once per interval_days; a due pack in shadow is only counted (would_report). COMPLIANCE_PACKS_MODE off reads nothing; so the
loop costs one indexed read an hour on a frame where no organization keeps a reporting rule.
"""
from __future__ import annotations

import asyncio
import logging
import os

logger = logging.getLogger(__name__)

WORKER_ID = "compliance_report_worker"
_running = False


def cycle_seconds() -> int:
    try:
        return max(60, int(os.getenv("COMPLIANCE_REPORT_CYCLE_SECONDS", "3600")))
    except ValueError:
        return 3600


async def compliance_report_loop() -> None:
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    from ..services import pack_report
    global _running
    _running = True
    interval = cycle_seconds()
    logger.info("[PackReport] report worker started (%ds cycle)", interval)
    await _vitals.register(WORKER_ID, module=__name__, pattern="hand-rolled", interval_sec=interval, enabled=True)
    while _running:
        try:
            if await try_acquire_leadership(WORKER_ID):
                async with _vitals.cycle(WORKER_ID) as ctx:
                    out = await pack_report.run_cycle()
                    ctx.note(written=len(out["written"]), would_report=len(out["would_report"]), skipped=len(out["skipped"]))
                if out["written"] or out["skipped"]:
                    logger.info("[PackReport] cycle: %s", out)
        except asyncio.CancelledError:
            break
        except Exception:  # vitals stamps the failure; the loop survives
            logger.error("[PackReport] cycle error", exc_info=True)
        try:
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            break


def stop_compliance_report_worker() -> None:
    global _running
    _running = False
