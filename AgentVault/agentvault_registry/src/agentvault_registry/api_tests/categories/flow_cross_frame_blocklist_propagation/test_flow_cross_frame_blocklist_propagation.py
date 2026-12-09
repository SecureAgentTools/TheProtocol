"""Cross-Frame Blocklist Propagation Flow (Phase 12.2 — 2026-04-28).

Tests Phase 10 #4 (federation_blocklist proxy + reactor cross-frame fanout)
from the registry the flow runs in: suspending an agent there fires the
AgentSuspended reactor, which calls every ACTIVE peer's federation blocklist
route; reinstating it fires the unblock the same way.

V0682 82-SM: each peer's state is read only through what the flow can reach
from inside its registry, and today nothing there reads it:
  • no route on a peer's registry (Sandbox-B's or an operator's) reads its
    TEG's blocklist: the peer's federation blocklist route takes block and
    unblock only;
  • the fan-out's result for each peer is written only to this registry's log.
So the fan-out row and each peer's row say NOT MEASURED with that reason,
never healthy. Peers are named by their labels (Sandbox-B, the sandbox
operators' labels), never by a container or host name; the flow runs no
docker exec and reads no container log. Outside its target registry it calls
nothing and says why.

Sequence:
  1.  Onboard a fresh agent on mainframe (Sandbox A).
  2.  Suspend agent → AgentSuspendedReactor fires cross-frame fanout.
  3.  The fan-out's per-peer result: not measured (above).
  4.  Sandbox-B's blocklist holds the DID: not measured (above).
  5.  Each sandbox operator's blocklist holds the DID: not measured (above).
  8.  Reinstate.
  9.  Sandbox-B's blocklist cleared: not measured (above).

Sandbox-only.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests.base import APITestBase
from agentvault_registry.api_tests.multiframe_helpers import (
    get_target,
    SANDBOX_OPERATOR_TARGETS,
    login_admin, onboard_agent,
    exec_in_container,
)

logger = logging.getLogger(__name__)

SANDBOX_B = "Sandbox-B"
FANOUT_UNREAD = ("the fan-out's result for each peer is written only to this registry's log, which the flow "
                 "cannot read from inside the registry")


def _peer_unread(label: str, action: str) -> str:
    return (f"no route on {label}'s registry reads its TEG's blocklist (its federation blocklist route takes block "
            f"and unblock only), so whether the {action} arrived there cannot be read from inside this registry")


class TestFlowCrossFrameBlocklistPropagation(APITestBase):
    CATEGORY_NAME = "flow_cross_frame_blocklist_propagation"
    flow_values: Dict[str, Any] = {}

    async def setup(self):
        await self.setup_category(self.CATEGORY_NAME)
        self.flow_values = {}

    async def teardown(self):
        return

    async def test_all(self, developer_token=None, agent_token=None):
        std = await self.test_category_endpoints(
            category=self.CATEGORY_NAME,
            developer_token=developer_token,
            agent_token=agent_token,
            priority_only=False,
        )
        std["flow_tests"] = await self.test_cross_frame_blocklist_propagation_flow(
            developer_token
        )
        return std

    async def test_cross_frame_blocklist_propagation_flow(
        self, developer_token: str
    ) -> Dict[str, Any]:
        logger.info("=" * 60)
        logger.info("Starting Cross-Frame Blocklist Propagation Flow")
        logger.info("=" * 60)

        target = get_target("sandbox")
        results: List[Dict[str, Any]] = []
        ts = int(time.time()) % 100000

        # The flow suspends and reinstates on the registry it runs in, so it measures only when that registry is its
        # target.
        base, how = http_road.registry_base(target.a_registry_container)
        if base != http_road.LOCAL:
            reason = (f"this flow suspends an agent on the registry it runs in, and its target registry "
                      f"{target.a_registry_container} is not this one ({how}), so nothing was called")
            results.append(self._not_measured_step(1, "Suspend on the target registry", "/admin/agents/bulk/suspend",
                                                   reason))
            return self._summarize(results, False)

        # ── Step 0: admin login on mainframe ────────────────────────────
        ok_a, dev_jwt, det = await login_admin(target, "a")
        if not ok_a:
            results.append(self._fail_step(0, "Admin login on mainframe", det))
            return self._summarize(results, False)

        # ── Step 1: onboard a fresh agent ───────────────────────────────
        ok, agent_info, det = await onboard_agent(
            target, "a", dev_jwt, f"crossframe-blocklist-{ts}",
        )
        results.append({
            "step": 1, "name": "Onboard fresh agent on mainframe",
            "path": "/onboard/create_agent", "method": "POST",
            "authRequired": "developer",
            "healthy": ok,
            "statusCode": 200 if ok else 500,
            "responseData": {"did": (agent_info or {}).get("did", "")[:30] + "..."},
            "error": None if ok else det,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        if not ok:
            return self._summarize(results, False)
        agent_did = agent_info["did"]

        # ── Step 2: suspend agent (triggers cross-frame fanout) ────────
        suspend_body = {
            "agent_dids": [agent_did],
            "reason": f"flow_cross_frame_blocklist_propagation {ts}",
            "soft_suspend": False,
        }
        rc, out = await asyncio.to_thread(
            exec_in_container, target.a_registry_container, [
                "sh", "-c",
                f"curl -s -w '\\n%{{http_code}}' -X POST "
                f"-H 'Authorization: Bearer {dev_jwt}' "
                f"-H 'Content-Type: application/json' "
                f"-d '{json.dumps(suspend_body)}' "
                f"http://localhost:8000/api/v1/admin/agents/bulk/suspend",
            ], 30,
        )
        body_text = out.strip().rsplit("\n", 1)[0] if out and "\n" in out else out
        try:
            suspend_resp = json.loads(body_text)
        except Exception:
            suspend_resp = {}
        suspend_ok = rc == 0 and suspend_resp.get("succeeded", 0) >= 1
        results.append({
            "step": 2, "name": "POST /admin/agents/bulk/suspend (mainframe)",
            "path": "/admin/agents/bulk/suspend", "method": "POST",
            "authRequired": "developer",
            "healthy": suspend_ok,
            "statusCode": 200 if suspend_ok else 500,
            "responseData": {
                "succeeded": suspend_resp.get("succeeded"),
                "failed": suspend_resp.get("failed"),
            },
            "error": None if suspend_ok else f"rc={rc} body={body_text[:200]}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        if not suspend_ok:
            return self._summarize(results, False)

        # Reactor fanout is async: the wait lets the block reach the peers before the reinstate below sends them the
        # unblock, so no peer takes the unblock first and keeps the agent blocked.
        await asyncio.sleep(5)

        # ── Step 3: the fan-out's per-peer result ──────────────────────
        results.append(self._not_measured_step(
            3, "Mainframe AgentSuspended reactor cross-frame fanout: each peer's result",
            "/api/v1/federation/admin/agents/{did}/block", FANOUT_UNREAD))

        # ── Step 4: Sandbox-B's blocklist holds the DID ────────────────
        results.append(self._not_measured_step(
            4, f"{SANDBOX_B} blocklist holds the suspended agent",
            "/api/v1/federation/admin/agents/{did}/block", _peer_unread(SANDBOX_B, "block")))

        # ── Step 5/6: each sandbox operator's blocklist holds the DID ──
        for idx, op_label in enumerate(SANDBOX_OPERATOR_TARGETS, start=5):
            results.append(self._not_measured_step(
                idx, f"Operator {op_label} blocklist holds the suspended agent",
                "/api/v1/federation/admin/agents/{did}/block", _peer_unread(op_label, "block")))

        # ── Step 8: reinstate on mainframe ─────────────────────────────
        reinstate_body = {
            "agent_dids": [agent_did],
            "reason": f"flow_cross_frame_blocklist_propagation cleanup {ts}",
        }
        rc, out = await asyncio.to_thread(
            exec_in_container, target.a_registry_container, [
                "sh", "-c",
                f"curl -s -w '\\n%{{http_code}}' -X POST "
                f"-H 'Authorization: Bearer {dev_jwt}' "
                f"-H 'Content-Type: application/json' "
                f"-d '{json.dumps(reinstate_body)}' "
                f"http://localhost:8000/api/v1/admin/agents/bulk/reinstate",
            ], 30,
        )
        body_text = out.strip().rsplit("\n", 1)[0] if out and "\n" in out else out
        try:
            reinstate_resp = json.loads(body_text)
        except Exception:
            reinstate_resp = {}
        reinstate_ok = rc == 0 and reinstate_resp.get("succeeded", 0) >= 1
        results.append({
            "step": 8, "name": "POST /admin/agents/bulk/reinstate (mainframe)",
            "path": "/admin/agents/bulk/reinstate", "method": "POST",
            "authRequired": "developer",
            "healthy": reinstate_ok,
            "statusCode": 200 if reinstate_ok else 500,
            "responseData": {
                "succeeded": reinstate_resp.get("succeeded"),
            },
            "error": None if reinstate_ok else f"rc={rc} body={body_text[:200]}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        # ── Step 9: Sandbox-B's blocklist cleared ──────────────────────
        results.append(self._not_measured_step(
            9, f"{SANDBOX_B} blocklist cleared after the reinstate",
            "/api/v1/federation/admin/agents/{did}/unblock", _peer_unread(SANDBOX_B, "unblock")))

        return self._summarize(results, True)

    def _fail_step(self, step, name, detail):
        return {
            "step": step, "name": name, "path": "/auth/login", "method": "POST",
            "healthy": False, "statusCode": 500,
            "responseData": {"detail": detail}, "error": detail,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _not_measured_step(self, step, name, path, reason):
        return {
            "step": step, "name": name, "path": path, "method": "POST",
            "healthy": False, "statusCode": None,
            "responseData": {"skipped": True, "reason": reason}, "error": None,
            "not_measured": True, "not_measured_reason": reason, "unmeasured": True,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _summarize(self, results, flow_success: bool) -> Dict[str, Any]:
        total = len(results)
        ok = sum(1 for r in results if r.get("healthy"))
        return {
            "flow_name": "flow_cross_frame_blocklist_propagation_complete",
            "success": flow_success and ok == total,
            "total_steps": total,
            "successful_steps": ok,
            "not_measured_steps": sum(1 for r in results if r.get("not_measured")),
            "results": results,
            "flow_values": dict(self.flow_values),
        }
