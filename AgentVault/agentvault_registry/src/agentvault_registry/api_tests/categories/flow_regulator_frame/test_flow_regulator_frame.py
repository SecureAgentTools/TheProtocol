"""V0677 77-RT: the regulator frame suite (`flow_regulator_frame_complete`): what a regulator frame checks with its own identity and public
documents (api_tests/regulator_frame.py says what, and what stays in the stack's regulator gate). It runs on the frame itself: the MCP tester
offers it only on a target proven sandbox whose licence carries the regulator role and that holds the role."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import httpx

from agentvault_registry.api_tests.base import APITestBase
from agentvault_registry.api_tests.regulator_frame import run_checks

logger = logging.getLogger(__name__)
FLOW_NAME = "flow_regulator_frame_complete"


class TestFlowRegulatorFrame(APITestBase):
    CATEGORY_NAME = "flow_regulator_frame"
    flow_values: Dict[str, Any] = {}

    async def setup(self):
        await self.setup_category(self.CATEGORY_NAME)
        self.flow_values = {}

    async def teardown(self):
        return

    async def test_regulator_frame_flow(self, developer_token: Optional[str] = None) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0), follow_redirects=False) as client:
            async def fetch(url: str, headers: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
                r = await client.get(url, headers=headers or {})
                return r.status_code, r.text
            admin = {"Authorization": f"Bearer {developer_token}"} if developer_token else None
            # V0681 80-GT: a run without this frame's admin token says why (test-flow's token_note)
            rows = await run_checks(fetch, self.base_url, admin, no_token_why=getattr(self, "token_note", "") or "")
        return summarize(rows)


def summarize(rows) -> Dict[str, Any]:
    """The tester's flow shape: one result per check; a NOT MEASURED check is a skip with its reason, never a pass."""
    now = datetime.now(timezone.utc).isoformat()
    results = []
    for i, r in enumerate(rows, 1):
        measured = r["ok"] is not None
        results.append({
            "step": i, "name": f"{r['group']} {r['name']}", "group": r["group"], "method": "GET", "authRequired": "public",
            "healthy": bool(r["ok"]) if measured else True, "skipped": not measured,
            **({} if measured else {"skip_reason": f"NOT MEASURED: {r['said']}"}),
            "statusCode": 200 if r["ok"] else 0, "responseData": {"said": r["said"]},
            "error": None if (r["ok"] or not measured) else (r["said"] or "failed"), "timestamp": now,
        })
    measured = [r for r in rows if r["ok"] is not None]
    passed = sum(1 for r in measured if r["ok"])
    return {
        "flow_name": FLOW_NAME,
        "success": bool(measured) and passed == len(measured),
        "total_steps": len(results),
        "successful_steps": passed,
        "results": results,
        "flow_values": {"not_measured": [f"{r['group']} {r['name']}: {r['said']}" for r in rows if r["ok"] is None],
                        "groups": sorted({r["group"] for r in rows})},
    }
