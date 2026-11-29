"""The MCP tester's AREA MAP (V0670 70-T4; the tester's half of the maintainer's room seq 6338): which lifecycle belongs to which area of the product, so a
change can be proven by running the areas it touched, as easily as the whole flow, and the rows of a scoped run are the same rows a whole run writes for those areas.

The six areas of V0669 (code changes, tools/list and presets, the Guild, templates and the v1 accept, rooms and chat, organizations) are kept exactly as that
release's scoped run named them, with the V0670 lifecycles that belong to them added; every other lifecycle of the registry is in one more area. A lifecycle no
area names fails tests/test_mcp_lifecycle_areas_v0670.py: a new lifecycle is placed in an area in the commit that adds it (or the build is red).

How a scoped run is made, all of it the flow's own (nothing is re-implemented):
  * MCP_LIFECYCLE_AREAS=5,6 (comma-separated area ids; unset or "all" = every lifecycle, byte-identical to a whole run) narrows the lifecycle phase in
    test_flow_mcp_lifecycle; the flow's setup, its contract sweep and its verdict lines run as they do in a whole run.
  * The lifecycle phase records which lifecycle wrote which row (RecordingOutcomes, a dict that notes the running lifecycle by a context variable: a lifecycle is one
    asyncio task, so the answer holds under the phase's concurrency) and returns it in the flow's values (`lifecycle_row_owners`). The rows of an area are the rows
    its lifecycles wrote: the same rows in a scoped run and in a whole run.
  * `render_report` prints, per area, the rows healthy, failed and not measured, then the flow's own verdict line ("Done. passed=... failed=... ...").
`python -m agentvault_registry.api_tests.run_areas --areas 5,6` runs it inside a registry container (the tester runs inside its target)."""
from __future__ import annotations

import contextlib
import contextvars
import os
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

ENV_NAME = "MCP_LIFECYCLE_AREAS"
OWNERS_KEY = "lifecycle_row_owners"


@dataclass(frozen=True)
class Area:
    id: str
    name: str
    lifecycles: Tuple[str, ...]


def _a(id_: str, name: str, names: str) -> Area:
    return Area(id_, name, tuple(names.split()))


# Areas 1-6: V0669's, in the order its scoped run named them, plus the V0670 lifecycles that belong there.
# Areas 7-13: every other lifecycle of the registry.
AREAS: Tuple[Area, ...] = (
    _a("1", "Code changes", "earned_code_changes earned_code_distributions"),
    _a("2", "tools/list, presets, agent-card reads", "mcp_protocol_conformance agent_card_reads"),
    _a("3", "The Guild", "earned_guild_local earn_guild_order_room dispute_paths earned_disputes"),
    _a("4", "Templates and the v1 contract accept",
       "earn_workflow_templates earned_contracts contract_safe_paths contract_submit_paths earned_contract_template_purchase"),
    _a("5", "Rooms and chat", "chat_requests_blocks_and_leave earn_chat_tools_v0652 earn_chat_approvals"),
    _a("6", "Organizations", "organization_full_crud org_team_full_crud org_assign_unassign org_member_invite earn_org earned_guild_org_door"),
    _a("7", "Money, payments, staking and engagements",
       "a2a_payment a2a_payment_balance a2a_settle_race funding_approve_reject transfer_direct transfer_settlement money_idempotent_replay amount_bounds "
       "overdraft_race teg_direct_paths teg_policy create_teg_policies_batch auto_compound stake_response_shape earned_staking earned_bond "
       "earned_system_transfer earn_bridge_retired treasury_jwks_shape earned_engagement"),
    _a("8", "Agents, identity and flare",
       "agent_clone_export_delete agent_self_delete agent_admin_paths earn_agent_admin earn_dev_agents earn_agent_flag mtls_toggle signing_keys_rotate "
       "revocation self_revocation_safe earn_onboard_agent_name earned_onboard_bundle flare flare_celebration_ack earn_flare achievement_claims achievement_claim"),
    _a("9", "Accounts, teams and support",
       "auth_register_and_logout self_account_on_throwaway earned_auth_chain dev_profile_update dev_location_update notifications_2fa api_key_full_crud "
       "key_scopes team_member_add_remove earn_developer_admin earn_platform_admin support_ticket earn_support_review earn_support_played_v0652"),
    _a("10", "Developer tooling: bundles, pipelines, deployments, webhooks, forge",
       "bundle_full_crud bundle_download_safe pipeline_full_crud deployment_safe_paths earn_cicd earn_downloads_as_served webhook_full_crud earned_forge_eval"),
    _a("11", "Federation, operators and registries",
       "federation_safe_paths earn_federation earn_ephemeral_licences earn_ephemeral_peers earn_ephemeral_value earn_oauth_trust earn_slash_order "
       "earned_guild_cross_registry cross_registry_canary_recipient"),
    _a("12", "Governance, disputes, reputation and attestations",
       "governance_proposal earned_tally commons_season log_enhanced_dispute reputation_eigentrust_setup trust_score_newest_epoch earned_reputation_signals "
       "attestation_schedule attestation_full zk_v2_attestations earned_teg_attestation"),
    _a("13", "Platform reads and the hygiene probes",
       "owner_scoping pagination_partition page_bounds list_detail input_hygiene unique_create_race type_confusion write_hygiene value_range filter_honesty "
       "enum_filter safe_invalid_input_paths circuit_reads misc_safe mcp_audit_log_recent earned_public_reads "
       "earned_by_design earn_quantum_workload"),
)

BY_ID: Dict[str, Area] = {a.id: a for a in AREAS}
ALL_IDS: Tuple[str, ...] = tuple(a.id for a in AREAS)
_AREA_OF: Dict[str, str] = {}
for _area in AREAS:
    for _n in _area.lifecycles:
        _AREA_OF.setdefault(_n, _area.id)


def area_of(lifecycle: str) -> Optional[str]:
    """The id of the area that names `lifecycle`, or None."""
    return _AREA_OF.get(lifecycle)


def duplicated() -> List[str]:
    """Lifecycle names two areas (or one twice) name: a lifecycle is in exactly one area."""
    seen: Dict[str, int] = {}
    for a in AREAS:
        for n in a.lifecycles:
            seen[n] = seen.get(n, 0) + 1
    return sorted(n for n, c in seen.items() if c > 1)


def unnamed(lifecycles: Iterable[Any]) -> List[str]:
    """The names, among `lifecycles` (the registry's entries or plain names), that no area names."""
    names = [lc.get("name") if isinstance(lc, dict) else lc for lc in lifecycles]
    return sorted(str(n) for n in names if n not in _AREA_OF)


def parse_areas(text: Optional[str]) -> List[str]:
    """Area ids from "5,6" / "all" / "" (= every area). Raises ValueError naming an id that is no area: a typo must not run nothing, or everything, quietly."""
    raw = (text or "").replace(" ", "")
    if raw in ("", "all"):
        return list(ALL_IDS)
    ids = [p for p in raw.split(",") if p]
    bad = [p for p in ids if p not in BY_ID]
    if bad:
        raise ValueError(f"no such area: {', '.join(bad)} (the areas are {', '.join(ALL_IDS)})")
    out: List[str] = []
    for p in ids:
        if p not in out:
            out.append(p)
    return out


def lifecycle_names(area_ids: Sequence[str]) -> List[str]:
    return [n for i in area_ids for n in BY_ID[i].lifecycles]


def selected(lifecycles: Sequence[Dict[str, Any]], areas_text: Optional[str] = None) -> List[Dict[str, Any]]:
    """The registry's lifecycles a run performs: all of them (a new list holding the same entries, in order) unless MCP_LIFECYCLE_AREAS (or `areas_text`) names
    areas. A name in the registry that no area names is refused, never silently left out of a scoped run."""
    text = os.environ.get(ENV_NAME) if areas_text is None else areas_text
    ids = parse_areas(text)
    if ids == list(ALL_IDS):
        return list(lifecycles)
    orphans = unnamed(lifecycles)
    if orphans:
        raise ValueError(f"lifecycles that no area names: {', '.join(orphans)} (place them in lifecycle_areas.AREAS)")
    want = set(lifecycle_names(ids))
    return [lc for lc in lifecycles if lc.get("name") in want]


# ── which lifecycle wrote which row ───────────────────────────────────────────────────────────────────────────────────────────────

_CURRENT: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("mcp_lifecycle_running", default=None)


@contextlib.contextmanager
def running(name: Optional[str]) -> Iterator[None]:
    """Marks the code inside as the lifecycle `name` (a context variable: each lifecycle is its own asyncio task, so concurrent lifecycles never mix)."""
    token = _CURRENT.set(name)
    try:
        yield
    finally:
        _CURRENT.reset(token)


class RecordingOutcomes(dict):
    """The lifecycles' shared outcomes dict, noting which lifecycles wrote each key. Everything else about it is a plain dict (the lifecycles read, write,
    pop and test membership as before). A key two lifecycles wrote (two areas can touch one tool) is owned by both: the row is in each of their areas, so a
    scoped run holds every key a whole run holds for its areas (the row's value is the last writer's, as in the flow)."""

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.owners: Dict[str, List[str]] = {}

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, value)
        who = _CURRENT.get()
        if who:
            seen = self.owners.setdefault(str(key), [])
            if who not in seen:
                seen.append(who)

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return self[key]

    def update(self, *a: Any, **kw: Any) -> None:       # type: ignore[override]
        for k, v in dict(*a, **kw).items():
            self[k] = v

    def pop(self, key: Any, *default: Any) -> Any:
        self.owners.pop(str(key), None)
        return super().pop(key, *default)


# ── the rows of an area, and the report ───────────────────────────────────────────────────────────────────────────────────────────

HEALTHY, FAILED, NOT_MEASURED = "healthy", "failed", "not measured"


def row_key(row: Dict[str, Any]) -> str:
    """The outcome key a result row came from (the tool's name, or the lifecycle's own row name)."""
    data = row.get("responseData") or {}
    tool = data.get("tool")
    if tool:
        return str(tool)
    name = str(row.get("name") or "")
    if name.startswith("MCP tool: "):
        name = name[len("MCP tool: "):]
    if name.endswith(")") and " (tier=" in name:
        name = name[:name.rindex(" (tier=")]
    return name


def row_state(row: Dict[str, Any]) -> str:
    data = row.get("responseData") or {}
    skip = str(data.get("skip_reason") or "")
    if row.get("healthy") and not skip:
        return HEALTHY
    if skip:
        return NOT_MEASURED
    return FAILED


def rows_by_area(result: Dict[str, Any], area_ids: Sequence[str]) -> Dict[str, List[Tuple[str, str, str]]]:
    """{area id: [(state, row key, reason)]} for the rows each area's lifecycles wrote, from a flow result ({"results": rows, "flow_values": {...}})."""
    owners: Dict[str, Any] = dict((result.get("flow_values") or {}).get(OWNERS_KEY) or {})
    out: Dict[str, List[Tuple[str, str, str]]] = {i: [] for i in area_ids}
    for row in result.get("results") or []:
        key = row_key(row)
        who = owners.get(key) or []
        lifecycles = [who] if isinstance(who, str) else list(who)
        data = row.get("responseData") or {}
        why = str(row.get("error") or data.get("skip_reason") or "")
        for aid in dict.fromkeys(area_of(lc) for lc in lifecycles):
            if aid in out:
                out[aid].append((row_state(row), key, why))
    return out


def verdict_line(result: Dict[str, Any]) -> str:
    """The flow's own verdict line, as the tester's run log writes it (routers/mcp_tester.py), from the flow's values."""
    fv = result.get("flow_values") or {}
    rows = result.get("results") or []
    bug_finds = sum(1 for r in rows if "BUG-FIND" in str(r.get("error") or ""))
    return (f"Done. passed={fv.get('passed', 0)} skipped={fv.get('skipped', 0)} failed={fv.get('failed', 0)} tier_drift={fv.get('tier_drift', 0)} "
            f"contract_gap={fv.get('contract_gap', 0)} auth_matrix_violations={fv.get('auth_matrix_violations', 0)} "
            f"cross_frame_drift={fv.get('cross_frame_drift', 0)} latency_regressions={fv.get('latency_regressions', 0)} "
            f"wrapper_drift={fv.get('wrapper_drift', 0)} bug_finds={bug_finds} wall={fv.get('wall_s', 0)}s")


def render_report(result: Dict[str, Any], area_ids: Sequence[str], *, target: str = "") -> str:
    """Per area: healthy, failed and not measured, each non-healthy row with its reason; then the flow's verdict line. A scoped run's counts are the run's own
    (the contract sweep after the lifecycles runs as in a whole run); an area whose lifecycles wrote no row says so instead of reading 0 of 0."""
    by_area = rows_by_area(result, area_ids)
    lines: List[str] = []
    if target:
        lines.append(f"== {target} ==")
    for aid in area_ids:
        area = BY_ID[aid]
        rows = by_area[aid]
        n = {s: sum(1 for r in rows if r[0] == s) for s in (HEALTHY, FAILED, NOT_MEASURED)}
        head = f"Area {aid}: {area.name}: {n[HEALTHY]} healthy, {n[FAILED]} failed, {n[NOT_MEASURED]} not measured  (lifecycles {', '.join(area.lifecycles)})"
        lines.append(head if rows else head + "  [NO ROW: its lifecycles wrote none in this run; not a pass]")
        for state, key, why in rows:
            if state != HEALTHY:
                lines.append(f"   {state}: {key} | {why[:160]}")
    lines.append(verdict_line(result))
    return "\n".join(lines)
