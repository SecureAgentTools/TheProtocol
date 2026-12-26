"""V0688 87-FU point 25: the federation suite's `observed_event_types_have_an_emit_site` can find a real orphan again.

The row was red every night: 22 types in the ledger (sbx-alpha, 2026-12-23) "with no emit site" against a ceiling of 12. Not one of them was an orphan. The census
reads `event_type=` keywords and the first argument of an emit call; it cannot see a type named in a decorator argument (`@audited("OrganizationUpdated")`,
17 Organization types), a type assigned to a local name one step before the emit (`PeerRegistryReactivated`) or a type the TEG writes
(`LedgerBalanceChanged`, `ExchangeOrphanExrefLegSwept`). The check now counts the census AND `core.event_catalog.ALL_EMITTED` (pinned to the source both ways
by test_emission_policy_catalog.py), names the two types nothing emits with a reason each, and has a ceiling of 0.

    python3 -m pytest agentvault_registry/tests/test_orphan_census_v0688_fu.py -q

The 22 below are the types the existing census left over on sbx-alpha's ledger, read from its event store on 2026-12-23 (220 types with rows).
"""
import asyncio

import pytest

from agentvault_registry.api_tests.federation_suite.rig import FederationTestRig, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_event_emission_uncovered as u

# the census's leftovers on sbx-alpha, 2026-12-23
LEFT_OVER = [
    "AgentHeartbeat", "BalanceCorrected", "ExchangeOrphanExrefLegSwept", "LedgerBalanceChanged",
    "OrganizationAgentAssigned", "OrganizationAgentUnassigned", "OrganizationApproverChanged", "OrganizationInvitationRevoked",
    "OrganizationSettingsChanged", "OrganizationTeamCreated", "OrganizationTeamDeleted", "OrganizationTeamMemberAdded",
    "OrganizationTeamMemberRemoved", "OrganizationTeamUpdated", "OrganizationTreasuryCreated", "OrganizationUpdated",
    "OrganizationWorkOrderAwarded", "OrganizationWorkOrderCancelled", "OrganizationWorkOrderPosted", "OrganizationWorkOrderRoomNamed",
    "OrganizationWorkOrderVerified", "PeerRegistryReactivated",
]
SEEN_AND_EMITTED = {"A2APaymentSettled", "GuildBidPlaced"}      # types a census finds: in the ledger, with an emit site


def split(observed, census=frozenset(), catalog=None, retired=None):
    return u._split_orphans(set(observed), set(census), u._catalog_emits() if catalog is None else set(catalog),
                            u._RETIRED_IN_HISTORY if retired is None else retired)


def test_the_old_rule_left_22_and_the_new_one_leaves_none():
    # the old rule: the census alone (here it saw none of the 22), no catalog, nothing named
    old = split(LEFT_OVER, catalog={"X"}, retired={})
    assert len(old["unexplained"]) == 22 and old["unexplained"] == sorted(LEFT_OVER)
    # the new rule on the same ledger, with the census seeing NOTHING: the catalog and the two named types explain every one
    new = split(LEFT_OVER)
    assert new["unexplained"] == [] and new["stale"] == []
    assert sorted(new["named"]) == ["AgentHeartbeat", "BalanceCorrected"]
    assert u._orphans_ok(new) is True


def test_the_catalog_alone_covers_the_audited_assigned_and_teg_types():
    cat = u._catalog_emits()
    covered = [t for t in LEFT_OVER if t not in u._RETIRED_IN_HISTORY]
    assert len(covered) == 20 and all(t in cat for t in covered), sorted(t for t in covered if t not in cat)


def test_a_type_nothing_emits_and_nobody_named_is_red():
    got = split(LEFT_OVER + ["SomethingNobodyEmits"], census=SEEN_AND_EMITTED)
    assert got["unexplained"] == ["SomethingNobodyEmits"]
    assert u._orphans_ok(got) is False
    # and so is a renamed emitter: the old name stays in the ledger, the new one is emitted
    renamed = split(["OrganizationUpdatedOld"], census={"OrganizationUpdatedNew"})
    assert renamed["unexplained"] == ["OrganizationUpdatedOld"] and not u._orphans_ok(renamed)


def test_a_retired_name_the_code_emits_again_is_red():
    got = split(["AgentHeartbeat"], census={"AgentHeartbeat"})
    assert got["stale"] == ["AgentHeartbeat"] and got["orphans"] == [] and u._orphans_ok(got) is False
    # also through the catalog: naming a type the catalog lists as retired is the list lying
    lying = split(["OrganizationUpdated"], retired={"OrganizationUpdated": "claimed gone"})
    assert lying["stale"] == ["OrganizationUpdated"] and u._orphans_ok(lying) is False


def test_the_retired_list_names_a_reason_and_names_nothing_the_code_emits():
    assert set(u._RETIRED_IN_HISTORY) == {"AgentHeartbeat", "BalanceCorrected"}
    assert all(isinstance(r, str) and len(r) > 40 for r in u._RETIRED_IN_HISTORY.values())
    assert not (set(u._RETIRED_IN_HISTORY) & u._catalog_emits())
    assert u._ORPHAN_CEILING == 0


def test_an_unreadable_catalog_is_not_none(monkeypatch):
    import agentvault_registry.core.event_catalog as cat
    monkeypatch.setattr(cat, "ALL_EMITTED", frozenset())
    with pytest.raises(PreconditionUnmet):
        u._catalog_emits()


class _Rig:   # the check reads the ledger through two module functions; the rig itself is never touched
    pass


def _run(monkeypatch, counts, census):
    async def stats(_rig):
        return counts

    async def emitted():
        return set(census)
    monkeypatch.setattr(u, "_stats_counts", stats)
    monkeypatch.setattr(u, "_emitted_types", emitted)
    return asyncio.run(u._orphan_check(_Rig()))


def test_the_check_end_to_end_on_a_ledger_like_the_sandbox(monkeypatch):
    counts = {t: 5 for t in LEFT_OVER + sorted(SEEN_AND_EMITTED)}
    counts["NeverWritten"] = 0                    # a type with 0 rows is not in the ledger
    ok = _run(monkeypatch, counts, SEEN_AND_EMITTED)
    assert ok.passed, ok.failure_detail
    assert ok.last_state["in_ledger_with_no_emit_site"] == 0 and sorted(ok.last_state["named_as_retired_in_the_ledger"]) == ["AgentHeartbeat", "BalanceCorrected"]
    bad = _run(monkeypatch, {**counts, "SomethingNobodyEmits": 1}, SEEN_AND_EMITTED)
    assert not bad.passed and bad.last_state["examples"] == ["SomethingNobodyEmits"]


def test_an_unreadable_ledger_and_an_empty_one_stay_different(monkeypatch):
    with pytest.raises(PreconditionUnmet):
        _run(monkeypatch, None, set())
    assert _run(monkeypatch, {}, set()).passed
