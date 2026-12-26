"""V0687 87-PC (Guild gwo_798036515183a4bb994bb990), point 1: a network whose only peer is a treaty partner still reads its partner's card.

`FederationSyncWorker._perform_sync_cycle` ended early in two places ("No active peer registries to sync with", "No license-active
peer registries to sync with"). Its first list leaves out the rows of a partner root on purpose (agent cards are not copied between
separate networks), but the registry card pull, the pass for rows that name the registry itself and the licence cycle stand further
down and run for partners: a network whose only peer is a treaty partner never reached them. Its row stayed PENDING, read
NEVER_SYNCED after 24 hours, and an exchange of units found no verdict about the partner.

The whole cycle runs here against fakes (no database, no network). Pinned:
  - one partner row and nothing else: the registry card pull reads the partner, the pass for own rows and the licence cycle run, no
    agent card is copied, and the figures say neither an error nor a success;
  - one ordinary peer held back by its licence: the same;
  - no peers at all: no error, no request to anybody;
  - ordinary peers: the steps run in the same order, with the same number of requests, and the figures and the success mark are
    written as before (the control: these tests pass on the order's base too).
RED on fd47a08f8790 (the order's base) for the partner-only, the held-back and the no-peers tests and for the figure's own test; the three
control tests with ordinary peers (the steps and their order, the errors, the held-back peer beside an ordinary one) pass there too.
"""
import asyncio
import types

import pytest

from agentvault_registry.background_tasks import federation_sync as fs

pytestmark = pytest.mark.asyncio


class _Db:
    async def commit(self):
        return None


class _Session:
    async def __aenter__(self):
        return _Db()

    async def __aexit__(self, *exc):
        return False


def _peer(name, ptype="direct_peer", licence_active=True):
    return types.SimpleNamespace(name=name, peer_type=ptype, base_url=f"https://{name}.example.net", trust_domain=f"{name}.example.net",
                                 parent_registry_id=None, status="ACTIVE", licence_active=licence_active)


class _Rig:
    """Everything the cycle touches outside itself, as fakes that record what was asked of whom, in order."""

    def __init__(self, monkeypatch, copy_rows, rc_rows, licence_inactive=(), copy_result=True):
        self.calls, self.success_set, self.webhooks, self.errors = [], [], [], []
        self.requests = 0
        calls = self.calls

        monkeypatch.setattr(fs, "AsyncSessionLocal", lambda: _Session())

        async def _noop():
            return None
        monkeypatch.setattr(fs, "_publish_reachability", _noop)
        monkeypatch.setattr(fs, "_publish_card_identity_moves", _noop, raising=False)
        monkeypatch.setattr(fs.svid_client, "get_spiffe_id", lambda: "spiffe://own.example.net/registry/self")

        async def _gauges(db):
            calls.append("gauges")
        monkeypatch.setattr(fs, "_refresh_federation_gauges", _gauges)

        async def _list(db, skip=0, limit=1000, include_partner=False):
            if include_partner:
                calls.append("list(partners)")
                return list(rc_rows)
            calls.append("list")
            return list(copy_rows)
        monkeypatch.setattr(fs.crud_peer_registry, "list_active_peer_registries_all", _list)

        async def _rc_peers(db):
            calls.append("registry card peers")
            return list(rc_rows), [p for p in rc_rows if (p.peer_type or "").lower() != "discovered"]
        monkeypatch.setattr(fs, "registry_card_peers", _rc_peers)

        from agentvault_registry.services import federation_license_gate as gate

        async def _operator(db, peer):
            return f"did:op:{peer.name}"

        async def _active(db, did):
            return did.split(":", 2)[2] not in licence_inactive

        async def _assert(db=None, operator_did=None, context=None):
            raise RuntimeError("held back")
        monkeypatch.setattr(gate, "resolve_peer_operator_did", _operator)
        monkeypatch.setattr(gate, "is_peer_license_active", _active)
        monkeypatch.setattr(gate, "assert_peer_license_active", _assert)

        worker = fs.federation_sync_worker

        async def _copy(peer, spiffe, **kw):
            self.requests += 1
            calls.append(f"copy:{peer.name}")
            await asyncio.sleep(0)
            return copy_result
        monkeypatch.setattr(worker, "_sync_with_peer", _copy)

        async def _card(peer, spiffe):
            self.requests += 1
            calls.append(f"card:{peer.name}")
            return True
        monkeypatch.setattr(worker, "_sync_registry_card_standalone", _card)

        async def _fanout(sources, spiffe):
            calls.append(f"fan-out:{len(sources)}")
            self.requests += len(sources)
        monkeypatch.setattr(worker, "_pull_registry_cards_via_fanout", _fanout)

        async def _trust(db, peers):
            calls.append(f"derived trust:{len(peers)}")
        monkeypatch.setattr(worker, "_refresh_derived_trust", _trust)

        async def _es(db, peers):
            calls.append(f"event store trust:{len(peers)}")
        monkeypatch.setattr(worker, "_sync_trust_to_eventstore", _es)

        from agentvault_registry.services import peer_self_rows

        async def _self_rows(db):
            calls.append("own rows")
        monkeypatch.setattr(peer_self_rows, "deactivate_self_rows", _self_rows)

        async def _licence():
            calls.append("licence cycle")
            return {"skipped": True}
        monkeypatch.setattr(fs, "licence_cycle", _licence)

        from agentvault_registry.background_tasks import reactor_helpers

        def _webhook(name, payload, source_label=None):
            self.webhooks.append((name, payload))

            async def _done():
                return None
            return _done()
        monkeypatch.setattr(reactor_helpers, "dispatch_webhook_event", _webhook)

        class _Mark:
            def labels(_self, **kw):
                return types.SimpleNamespace(set=lambda v: self.success_set.append(v))
        monkeypatch.setattr(fs, "FEDERATION_SYNC_LAST_SUCCESS_TIMESTAMP", _Mark(), raising=False)
        monkeypatch.setattr(fs, "_FED_PROM_AVAILABLE", True)

        class _Err:
            def labels(_self, **kw):
                return types.SimpleNamespace(inc=lambda *a: self.errors.append(kw))
        monkeypatch.setattr(fs, "FEDERATION_SYNC_ERRORS_TOTAL", _Err())

        def _no_client(*a, **k):
            raise AssertionError("a request was made to somebody")
        monkeypatch.setattr(fs.httpx, "AsyncClient", _no_client)
        monkeypatch.setattr(fs.peer_reader, "client", _no_client)

    async def cycle(self):
        await fs.federation_sync_worker._perform_sync_cycle()
        await asyncio.sleep(0)
        return fs._LAST_CYCLE_STATS


def _honest(stats, rig):
    assert stats["error_count"] == 0 and stats["success_count"] == 0 and stats["cycle_error"] is None
    assert rig.errors == [], "no peers to copy from is not an error"
    assert rig.success_set == [], "and not a success: the last-success mark is not set"
    assert rig.webhooks == [], "and not a completed sweep: no federation.sync_completed event"
    assert not [c for c in rig.calls if c.startswith("copy:")], "no agent card is copied"


# ── point 1: the cycle goes on ─────────────────────────────────────────────────────────────────────────────
async def test_a_network_whose_only_peer_is_a_partner_reads_the_partners_card_and_runs_the_licence_cycle(monkeypatch):
    partner = _peer("partner-a", ptype="partner")
    rig = _Rig(monkeypatch, copy_rows=[], rc_rows=[partner])
    stats = await rig.cycle()
    assert "card:partner-a" in rig.calls, "the registry card pull read the partner"
    assert "own rows" in rig.calls and "licence cycle" in rig.calls
    assert stats["agent_card_copy"] == "no_peers" and stats["active_peers"] == 0
    _honest(stats, rig)
    assert "derived trust:0" not in rig.calls and not [c for c in rig.calls if c.startswith("event store trust")], "nothing is derived from peers that were not copied"


async def test_one_ordinary_peer_held_back_by_its_licence_still_gets_its_card_pulled_and_the_licence_cycle_run(monkeypatch):
    held = _peer("held-op", ptype="cloud_operator")
    rig = _Rig(monkeypatch, copy_rows=[held], rc_rows=[held], licence_inactive=("held-op",))
    stats = await rig.cycle()
    assert "card:held-op" in rig.calls and "own rows" in rig.calls and "licence cycle" in rig.calls
    assert stats["agent_card_copy"] == "all_held_back" and stats["active_peers"] == 0
    _honest(stats, rig)


async def test_no_peers_at_all_is_no_error_and_no_request_to_anybody(monkeypatch):
    rig = _Rig(monkeypatch, copy_rows=[], rc_rows=[])
    stats = await rig.cycle()
    _honest(stats, rig)
    assert rig.requests == 0
    assert not [c for c in rig.calls if c.startswith(("card:", "copy:"))] and "fan-out:0" in rig.calls
    assert "own rows" in rig.calls and "licence cycle" in rig.calls, "the passes that read no peer still run"
    assert stats["agent_card_copy"] == "no_peers"


async def test_a_partner_beside_a_held_back_ordinary_peer_is_read_too(monkeypatch):
    held, partner = _peer("held-op", ptype="cloud_operator"), _peer("partner-a", ptype="partner")
    rig = _Rig(monkeypatch, copy_rows=[held], rc_rows=[held, partner], licence_inactive=("held-op",))
    stats = await rig.cycle()
    assert "card:held-op" in rig.calls and "card:partner-a" in rig.calls and "licence cycle" in rig.calls
    _honest(stats, rig)


# ── the control: ordinary peers, as before ─────────────────────────────────────────────────────────────────
ORDINARY_ORDER = ["gauges", "list", "copy:a", "copy:b", "derived trust:2", "event store trust:2", "registry card peers", "card:a", "card:b",
                  "list", "fan-out:2", "own rows", "licence cycle"]


async def test_ordinary_peers_run_the_same_steps_in_the_same_order_with_the_same_requests(monkeypatch):
    a, b = _peer("a", ptype="frame"), _peer("b", ptype="direct_peer")
    rig = _Rig(monkeypatch, copy_rows=[a, b], rc_rows=[a, b])
    stats = await rig.cycle()
    assert rig.calls == ORDINARY_ORDER, rig.calls
    assert rig.requests == 6                                  # two copies, two card pulls, two fan-out sources
    assert stats["active_peers"] == 2 and stats["success_count"] == 2 and stats["error_count"] == 0
    assert len(rig.success_set) == 1, "the last-success mark is set once"
    assert len(rig.webhooks) == 1 and rig.webhooks[0][0] == "federation.sync_completed" and rig.webhooks[0][1]["active_peers"] == 2
    assert rig.errors == []


async def test_ordinary_peers_that_fail_are_still_counted_as_errors(monkeypatch):
    a = _peer("a", ptype="frame")
    rig = _Rig(monkeypatch, copy_rows=[a], rc_rows=[a], copy_result=False)
    stats = await rig.cycle()
    assert stats["error_count"] == 1 and stats["success_count"] == 0 and stats["active_peers"] == 1
    assert len(rig.success_set) == 1, "the mark is set after a cycle that asked, as before"


async def test_a_peer_held_back_beside_an_ordinary_one_counts_as_skipped_as_before(monkeypatch):
    a, held = _peer("a", ptype="frame"), _peer("held-op", ptype="cloud_operator")
    rig = _Rig(monkeypatch, copy_rows=[a, held], rc_rows=[a, held], licence_inactive=("held-op",))
    stats = await rig.cycle()
    assert stats["license_gated_skipped"] == 1 and stats["active_peers"] == 1
    assert "copy:a" in rig.calls and "copy:held-op" not in rig.calls


async def test_the_figure_says_whether_the_copy_ran_and_is_reset_each_cycle(monkeypatch):
    a = _peer("a", ptype="frame")
    rig = _Rig(monkeypatch, copy_rows=[a], rc_rows=[a])
    await rig.cycle()
    assert fs._LAST_CYCLE_STATS["agent_card_copy"] == "ran"
    rig2 = _Rig(monkeypatch, copy_rows=[], rc_rows=[])
    stats = await rig2.cycle()
    assert stats["agent_card_copy"] == "no_peers" and stats["success_count"] == 0 and stats["active_peers"] == 0
