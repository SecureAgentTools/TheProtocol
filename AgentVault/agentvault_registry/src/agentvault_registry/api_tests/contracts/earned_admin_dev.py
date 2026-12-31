"""§MCPTEST30 (V0636): the admin and developer tools that passed on a refusal alone, earning their success path
(agentvault2-aa; sessionlogs2026/BACKLOG_2026-10-19_MCP_REFUSAL_ONLY_PASSES.md, step 2).

Lifecycles only, on the subjects and row helpers of earned_fixtures. mcp_lifecycles.py extends its LIFECYCLES with
this module's at its end; this module never imports mcp_lifecycles at module level (earned_fixtures.lc())."""
from __future__ import annotations

from typing import Any, Dict, List

from agentvault_registry.api_tests.contracts import (
    earned_ad_rooms_audit,
    earned_ad_backlog,
    earned_ad_swarm,
    earned_ad_holds,
    earned_ad_reads,
    earned_ad_reads_net,
    earned_ad_reads_ops,
    earned_ad_work_rounds,
    earned_ad_writes_admin,
    earned_ad_writes_own,
    earned_ad_compared_access,
    earned_ad_compared_acts,
    earned_ad_compared_doors,
    earned_ad_compared_held,
    earned_ad_compared_limits,
    earned_ad_compared_market,
    earned_ad_compared_mine,
    earned_ad_compared_money,
    earned_ad_compared_private,
    earned_ad_compared_reads,
    earned_ad_compared_rights,
    earned_ad_compared_trade,
    earned_ad_v0690_tools,
    earned_ad_v0690_mw,
    earned_ad_ways_91cp,
    earned_ad_open_order,
    earned_ad_agents, earned_ad_chat_approvals, earned_ad_chat_plans, earned_ad_chat_tools, earned_ad_developers, earned_ad_devtools,
    earned_ad_ephemeral,
    earned_ad_federation, earned_ad_permission_who, earned_ad_platform, earned_ad_retired, earned_ad_support_played,
    earned_refusal_slice1,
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
    *earned_ad_chat_plans.LIFECYCLES,  # 91-MT: 91-IN's plan tools and the list of what waits, in a room of the run's own (pairs)
    *earned_ad_chat_tools.LIFECYCLES,  # V0652 (w) (aa) (ac): the ten new chat tools in a room of the run's own (pairs only)
    *earned_ad_support_played.LIFECYCLES,  # V0652 (ai): a support ticket played through, every notice counted (pairs)
    *earned_ad_retired.LIFECYCLES,     # V0651 (p): the retired token bridge's six routes answer 410
    *earned_refusal_slice1.LIFECYCLES,  # V0662 Wave 1 (gwo_fe22d7e8): refusal-only slice 1's success legs
    *earned_template_library.LIFECYCLES,  # V0666 Tests package B (gwo_c8a03e81): the six template tools' success legs (pairs)
    *earned_refusal_slice2.LIFECYCLES,  # V0682 82-SL (gwo_2a34db91): an agent's workflow (pairs) and an order's agreed test
    *earned_ad_rooms_audit.LIFECYCLES,  # chat room roles, an agent's status line and presence, the audit grant reads
    *earned_ad_backlog.LIFECYCLES,  # the backlog's five tools, on a throwaway organization of a sandbox
    *earned_ad_swarm.LIFECYCLES,  # the swarm scanner's exclusions and settings, and a finding's state, on a sandbox
    *earned_ad_holds.LIFECYCLES,  # the four funds-hold tools, only on a target torn down after its run
    *earned_ad_reads.LIFECYCLES,  # 89-MT2: money and account reads, each against a second source
    *earned_ad_reads_net.LIFECYCLES,  # 89-MT2: federation, worker, event and support reads
    *earned_ad_reads_ops.LIFECYCLES,  # 89-MT3: the node's own operation, and answers computed from the call
    *earned_ad_writes_admin.LIFECYCLES,  # 89-MT3: bulk suspend and reinstate, card refresh, quota, read back
    *earned_ad_writes_own.LIFECYCLES,  # 89-MT3: writes of the run's own account and agents, each read back
    *earned_ad_compared_money.LIFECYCLES,  # 89-MT6: moves of units, judged by balances, events and what is held
    *earned_ad_work_rounds.LIFECYCLES,  # 91-WR: a round of changes on an order, an organization's order and a contract's part
    *earned_ad_compared_private.LIFECYCLES,  # 89-MT6: private data, held against the ledger row by row
    *earned_ad_compared_rights.LIFECYCLES,  # 89-MT6: a right used once, taken away, and seen refused
    *earned_ad_compared_trade.LIFECYCLES,  # 89-MT8: payments, orders and the exchange, judged by what moved
    *earned_ad_compared_access.LIFECYCLES,  # 89-MT8: a right changed, and the other answer seen
    *earned_ad_compared_reads.LIFECYCLES,  # 89-MT8: private reads, held against ledger, events and rows
    *earned_ad_compared_market.LIFECYCLES,  # 89-MT9: the exchange's views and a distribution, held against its rows
    *earned_ad_compared_held.LIFECYCLES,  # 89-MT9: units held or asked for, held against the books and the rows
    *earned_ad_compared_doors.LIFECYCLES,  # 89-MT9: what opens or shuts something, refused first, then held against its row
    *earned_ad_compared_mine.LIFECYCLES,  # 89-MT10: every tool named "my", two of the run's own, held against the rows
    *earned_ad_compared_acts.LIFECYCLES,  # 89-MT11: what acts does it once, for the asker, and nowhere else
    *earned_ad_compared_limits.LIFECYCLES,  # 89-MT14: an owner's limits at every door that takes units from an agent
    *earned_ad_v0690_tools.LIFECYCLES,  # 90-MT: the tools and routes V0690 adds or changes, three rows each
    *earned_ad_v0690_mw.LIFECYCLES,  # 90-MW: sign-out everywhere, an offer refused or withdrawn, a milestone rejected
    *earned_ad_ways_91cp.LIFECYCLES,  # 91-CP: the ways out without a ruling and what is collected, each asked by the wrong one first
    *earned_ad_permission_who.LIFECYCLES,  # 91-MT group 5: an agent without the permission, then with it, at eight doors
    *earned_ad_open_order.LIFECYCLES,  # 91-OR: a bid changed or taken back, an order raised or given time, questions, across
]
