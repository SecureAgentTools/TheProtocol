"""Cross-TEG External Blocklist Enforcement Flow.

Tests Phase 8 (transfer-path enforcement of `_external_blocklist`) end-to-end.
Phase 7 wired the AgentSuspendedReactor to populate the blocklist; Phase 8
made the blocklist load-bearing at the protocol-edge of cross-TEG /transfer
and /accept.

This flow is **endpoint-level** (not full cross-frame). It proves:
  • POST /cross-teg/admin/agents/{did}/block adds the DID to the TEG's blocklist
  • GET /cross-teg/admin/agents/blocklist returns the entry
  • Idempotent block (already_blocked) on repeat
  • POST /cross-teg/transfer started by a blocked agent, with that agent's own
    TEG token, is refused with 403 and detail.code='AGENT_BLOCKED' (role
    'source'), the Phase 8 guard itself
  • Unblock removes the entry

V0682 82-SM: the flow reaches the TEG the way the registry it runs in does: that registry's own TEG client at
TEG_API_BASE_URL (on a frame with mTLS, through its nginx-teg on the registry's SVID), the registry's admin key on the
TEG's admin routes, and for the transfer the agent's own TEG token from the registry's token exchange
(get_teg_token_for_agent). No container name, no host name and no docker exec, so it runs on a frame that holds no
Docker socket. It measures only inside its target registry (the API tester runs in the registry that receives
test-flow); anywhere else it says so and calls nothing.

The full cross-frame test (Sandbox A → Sandbox B with mTLS-authenticated
cross-registry transfer) is a future test once the dual-frame harness is
integrated. Today's flow assertion is "does the local guard fire when the
DID is on this TEG's blocklist".

Sandbox-only.
"""
from __future__ import annotations

import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests.base import APITestBase
from agentvault_registry.api_tests.multiframe_helpers import (
    get_target,
    login_admin, onboard_agent,
)

logger = logging.getLogger(__name__)

ADMIN_AGENTS = "/api/v1/cross-teg/admin/agents"
TRANSFER_PATH = "/api/v1/cross-teg/transfer"
# The TEG checks the transfer's expiry: after its start and at most 300 s later.
TRANSFER_TTL_S = 120


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _teg_call(method: str, path: str, bearer: str,
                    body: Optional[Dict[str, Any]] = None) -> Tuple[bool, Any, int]:
    """One call to the TEG of the registry this flow runs in, on that registry's own TEG client. Returns (reached, the
    parsed answer, the status code); a call that reached nothing answers (False, the reason, 0). The bearer is never
    written into a result."""
    import httpx
    from agentvault_registry.routers import teg_integration as ti
    headers = {"Authorization": f"Bearer {bearer}", "Content-Type": "application/json"}
    try:
        resp = await ti._get_teg_client().request(method, f"{ti.TEG_API_BASE_URL}{path}", headers=headers,
                                                  json=body, timeout=15.0)
    except httpx.HTTPError as e:
        return False, f"the TEG could not be reached: {type(e).__name__}", 0
    try:
        parsed = resp.json()
    except ValueError:
        parsed = (resp.text or "")[:300]
    return True, parsed, resp.status_code


async def _agent_db_id(did: str) -> Optional[int]:
    """The agent's row id in this registry (the token exchange keys its cache on it)."""
    from sqlalchemy import select
    from agentvault_registry.database import AsyncSessionLocal
    from agentvault_registry.models import Agent
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(Agent.id).where(Agent.did == did))).scalar_one_or_none()


async def _agent_teg_token(did: str) -> Tuple[Optional[str], str]:
    """The agent's own TEG token, from the registry's token exchange, or (None, why not)."""
    from fastapi import HTTPException
    from agentvault_registry.routers import teg_integration as ti
    try:
        agent_id = await _agent_db_id(did)
    except Exception as e:  # noqa: BLE001 - the reason goes into the step
        return None, f"the agent's row could not be read: {type(e).__name__}"
    if agent_id is None:
        return None, "the agent has no row in this registry"
    try:
        return await ti.get_teg_token_for_agent(agent_id, did), "ok"
    except HTTPException as e:
        return None, f"the registry's token exchange failed: HTTP {e.status_code} {e.detail}"


class TestFlowBlocklistEnforcement(APITestBase):
    CATEGORY_NAME = "flow_blocklist_enforcement"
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
        std["flow_tests"] = await self.test_blocklist_enforcement_flow(developer_token)
        return std

    async def test_blocklist_enforcement_flow(self, developer_token: str) -> Dict[str, Any]:
        logger.info("=" * 60)
        logger.info("Starting Cross-TEG External Blocklist Enforcement Flow")
        logger.info("=" * 60)

        target = get_target("sandbox")
        results = []
        ts = int(time.time()) % 100000
        TEST_DID = f"did:theprotocol:blocklist-flow-{ts}"

        # The TEG is reached through the registry this flow runs in, so the flow measures only when that registry is
        # its target.
        base, how = http_road.registry_base(target.a_registry_container)
        if base != http_road.LOCAL:
            reason = (f"this flow drives the TEG of the registry it runs in, and its target registry "
                      f"{target.a_registry_container} is not this one ({how}), so nothing was called")
            results.append(self._not_measured_step(1, "The TEG of the target registry", reason))
            return self._summarize(results, False)

        from agentvault_registry.routers import teg_integration as ti
        admin_key = ti.TEG_ADMIN_API_KEY
        if not admin_key:
            results.append(self._fail_step(
                1, "The TEG's admin routes",
                "this registry holds no TEG admin key, so the TEG's admin routes cannot be called from it"))
            return self._summarize(results, False)

        # Step 0: admin login
        ok_a, dev_jwt, det = await login_admin(target, "a")
        if not ok_a:
            results.append(self._fail_step(1, "Admin login", det))
            return self._summarize(results, False)

        async def _teg_admin_call(method: str, path: str, body: Dict[str, Any] | None = None):
            reached, parsed, code = await _teg_call(method, path, admin_key, body)
            return reached, parsed, str(code)

        # Step 1: block synthetic DID — Phase 11.1 (2026-04-28) Redis migration
        # made the blocklist canonical in Redis SET, so a single call propagates
        # to all uvicorn workers within sub-ms via SISMEMBER. The Phase 7-era
        # `block 4×` workaround is no longer needed.
        ok, body, code = await _teg_admin_call(
            "POST",
            f"{ADMIN_AGENTS}/{TEST_DID}/block",
            {"reason": "flow_blocklist_enforcement_complete", "actor": "flow"},
        )
        first_block_ok = (
            ok
            and isinstance(body, dict)
            and body.get("status") in ("blocked", "already_blocked")
        )
        results.append({
            "step": 1, "name": f"POST /cross-teg/admin/agents/{{did}}/block ({TEST_DID[-12:]})",
            "path": "/cross-teg/admin/agents/{did}/block", "method": "POST",
            "authRequired": "admin",
            "healthy": first_block_ok,
            "statusCode": int(code) if str(code).isdigit() else 500,
            "responseData": {"status": (body or {}).get("status") if isinstance(body, dict) else None,
                             "blocklist_size": (body or {}).get("blocklist_size") if isinstance(body, dict) else None},
            "error": None if first_block_ok else f"unexpected: http={code} body={str(body)[:200]}",
            "timestamp": _now(),
        })
        if not first_block_ok:
            return self._summarize(results, False)

        # Step 2: list blocklist — DID should be there. Phase 11.1: Redis SET is
        # canonical, list endpoint reads via SMEMBERS; cross-worker uniform.
        ok, body, code = await _teg_admin_call("GET", f"{ADMIN_AGENTS}/blocklist")
        agents = (body or {}).get("agents", []) if isinstance(body, dict) else []
        size = (body or {}).get("size") if isinstance(body, dict) else None
        backend = (body or {}).get("backend") if isinstance(body, dict) else None
        list_ok = ok and TEST_DID in agents
        results.append({
            "step": 2, "name": "GET /cross-teg/admin/agents/blocklist — DID present",
            "path": "/cross-teg/admin/agents/blocklist", "method": "GET",
            "authRequired": "admin",
            "healthy": list_ok,
            "statusCode": int(code) if str(code).isdigit() else 500,
            "responseData": {
                "blocklist_size": size,
                "test_did_present": TEST_DID in agents,
                "backend": backend,
            },
            "error": None if list_ok else f"http={code} test_did_present=False size={size} backend={backend}",
            "timestamp": _now(),
        })

        # Step 3: idempotent re-block — expect already_blocked (Redis is canonical
        # so the second call ALWAYS lands as already_blocked, no per-worker drift).
        ok, body, code = await _teg_admin_call(
            "POST",
            f"{ADMIN_AGENTS}/{TEST_DID}/block",
            {"reason": "idempotency probe", "actor": "flow"},
        )
        idemp_status = (body or {}).get("status") if isinstance(body, dict) else None
        idemp_ok = ok and idemp_status == "already_blocked"
        results.append({
            "step": 3, "name": "POST /block again — idempotent (already_blocked)",
            "path": "/cross-teg/admin/agents/{did}/block", "method": "POST",
            "authRequired": "admin",
            "healthy": idemp_ok,
            "statusCode": int(code) if str(code).isdigit() else 500,
            "responseData": {"status": idemp_status,
                             "blocklist_size": (body or {}).get("blocklist_size") if isinstance(body, dict) else None},
            "error": None if idemp_ok else f"unexpected idempotency: status={idemp_status}",
            "timestamp": _now(),
        })

        # Step 4: onboard a real agent; step 6 starts a transfer from it with its own TEG token.
        ok, agent_info, det = await onboard_agent(
            target, "a", dev_jwt, f"blocklist-test-{ts}",
        )
        results.append({
            "step": 4, "name": "Onboard agent for transfer probe",
            "path": "/onboard/create_agent", "method": "POST", "authRequired": "developer",
            "healthy": ok, "statusCode": 200 if ok else 500,
            "responseData": {"did": (agent_info or {}).get("did", "")[:30] + "..."},
            "error": None if ok else det,
            "timestamp": _now(),
        })
        if not ok:
            await _teg_admin_call("POST", f"{ADMIN_AGENTS}/{TEST_DID}/unblock", {"reason": "flow cleanup", "actor": "flow"})
            return self._summarize(results, False)
        agent_did = agent_info["did"]

        # Step 5: block the real agent's DID on TEG so the gate fires.
        # Phase 11.1: single call — Redis SET is canonical across workers.
        ok, body, code = await _teg_admin_call(
            "POST",
            f"{ADMIN_AGENTS}/{agent_did}/block",
            {"reason": "transfer-gate probe", "actor": "flow"},
        )
        block_real_ok = (
            ok
            and isinstance(body, dict)
            and body.get("status") in ("blocked", "already_blocked")
        )
        results.append({
            "step": 5, "name": "Block real agent DID for transfer gate test",
            "path": "/cross-teg/admin/agents/{did}/block", "method": "POST",
            "authRequired": "admin",
            "healthy": block_real_ok,
            "statusCode": int(code) if str(code).isdigit() else 500,
            "responseData": {"agent_did": agent_did[:30] + "...",
                             "status": (body or {}).get("status") if isinstance(body, dict) else None},
            "error": None if block_real_ok else f"unable to block real DID: http={code}",
            "timestamp": _now(),
        })

        # Step 6: the blocked agent starts a cross-TEG transfer with its own TEG token, on the registry's lane to its
        # TEG. The TEG authenticates the agent, checks the source is its own, and then refuses the blocked source with
        # 403 AGENT_BLOCKED before any 2PC work (the body's authorization_token is never used). Any other answer
        # (a 401, a 400, another 403) is not the guard and fails the step.
        gate_fired = False
        gate_code: Any = None
        excerpt = ""
        teg_token, why = await _agent_teg_token(agent_did)
        if teg_token is None:
            excerpt = why
        else:
            transfer_id = f"flow-blocklist-{ts}-{secrets.token_hex(4)}"
            transfer_body = {
                "transfer_id": transfer_id,
                "correlation_id": f"flow-blocklist-corr-{ts}",
                "source_teg_id": ti._get_local_teg_id(),
                "source_registry_id": ti._get_local_registry_id(),
                "source_agent_id": agent_did,
                "target_teg_id": "flow-blocklist-target-teg",
                "target_registry_id": "flow-blocklist-target-registry",
                "target_agent_id": "did:theprotocol:imaginary-target",
                "amount": "1.0",
                "authorization_token": "synthetic-not-validated-because-blocklist-fires-first",
                "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=TRANSFER_TTL_S)).isoformat(),
                "idempotency_key": transfer_id,
            }
            reached, parsed, status_code = await _teg_call("POST", TRANSFER_PATH, teg_token, transfer_body)
            gate_code = status_code if reached else None
            detail = parsed.get("detail") if isinstance(parsed, dict) else None
            gate_fired = (
                reached
                and status_code == 403
                and isinstance(detail, dict)
                and detail.get("code") == "AGENT_BLOCKED"
                and detail.get("role") == "source"
            )
            excerpt = str(parsed)[:300]
        results.append({
            "step": 6, "name": "POST /cross-teg/transfer by the blocked agent (its own TEG token) — AGENT_BLOCKED",
            "path": "/cross-teg/transfer", "method": "POST", "authRequired": "agent",
            "healthy": gate_fired,
            "statusCode": gate_code if isinstance(gate_code, int) and gate_code else 500,
            "responseData": {
                "http_code": gate_code,
                "agent_blocked_code_seen": gate_fired,
                "body_excerpt": excerpt,
            },
            "error": None if gate_fired else (
                f"the agent's TEG token could not be had: {excerpt}" if teg_token is None
                else f"the TEG did not refuse the blocked source: http={gate_code} body={excerpt[:200]}"),
            "timestamp": _now(),
        })

        # Step 7: unblock + verify status
        ok, body, code = await _teg_admin_call(
            "POST",
            f"{ADMIN_AGENTS}/{agent_did}/unblock",
            {"reason": "cleanup", "actor": "flow"},
        )
        unblock_ok = (
            ok
            and isinstance(body, dict)
            and body.get("status") in ("unblocked", "not_blocked")
        )
        results.append({
            "step": 7, "name": "Unblock real agent DID",
            "path": "/cross-teg/admin/agents/{did}/unblock", "method": "POST",
            "authRequired": "admin",
            "healthy": unblock_ok,
            "statusCode": int(code) if str(code).isdigit() else 500,
            "responseData": {"status": (body or {}).get("status") if isinstance(body, dict) else None},
            "error": None if unblock_ok else f"unblock failed: http={code}",
            "timestamp": _now(),
        })

        # Step 8: cleanup synthetic DID, with its real outcome
        ok, body, code = await _teg_admin_call(
            "POST",
            f"{ADMIN_AGENTS}/{TEST_DID}/unblock",
            {"reason": "flow cleanup", "actor": "flow"},
        )
        cleanup_ok = ok and isinstance(body, dict) and body.get("status") in ("unblocked", "not_blocked")
        results.append({
            "step": 8, "name": "Unblock synthetic test DID (cleanup)",
            "path": "/cross-teg/admin/agents/{did}/unblock", "method": "POST",
            "authRequired": "admin",
            "healthy": cleanup_ok,
            "statusCode": int(code) if str(code).isdigit() else 500,
            "responseData": {"test_did": TEST_DID,
                             "status": (body or {}).get("status") if isinstance(body, dict) else None},
            "error": None if cleanup_ok else f"cleanup unblock failed: http={code}",
            "timestamp": _now(),
        })

        self.flow_values = {
            "synthetic_did": TEST_DID,
            "real_agent_did": agent_did,
            "first_block_status": "blocked",
            "idempotency_status": idemp_status,
            "transfer_gate_fired": gate_fired,
            "transfer_gate_code": gate_code,
        }
        return self._summarize(results, True)

    def _fail_step(self, step, name, detail):
        return {
            "step": step, "name": name, "path": "/auth/login", "method": "POST",
            "healthy": False, "statusCode": 500,
            "responseData": {"detail": detail}, "error": detail,
            "timestamp": _now(),
        }

    def _not_measured_step(self, step, name, reason):
        return {
            "step": step, "name": name, "path": "/cross-teg", "method": "POST",
            "healthy": False, "statusCode": None,
            "responseData": {"skipped": True, "reason": reason}, "error": None,
            "not_measured": True, "not_measured_reason": reason, "unmeasured": True,
            "timestamp": _now(),
        }

    def _summarize(self, results, flow_success: bool) -> Dict[str, Any]:
        total = len(results)
        ok = sum(1 for r in results if r.get("healthy"))
        return {
            "flow_name": "flow_blocklist_enforcement_complete",
            "success": flow_success and ok == total,
            "total_steps": total,
            "successful_steps": ok,
            "not_measured_steps": sum(1 for r in results if r.get("not_measured")),
            "results": results,
            "flow_values": dict(self.flow_values),
        }
