"""§MCPTEST30 (V0636): the admin and developer tools that passed on a refusal alone, earning their success path
(agentvault2-aa; sessionlogs2026/BACKLOG_2026-10-19_MCP_REFUSAL_ONLY_PASSES.md, step 2).

Lifecycles only, on the subjects and row helpers of earned_fixtures. mcp_lifecycles.py extends its LIFECYCLES with
this module's at its end; this module never imports mcp_lifecycles at module level (earned_fixtures.lc())."""
from __future__ import annotations

from typing import Any, Dict, List

from agentvault_registry.api_tests.contracts import (
    earned_ad_agents, earned_ad_chat_approvals, earned_ad_chat_tools, earned_ad_developers, earned_ad_devtools,
    earned_ad_ephemeral,
    earned_ad_federation, earned_ad_platform, earned_ad_retired, earned_ad_support_played, earned_refusal_slice1,
    earned_refusal_slice2, earned_template_library,
)

LIFECYCLES: List[Dict[str, Any]] = [
    *earned_ad_agents.LIFECYCLES,      # the admin agent tools on the run's own agents
    *earned_ad_developers.LIFECYCLES,  # the admin developer tools, and the flare tools on the run's own agents
    *earned_ad_platform.LIFECYCLES,    # broadcasts, a bundle report, an emission policy, the API tester, a canary
    *earned_ad_federation.LIFECYCLES,  # fixture peers, an invitation and the compliance mode of the run's own
    *earned_ad_devtools.LIFECYCLES,    # CI/CD, organization invitations, a support review and agent tools
    *earned_ad_ephemeral.LIFECYCLES,   # only on a target torn down after its run: a federation licence of the run's own
    *earned_ad_chat_approvals.LIFECYCLES,  # V0650 (l): approvals in an organization room of the run's own (pairs only)
    *earned_ad_chat_tools.LIFECYCLES,  # V0652 (w) (aa) (ac): the ten new chat tools in a room of the run's own (pairs only)
    *earned_ad_support_played.LIFECYCLES,  # V0652 (ai): a support ticket played through, every notice counted (pairs)
    *earned_ad_retired.LIFECYCLES,     # V0651 (p): the retired token bridge's six routes answer 410
    *earned_refusal_slice1.LIFECYCLES,  # V0662 Wave 1 (gwo_fe22d7e8): refusal-only slice 1's success legs
    *earned_template_library.LIFECYCLES,  # V0666 Tests package B (gwo_c8a03e81): the six template tools' success legs (pairs)
    *earned_refusal_slice2.LIFECYCLES,  # V0682 82-SL (gwo_2a34db91): an agent's workflow (pairs) and an order's agreed test
]
