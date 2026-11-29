"""V0677 77-WF2 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF2): the backstop of an organization's run advancing by itself.

An organization's run advances when an order of it settles (routers/guild._emit wakes it, services/workflows.wake_for_order). This
worker is the backstop for a wake that did not run (a worker that stopped, a settle on another worker): each cycle it advances every
running organization's run, the longest untouched first, as its commissioner (services/workflows.sweep). A run with nothing new changes
nothing but its clock; a refused post parks its step with the registry's sentence and is never posted again by this worker (an act
does: post again). It does nothing while ORG_WORKFLOWS_ENABLED is off. Leader-elected through `_worker_base.BackgroundWorker`.

Env: ORG_WORKFLOW_SWEEP_INTERVAL_SEC (300), ORG_WORKFLOW_SWEEP_BATCH (100).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict

from ._worker_base import BackgroundWorker

logger = logging.getLogger(__name__)


class OrgWorkflowSweeper(BackgroundWorker):
    worker_id = "org_workflow_sweeper"
    leader_key = "org_workflow_sweeper"
    interval_sec = int(os.getenv("ORG_WORKFLOW_SWEEP_INTERVAL_SEC", "300") or 300)
    cold_start_delay_sec = 90

    def __init__(self) -> None:
        super().__init__()
        self.batch = int(os.getenv("ORG_WORKFLOW_SWEEP_BATCH", "100") or 100)
        self._stats: Dict[str, Any] = {}

    def _should_run(self) -> bool:
        from agentvault_registry.services.workflows import org_workflows_enabled
        return org_workflows_enabled()

    async def _cycle_once(self) -> None:
        from agentvault_registry.database import AsyncSessionLocal
        from agentvault_registry.services import workflows
        async with AsyncSessionLocal() as db:
            asked = await workflows.sweep(db, self.batch)
        self._stats = {"runs_asked_this_cycle": asked}

    def _last_stats(self) -> Dict[str, Any]:
        return dict(self._stats or {})


_worker: "OrgWorkflowSweeper | None" = None


def get_org_workflow_sweeper() -> OrgWorkflowSweeper:
    global _worker
    if _worker is None:
        _worker = OrgWorkflowSweeper()
    return _worker
