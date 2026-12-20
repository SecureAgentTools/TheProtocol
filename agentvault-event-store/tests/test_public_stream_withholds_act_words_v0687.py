"""V0687 87-EV: the store's public stream shows no text that a person typed about an act.

An event of an earlier release can carry a reason or a note an administrator typed about a person, an agent, an application or a
registry. The ledger keeps such an event as it was written, and every console's connection to /ws/events presents no credential.
What these tests pin, through FastAPI on the real /ws/events route (the world of test_ws_public_stream_withholds_personal_ids):
- a public connection gets the event, in its backlog and live, with the text withheld; ids, times and one of the registry's own
  codes stay, and so does a field of the same name in another event;
- a connection that presents this store's key (the registry's reactors) gets it as stored;
- what a caller without an account sent (a frame's invitation, a refused payment message) is shown without the text they typed
  and without the address they called from;
- a long text costs the time of one pass over it;
- a notice to one organization loses its title, one to everyone keeps it; a typed reference stays only when it has an id's shape;
  a signal loses its sender's words;
- the ledger's own event (LedgerBalanceChanged) says what moved the units by one of its codes, whatever was stored;
- the tables and the patterns are the ones the registry withholds by: both tests hold the same number.
Run: python -m pytest tests/test_public_stream_withholds_act_words_v0687.py -q   (needs pytest and httpx)
"""
import datetime
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402
import test_ws_public_stream_withholds_personal_ids as base  # noqa: E402  (its module puts the store on sys.path)
from src import personal_ids as ids  # noqa: E402

app = base.app                     # the route, this store's key, no Redis
TYPED = "two complaints in one week, ask Iris"
AGENT = "did:theprotocol:6f1c2a8e-0b1d-4c3e-9f00-evwords1"


def _event(kind, data, n=1):
    return SimpleNamespace(id=uuid.UUID(int=n), event_type=kind, aggregate_id=AGENT, aggregate_type="Agent", data=data,
                           timestamp=base.T0 + datetime.timedelta(seconds=n), version=1, source_service="registry")


def _live(kind, data):
    return {"type": "event", "event": {"id": "live-1", "event_type": kind, "aggregate_id": AGENT, "data": data,
                                       "timestamp": base.T0.isoformat(), "version": 1}}


def _seen(app, monkeypatch, url, kind, data):
    """The event's data as a connection gets it: from the backlog and live."""
    monkeypatch.setattr(base, "_stored", lambda n: _event(kind, data, n))
    monkeypatch.setattr(base, "_live_message", lambda: _live(kind, data))
    events, _ = base._subscribe_and_collect(app, url)
    assert len(events) == 3, events                      # two from the backlog, one live
    return [e["data"] for e in events]


SAID = {"target_agent_did": AGENT, "reason": TYPED, "bulk": False, "suspended_at": "2026-11-02T08:00:00+00:00"}


def test_a_public_connection_gets_the_act_without_the_text(app, monkeypatch):
    for data in _seen(app, monkeypatch, "/ws/events", "AgentSuspended", SAID):
        assert data == {**SAID, "reason": ids.WORDS_WITHHELD}


def test_a_connection_with_this_stores_key_gets_it_as_stored(app, monkeypatch):
    for data in _seen(app, monkeypatch, f"/ws/events?token={base.KEY}", "AgentSuspended", SAID):
        assert data == SAID


def test_a_code_stays_and_so_does_the_same_field_of_another_event(app, monkeypatch):
    for kind, data in (("PeerRegistryDeactivated", {"peer_id": 4, "reason": "owner_deactivated"}),
                       ("GuildOrderPosted", {"order_id": "gwo_1", "reason": TYPED})):
        assert _seen(app, monkeypatch, "/ws/events", kind, data) == [data] * 3


@pytest.mark.parametrize("kind, data, shown", [
    ("FrameInvitationRequested", {"invitation_id": "i-1", "initiator_name": TYPED, "initiator_ip": "203.0.113.9"},
     {"invitation_id": "i-1", "initiator_name": ids.WORDS_WITHHELD, "initiator_ip": ids.WORDS_WITHHELD}),
    ("FiatProviderSignatureFailed", {"payment_provider": "mollie", "error": f"body={TYPED!r}", "source_ip": "203.0.113.9"},
     {"payment_provider": "mollie", "error": ids.WORDS_WITHHELD, "source_ip": ids.WORDS_WITHHELD})])
def test_a_caller_without_an_account_is_shown_neither_by_their_words_nor_by_their_address(app, monkeypatch, kind, data, shown):
    assert _seen(app, monkeypatch, "/ws/events", kind, data) == [shown] * 3
    assert _seen(app, monkeypatch, f"/ws/events?token={base.KEY}", kind, data) == [data] * 3


LONG = 64_000


@pytest.mark.parametrize("words", ["x" * LONG + " @", "x" * LONG + "@", "a@" + "b" * LONG, "a@b" + ".c" * (LONG // 2) + "!", "." * LONG + "@",
                                   "a@" * (LONG // 2), "x " * (LONG // 2) + "iris@example.org"],
                         ids=["one word", "one word and the sign", "one label", "labels", "dots", "signs", "words and an address"])
def test_a_long_text_takes_the_time_of_one_pass_over_it(words):
    """About 10 ms here. A pattern without limits starts anew at every character: 4 seconds for one of these words."""
    began = time.perf_counter()
    shown = ids.withhold_personal_ids(_live("ContractCreated", {"scope_description": words}))["event"]["data"]["scope_description"]
    took = time.perf_counter() - began
    assert took < 1.0, f"{took:.2f} s"
    assert "iris@" not in shown and (ids.EMAIL_WITHHELD in shown) == ("iris@" in words or ".c.c" in words)


@pytest.mark.parametrize("kind, field", [(k, f) for k, fields in ids.ACT_WORDS.items() for f in fields])
def test_every_listed_field_is_withheld(kind, field):
    shown = ids.withhold_personal_ids(_live(kind, {field: TYPED, "id": 7}))["event"]
    assert shown == {**_live(kind, {field: ids.WORDS_WITHHELD, "id": 7})["event"]}


def test_a_notice_to_one_organization_a_reference_and_a_signal():
    one, all_ = {"title": TYPED, "target_org_id": "o1"}, {"title": TYPED, "target_org_id": None}
    assert ids.without_act_words("AdminBroadcastSent", one) == {**one, "title": ids.WORDS_WITHHELD}
    assert ids.without_act_words("AdminBroadcastSent", all_) == all_
    for value, shown in (("DSP-2026-11.4", "DSP-2026-11.4"), ("see the mail of Tuesday", ids.WORDS_WITHHELD)):
        for kind, (field,) in ids.ACT_IDS.items():
            assert ids.without_act_words(kind, {field: value})[field] == shown
    for value, shown in (("reputation_signal:+1:" + TYPED, f"reputation_signal:+1:{ids.WORDS_WITHHELD}"),
                         ("reputation_signal:-1:tx:0b1d-4c3e", "reputation_signal:-1:tx:0b1d-4c3e"), ("reputation_signal:+1", "reputation_signal:+1")):
        assert ids.withhold_personal_ids(_live("ReputationChanged", {"reason": value}))["event"]["data"]["reason"] == shown


MOVED = {"agent_id": AGENT, "delta_liquid": "5", "kind": f"treasury_rcv_{TYPED}"[:48], "txid": 41}


def test_a_public_connection_gets_the_ledgers_event_with_a_code_for_what_moved_the_units(app, monkeypatch):
    for data in _seen(app, monkeypatch, "/ws/events", "LedgerBalanceChanged", MOVED):
        assert data == {**MOVED, "kind": "treasury_rcv_other"}
    for data in _seen(app, monkeypatch, f"/ws/events?token={base.KEY}", "LedgerBalanceChanged", MOVED):
        assert data == MOVED, "the registry's own readers and the books get it as stored"


@pytest.mark.parametrize("kind, shown", [
    *((k, k) for k in ("mint", "dispute_comp", "slash", "burn", "transfer", "unknown", "reward_claim", "treasury_rcv_manual",
                       "reward_staking_reward", "fee_dist_manual_payout", "exchange_listing_fee")),
    ("treasury_Two words", "treasury_other"), ("reward_Req #12: rent", "reward_other"), ("fee_dist_x", "fee_dist_other"),
    ("reward_allocation:41", "reward_allocation"), ("treasury_rcv_", "treasury_rcv_other"), ("mint ", "other"), (TYPED, "other"), (["mint"], "other")])
def test_the_ledgers_event_says_one_of_its_codes(kind, shown):
    assert ids.without_act_words("LedgerBalanceChanged", {"kind": kind, "id": 7}) == {"kind": shown, "id": 7}
    assert ids.without_act_words("LedgerBalanceChanged", {"id": 7}) == {"id": 7}
    assert ids.without_act_words("AgentFlagged", {"kind": kind}) == {"kind": kind}


def test_the_stored_event_is_never_changed():
    stored = _live("AgentSuspended", dict(SAID))
    ids.withhold_personal_ids(stored)
    assert stored == _live("AgentSuspended", SAID)


def test_the_tables_are_the_ones_the_registry_keeps():
    """The registry's public reads withhold by the same tables and patterns (its identifiers.py), and its own test holds the same
    number (tests/test_event_words_v0687.py). A change on one side changes it: make it on both sides and write the new number on
    both."""
    tables = [{k: list(v) for k, v in ids.ACT_WORDS.items()}, {k: [n, list(v)] for k, (n, v) in ids.ACT_WORDS_TARGETED.items()},
              {k: list(v) for k, v in ids.ACT_IDS.items()}, sorted(ids.ACT_CODES), ids.WORDS_WITHHELD, ids._ID_SHAPE_RE.pattern,
              ids._SIGNAL_WORDS_RE.pattern, sorted(ids.LEDGER_KINDS), list(ids.LEDGER_MOVERS), sorted(ids.LEDGER_REASONS),
              ids._EMAIL_ADDRESS_RE.pattern, ids._EMAIL_DERIVED_DID_RE.pattern]
    assert hashlib.sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()[:16] == "4a29ad57cc1d2cd2"
