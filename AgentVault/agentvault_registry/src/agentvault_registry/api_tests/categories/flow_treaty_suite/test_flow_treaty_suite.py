"""Flow wrapper that invokes the treaty suite (87-TS): the federation suite between two networks that hold a treaty.

Registered as flow_treaty_suite_complete in routers/admin_api_test.py:flow_map. Sandbox-only, and only where this console's registry has a
treaty with a network whose root the console names as a test root (the run refuses itself, with the reason, anywhere else).
"""
from __future__ import annotations

from typing import Any, Dict

from agentvault_registry.api_tests.base import APITestBase
from agentvault_registry.api_tests.federation_suite.treaty.runner import run_treaty_suite


class TestFlowTreatySuite(APITestBase):
    CATEGORY_NAME = "flow_treaty_suite"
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
        std["flow_tests"] = await self.test_treaty_suite_flow(developer_token)
        return std

    async def test_treaty_suite_flow(self, developer_token: str = None) -> Dict[str, Any]:
        """The whole treaty suite: the marked checks, the refused table, the page."""
        result = await run_treaty_suite()
        self.flow_values = result.get("flow_values", {})
        return result

    async def test_treaty_suite_rows_flow(self, developer_token: str = None) -> Dict[str, Any]:
        """The refused table only (what a gate or a quick look needs)."""
        result = await run_treaty_suite(checks=False)
        self.flow_values = result.get("flow_values", {})
        return result
