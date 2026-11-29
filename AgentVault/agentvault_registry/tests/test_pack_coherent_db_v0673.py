"""V0673 73-P7 (order gwo_9cecf07a4464c5a141f991a4; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md section 3.7): the verifier's two pack coherence rules on a REAL
Postgres, through the verifier's own readers (verifier/facts.py::NodeSources), the real builders and, when OPA_VERIFIER_BIN and OPA_VERIFIER_POLICY_DIR are set,
the real Rego.

  pack_rooms_coherent     no room an organization owns keeps a message past its pack's ENFORCED window plus the sweep's grace
  pack_payments_coherent  no payment of the organization's agents at or above its ENFORCED threshold settled with no approval released for it

(The third rule of the design, no card exported to a peer outside the regions, has no record to read: the card feed keeps none. It is not a rule here.)

Pinned: each reader returns the facts from the rows alone (the enforced window and threshold from the stored packs, the oldest message, the settled payments of the
organization's agents from the event store's own rows, the released approvals); a pack that does not act enforced (the frame's shadow, the rule's own shadow, no
such rule) is not judged; before the first recorded hold nothing is judged; a clean node raises nothing and breaking ONE row raises exactly that rule's alert.
Skipped unless OPA_VERIFIER_TEST_DB names a throwaway database it may WIPE. Skipped, never silently passed.
RED before: the verifier has no such rule and no such reader.
"""
from __future__ import annotations

import datetime as dt
import os
import pathlib

import pytest

DB = os.environ.get("OPA_VERIFIER_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres database it may wipe: set OPA_VERIFIER_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry.verifier import evaluator, facts, rules, runner  # noqa: E402

NOW = dt.datetime(2026, 11, 23, 12, 0, tzinfo=dt.timezone.utc)
OWN = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "verifier" / "policies"
BIN, POLICIES = os.environ.get("OPA_VERIFIER_BIN"), os.environ.get("OPA_VERIFIER_POLICY_DIR")
ORG = "org-a"
A, B = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000a1", "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000a2"
PACKS = {"board": {"approval_thresholds": {"payment_amount": 100, "mode": "enforce"}, "retention": {"chat_message_days": 7, "mode": "enforce"}}}
D = lambda n: dt.timedelta(days=n)  # noqa: E731


def _env(frame="enforce"):
    return f'["COMPLIANCE_PACKS_MODE={frame}","CHAT_RETENTION_INTERVAL=900","DATABASE_URL=postgresql://u:SECRET@h/d"]'


class Src(facts.NodeSources):
    """The real readers with a fixed clock (and the frame's switch the test names)."""

    def __init__(self, frame="enforce"):
        super().__init__([{"name": "n1", "container": "n1-registry", "db_env": "DB", "es_env": "DB", "base_url": "http://n1"}],
                         environ={"DB": DB}, runner=lambda cmd: _env(frame), fetch=lambda url: {"paths": {}})

    def now(self):
        return NOW


@pytest.fixture
async def maker(monkeypatch):
    from agentvault_registry.models import Base
    engine = create_async_engine(DB)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("CREATE TABLE events (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), event_type varchar(100) NOT NULL, "
                                "aggregate_id varchar(255) NOT NULL, data jsonb NOT NULL DEFAULT '{}', timestamp timestamptz NOT NULL DEFAULT now(), "
                                "idempotency_key varchar(255))"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _transfer(s, payer, amount, at, key="xfer-{n}", frm=None, n=[0]):  # noqa: B006 - a counter for unique idempotency keys across a test run
    n[0] += 1
    await s.execute(text("INSERT INTO events (event_type, aggregate_id, data, timestamp, idempotency_key) "
                         "VALUES ('TokensTransferred', :p, CAST(:d AS jsonb), :t, :k)"),
                    {"p": payer, "d": '{"from": "%s", "to": "did:x", "amount": "%s"}' % (frm or payer, amount), "t": at, "k": key.format(n=n[0]) + f"-{n[0]}"})


async def _seed(maker, *, old_message=False, big_unreleased=False, packs=None, hold=True, hold_days=2, extra=()):
    from agentvault_registry import models as m
    async with maker() as s:
        s.add(m.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        s.add(m.Organization(id=ORG, name="Sessions", slug="sessions", owner_id=1, is_active=True, settings={"compliance_packs": packs or PACKS}))
        s.add(m.Organization(id="org-b", name="Other", slug="other", owner_id=1, is_active=True, settings={}))
        await s.flush()
        for did in (A, B):
            s.add(m.Agent(did=did, client_id=f"c-{did[-3:]}", hashed_client_secret="x", creator_developer_id=1, status="active",
                          enforcement_status="active", organization_id=ORG))
        room = m.Conversation(id="room-1", kind="room", org_id=ORG, created_by_ptype="developer", created_by_id="1")
        dm = m.Conversation(id="dm-1", kind="dm", org_id=None, created_by_ptype="developer", created_by_id="1", dm_pair_key="1:2")
        s.add_all([room, dm])
        await s.flush()
        s.add(m.ChatMessage(conversation_id="room-1", seq=1, sender_ptype="developer", sender_id="1", kind="text", body="inside", client_ref="c1",
                            created_at=NOW - D(3)))
        s.add(m.ChatMessage(conversation_id="dm-1", seq=1, sender_ptype="developer", sender_id="1", kind="text", body="a direct message is no room",
                            client_ref="c2", created_at=NOW - D(300)))        # never a room an organization owns
        if old_message:
            s.add(m.ChatMessage(conversation_id="room-1", seq=2, sender_ptype="developer", sender_id="1", kind="text", body="kept too long",
                                client_ref="c3", created_at=NOW - D(10)))
        if hold:
            for outcome, at in (("held", NOW - D(hold_days)), ("released", NOW - D(hold_days) + dt.timedelta(minutes=5))):
                s.add(m.OrgComplianceEvent(org_id=ORG, rule="approval_thresholds", pack="board", outcome=outcome, approval_id="apr_1", actor=A,
                                           detail={"amount": "500.00", "kind": "payment"}, at=at))
        await s.commit()
        t = NOW - D(1)
        for payer, amount in ((A, "500"), (A, "20"), (B, "99.99")) + (((A, "800"),) if big_unreleased else ()):
            await _transfer(s, payer, amount, t)
        await _transfer(s, A, "700", NOW - D(5))                                       # before the first recorded hold: not judged
        for kwargs in extra:
            await _transfer(s, **{"at": t, **kwargs})
        await s.commit()


async def test_each_reader_returns_the_facts_from_the_rows_alone(maker):
    await _seed(maker, old_message=True, big_unreleased=True)
    (sid, f), = await Src().subjects("pack_rooms_coherent", "n1")
    assert sid == f"org:{ORG}"
    assert f["window_hours"] == 168                                       # the pack's 7 days, enforced
    assert f["oldest_message_age_seconds"] == pytest.approx(10 * 86400)   # the room's oldest; the 300-day-old direct message is no room's
    assert f["env"] == {"COMPLIANCE_PACKS_MODE": "enforce", "CHAT_RETENTION_INTERVAL": "900"}     # the DSN never left the reader
    (sid, f), = await Src().subjects("pack_payments_coherent", "n1")
    assert sid == f"org:{ORG}" and f["threshold"] == "100"
    assert sorted((r["payer"][-2:], r["amount"]) for r in f["settled"]) == [("a1", "500"), ("a1", "800")]       # the 20 and the 99.99 are under it; the 700 predates the hold
    assert [(r["payer"][-2:], r["amount"]) for r in f["released"]] == [("a1", "500.00")]


async def test_a_pack_that_does_not_act_enforced_is_not_judged_and_before_the_first_hold_nothing_is(maker):
    await _seed(maker, old_message=True, big_unreleased=True)
    for rule in ("pack_rooms_coherent", "pack_payments_coherent"):
        assert await Src("shadow").subjects(rule, "n1") == []             # the frame's switch is not enforce: nothing acts
        assert await Src("off").subjects(rule, "n1") == []
    async with maker() as s:
        await s.execute(text("DELETE FROM org_compliance_events"))
        await s.commit()
    assert await Src().subjects("pack_payments_coherent", "n1") == []     # no hold or release was ever recorded: the enforcement's start is unknown
    assert len(await Src().subjects("pack_rooms_coherent", "n1")) == 1    # the rooms' rule needs no anchor


async def test_a_rule_that_is_shadow_or_absent_in_the_pack_is_not_judged(maker):
    await _seed(maker, old_message=True, big_unreleased=True, packs={"board": {"approval_thresholds": {"payment_amount": 100, "mode": "shadow"},
                                                                              "retention": {"chat_message_days": 7}}})
    assert await Src().subjects("pack_rooms_coherent", "n1") == []        # a rule with no mode reads as shadow
    assert await Src().subjects("pack_payments_coherent", "n1") == []


async def test_a_transfer_is_judged_only_when_the_spend_gate_could_have_held_it(maker):
    # ABOVE the threshold and unreleased, yet none of these may be read: another rail's event key, a sender that is not the organization's agent, and a transfer
    # outside the look-back (the first hold is ten days old, so the cut is 48 h before now, not the first hold)
    await _seed(maker, hold_days=10, extra=[
        {"payer": A, "amount": "900", "key": "escrow-{n}"},                                 # another rail's event, never held by the gate
        {"payer": A, "amount": "901", "frm": "did:foreign"},                                # aggregate is ours, the sender is not
        {"payer": A, "amount": "902", "at": NOW - D(5)},                                    # older than the look-back
        {"payer": A, "amount": "903", "at": NOW - dt.timedelta(hours=47)},                  # inside it: this one IS judged
    ])
    (_sid, f), = await Src().subjects("pack_payments_coherent", "n1")
    assert sorted(r["amount"] for r in f["settled"]) == ["500", "903"], f["settled"]


async def test_an_amount_written_with_an_exponent_is_compared_as_a_number(maker):
    await _seed(maker, extra=[{"payer": A, "amount": "1E+3"}])
    (_sid, f), = await Src().subjects("pack_payments_coherent", "n1")
    assert "1E+3" in [r["amount"] for r in f["settled"]]                                   # 1E+3 is 1000: at or above the threshold, so judged, never skipped


async def test_an_amount_that_is_no_number_makes_the_rule_unmeasured_never_clean(maker):
    await _seed(maker, extra=[{"payer": A, "amount": "not-a-number"}])
    with pytest.raises(facts.Unmeasured) as e:
        await Src().subjects("pack_payments_coherent", "n1")
    assert "could not be read as a number" in str(e.value)
    assert len(await Src().subjects("pack_rooms_coherent", "n1")) == 1                    # the other rule is judged as before


@pytest.fixture
def opa():
    if not (BIN and POLICIES and os.path.exists(BIN) and os.path.isdir(POLICIES)):
        pytest.skip("needs an opa binary (OPA_VERIFIER_BIN) and the stack's identity-fabric/policies (OPA_VERIFIER_POLICY_DIR)")
    return evaluator.OpaEvaluator(BIN, [POLICIES, str(OWN)])


async def _verdict(opa, monkeypatch):
    pack_rules = {k: v for k, v in rules.RULES.items() if k in ("pack_rooms_coherent", "pack_payments_coherent")}      # the third has its own file (V0674 74-X25)
    monkeypatch.setattr(runner, "RULES", pack_rules)
    return await runner.run_once(Src(), opa)


async def test_a_clean_node_raises_nothing(maker, opa, monkeypatch):
    await _seed(maker)
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {"pack_rooms_coherent": 0, "pack_payments_coherent": 0}
    assert res.subjects == {"pack_rooms_coherent": 1, "pack_payments_coherent": 1}, res.subjects        # both rules JUDGED the organization
    assert res.errors == {"pack_rooms_coherent": 0, "pack_payments_coherent": 0} and res.unmeasured == res.errors


async def test_a_message_kept_past_the_window_raises_exactly_the_rooms_alert(maker, opa, monkeypatch):
    await _seed(maker, old_message=True)
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {"pack_rooms_coherent": 1, "pack_payments_coherent": 0}
    assert [f["subject"] for f in res.findings] == [f"org:{ORG}"]


async def test_an_exponent_amount_settled_with_no_release_is_a_breach(maker, opa, monkeypatch):
    await _seed(maker, extra=[{"payer": A, "amount": "1E+3"}])
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {"pack_rooms_coherent": 0, "pack_payments_coherent": 1}
    (finding,) = res.findings
    assert finding["input"] == {"threshold": "100", "settled_count": 2, "matched_count": 1}


async def test_an_unreadable_amount_is_counted_unmeasured_not_a_violation(maker, opa, monkeypatch):
    await _seed(maker, extra=[{"payer": A, "amount": "not-a-number"}])
    res = await _verdict(opa, monkeypatch)
    assert res.unmeasured == {"pack_rooms_coherent": 0, "pack_payments_coherent": 1}, res.unmeasured
    assert res.violations == {"pack_rooms_coherent": 0, "pack_payments_coherent": 0}


async def test_a_big_payment_settled_with_no_release_raises_exactly_the_payments_alert(maker, opa, monkeypatch):
    await _seed(maker, big_unreleased=True)
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {"pack_rooms_coherent": 0, "pack_payments_coherent": 1}
    (finding,) = res.findings
    assert finding["input"] == {"threshold": "100", "settled_count": 2, "matched_count": 1}


async def test_both_breaks_raise_both_and_the_run_still_writes_nothing(maker, opa, monkeypatch):
    await _seed(maker, old_message=True, big_unreleased=True)
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {"pack_rooms_coherent": 1, "pack_payments_coherent": 1}
    async with maker() as s:                                              # the verifier's own engine is read-only; the node's rows are as seeded
        n = (await s.execute(text("SELECT count(*) FROM org_compliance_events"))).scalar_one()
    assert n == 2


# --- the retention mirror against the real sweeper -----------------------------------------------------------------------------------------------------------

AGES = [50, 99, 101, 160, 170, 250, 299, 310]          # hours old; each sits at least an hour from a boundary (the window 168 h, the timers 100 h and 300 h)
TIMERS = {"room-t0": None, "room-t100": 100, "room-t300": 300}


def _mirror_all(inp):
    mirror = pathlib.Path(POLICIES) / "agentvault_packs.rego"
    assert mirror.is_file(), f"the policy directory has no agentvault_packs.rego ({POLICIES}): the mirror ships in the stack with this change"
    import json
    import subprocess
    p = subprocess.run([BIN, "eval", "--format", "json", "--stdin-input", "--data", str(mirror), "data.agentvault.packs"],
                       input=json.dumps(inp).encode(), capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr.decode(errors="replace")[:300]
    return json.loads(p.stdout)["result"][0]["expressions"][0]["value"]


async def _seed_rooms(maker, mode):
    from agentvault_registry import models as m
    async with maker() as s:
        s.add(m.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        s.add(m.Organization(id=ORG, name="Sessions", slug="sessions", owner_id=1, is_active=True,
                             settings={"compliance_packs": {"board": {"retention": {"chat_message_days": 7, "mode": mode}}}}))
        await s.flush()
        now = dt.datetime.now(dt.timezone.utc)
        for room, timer in TIMERS.items():
            s.add(m.Conversation(id=room, kind="room", org_id=ORG, created_by_ptype="developer", created_by_id="1", retention_hours=timer))
        await s.flush()
        for room in TIMERS:
            for i, age in enumerate(AGES):
                s.add(m.ChatMessage(id=f"{room}-{age}", conversation_id=room, seq=i + 1, sender_ptype="developer", sender_id="1", kind="text",
                                    body="x", client_ref=f"{room}-{age}", created_at=now - dt.timedelta(hours=age)))
        await s.commit()


async def test_the_mirror_expires_exactly_what_the_real_sweeper_deletes(maker, monkeypatch):
    if not (BIN and POLICIES and os.path.exists(BIN) and os.path.isdir(POLICIES)):
        pytest.skip("needs an opa binary (OPA_VERIFIER_BIN) and the stack's identity-fabric/policies (OPA_VERIFIER_POLICY_DIR)")
    from agentvault_registry.background_tasks import chat_retention_sweeper as sweeper
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")

    def verdicts(mode):
        out = {}
        for room, timer in TIMERS.items():
            for age in AGES:
                got = _mirror_all({"frame_mode": "enforce", "packs": [{"mode": mode, "chat_message_days": 7}], "age_hours": age, "timer_hours": timer})
                out[f"{room}-{age}"] = got
        return out

    # shadow first: the sweeper counts what it WOULD delete and deletes nothing; the mirror's would_expire is the same set
    await _seed_rooms(maker, "shadow")
    shadow = verdicts("shadow")
    async with maker() as s:
        res = await sweeper.purge_pack_windows(s)
    assert res[ORG]["mode"] == "shadow" and res[ORG]["would_delete"] == sum(1 for v in shadow.values() if v["would_expire"]) > 0, (res, shadow)
    assert not any(v["message_expired"] for v in shadow.values())                  # a shadow window deletes nothing, so it states nothing
    async with maker() as s:
        assert (await s.execute(text("SELECT count(*) FROM chat_messages"))).scalar_one() == len(TIMERS) * len(AGES)

    # enforce: the messages the real sweeper deletes are the messages the mirror calls expired
    async with maker() as s:
        await s.execute(text("""UPDATE organizations SET settings = CAST('{"compliance_packs": {"board": {"retention": {"chat_message_days": 7, "mode": "enforce"}}}}' AS json)"""))
        await s.commit()
    enforce = verdicts("enforce")
    async with maker() as s:
        res = await sweeper.purge_pack_windows(s)
        kept = {r[0] for r in (await s.execute(text("SELECT id FROM chat_messages"))).all()}
    deleted = {mid for mid in enforce if mid not in kept}
    expired = {mid for mid, v in enforce.items() if v["message_expired"]}
    assert res[ORG]["mode"] == "enforce" and res[ORG]["deleted"] == len(deleted)
    assert deleted == expired and 0 < len(expired) < len(enforce), (sorted(deleted ^ expired), sorted(expired))
    assert not any(v["would_expire"] for v in enforce.values())                    # under enforce nothing is "would"
