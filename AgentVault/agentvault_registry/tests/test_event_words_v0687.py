"""V0687 87-EV: an event about an act on a person, an agent, an application or a registry carries no text that somebody typed,
and no event the address a caller came from (87-EV2).

Four parts, none needs a database (tests/test_act_words_v0687_db.py goes through every door on a real one):

  1. A PUBLIC answer withholds such a text in an event that was stored before V0687 (identifiers.ACT_WORDS): the feed's read,
     the live socket and the assistant tool that asks the feed, all through `withhold_personal_ids`.
  2. services/act_words: what is written, what a page and a reactor are given back, and what they get when the log is away.
  3. THE RULE, read from the source: every place where a text can get into an event is in MEANT below, with its reason.
  4. The ledger's own event names what moved the units by a code: the registry's list is the ledger's, and every reason this
     registry's code gives a move is in it.

Is your new event in a message of part 3? Then one of two things is right. A text about a person, an agent, an application or a
registry: keep it with `services/act_words.keep` and send the event with `audit_id`. Anything else that belongs in the event:
name the place in MEANT, under the reason that fits.
"""
from __future__ import annotations

import ast
import hashlib
import json
import pathlib
import runpy
from types import SimpleNamespace

import pytest

from agentvault_registry import identifiers as ids
from agentvault_registry.services import act_words
from tests import _event_texts
from tests._doubles import Keeping

TYPED = "left on a bad note, ask iris@example.org"
AGENT = "did:theprotocol:here.example:6f1c2e9a-1b2c-4d5e-8f90-123456789abc"
FIELDS = [(kind, name) for kind, names in sorted(ids.ACT_WORDS.items()) for name in names]


# ================================================================================================ 1. what the public is shown
def _shown(kind, data):
    """One event in each form a public answer has: the feed's row, the socket's message, a list inside an answer."""
    event = {"id": 7, "event_type": kind, "aggregate_id": AGENT, "data": data}
    out = [ids.withhold_personal_ids(event), ids.withhold_personal_ids({"type": "event", "event": event})["event"],
           ids.withhold_personal_ids({"events": [event], "count": 1})["events"][0]]
    assert out[0] == out[1] == out[2]
    assert event["data"] is data, "the stored event is never changed"
    return out[0]


@pytest.mark.parametrize("kind, name", FIELDS, ids=[f"{k}.{n}" for k, n in FIELDS])
def test_a_text_of_before_v0687_is_withheld_and_a_code_is_shown(kind, name):
    data = {name: TYPED, "agent_did": AGENT, "amount": "5", "bulk": True, "actor_developer_id": 4, "audit_id": "a-1"}
    shown = _shown(kind, data)
    assert shown["data"] == {**data, name: ids.WORDS_WITHHELD}, "only the text goes, the ids and the numbers stay"
    assert data[name] == TYPED
    for said in (*sorted(ids.ACT_CODES), None, ""):
        assert _shown(kind, {name: said})["data"] == {name: said}
    assert _shown(kind, {name: {"typed": [TYPED]}})["data"] == {name: ids.WORDS_WITHHELD}, "whatever its shape"


def test_a_field_of_the_same_name_in_another_event_is_left_alone():
    assert _shown("TokensTransferred", {"memo": "for the lamp", "reason": "a gift"})["data"] == {"memo": "for the lamp", "reason": "a gift"}
    assert _shown("DisputeFiled", {"reason": TYPED, "dispute_id": 3})["data"] == {"reason": ids.WORDS_WITHHELD, "dispute_id": 3}
    for odd in (None, "a word", ["a list"], 4):
        assert _shown("AgentSuspended", odd)["data"] == odd


def test_a_notice_to_one_organization_is_withheld_and_one_to_everyone_is_public():
    assert _shown("AdminBroadcastSent", {"title": "The office is closed", "target_org_id": None})["data"]["title"] == "The office is closed"
    assert _shown("AdminBroadcastSent", {"title": "Your invoice", "target_org_id": "org-1"})["data"]["title"] == ids.WORDS_WITHHELD
    assert _shown("AdminDirectNoticeSent", {"title": "Your invoice"})["data"]["title"] == ids.WORDS_WITHHELD


@pytest.mark.parametrize("value, shown", [("tx-1:a.b_c", "tx-1:a.b_c"), (None, None), (TYPED, ids.WORDS_WITHHELD), ("x" * 129, ids.WORDS_WITHHELD),
                                          (["tx-1"], ids.WORDS_WITHHELD), ("tx-1\n", ids.WORDS_WITHHELD)])
def test_a_reference_stays_when_it_has_an_ids_shape(value, shown):
    for kind, names in ids.ACT_IDS.items():
        for name in names:
            assert _shown(kind, {name: value})["data"][name] == shown
    assert ids.act_id(value) == (value if shown == value else None)


@pytest.mark.parametrize("value, shown", [
    ("reputation_signal:+1:rude to me\nand late", "reputation_signal:+1:[text withheld]"),
    ("reputation_signal:-1:tx:not an id", "reputation_signal:-1:[text withheld]"),
    ("reputation_signal:1:tx:6f1c2e9a-1b2c", "reputation_signal:1:tx:6f1c2e9a-1b2c"),
    ("reputation_signal:1", "reputation_signal:1"), ("EigenTrust++ epoch 4", "EigenTrust++ epoch 4")])
def test_a_signal_loses_its_senders_words_and_keeps_its_value(value, shown):
    assert _shown("ReputationChanged", {"reason": value})["data"]["reason"] == shown


@pytest.mark.parametrize("kind, shown", [
    *((k, k) for k in ("mint", "dispute_comp", "slash", "burn", "transfer", "mixed", "unknown", "reward_claim", "treasury_rcv_manual",
                       "treasury_guild_escrow", "reward_staking_reward", "fee_dist_manual_payout", "exchange_listing_fee")),
    (f"treasury_rcv_{TYPED}"[:48], "treasury_rcv_other"), (f"treasury_{TYPED}"[:48], "treasury_other"), ("reward_Req #12: rent", "reward_other"),
    (f"fee_dist_{TYPED}"[:48], "fee_dist_other"), (f"exchange_{TYPED}"[:48], "exchange_other"), ("reward_allocation:41", "reward_allocation"),
    ("reward_manual: " + TYPED, "reward_manual"), ("treasury_rcv_", "treasury_rcv_other"), ("mint ", "other"), (TYPED, "other"), ([TYPED], "other")])
def test_the_ledgers_own_event_is_shown_with_a_code_for_what_moved_the_units(kind, shown):
    data = {"agent_id": AGENT, "delta_liquid": "5", "kind": kind, "txid": 41}
    assert _shown("LedgerBalanceChanged", data)["data"] == {**data, "kind": shown}
    assert _shown("LedgerBalanceChanged", {"delta_liquid": "5"})["data"] == {"delta_liquid": "5"}
    assert _shown("AgentFlagged", {"kind": "two words"})["data"] == {"kind": "two words"}, "another event's field of that name is its own"


SHOWN = ids.WORDS_WITHHELD


@pytest.mark.parametrize("kind, data, shown", [
    ("AgentSuspended", {"reason": TYPED, "bulk": True}, {"reason": SHOWN, "bulk": True}),
    ("FrameInvitationRequested", {"invitation_id": "i-1", "initiator_name": TYPED, "initiator_ip": "203.0.113.9"},
     {"invitation_id": "i-1", "initiator_name": SHOWN, "initiator_ip": SHOWN}),
    ("FiatProviderSignatureFailed", {"payment_provider": "mollie", "error": f"body={TYPED!r}", "source_ip": "203.0.113.9"},
     {"payment_provider": "mollie", "error": SHOWN, "source_ip": SHOWN})])
async def test_the_public_feed_and_the_live_socket_withhold_it(monkeypatch, kind, data, shown):
    """The route anyone can ask (the assistant tool asks the same one), and the message the registry itself broadcasts."""
    import httpx

    from agentvault_registry import main
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.event_emitter import EventEmitter
    from agentvault_registry.routers import websocket
    event = {"id": "e1", "event_type": kind, "aggregate_id": AGENT, "data": data}

    class Ring:
        async def lrange(self, _key, start, end):
            return [json.dumps({"event": event})]

    async def redis():
        return Ring()
    monkeypatch.setattr(leader, "get_redis", redis)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.create_app()), base_url="http://t") as c:
        r = await c.get("/api/v1/public/eventstore-recent?limit=10")
    assert r.status_code == 200 and r.json()["events"][0]["event"]["data"] == shown

    sent = []

    async def broadcast(_topic, message):
        sent.append(message)
    monkeypatch.setattr(websocket.manager, "broadcast_to_subscribers", broadcast)
    await EventEmitter()._broadcast_to_ws({**event, "aggregate_type": "Agent", "metadata": {}}, {"event_id": "e1"})
    said = json.dumps(sent)
    assert len(sent) == 1 and TYPED not in said and "203.0.113.9" not in said and said.count(SHOWN) == list(shown.values()).count(SHOWN)


@pytest.mark.parametrize("status, named", [("pending", False), ("rejected", False), ("revoked", False), ("approved", True),
                                           ("completed", True)])
async def test_an_event_names_a_frame_by_the_name_it_gave_only_once_it_is_accepted(monkeypatch, status, named):
    from agentvault_registry import models
    from agentvault_registry.routers import frame_invitations
    from tests._doubles import StrictEmitter
    emitter = StrictEmitter()
    monkeypatch.setattr(frame_invitations, "get_event_emitter", lambda: emitter)
    await frame_invitations._emit_event("Act", models.FrameInvitation(
        id="i-1", status=status, initiator_name=TYPED, initiator_trust_domain="there.example", initiator_ip="203.0.113.9",
        peer_registry_id=4), side="approver")
    event = emitter.assert_received("Act")
    assert len(emitter.received) == 1
    data = {k: v for k, v in event["data"].items() if k != "timestamp"}
    assert data == {"invitation_id": "i-1", "initiator_trust_domain": "there.example", "status": status, "peer_registry_id": 4,
                    "side": "approver", **({"initiator_name": TYPED} if named else {})}


@pytest.mark.parametrize("error, failed", [
    ("Mollie signature mismatch", "signature"), ("missing Stripe-Signature header", "signature"),
    ("malformed X-Mollie-Signature header", "signature"), (f"the body has no id; body={TYPED!r}", "body")])
async def test_a_payment_message_that_is_refused_is_counted_and_its_event_says_which_check_failed(monkeypatch, error, failed):
    import httpx
    from fastapi import FastAPI

    from agentvault_registry.routers import fiat_onramp
    sent, counted, logged = [], [], []

    class Refuses:
        async def verify_webhook(self, body, headers):
            raise ValueError(error)

    async def log(**row):
        logged.append(row)

    async def emit(**event):
        sent.append(event)
    for name in ("FIAT_GENESIS_REGISTRY", "FIAT_ONRAMP_ENABLED"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setattr(fiat_onramp, "get_provider", lambda name: Refuses())
    monkeypatch.setattr(fiat_onramp, "_log_inbound_webhook", log)
    monkeypatch.setattr(fiat_onramp, "_emit", emit)
    monkeypatch.setattr(fiat_onramp, "_inc_signature_failed", lambda name: counted.append(("signature", name)))
    monkeypatch.setattr(fiat_onramp, "_inc_parse_failed", lambda name: counted.append(("body", name)))
    app = FastAPI()
    app.include_router(fiat_onramp.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 1)), base_url="http://t") as c:
        r = await c.post("/api/v1/fiat/webhook/mollie", content="x")
    assert r.status_code == 401 and counted == [(failed, "mollie")]
    assert [e["data"] for e in sent] == [{"payment_provider": "mollie", "failed": failed}]
    assert [(row["error_detail"], row["source_ip"]) for row in logged] == [(error, "203.0.113.9")], "the record keeps both"


def test_the_tables_are_the_ones_the_event_store_keeps():
    """The store's public stream withholds by the same tables and patterns (agentvault-event-store/src/personal_ids.py), and its
    own test holds the same number. A change on one side changes it: make it on both sides and write the new number on both."""
    tables = [{k: list(v) for k, v in ids.ACT_WORDS.items()}, {k: [n, list(v)] for k, (n, v) in ids.ACT_WORDS_TARGETED.items()},
              {k: list(v) for k, v in ids.ACT_IDS.items()}, sorted(ids.ACT_CODES), ids.WORDS_WITHHELD, ids._ID_SHAPE_RE.pattern,
              ids._SIGNAL_WORDS_RE.pattern, sorted(ids.LEDGER_KINDS), list(ids.LEDGER_MOVERS), sorted(ids.LEDGER_REASONS),
              ids._EMAIL_ADDRESS_RE.pattern, ids._EMAIL_DERIVED_DID_RE.pattern]
    assert hashlib.sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()[:16] == "4a29ad57cc1d2cd2"


# ============================================================================================== 2. the words and who reads them
ADMIN = SimpleNamespace(id=4, email="admin@example.org")


class Log:
    """A session double: the audit log's rows and the accounts' addresses, as `rows` and `_addresses` ask for them."""

    def __init__(self, *rows, people=()):
        self.kept, self.people, self.asked = rows, people, 0

    async def execute(self, query):
        self.asked += 1
        text = str(query)
        return SimpleNamespace(all=lambda: list(self.people if "developers" in text else self.kept))


def _row(**cols):
    return SimpleNamespace(**{"id": "a-1", "details": json.dumps({"words": {"reason": TYPED}}), "action": "admin.agent.suspended",
                              "actor_type": "admin", "actor_id": "4", "target_type": "agent", "target_id": AGENT, **cols})


EVENT = {"event_type": "AgentSuspended", "data": {"audit_id": "a-1", "target_agent_did": AGENT}}


def test_a_row_is_added_to_the_acts_own_transaction_and_to_nothing_else():
    db = Keeping()
    row_id = act_words.keep(db, action="agent.suspended", actor=act_words.administrator(ADMIN), target_type="agent", target_id=AGENT,
                            words={"reason": TYPED, "note": "", "empty": None}, soft_suspend=True)
    (row,) = db.kept
    assert (row["id"], row["action"], row["actor"], row["target"]) == (row_id, "admin.agent.suspended", ("admin", "4"), ("agent", AGENT))
    assert row["words"] == {"reason": TYPED}, "what was left empty is no text"
    assert row["facts"] == {"soft_suspend": True} and not hasattr(db, "commit"), "the caller commits the act and its words together"


def test_a_row_that_cannot_be_written_stops_the_act():
    class Refuses:
        def add(self, row):
            raise RuntimeError("no")
    with pytest.raises(RuntimeError):
        act_words.keep(Refuses(), action="x", actor=("system", "here"), target_type="agent", target_id=1, words={})


def test_a_value_longer_than_its_column_is_cut_and_the_row_says_so():
    db = Keeping()
    act_words.keep(db, action="cli.reported", actor=("operator", "did:" + "o" * 900), target_type="x", target_id="y", words={"a": "b"})
    (row,) = db.kept
    assert len(row["actor"][1]) < 900 and row["facts"]["clipped"], "a long id never costs the act its row"


def test_what_an_event_may_say_where_a_reason_can_be_typed():
    assert act_words.code("policy_drift") == "policy_drift" and act_words.code("policy_drift", "manual") == "policy_drift"
    assert act_words.code(TYPED) is None and act_words.code(TYPED, "manual") == "manual" and act_words.code(["penalty"], "manual") == "manual"
    assert act_words.administrator(ADMIN) == ("admin", "4") and act_words.administrator(None) == ("admin", "")


def test_a_reader_is_told_the_kept_words_else_the_older_events_else_the_code():
    assert act_words.said({"words": {"reason": TYPED}, "data": {"reason": "manual"}}, "reason") == TYPED
    assert act_words.said({"data": {"reason": "an older text"}}, "reason") == "an older text"
    assert act_words.said({"data": None}, "reason") is None and act_words.said(None, "reason") is None


async def test_a_page_finds_the_words_and_the_actor_beside_the_stored_event():
    older = {"event_type": "AgentSuspended", "data": {"reason": "an older text"}}
    elsewhere = {"event_type": "AgentSuspended", "data": {"audit_id": "a-of-another-registry"}}
    db = Log(_row(), people=[(4, ADMIN.email)])
    shown = await act_words.beside([EVENT, older, elsewhere], db=db)
    assert shown == [{**EVENT, "words": {"reason": TYPED}, "by": ADMIN.email}, older, elsewhere]
    assert "words" not in EVENT, "the event that was handed in is not changed"
    gone = await act_words.beside([EVENT], db=Log(_row(), people=[]))
    assert gone[0]["by"] == "developer 4", "an account that is gone is still named by its number"
    agent = await act_words.beside([EVENT], db=Log(_row(actor_type="agent", actor_id=AGENT)))
    assert agent[0]["by"] == AGENT


async def test_events_that_name_no_row_ask_the_log_nothing():
    db = Log()
    events = [{"event_type": "TokensTransferred", "data": {"memo": "x"}}, {"event_type": "X", "data": None}, {}]
    assert await act_words.beside(events, db=db) == events and await act_words.beside(None) == [] and db.asked == 0


@pytest.mark.parametrize("row, mine", [
    (_row(), True), (_row(target_id="did:theprotocol:another"), False), (_row(target_type="developer", target_id=AGENT), False),
    (_row(target_type="developer", target_id="9"), True), (_row(target_type="developer", target_id="99"), False),
    (_row(target_type="funding_request", target_id="9"), False), (_row(target_type="developer", target_id=None), False),
    (_row(target_type="x", target_id="1", actor_type="agent", actor_id=AGENT), True),
    (_row(target_type="agents", target_id="2", details=json.dumps({"words": {"reason": TYPED}, "agent_dids": ["b", AGENT]})), True)])
async def test_a_person_reads_the_words_of_acts_on_themselves_and_on_their_own_agents(row, mine):
    (shown,) = await act_words.beside([EVENT], own=[AGENT], person=9, db=Log(row, people=[(4, ADMIN.email)]))
    assert shown == ({**EVENT, "words": {"reason": TYPED}} if mine else EVENT), "and never who typed them"


async def test_a_page_that_names_no_account_shows_no_act_on_one():
    for target in ("9", None, "None"):
        event = [EVENT]
        assert await act_words.beside(event, own=[AGENT], db=Log(_row(target_type="developer", target_id=target))) == event


class Away:
    async def execute(self, _query):
        raise RuntimeError("the log is away")


async def test_a_log_that_cannot_be_read_costs_a_page_only_the_words():
    assert await act_words.beside([EVENT], db=Away()) == [EVENT] and await act_words.beside([EVENT], own=[AGENT], db=Away()) == [EVENT]


async def test_a_row_that_holds_no_words_says_none():
    for details in ("", "not json", "[]", json.dumps({"words": "x"}), None):
        (shown,) = await act_words.beside([EVENT], db=Log(_row(details=details)))
        assert shown["words"] == {}


async def test_a_reactor_gets_the_words_and_the_addresses_back():
    data = {"audit_id": "a-1", "target_developer_id": 9, "bulk": True, "reason": "administrator"}
    db = Log(_row(action="admin.developer.suspended", target_type="developer", target_id="9"),
             people=[(4, ADMIN.email), (9, "iris@example.org")])
    act = {"act": "developer.suspended", "about": 9, "db": db}
    told, own = await act_words.told(data, **act, actor_as="actor_email", target_as="target_email")
    assert own and told == {**data, "reason": TYPED, "actor_email": ADMIN.email, "target_email": "iris@example.org"}
    assert data == {"audit_id": "a-1", "target_developer_id": 9, "bulk": True, "reason": "administrator"}, "what was handed in stays"
    plain, _own = await act_words.told(data, **act)
    assert "@" not in json.dumps({k: v for k, v in plain.items() if k != "reason"}), "an address only under a name that was asked for"


SUSPENDED = {"act": "agent.suspended", "about": AGENT}


async def test_an_event_of_before_v0687_is_told_as_it_is_and_one_of_another_registry_without_words():
    older = {"reason": "an older text", "actor_email": ADMIN.email}
    assert await act_words.told(older, **SUSPENDED, actor_as="actor_email", db=Away()) == (older, True)
    assert await act_words.told({"audit_id": "a-2"}, **SUSPENDED, db=Log()) == ({"audit_id": "a-2"}, False)
    assert await act_words.told({"audit_id": "a-1"}, **SUSPENDED, db=Away()) == ({"audit_id": "a-1"}, False), "never raises, and tells nobody"


@pytest.mark.parametrize("row, data", [
    (_row(target_id="did:theprotocol:here.example:another"), {}), (_row(action="admin.agent.reinstated"), {}),
    (_row(action="agent.suspended"), {}), (_row(action="admin.agent.suspended.x"), {}), (_row(target_id=None), {}),
    (_row(), {"_foreign_frame_id": "there.example"})])
async def test_a_row_of_another_act_or_of_another_subject_gives_a_reactor_nothing(row, data):
    """The ids of the rows are on the public feed and other registries write to the same store: an event that names a row gets
    its words back only for the act and the subject the row itself names."""
    data = {"audit_id": "a-1", "target_agent_did": AGENT, **data}
    people = [(4, ADMIN.email), (9, "iris@example.org")]
    assert await act_words.told(data, **SUSPENDED, actor_as="actor_email", db=Log(row, people=people)) == (data, False)
    named = {"audit_id": "a-1", "target_agent_did": AGENT}
    assert (await act_words.told(named, **SUSPENDED, db=Log(_row(), people=people)))[0]["reason"] == TYPED
    assert await act_words.told(named, act="agent.suspended", about=None, db=Log(_row(target_id="None"))) == (named, False)


# ================================================================================================= 3. the rule, read from the source
MEANT = {
    "the memo of a transfer, by its sender or by the registry (the privacy policy names it)": """
        background_tasks/reactor_cross_frame_initiated.py handle_event CrossFrameTransferSettled.memo
        routers/teg_integration.py _cross_registry_transfer_async CrossFrameTransferInitiated.memo
        routers/teg_integration.py _cross_registry_transfer_async TokensTransferred.memo
        routers/teg_integration.py _cross_registry_transfer_run CrossFrameTransferSettled.memo
        routers/teg_integration.py _cross_registry_transfer_run TokensTransferred.memo
        routers/teg_integration.py _emit_bulk_transfer_events TokensTransferred.memo
        routers/teg_integration.py _fund_agent_from_treasury_internal TokensTransferred.memo
        routers/teg_integration.py _fx_route_1to1_2pc TokensTransferred.memo
        routers/teg_integration.py fx_route_sweep TokensTransferred.memo
        services/reward_funding.py _emit_leg_events TokensTransferred.memo
        services/reward_funding.py fund_reward_via_waterfall TokensTransferred.memo
        services/teg_stream_proxy.py _emit_events_safe TokensTransferred.memo
    """,
    "the text of a contract or of a Guild order (the privacy policy names them)": """
        background_tasks/guild_order_reaper.py _flag_disputed GuildOrderDisputed.reason
        routers/contracts.py create_contract ContractCreated.scope_description
        routers/contracts.py mark_contract_failed ContractFailed.reason
        routers/guild.py _cancel GuildOrderCancelled.reason
        routers/guild.py return_order_bounty GuildOrderCancelled.reason
        services/contract_xframe.py emit_mirror ContractMirrored.*
    """,
    "written to be read by everyone: a proposal and a vote (GET /governance/proposals/{id}/votes), a Commons season, an agent's own "
    "description and proof, a broadcast to all, a probe's note": """
        background_tasks/auto_tally.py _tally_cycle ProposalAutoTallied.title
        background_tasks/auto_tally.py _tally_cycle ProposalTallied.title
        crud_agent_enhanced.py _emit_agent_updated AgentUpdated.*
        crud_agent_enhanced.py enhanced_create_agent AgentCreated.description
        routers/admin_broadcast.py create_broadcast emit.*
        routers/admin_broadcast.py create_broadcast emit.title
        routers/admin_broadcast.py retract_broadcast AdminBroadcastRetracted.*
        routers/admin_broadcast.py update_broadcast AdminBroadcastEdited.*
        routers/admin_health.py ledger_probe LedgerProbe.note
        routers/attestations.py submit_attestation AttestationSubmitted.attestation_data
        routers/governance.py cast_vote VoteCast.reason
        routers/governance.py create_proposal ProposalCreated.title
        routers/governance.py create_proposal dispatch_webhook_event.title
        services/commons.py open_season CommonsSeasonOpened.title
    """,
    "a code, an id, a yes or no, or a sentence of the registry's own": """
        agent_delegation.py note_capability_misuse AgentCapabilityCircuitBreakerTripped.last_reason
        background_tasks/agent_card_pullsync.py _pull_one AgentCardJWSVerifyFailed.reason
        background_tasks/reactor_jws_verify_failed_throttle.py handle_event AgentFlaggedForJWSFailures.last_reason
        core/reputation_manager.py update_reputation ReputationChanged.reason
        crud/crud_disputes.py update_dispute_ruling DisputeResolved.reason
        routers/admin.py update_dispute_ruling_endpoint ContractResolved.provider_pct
        routers/admin.py update_dispute_ruling_endpoint DisputeCompensationApplied.ruling
        routers/admin.py update_dispute_ruling_endpoint DisputeCompensationRequest.ruling
        routers/admin_broadcast.py create_broadcast emit.send_email
        routers/admin_diagnostics.py _run_one CommandCenterProbe.summary
        routers/agent_delegation_api.py create_delegation AgentDelegationGranted.principal
        routers/agent_delegation_api.py delegate_cross_registry AgentXRegDelegationIssued.caveats
        routers/agent_delegation_api.py mint_act_token AgentActTokenMinted.act_as
        routers/agent_delegation_api.py receive_delegation_credential AgentXRegDelegationReceived.caveats
        routers/consul_admin.py _set_check_mode ComplianceEnforcementModeChanged.check
        routers/consul_admin.py _set_check_mode ComplianceEnforcementModeChanged.idempotency_key
        routers/federation_cli_audit.py receive_cli_audit OperatorCliAction.command
        routers/fiat_onramp.py create_checkout FiatPurchaseInitiated.payment_provider
        routers/fiat_onramp.py provider_webhook FiatProviderSignatureFailed.aggregate_id
        routers/fiat_onramp.py provider_webhook FiatProviderSignatureFailed.idempotency_key
        routers/fiat_onramp.py provider_webhook FiatProviderSignatureFailed.payment_provider
        routers/reputation_signal.py submit_reputation_signal ReputationChanged.reason
        routers/teg_integration.py apply_reputation_signal ReputationChanged.reason
        services/diagnostics/actions.py run_action CommandCenterAction.summary
        services/dispute_correction.py _tell_ledger_reputation ReputationChanged.reason
        services/eigentrust_engine.py run_epoch ReputationChanged.reason
        services/federation_compliance_monitor.py trigger_quarantine RegistryQuarantined.reason
        services/federation_license_gate.py assert_peer_license_active CrossRegistryBlockedBySuspension.reason
        services/force_unstake.py force_unstake_for_slash StakeForceUnstaked.reason
        services/funds_hold.py _announce AgentFundsEscalated.release_reason
        services/funds_hold.py _announce AgentFundsHeld.release_reason
        services/funds_hold.py _announce AgentFundsReleased.release_reason
        services/reputation_bond.py forfeit ReputationBondForfeited.reason
        services/settlement_saga.py rollback SettlementRolledBack.reason
        services/slash_order.py _record SlashMoved.reason
    """,
    "what a program answered when something failed, or a payment provider's code": """
        crud/crud_governance.py tally_votes GovernancePolicyChangeFailed.error
        routers/fiat_onramp.py _handle_charge_disputed FiatPurchaseDisputed.dispute_reason
        routers/fiat_onramp.py _handle_charge_refunded FiatPurchaseRefunded.refund_reason
        routers/funding_requests.py approve_funding_request FundingRequestApproved.funding_error
        routers/teg_integration.py _emit_fx_event emit_background.refund_reason
        routers/teg_integration.py _fx_cross_currency_swap FxSwapRefunded.refund_reason
        routers/teg_integration.py _fx_route_origin FxRouteStranded.hops
        services/agent_cicd_service.py _send_webhook DeploymentWebhookExhausted.last_error
        services/settlement_saga.py record_slash_failed SettlementSlashFailed.error
        services/webhook_service.py _emit_retry_exhausted WebhookRetryExhausted.last_error
    """,
    "an address in an event without a typed text: every public answer withholds it": """
        routers/admin_agents.py _emit_admin_action emit.actor_email
        routers/admin_developers.py _emit_admin_action emit.actor_email
        routers/admin_developers.py force_email_verify DeveloperForceEmailVerify.target_email
        routers/admin_developers.py force_password_reset DeveloperForcePasswordReset.target_email
        routers/admin_developers.py revoke_api_keys DeveloperRevokeApiKeys.target_email
        routers/admin_developers.py update_admin_flags DeveloperAdminFlagsChanged.target_email
        routers/admin_diagnostics.py _run_one CommandCenterProbe.actor
        routers/agent_mtls.py admin_revoke_agent AgentMtlsRevoked.revoked_by
        routers/agent_signing_keys_admin.py rotate_signing_key AgentSigningKeyRotated.rotated_by_email
        routers/cloud_operators.py reconcile_operator_identity OperatorRenamed.actor
        routers/federation_admission.py complete_admission RegistryFederated.admitted_by
        routers/federation_disputes.py update_peer_slash_config PeerSlashConfigUpdated.updated_by_email
        routers/fiat_onramp.py _handle_routed_settle FiatRoutedSettlementInitiated.customer_email
        routers/funding_requests.py approve_funding_request FundingRequestApproved.approved_by
        routers/onboarding.py reset_agent_credentials AgentCredentialReset.reset_by_email
        services/coordinated_suspension.py _ironhand_revoke AgentMtlsRevoked.revoked_by
        services/diagnostics/actions.py run_action CommandCenterAction.actor
        services/federation_compliance_monitor.py lift_quarantine RegistryQuarantineLifted.lifted_by
        services/organization_service.py create_invitation OrganizationMemberInvited.email
    """,
    "data that another function builds, out of ids, codes, times and amounts": """
        background_tasks/federation_sync.py _emit_trust_action emit.*
        background_tasks/reactor_cicd_notification.py _fire_one CICDNotificationSent.*
        routers/a2a_payment.py authorize_payment A2APaymentAuthorized.*
        routers/consul_admin.py accept_peer_baseline ComplianceBaselineAccepted.*
        routers/guild.py _award_bid GuildOrderAwarded.*
        routers/guild.py _pay_split GuildOrderResolved.*
        routers/guild.py _settle_paid GuildOrderSettled.*
        routers/guild.py receive_work_credential GuildCredentialReceived.*
        services/agent_reachability.py emit_change AgentReachabilityChanged.*
        services/compliance_checks.py record_one ComplianceCheckCleared.*
        services/compliance_checks.py record_one ComplianceCheckDrift.*
        services/compliance_checks.py record_one ComplianceCheckSoon.*
        services/compliance_checks.py record_one ComplianceCheckUnreadable.*
        services/funds_hold.py _announce AgentFundsEscalated.*
        services/funds_hold.py _announce AgentFundsHeld.*
        services/funds_hold.py _announce AgentFundsReleased.*
        services/org_audit.py wrapper _emit_org_event.*
        services/organization_service.py _clear_pending_transfer _emit_org_event.*
        services/peer_trust_policy.py _emit_transition PeerTrustStateChanged.*
        services/reputation_bond.py _emit emit.*
    """,
    "an event that is sent on as it was stored, or no event of the store at all": """
        background_tasks/es_emit_outbox_drainer.py _cycle_once emit.*
        background_tasks/reactor_helpers.py dispatch_supply_breach_alert supply.invariant_breach.*
        background_tasks/reactor_helpers.py dispatch_webhook_event emit_event.*
    """,
}


def test_every_place_where_a_text_can_get_into_an_event_is_meant():
    meant = [line.strip() for lines in MEANT.values() for line in lines.strip().splitlines()]
    assert len(meant) == len(set(meant)), "a place is named once"
    found = {str(p) for p in _event_texts.places(_event_texts.package())}
    new, gone = sorted(found - set(meant)), sorted(set(meant) - found)
    assert not new, ("a text can get into these events (see this file's first lines: keep it with services/act_words.keep, or name "
                     "the place in MEANT with its reason):\n  " + "\n  ".join(new))
    assert not gone, "these places are no longer there, take them out of MEANT:\n  " + "\n  ".join(gone)


HEAD = '''
class Item(BaseModel):
    remark: str


class Ask(BaseModel):
    reason: str = Field(..., max_length=500)
    remark: Optional[str] = None
    flavour: str = ""
    items: List[Item] = []
    free: Dict[str, Any] = {}
    kind: str = "x"
    tone: Literal["a", "b"] = "a"
    level: int = 1
'''
SEND = "await e.emit(event_type='Act', data={'b': %s})"


@pytest.mark.parametrize("body, found", [
    # the value itself: however it is cut, joined or chosen
    (SEND % "body.flavour", ["Act.b"]), (SEND % "body.flavour[:40]", ["Act.b"]), (SEND % "(body.remark or '').strip()", ["Act.b"]),
    (SEND % "f'said: {body.flavour}'", ["Act.b"]), (SEND % "clean(body.flavour)", ["Act.b"]), (SEND % "['x', body.flavour]", ["Act.b"]),
    (SEND % "'' if body.level else body.flavour", ["Act.b"]), (SEND % "{'in': {'it': body.flavour}}", ["Act.b"]),
    (SEND % "body.items[0].remark", ["Act.b"]), (SEND % "[i.remark for i in body.items]", ["Act.b"]), (SEND % "body.free['colour']", ["Act.b"]),
    (SEND % "body.free.get('colour')", ["Act.b"]), (SEND % "tint", ["Act.b"]), (SEND % "note", ["Act.b"]),
    # read from something that is named like a text
    (SEND % "row.description", ["Act.b"]), (SEND % "row['note']", ["Act.b"]), (SEND % "row.get('note', '')", ["Act.b"]),
    (SEND % "getattr(row, 'reason', None)", ["Act.b"]), ("await e.emit(event_type='Act', data={'reason': row.x})", ["Act.reason"]),
    (SEND % "row.content", ["Act.b"]), (SEND % "letter['body']", ["Act.b"]),
    ("await e.emit(event_type='Act', data={'by_email': admin.x})", ["Act.by_email"]),
    ("await e.emit(event_type='Act', data={'source_ip': row.x})", ["Act.source_ip"]), (SEND % "row.initiator_ip", ["Act.b"]),
    # through a variable, a loop, a part of the data
    ("why = body.flavour\n    " + SEND % "why", ["Act.b"]), ("a, why = 1, body.flavour\n    " + SEND % "why", ["Act.b"]),
    ("why = 'x: '\n    why += body.flavour\n    " + SEND % "why", ["Act.b"]), ("for i in body.items:\n        " + SEND % "i.remark", ["Act.b"]),
    ("if (why := body.flavour):\n        " + SEND % "why", ["Act.b"]), ("async def later():\n        " + SEND % "body.flavour" + "\n    later()", ["Act.b"]),
    ("data = {'id': 1}\n    data['b'] = body.flavour\n    await e.emit(event_type='Act', data=data)", ["Act.b"]),
    ("data = {}\n    data.update(b=body.flavour)\n    await e.emit(event_type='Act', data=data)", ["Act.b"]),
    ("data = {'id': 1}\n    data.setdefault('b', body.flavour)\n    await e.emit(event_type='Act', data=data)", ["Act.b"]),
    ("data = {'in': {}}\n    data['in']['it'] = body.flavour\n    await e.emit(event_type='Act', data=data)", ["Act.in"]),
    ("steps = []\n    steps.append(body.flavour)\n    " + SEND % "steps", ["Act.b"]),
    ("steps = []\n    steps.extend({'it': i.remark} for i in body.items)\n    " + SEND % "steps", ["Act.b"]),
    ("await e.emit(event_type='Act', data={'id': 1, **({'b': body.flavour} if body.level else {})})", ["Act.b"]),
    ("e.emit_background(event_type='Act', data=dict(b=body.flavour))", ["Act.b"]),
    ("await e.emit(event_type='Act', data={'id': 1}, metadata={'m': body.flavour})", ["Act.metadata"]),
    ("await e.emit(event_type='Act', aggregate_id=body.flavour, data={'id': 1})", ["Act.aggregate_id"]),
    ("await e.emit('Act', row.id, {'b': body.flavour})", ["Act.b"]),
    # what this reading does not reach
    ("await e.emit(event_type='Act', data=build(row))", ["Act.*"]), ("await e.emit(event_type='Act', data={'id': 1, **row.facts()})", ["Act.*"]),
    # what holds no text
    ("await e.emit(event_type='Act', data={'kind': body.kind, 'tone': body.tone, 'level': body.level, 'reason': 'manual', 'id': row.id})", []),
    ("await e.emit(event_type='Act', data={'reason': act_words.code(body.reason, 'manual'), 'n': len(body.reason), 'ref': act_id(body.flavour)})", []),
    ("why = 'late' if body.level else 'early'\n    await e.emit(event_type='Act', data={'reason': why})", []),
    ("a = act_words.keep(db, words={'reason': body.reason})\n    await e.emit(event_type='Act', data={'audit_id': a, 'has': body.remark is not None})", []),
    ("got = await post(memo=body.flavour)\n    " + SEND % "got.x", []),
])
def test_the_reading_finds_a_text_however_it_gets_there(body, found):
    source = HEAD + f"\n@router.post('/act')\nasync def act(body: Ask, note: str, tint: str, db=None):\n    {body}\n"
    assert [f"{p.event}.{p.field}" for p in _event_texts.places({"x.py": source})] == found


@pytest.mark.parametrize("field", ["action", "actor_host", "cli_version", "reference_id", "external_id", "category", "source", "outcome",
                                   "verdict", "surface", "rail"])
def test_a_free_field_of_the_request_is_no_code_for_having_such_a_name(field):
    source = HEAD.replace("flavour", field) + f"\n@router.post('/act')\nasync def act(body: Ask):\n    {SEND % ('body.' + field)}\n"
    assert [f"{p.event}.{p.field}" for p in _event_texts.places({"x.py": source})] == ["Act.b"]


SENDERS = """
async def punish(e, row, why, ref):
    await e.emit(event_type="Act", data={"who": row.did, "ref": ref, "n": len(why)})


async def between(e, row, said):
    await punish(e, row, "late", ref=said)


async def tell(row, words, event_data):
    await dispatch_webhook_for_agents("act", {"reason": words}, [row.did])
    await dispatch_webhook_event("act", {"reason": words}, developer_id=row.owner)


async def dispatch_webhook_for_agents(event_type, event_data, dids):
    await dispatch_webhook_event(event_type, event_data, developer_id=1)


async def dispatch_webhook_event(event_type, event_data, developer_id=None):
    await hooks.emit_event(event_type=event_type, data=event_data, developer_id=developer_id)
"""


@pytest.mark.parametrize("call, found", [
    ("punish(e, row, body.flavour, 'x')", []), ("punish(e, row, 'x', body.flavour)", ["Act.ref"]), ("punish(e, row, 'x', body.level)", []),
    ("between(e, row, body.flavour or 'manual')", ["Act.ref"]), ("between(e, row, act_id(body.flavour))", []),
    ("between(e, row, said=note)", ["Act.ref"]), ("between(e, row, row.reason)", []), ("elsewhere(e, row, body.flavour)", []),
    ("tell(row, body.flavour, {})", []), ("dispatch_webhook_event('act', {'b': body.flavour}, developer_id=row.owner)", []),
    ("dispatch_webhook_event('act', {'b': body.flavour})", ["dispatch_webhook_event.b"])])
def test_a_function_that_sends_and_is_not_named_after_it_is_followed_to_the_door(call, found):
    """What a door types is found where the door hands it over. A message to one person's webhooks is no event."""
    door = HEAD + f"\n@router.post('/act')\nasync def act(body: Ask, note: str, db=None):\n    await {call}\n"
    got = [f"{p.event}.{p.field}" for p in _event_texts.places({"one.py": SENDERS, "two.py": door}) if p.file == "two.py"]
    assert got == found


def test_a_function_that_shares_its_name_is_followed_only_inside_its_own_file():
    door = HEAD + "\n@router.post('/act')\nasync def act(body: Ask):\n    await punish(e, row, 'x', body.flavour)\n"
    sources = {"one.py": SENDERS, "three.py": "async def punish(a, b, c, d):\n    return a\n", "two.py": door}
    assert [p for p in _event_texts.places(sources) if p.file == "two.py"] == []
    sources["two.py"] = door + SENDERS
    assert [f"{p.event}.{p.field}" for p in _event_texts.places(sources) if p.file == "two.py" and p.function == "act"] == ["Act.ref"]


def test_a_text_that_goes_through_a_helper_is_found_where_it_comes_from():
    """By the field the helper sends it as, whatever the caller, the parameter and the helpers in between call it."""
    source = HEAD + '''
class E:
    async def emit_act(self, who, sentence=None, count=0, **more):
        await self.emit(event_type="Act", data={"who": who, "reason": sentence, "long": f"act:{sentence or ''}", "n": count, **more})


async def _emit_both(e, row, why, remark_len):
    await e.emit_act(row.did, why, count=remark_len)


@router.post("/act")
async def act(body: Ask):
    await e.emit_act(row.did, body.flavour, flavour=body.flavour)
    await _emit_both(e, row, body.flavour, len(body.remark))
    await _emit_both(e, row, "manual", 0)
    await e.emit_act(row.did, "manual")
'''
    assert sorted(f"{p.function} {p.event}.{p.field}" for p in _event_texts.places({"x.py": source})) == [
        "act Act.flavour", "act Act.long", "act Act.reason"]


# ================================================================================================= 4. the ledger's own event
LEDGER = pathlib.Path(__file__).resolve().parents[2] / "agentvault_teg_layer_mvp" / "src" / "teg_core_service" / "core" / "event_kinds.py"


def test_the_list_of_the_ledgers_kinds_is_the_ledgers_own():
    """The event is the ledger's and the public answers are the registry's and the store's: one list in three places (the store's
    is held to this one by the number of the tables above)."""
    ledger = runpy.run_path(str(LEDGER))
    assert ids.LEDGER_KINDS == ledger["KINDS"] and ids.LEDGER_MOVERS == ledger["MOVERS"] and ids.LEDGER_REASONS == ledger["REASONS"]
    for kind in (*sorted(ids.LEDGER_KINDS), *(m + r for m in ids.LEDGER_MOVERS for r in (*sorted(ids.LEDGER_REASONS), "x y", "allocation:4", ""))):
        assert ids.ledger_kind(kind) == ledger["event_kind"](kind), kind


# a move of units is asked with a body that names a reason and an agent, or by one of these functions
MOVES = {"escrow_deposit", "escrow_payout", "fund_reward", "fund_reward_via_waterfall", "TreasuryFundAgentRequest", "move_to_treasury", "drain",
         "_fee_collector_distribute", "_two_leg_move"}
AGENT_OF_A_MOVE = {"target_agent_id", "source_agent_id", "from_did"}
# a reason the code computes: what it can be ("typed": whatever an administrator or an agent writes, the event says `other`)
COMPUTED = {
    "reason": "the function's own parameter: judged where it is called",
    "request.reason": "typed", "safe_reason": "typed", "act_words.code(request.reason, 'manual')": "the registry's own event of the same act",
    "f'routed_fiat_treasury_topup:{correlation_id}'": "an issue of units: its kind is mint",
    "leg.reason": {"contract_settle", "contract_refund"},
    "ctx.reason": {"dispute_slash", "enforcement_slash"}, "treasury_reason": {"dispute_slash", "enforcement_slash"},
    "str(detail.get('reason') or 'enforcement_slash')": {"dispute_slash", "enforcement_slash"},
    "f'treasury_{action}'": {"treasury_transfer", "treasury_sweep"}, "f'treasury_{action}_out'": {"treasury_transfer_out", "treasury_sweep_out"},
    "f'{reason}_out'": {"org_treasury_fund_out", "org_treasury_remit_out", "org_treasury_sweep_out"},
}


def _reasons_of_moves(sources):
    """{reason: where}: every reason these files give a move of units; one the code computes is its source text after `~`."""
    out = {}
    for file, source in sources.items():
        tree = ast.parse(source)
        named = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                 for t in n.targets if isinstance(t, ast.Name)}

        def said(v):
            if isinstance(v, ast.IfExp):
                return said(v.body) + said(v.orelse)
            if isinstance(v, ast.BoolOp):
                got = [x for each in v.values for x in said(each)]
                return got if not any(x.startswith("~") for x in got) else ["~" + ast.unparse(v)]
            if isinstance(v, ast.Name) and v.id in named:
                return [str(named[v.id])]
            if isinstance(v, ast.Constant):
                return [v.value] if isinstance(v.value, str) else []
            return ["~" + ast.unparse(v)]
        for n in ast.walk(tree):
            given = []
            if isinstance(n, ast.Dict):
                body = {k.value: v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant)}
                given = [body["reason"]] if "reason" in body and AGENT_OF_A_MOVE & set(body) else []
            elif isinstance(n, ast.Call):
                name = _event_texts._name(n)
                given = ([k.value for k in n.keywords if k.arg == "reason"] if name in MOVES else []) + (n.args[3:4] if name == "move" else [])
            elif isinstance(n, _event_texts.Functions) and n.name in MOVES:
                a = n.args
                names = a.posonlyargs + a.args
                given = [d for x, d in (*zip(names[len(names) - len(a.defaults):], a.defaults), *zip(a.kwonlyargs, a.kw_defaults))
                         if x.arg == "reason" and d is not None]
            for v in given:
                for reason in said(v):
                    out.setdefault(reason, f"{file}:{n.lineno}")
    return out


def test_every_reason_the_registrys_code_gives_a_move_is_one_the_ledgers_event_can_say():
    """A code that is not in the list would read `other` in the event: name it in the three lists and write the new number."""
    found = _reasons_of_moves(_event_texts.package())
    assert len([r for r in found if not r.startswith("~")]) > 40, "this reading no longer finds the moves"
    codes = {r: at for r, at in found.items() if not r.startswith("~")}
    assert {r: at for r, at in codes.items() if r.split(":")[0] not in ids.LEDGER_REASONS} == {}
    computed = {r[1:]: at for r, at in found.items() if r.startswith("~")}
    assert {r: at for r, at in computed.items() if r not in COMPUTED} == {}, "say in COMPUTED what these can be"
    assert sorted(set(COMPUTED) - set(computed)) == [], "these are no longer there"
    assert set().union(*(v for v in COMPUTED.values() if isinstance(v, set))) <= ids.LEDGER_REASONS


@pytest.mark.parametrize("code, found", [
    ("await c.post(u, json={'source_agent_id': d, 'amount': a, 'reason': 'two words'})", ["two words"]),
    ("await c.post(u, json={'agent': d, 'reason': 'no move'})", []), ("await escrow.escrow_payout(db, d, a, r, reason='late' if x else 'early')", ["early", "late"]),
    ("await mover.move(a, b, c, 'fee_x', 'key')", ["fee_x"]), ("await mover.move(a, b)", []), ("await drain(db, a, 1, reason=WHY)", ["why_not"]),
    ("await drain(db, a, 1, reason=x or 'late')", ["~x or 'late'"]), ("async def drain(db, *, reason='by_default'): pass", ["by_default"])])
def test_the_reading_of_the_moves_finds_their_reasons(code, found):
    assert sorted(_reasons_of_moves({"x.py": f"WHY = 'why_not'\nasync def f():\n    {code}\n"})) == found
