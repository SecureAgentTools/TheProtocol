"""Auth Boundary Flow.

Probes authorization boundaries — verifies that wrong-tier / cross-account /
tampered / expired tokens are properly REJECTED. Catches IDOR-style bugs and
admin-gate omissions before they hit prod.

Each "negative test" expects a 4xx response. A success (200) for any of these
probes indicates a real authz hole.

Sandbox-only.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict

from agentvault_registry.api_tests.base import APITestBase, not_measured_result
from agentvault_registry.api_tests.multiframe_helpers import (
    SANDBOX_TARGET, get_target,
    login_admin, onboard_agent, get_agent_jwt, http_in_container,
)

logger = logging.getLogger(__name__)


class TestFlowAuthBoundary(APITestBase):
    CATEGORY_NAME = "flow_auth_boundary"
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
        std["flow_tests"] = await self.test_auth_boundary_flow(developer_token)
        return std

    async def test_auth_boundary_flow(self, developer_token: str) -> Dict[str, Any]:
        logger.info("=" * 60)
        logger.info("Starting Auth Boundary Flow")
        logger.info("=" * 60)

        target = get_target("sandbox")
        results = []
        ts = int(time.time()) % 100000

        # Bootstrap: login admin + non-admin developer
        ok_a, dev_jwt_admin, det = await login_admin(target, "a")
        if not ok_a:
            results.append(self._fail_step(1, "Sandbox-A admin login", det))
            return self._summarize(results, False)

        # The non-admin developer is a person the run makes for itself (retired at the end). Without one, the rows that
        # need them are not measured, and say why.
        from agentvault_registry.api_tests.categories.flow_mcp_lifecycle.test_flow_mcp_lifecycle import (
            _mint_throwaway_developer,
        )
        second = await _mint_throwaway_developer(target.a_registry_container, "boundary")
        non_admin_jwt = second.get("access_token") or ""
        non_admin_login_ok = bool(non_admin_jwt)
        why_no_second = "" if non_admin_login_ok else f"no second developer this run: {second.get('why', 'unknown')}"
        if non_admin_login_ok:
            results.append({
                "step": 1, "name": "Login as non-admin developer",
                "path": "/auth/login", "method": "POST", "authRequired": "none",
                "healthy": True, "statusCode": 200, "responseData": {"jwt_acquired": True}, "error": None,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
        else:
            results.append({"step": 1, "name": "Login as non-admin developer",
                            **not_measured_result("POST", "/auth/login", "none", "fixture", why_no_second)})

        # Onboard alice + bob
        ok_a1, alice, det = await onboard_agent(target, "a", dev_jwt_admin, f"boundary-alice-{ts}")
        results.append(self._step_from_onboard(2, f"Onboard boundary-alice-{ts}", ok_a1, alice, det))
        if not ok_a1:
            return self._summarize(results, False)

        ok_b, bob, det = await onboard_agent(target, "a", dev_jwt_admin, f"boundary-bob-{ts}")
        results.append(self._step_from_onboard(3, f"Onboard boundary-bob-{ts}", ok_b, bob, det))
        if not ok_b:
            return self._summarize(results, False)

        # Get alice agent JWT
        ok_jwt, alice_jwt, det = await get_agent_jwt(target, "a", alice["client_id"], alice["client_secret"])
        if not ok_jwt:
            results.append(self._fail_step(4, "alice agent JWT", det))
            return self._summarize(results, False)

        # ── Probe 1: alice agent JWT used on a developer-tier endpoint ─────
        # /developers/me/agents requires developer JWT. alice's agent JWT should be rejected.
        ok, body, code = await http_in_container(
            target.a_registry_container, "GET",
            "/api/v1/developers/me/agents",
            jwt=alice_jwt, timeout=15,
        )
        # Expect REJECTION (4xx). 2xx = bug.
        rejected = (not ok) and code.isdigit() and 400 <= int(code) < 500
        results.append({
            "step": 4, "name": "Agent JWT on developer-tier endpoint (must reject)",
            "path": "/developers/me/agents", "method": "GET",
            "authRequired": "developer",
            "healthy": rejected,
            "statusCode": int(code) if code.isdigit() else 500,
            "responseData": {"expected": "401/403 — agent token rejected", "got": code,
                             "raw_excerpt": str(body)[:120]},
            "error": None if rejected else f"AUTH HOLE: agent JWT accepted on dev-tier endpoint (code={code})",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        # ── Probe 2: developer JWT used on agent-tier endpoint ─────────────
        # /governance/proposals POST requires agent JWT. developer JWT should be rejected.
        ok, body, code = await http_in_container(
            target.a_registry_container, "POST",
            "/api/v1/governance/proposals",
            body={"title": "boundary probe", "description": "boundary test",
                  "duration_seconds": 60, "proposal_type": "standard"},
            jwt=dev_jwt_admin, timeout=15,
        )
        rejected = (not ok) and code.isdigit() and 400 <= int(code) < 500
        results.append({
            "step": 5, "name": "Developer JWT on agent-tier endpoint (must reject)",
            "path": "/governance/proposals", "method": "POST",
            "authRequired": "agent",
            "healthy": rejected,
            "statusCode": int(code) if code.isdigit() else 500,
            "responseData": {"expected": "401 — dev token on agent endpoint", "got": code,
                             "raw_excerpt": str(body)[:120]},
            "error": None if rejected else f"AUTH HOLE: dev JWT accepted on agent endpoint (code={code})",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        # ── Probe 3: non-admin developer hits admin-only endpoint ──────────
        # /admin/system-resources requires is_admin=True. Non-admin should be 403.
        if non_admin_jwt:
            ok, body, code = await http_in_container(
                target.a_registry_container, "GET",
                "/api/v1/admin/system-resources",
                jwt=non_admin_jwt, timeout=15,
            )
            rejected = (not ok) and code.isdigit() and 400 <= int(code) < 500
            results.append({
                "step": 6, "name": "Non-admin dev on admin-only endpoint (must reject)",
                "path": "/admin/system-resources", "method": "GET",
                "authRequired": "developer (admin)",
                "healthy": rejected,
                "statusCode": int(code) if code.isdigit() else 500,
                "responseData": {"expected": "403 — admin flag required", "got": code,
                                 "raw_excerpt": str(body)[:120]},
                "error": None if rejected else f"AUTH HOLE: non-admin dev reached admin endpoint (code={code})",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
        else:
            results.append({"step": 6, "name": "Non-admin dev on admin-only endpoint",
                            **not_measured_result("GET", "/admin/system-resources", "developer (admin)", "fixture", why_no_second)})

        # ── Probe 4: tampered JWT (one char flipped) ───────────────────────
        if len(alice_jwt) >= 3:
            # flip a char in the signature segment (last segment)
            sig_part = alice_jwt.rsplit(".", 1)[-1]
            flipped_char = "X" if sig_part[5] != "X" else "Y"
            tampered_jwt = alice_jwt[:-(len(sig_part))] + sig_part[:5] + flipped_char + sig_part[6:]
        else:
            tampered_jwt = alice_jwt + "X"
        ok, body, code = await http_in_container(
            target.a_registry_container, "GET",
            "/api/v1/teg/balance",
            jwt=tampered_jwt, timeout=15,
        )
        rejected = (not ok) and code.isdigit() and 400 <= int(code) < 500
        results.append({
            "step": 7, "name": "Tampered JWT signature (must reject)",
            "path": "/teg/balance", "method": "GET",
            "authRequired": "agent",
            "healthy": rejected,
            "statusCode": int(code) if code.isdigit() else 500,
            "responseData": {"expected": "401 — invalid signature", "got": code,
                             "raw_excerpt": str(body)[:120]},
            "error": None if rejected else f"AUTH HOLE: tampered JWT accepted (code={code})",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        # ── Probe 5: empty/missing Authorization on protected endpoint ─────
        ok, body, code = await http_in_container(
            target.a_registry_container, "GET",
            "/api/v1/teg/balance",
            jwt=None, timeout=15,
        )
        rejected = (not ok) and code.isdigit() and 400 <= int(code) < 500
        results.append({
            "step": 8, "name": "No Authorization header on protected endpoint (must reject)",
            "path": "/teg/balance", "method": "GET",
            "authRequired": "agent",
            "healthy": rejected,
            "statusCode": int(code) if code.isdigit() else 500,
            "responseData": {"expected": "401 — no creds", "got": code},
            "error": None if rejected else f"AUTH HOLE: missing auth header accepted (code={code})",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        # ── Probe 6: cross-developer admin on agent that isn't theirs ──────
        if non_admin_jwt:
            ok, body, code = await http_in_container(
                target.a_registry_container, "POST",
                f"/api/v1/onboard/agents/{alice['did']}/reset-credentials",
                jwt=non_admin_jwt, timeout=15,
            )
            rejected = (not ok) and code.isdigit() and 400 <= int(code) < 500
            results.append({
                "step": 9, "name": "Non-owner dev tries to reset others' agent credentials (must reject)",
                "path": "/onboard/agents/{agent_did}/reset-credentials", "method": "POST",
                "authRequired": "developer (owner)",
                "healthy": rejected,
                "statusCode": int(code) if code.isdigit() else 500,
                "responseData": {"expected": "403 — not owner", "got": code,
                                 "raw_excerpt": str(body)[:120]},
                "error": None if rejected else f"AUTH HOLE: cross-dev admin allowed (code={code})",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
        else:
            results.append({"step": 9, "name": "Cross-owner probe",
                            **not_measured_result("POST", "/onboard/agents/{agent_did}/reset-credentials", "developer (owner)", "fixture", why_no_second)})

        if non_admin_login_ok:   # the run's own person asks for their own deletion
            gone, body, code = await http_in_container(
                target.a_registry_container, "POST", "/api/v1/account/request-deletion",
                body={"password": second["password"], "confirmation": "DELETE MY ACCOUNT"},
                jwt=non_admin_jwt, timeout=15,
            )
            if not gone:
                logger.warning(f"the run's second person was not retired: HTTP {code}")

        self.flow_values = {
            "alice_did": alice["did"],
            "bob_did": bob["did"],
            "non_admin_jwt_acquired": non_admin_login_ok,
        }
        return self._summarize(results, True)

    def _step_from_onboard(self, step, name, ok, info, det):
        return {
            "step": step, "name": name,
            "path": "/onboard/create_agent", "method": "POST", "authRequired": "none",
            "healthy": ok, "statusCode": 200 if ok else 500,
            "responseData": {"did": (info or {}).get("did", "")[:30] + "..." if ok else None,
                             "detail": det},
            "error": None if ok else det,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _fail_step(self, step, name, detail):
        return {
            "step": step, "name": name, "path": "/auth/login", "method": "POST",
            "healthy": False, "statusCode": 500,
            "responseData": {"detail": detail}, "error": detail,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _summarize(self, results, flow_success: bool) -> Dict[str, Any]:
        total = len(results)
        ok = sum(1 for r in results if r.get("healthy"))
        return {
            "flow_name": "flow_auth_boundary_complete",
            "success": flow_success and ok == total,
            "total_steps": total,
            "successful_steps": ok,
            "results": results,
            "flow_values": dict(self.flow_values),
        }
