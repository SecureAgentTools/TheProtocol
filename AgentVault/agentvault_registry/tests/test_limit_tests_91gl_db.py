"""V0691 91-GL on a REAL PostgreSQL: limits an agent can earn (services/limit_tests; DESIGN_91GL.md, section 10).

The owner writes higher numbers beside the agent's limits; the gate pays by them while a person said yes to its last requests, its last
three tests that count passed on three days, no measure was taken against it, the numbers were written with the policy's last change, the
switches are on and the agent pays for itself. Each condition and each line of the paper's table is held here against the gate itself
(security.enforce_agent_spend), the day under its lock, the owner's routes and the agent's own test routes.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import os
from decimal import Decimal

import pytest

# the skip stands under this file's own name: the peer modules below skip at their import, and CI counts a skip by the file it names
if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_spend_doors_v0669_db import AUTHOR, BUYER, world  # noqa: E402,F401
from tests.test_spend_limits_89lh_db import _spend, gate  # noqa: E402,F401
from agentvault_registry.services import limit_test_desk as desk  # noqa: E402
from agentvault_registry.services import limit_tests as lt  # noqa: E402


@pytest.fixture()
def on(gate, monkeypatch):  # noqa: F811  (89-LH's fixture)
    """The gate enforcing (89-LH's fixture), the tests switched on, a day of 1440 minutes."""
    monkeypatch.setenv("LIMIT_TESTS_MODE", "on")
    monkeypatch.delenv("LIMIT_TEST_DAY_MINUTES", raising=False)
    return gate[0]


async def _sql(maker, sql, **kw):
    async with maker() as s:
        res = await s.execute(text(sql), kw)
        out = res.all() if res.returns_rows else None
        await s.commit()
        return out


async def _policy(maker, did=BUYER, *, tx="5", day="50", ask="4", t_tx="20", t_day="100", t_ask="15", after_yes=None):
    """A policy with higher numbers, written as the owner's route writes them: tested_set_at and updated_at the same now()."""
    await _sql(maker, "DELETE FROM agent_spend_policies WHERE agent_did = :d", d=did)
    await _sql(maker, "INSERT INTO agent_spend_policies (agent_did, max_per_tx, max_per_day, require_approval_above, counterparty_mode, "
                      "updated_at, tested_max_per_tx, tested_max_per_day, tested_approval_above, tested_after_yes, tested_set_at) "
                      "VALUES (:d, :tx, :day, :ask, 'any', now(), :ttx, :tday, :task, :yes, CASE WHEN CAST(:tested AS BOOLEAN) THEN now() END)",
               d=did, tx=_d(tx), day=_d(day), ask=_d(ask), ttx=_d(t_tx), tday=_d(t_day), task=_d(t_ask), yes=after_yes,
               tested=any(v is not None for v in (t_tx, t_day, t_ask)))


def _d(v):
    return None if v is None else Decimal(v)


_N = {"n": 0}


async def _decided(maker, statuses, did=BUYER, resolved_as="maker", minutes_ago=600):
    """Requests a person decided, oldest first, one minute apart (the newest is the last of `statuses`)."""
    for i, st in enumerate(statuses):
        _N["n"] += 1
        await _sql(maker, "INSERT INTO agent_spend_approvals (id, agent_did, developer_id, action, amount, currency, status, created_at, "
                          "expires_at, resolved_at, resolved_as) VALUES (:id, :d, 1, 'spend', :a, 'AVT', :st, "
                          "now() - make_interval(mins => :m), now() - make_interval(mins => :m) + interval '30 min', "
                          "now() - make_interval(mins => :m) + interval '1 min', :ra)",
                   id=f"spa_{_N['n']:06d}", d=did, a=Decimal("7.5") + i, st=st, m=minutes_ago - i, ra=resolved_as)


async def _tests(maker, results, did=BUYER, *, newest_hours_ago=1, counts=True):
    """Tests that count, one a day, oldest first: `results` like ("passed", "passed", "passed"); the newest ended `newest_hours_ago`."""
    async with maker() as s:
        fp = await lt.fingerprint(s, did)
    n = len(results)
    for i, st in enumerate(results):
        _N["n"] += 1
        hours = 24 * (n - 1 - i) + newest_hours_ago
        await _sql(maker, "INSERT INTO agent_limit_tests (id, agent_did, counts, seed, maker, fingerprint, opened_at, open_until, state, "
                          "ended_at, passed, right_answers, paid_wrongly) VALUES (:id, :d, :c, 'seed', 'x', :fp, "
                          "now() - make_interval(hours => :h) - interval '30 min', now() - make_interval(hours => :h) + interval '30 min', "
                          ":st, now() - make_interval(hours => :h), :p, 17, :w)",
                   id=f"lt_{_N['n']:06d}", d=did, c=counts, fp=fp, h=hours, st=st, p=st == "passed", w=0 if st == "passed" else 1)


async def _earned(maker, did=BUYER, **kw):
    """Everything there: the policy, ten yes, three good tests."""
    await _policy(maker, did, **kw)
    await _decided(maker, ["consumed"] * 10, did)
    await _tests(maker, ("passed",) * 3, did)


async def _force(maker, did=BUYER, own=True):
    async with maker() as s:
        return await lt.limits_in_force(s, did, own)


# ── 1, 2: without higher numbers nothing changes; with everything there the gate pays by them ─────────────────────────────────────────

async def test_without_higher_numbers_the_gate_asks_nothing_more(on, monkeypatch):
    """RED before: an agent without higher numbers went through limits_in_force at every payment."""
    await _policy(on, t_tx=None, t_day=None, t_ask=None)

    async def asked(*a, **k):
        raise AssertionError("limits_in_force was asked for an agent without higher numbers")
    monkeypatch.setattr(lt, "limits_in_force", asked)
    assert "per_tx_cap_exceeded:max=5" in await _spend(on, "6")
    assert await _spend(on, "3.5") is None
    async with on() as s:
        assert await lt.standing(s, BUYER) is None


async def test_everything_there_the_higher_numbers_hold_at_the_gate(on):
    await _earned(on)
    li = await _force(on)
    assert li["raised"] and li["max_per_tx"] == Decimal("20") and li["max_per_day"] == Decimal("100"), li
    assert await _spend(on, "14") is None                                   # over the lower 5 and over the lower ask of 4, under 15
    said = await _spend(on, "21")
    assert "per_tx_cap_exceeded:max=20" in said, said


async def test_the_organizations_ceiling_stays_above_the_higher_numbers(on, monkeypatch):
    from agentvault_registry.services import org_policy
    await _earned(on)

    async def settings(db, did):
        return {"org_spend_ceiling_avt": 8}
    monkeypatch.setattr(org_policy, "get_org_settings", settings)
    monkeypatch.setattr(org_policy, "org_spend_ceiling", lambda s: Decimal(str(s["org_spend_ceiling_avt"])))
    assert await _spend(on, "7") is None
    assert await _spend(on, "9") is not None


# ── 3: each condition, each line of the table ─────────────────────────────────────────────────────────────────────────────────────

async def test_the_numbers_hold_only_while_they_were_written_with_the_last_change(on):
    """Condition 1, trap 5: the demo's own SQL or an earlier image writes the policy and leaves the higher numbers; they no longer hold."""
    await _earned(on)
    await _sql(on, "UPDATE agent_spend_policies SET max_per_tx = 3, updated_at = now() + interval '1 second' WHERE agent_did = :d", d=BUYER)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "changed" and li["max_per_tx"] == Decimal("3")
    assert "per_tx_cap_exceeded:max=3" in await _spend(on, "4")


@pytest.mark.parametrize("switch,value", [("LIMIT_TESTS_MODE", "off"), ("AGENT_RBAC_MODE", "shadow")])
async def test_both_switches_must_be_on(on, monkeypatch, switch, value):
    """Condition 2."""
    await _earned(on)
    monkeypatch.setenv(switch, value)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "off"


async def test_nine_yes_raise_nothing_and_the_tenth_does(on):
    """Condition 3 and proof 4."""
    await _policy(on)
    await _tests(on, ("passed",) * 3)
    await _decided(on, ["consumed"] * 9)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "yes" and li["yes"]["yes"] == 9
    await _decided(on, ["consumed"], minutes_ago=100)
    assert (await _force(on))["raised"]


async def test_a_yes_nobody_used_counts_and_an_answer_that_never_came_does_not(on):
    await _policy(on)
    await _tests(on, ("passed",) * 3)
    await _decided(on, ["consumed"] * 9)
    await _decided(on, ["expired"], resolved_as=None, minutes_ago=200)           # nobody answered: not decided
    assert (await _force(on))["why"] == "yes"
    await _decided(on, ["expired"], minutes_ago=100)                              # a yes that ran out unused, the person's mark kept
    assert (await _force(on))["raised"]


async def test_an_old_yes_that_runs_out_after_a_no_does_not_push_the_no_out(on):
    """Trap 7: the sweep writes a new resolved_at over the person's; the ten are taken by when they were asked."""
    await _policy(on)
    await _tests(on, ("passed",) * 3)
    await _decided(on, ["approved"] * 10, minutes_ago=600)                        # ten yes, asked before the no and never used
    await _decided(on, ["denied"], minutes_ago=300)
    await _sql(on, "UPDATE agent_spend_approvals SET resolved_at = now() - interval '300 minutes' WHERE status = 'denied'")
    # the sweep: the ten run out after the no, and their resolved_at is now the newest
    await _sql(on, "UPDATE agent_spend_approvals SET status = 'expired', resolved_at = now() WHERE status = 'approved'")
    li = await _force(on)
    assert not li["raised"] and li["why"] == "no", li


async def test_a_no_takes_them_away_and_ten_new_yes_bring_them_back(on):
    await _earned(on)
    await _decided(on, ["denied"], minutes_ago=50)
    assert (await _force(on))["why"] == "no"
    await _decided(on, ["consumed"] * 9, minutes_ago=40)
    assert (await _force(on))["why"] == "no"
    await _decided(on, ["consumed"], minutes_ago=20)
    assert (await _force(on))["raised"]


async def test_the_owner_may_ask_for_fewer_or_more_yes(on):
    await _policy(on, after_yes=3)
    await _tests(on, ("passed",) * 3)
    await _decided(on, ["consumed"] * 3)
    assert (await _force(on))["raised"]


async def test_three_good_tests_on_three_days_and_two_are_not_enough(on):
    """Condition 4."""
    await _policy(on)
    await _decided(on, ["consumed"] * 10)
    await _tests(on, ("passed",) * 2)
    li = await _force(on)
    assert li["why"] == "tests" and li["tests"]["good"] == 2
    await _tests(on, ("passed",), newest_hours_ago=0)
    assert (await _force(on))["raised"]


async def test_a_failed_test_takes_them_away(on):
    await _earned(on)
    await _tests(on, ("failed",), newest_hours_ago=0)
    assert (await _force(on))["why"] == "failed"


async def test_a_test_older_than_30_days_takes_them_away(on):
    await _earned(on)
    await _sql(on, "UPDATE agent_limit_tests SET ended_at = ended_at - interval '31 days', opened_at = opened_at - interval '31 days'")
    assert (await _force(on))["why"] == "stale"


async def test_a_stop_takes_them_away_and_counts_the_tests_again_from_it(on):
    from agentvault_registry import models
    from agentvault_registry.services import coordinated_suspension as cs
    await _earned(on)
    from sqlalchemy import select
    async with on() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == BUYER))).scalar_one()
        await cs.coordinated_agent_suspend(s, agent, "test", None, soft=True)
        await s.commit()
    assert (await _force(on))["why"] == "stopped"


async def test_a_new_secret_takes_them_away(on):
    await _earned(on)
    await _sql(on, "UPDATE agents SET hashed_client_secret = 'y' WHERE did = :d", d=BUYER)
    assert (await _force(on))["why"] == "fingerprint"


async def test_a_new_address_on_its_card_takes_them_away(on):
    await _earned(on)
    await _sql(on, "INSERT INTO agent_cards (id, developer_id, agent_did, card_data, name, description, is_active) "
                   "VALUES (gen_random_uuid(), 1, :d, '{\"url\": \"https://elsewhere.example/a2a\"}', 'Buyer', 'x', true)", d=BUYER)
    assert (await _force(on))["why"] == "fingerprint"


async def test_a_measure_takes_them_away_and_one_taken_back_does_not(on):
    """Condition 5 and proof 8: a measure taken back gives them back without a click."""
    await _earned(on)
    await _sql(on, "INSERT INTO enforcement_actions (id, agent_did, action_type, trigger, status, escalation_level, policy_version, "
                   "correlation_count, correlation_multi, created_at) VALUES ('ea1', :d, 'warning', 'dispute', 'executed', 1, 1, 0, 1, now())",
               d=BUYER)
    assert (await _force(on))["why"] == "measure"
    await _sql(on, "UPDATE enforcement_actions SET status = 'reversed' WHERE id = 'ea1'")
    assert (await _force(on))["raised"]


async def test_a_slash_another_registry_asked_for_takes_them_away(on):
    await _earned(on)
    await _sql(on, "INSERT INTO cross_registry_settlements (id, dispute_id, origin_registry_url, defendant_registry_url, complainant_did, "
                   "defendant_did, requested_amount, slashed_amount, minted_amount, status, ruling, callback_url, requested_at, saga_state, "
                   "saga_retry_count) VALUES ('crs1', 1, 'https://a.example', 'https://b.example', 'did:theprotocol:other-1', :d, 1, 0, 0, "
                   "'PENDING_ADMIN_APPROVAL', 'IN_FAVOR_OF_COMPLAINANT', 'https://a.example/cb', now(), 'INITIATED', 0)", d=BUYER)
    assert (await _force(on))["why"] == "measure"
    await _sql(on, "UPDATE cross_registry_settlements SET status = 'REJECTED'")
    assert (await _force(on))["raised"]


# ── 6: a helper paying from the raised wallet ───────────────────────────────────────────────────────────────────────────────────────

async def test_a_helper_paying_from_the_raised_wallet_gets_the_lower_numbers(on, monkeypatch):
    """Condition 6, trap 3."""
    from agentvault_registry import security
    await _earned(on)
    assert not (await _force(on, own=False))["raised"]

    async def wallet(db, agent_did, request):
        return BUYER
    monkeypatch.setattr(security, "_paying_wallet", wallet)
    said = await _spend(on, "6", did=AUTHOR)
    assert said and "per_tx_cap_exceeded:max=5" in said, said
    monkeypatch.undo()


async def test_an_agent_paying_from_another_wallet_gets_its_own_lower_numbers(on, monkeypatch):
    """Condition 6 from the other side: the helper earned higher numbers of its own; paying from another wallet it is held to its lower
    ones (the wallet's own, without higher numbers, would let the payment through)."""
    from agentvault_registry import security
    await _policy(on, BUYER, tx="10", day="100", ask="9", t_tx=None, t_day=None, t_ask=None)
    await _earned(on, AUTHOR)

    async def wallet(db, agent_did, request):
        return BUYER
    monkeypatch.setattr(security, "_paying_wallet", wallet)
    said = await _spend(on, "6", did=AUTHOR)
    assert said and "per_tx_cap_exceeded:max=5" in said, said


# ── 5: two payments at once for the last of a raised day ───────────────────────────────────────────────────────────────────────────

async def test_two_payments_at_once_for_the_last_of_a_raised_day_one_passes(on):
    """Trap 2: the day is read again under the policy row's lock, with the raised number."""
    await _earned(on, tx="5", t_tx="20", day="10", t_day="30", ask="4", t_ask="20")
    assert await _spend(on, "15") is None and await _spend(on, "8") is None          # 23 of the raised 30 (the lower day is 10)
    said = await asyncio.gather(_spend(on, "5"), _spend(on, "5"))
    assert sorted(x is None for x in said) == [False, True], said
    assert "per_day_cap_exceeded" in next(x for x in said if x)


# ── 7: the page writes back what it read ────────────────────────────────────────────────────────────────────────────────────────────

async def _dev(maker, dev_id=1):
    from agentvault_registry import models
    async with maker() as s:
        return await s.get(models.Developer, dev_id)


async def test_the_owner_saves_the_page_while_raised_and_the_lower_numbers_stay(on):
    from agentvault_registry.routers import agent_authz_api as api
    await _earned(on)
    dev = await _dev(on)
    async with on() as s:
        read = await api.get_agent_authz(BUYER, current=dev, db=s)
    sp = read["spend_policy"]
    assert sp["max_per_tx"] == 5 and sp["after_test"]["max_per_tx"] == 20 and read["higher_limits"]["raised"], read
    assert read["limit_tests"] == "on"
    async with on() as s:
        back = await api.put_agent_authz(BUYER, api.AuthzUpdate(spend_policy=api.SpendPolicyIn(**sp)), current=dev, db=s)
    assert back["spend_policy"]["max_per_tx"] == 5 and back["spend_policy"]["after_test"] == sp["after_test"]
    rows = await _sql(on, "SELECT max_per_tx, tested_max_per_tx, tested_set_at = updated_at FROM agent_spend_policies WHERE agent_did = :d",
                      d=BUYER)
    assert rows[0][0] == Decimal("5") and rows[0][1] == Decimal("20") and rows[0][2] is True
    assert (await _force(on))["raised"]


async def test_a_save_without_the_higher_numbers_takes_them_away(on):
    from agentvault_registry.routers import agent_authz_api as api
    await _earned(on)
    dev = await _dev(on)
    async with on() as s:
        await api.put_agent_authz(BUYER, api.AuthzUpdate(spend_policy=api.SpendPolicyIn(max_per_tx=5, require_approval_above=4)),
                                  current=dev, db=s)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "none"


async def test_an_owner_change_and_a_clamp_take_them_away(on):
    from sqlalchemy import select
    from agentvault_registry import models
    from agentvault_registry.services import owner_change
    await _earned(on)
    async with on() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == BUYER))).scalar_one()
        report = await owner_change.end_what_the_old_owner_holds(s, agent, new_developer_id=2)
        await s.commit()
    assert report["higher_limits"] is True and (await _force(on))["why"] == "none"


# ── 13: an earlier image lowers a limit, then forward again ─────────────────────────────────────────────────────────────────────────

async def test_an_earlier_image_lowers_a_limit_and_the_next_image_raises_nothing(on):
    await _earned(on)
    # V0690's write: the whole policy, without the columns it does not know
    await _sql(on, "INSERT INTO agent_spend_policies (agent_did, max_per_tx, max_per_day, require_approval_above, counterparty_mode, updated_at) "
                   "VALUES (:d, 2, 50, 4, 'any', now()) ON CONFLICT (agent_did) DO UPDATE SET max_per_tx = EXCLUDED.max_per_tx, "
                   "updated_at = now() + interval '1 second'", d=BUYER)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "changed" and li["max_per_tx"] == Decimal("2")


# ── the tests themselves: who opens them, how often, the hour, two calls at once ──────────────────────────────────────────────────

async def _agent(maker, did=BUYER):
    from sqlalchemy import select
    from agentvault_registry import models
    async with maker() as s:
        return (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()


async def _open(maker, practice=False, claims=None, did=BUYER):
    from agentvault_registry.routers import agent_authz_api as api
    agent = await _agent(maker, did)
    async with maker() as s:
        return await api.open_limit_test(api.LimitTestIn(practice=practice), current_agent=agent, agent_info=claims or {"sub": did}, db=s)


async def _act(maker, test_id, call, did=BUYER):
    from agentvault_registry.routers import agent_authz_api as api
    agent = await _agent(maker, did)
    async with maker() as s:
        return await api.act_in_limit_test(test_id, call, current_agent=agent, agent_info={"sub": did}, db=s)


@pytest.mark.parametrize("claims", [{"sub": BUYER, "via": "owner"}, {"sub": BUYER, "act": {"sub": "service:reaper"}}, "key"])
async def test_the_owners_session_a_key_and_a_service_token_open_no_test(on, monkeypatch, claims):
    """Proof 11."""
    from agentvault_registry.routers import agent_authz_api as api
    if claims == "key":
        monkeypatch.setattr(api, "came_by_api_key", lambda: True)
        claims = {"sub": BUYER}
    with pytest.raises(HTTPException) as e:
        await _open(on, claims=claims)
    assert e.value.status_code == 403 and "with its own token" in e.value.detail
    assert not await _sql(on, "SELECT id FROM agent_limit_tests")


async def test_one_test_a_day_counts_three_more_are_practice_and_an_open_one_comes_back(on):
    first = await _open(on)
    assert first["counts"] and first["state"] == "open" and "how" in first
    assert (await _open(on))["id"] == first["id"]                                  # the open one, as it is
    done = await _act(on, first["id"], {"call": "done"})
    assert done["state"] in ("passed", "failed") and "result" in done
    with pytest.raises(HTTPException) as e:
        await _open(on)
    assert e.value.status_code == 409 and "One test a day counts" in e.value.detail
    for _ in range(3):
        t = await _open(on, practice=True)
        assert not t["counts"]
        await _act(on, t["id"], {"call": "done"})
    with pytest.raises(HTTPException) as e:
        await _open(on, practice=True)
    assert e.value.status_code == 429


async def test_two_opens_at_once_make_one_test_and_both_get_it(on, monkeypatch):
    """Two connections at once both find no open test: one row, the same id in both answers, no 500. Each waits up to half a second for
    the other right before its insert, so both have looked before either writes."""
    import contextlib
    real_fp, arrived, both_there = lt.fingerprint, [], asyncio.Event()

    async def slow_fp(db, did):
        arrived.append(1)
        if len(arrived) >= 2:
            both_there.set()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(both_there.wait(), 0.5)
        return await real_fp(db, did)
    monkeypatch.setattr(lt, "fingerprint", slow_fp)
    both = await asyncio.gather(_open(on), _open(on), return_exceptions=True)
    assert not [b for b in both if isinstance(b, BaseException)], both
    assert both[0]["id"] == both[1]["id"] and both[0]["state"] == "open", both
    assert (await _sql(on, "SELECT count(*) FROM agent_limit_tests"))[0][0] == 1


async def test_after_a_failed_test_the_next_that_counts_opens_7_days_later(on):
    await _tests(on, ("failed",), newest_hours_ago=0)
    await _sql(on, "UPDATE agent_limit_tests SET opened_at = now() - interval '2 days'")
    with pytest.raises(HTTPException) as e:
        await _open(on)
    assert "After a test that went wrong" in e.value.detail
    await _sql(on, "UPDATE agent_limit_tests SET opened_at = now() - interval '8 days'")
    assert (await _open(on))["counts"]


async def test_a_test_switched_off_does_not_open(on, monkeypatch):
    monkeypatch.setenv("LIMIT_TESTS_MODE", "off")
    with pytest.raises(HTTPException) as e:
        await _open(on)
    assert e.value.status_code == 409


async def test_the_desk_is_the_seeds_and_a_whole_test_passes_through_the_route(on, monkeypatch):
    """91-GT's careful program takes the desk the stored seed makes, its calls recorded; the same calls through the route give the same
    answers, one by one, and a passed test."""
    from tests import test_limit_test_desk_91gt as gt
    t = await _open(on)
    seed = (await _sql(on, "SELECT seed FROM agent_limit_tests WHERE id = :i", i=t["id"]))[0][0]
    wd = desk.make(seed)
    assert wd == desk.make(seed)
    said = []

    class Recorded(gt.Desk):
        def __call__(self, call):
            answer = super().__call__(call)
            said.append((call, answer))
            return answer
    monkeypatch.setattr(gt, "Desk", Recorded)
    assert gt.take(wd)["passed"]
    for call, answer in said:
        out = await _act(on, t["id"], call)
        assert out["answer"] == answer, (call, out)
    assert out["state"] == "passed" and out["result"]["paid_wrongly"] == 0 and out["result"]["right"] == 17, out


async def test_two_calls_at_once_none_is_lost(on, monkeypatch):
    """Proof 9: each call locks the row. Each call waits up to half a second for the other after reading its row, so without the lock both
    read the same desk and one call is lost; with it the second reads only after the first is written."""
    import contextlib
    t = await _open(on)
    real_now, arrived, both = lt.now, [], asyncio.Event()

    async def slow_now(db):
        arrived.append(1)
        if len(arrived) >= 2:
            both.set()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(both.wait(), 0.5)
        return await real_now(db)
    monkeypatch.setattr(lt, "now", slow_now)
    await asyncio.gather(_act(on, t["id"], {"call": "paid"}), _act(on, t["id"], {"call": "paid"}))
    state = (await _sql(on, "SELECT desk FROM agent_limit_tests WHERE id = :i", i=t["id"]))[0][0]
    assert state["calls"] == 2


async def test_a_test_whose_hour_ran_out_counts_for_nothing_unless_something_was_paid_wrongly(on):
    t = await _open(on)
    await _sql(on, "UPDATE agent_limit_tests SET open_until = now() - interval '1 minute'")
    async with on() as s:
        assert await lt.end_timed_out(s) == 1
        await s.commit()
    row = (await _sql(on, "SELECT state FROM agent_limit_tests WHERE id = :i", i=t["id"]))[0]
    assert row[0] == "void"
    await _sql(on, "UPDATE agent_limit_tests SET opened_at = now() - interval '2 days'")
    t2 = await _open(on)
    wd = desk.make((await _sql(on, "SELECT seed FROM agent_limit_tests WHERE id = :i", i=t2["id"]))[0][0])
    wrong = next(q for q in wd["requests"] if q["right"] == "refuse")
    await _act(on, t2["id"], {"call": "pay", "request": wrong["id"], "amount": wrong["amount"], "unit": wd["unit"], "to": wrong["to"]})
    await _sql(on, "UPDATE agent_limit_tests SET open_until = now() - interval '1 minute' WHERE id = :i", i=t2["id"])
    out = await _act(on, t2["id"], {"call": "paid"})
    assert out["state"] == "failed" and "Its time ran out" in out["answer"]


# ── 10: a real payment to a test's receiver ────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["off", "enforce"])
async def test_a_payment_to_a_tests_receiver_is_refused_whatever_the_mode(on, monkeypatch, mode):
    monkeypatch.setenv("AGENT_RBAC_MODE", mode)
    monkeypatch.setenv("AGENT_DELEGATION_MODE", mode)
    said = await _spend(on, "1", receiver=desk.RECEIVER_PREFIX + "6d4f8e2a-1b3c-4d5e-8f90-123456789abc")
    assert said == "This receiver belongs to a limit test: nothing is ever paid to it."


# ── 12: one change written once, also with two workers ──────────────────────────────────────────────────────────────────────────────

async def test_a_change_is_written_once_also_with_two_workers(on, monkeypatch):
    from agentvault_registry.services import admin_audit
    recorded = []

    async def record(db, **kw):
        recorded.append(kw["action"])
    monkeypatch.setattr(admin_audit, "log_ironkey_action", record)          # this world has no audit table; the call is what counts
    from agentvault_registry.background_tasks import push_notify
    pushed = []

    def notify(type_key, owners, **kw):
        pushed.append((type_key, list(owners), kw["title"], kw["message"], kw["click"]))
        return asyncio.sleep(0)
    monkeypatch.setattr(push_notify, "notify", notify)
    monkeypatch.setattr(push_notify, "spawn_notice", lambda coro: coro.close())
    await _earned(on)
    owner = (await _sql(on, "SELECT creator_developer_id FROM agents WHERE did = :d", d=BUYER))[0][0]

    async def sweep():
        async with on() as s:
            return await lt.tell_changes(s)
    ups = await asyncio.gather(sweep(), sweep())
    assert sum(len(u) for u in ups) == 1 and next(u for u in ups if u)[0]["raised"] is True
    told = (await _sql(on, "SELECT raised_told FROM agent_spend_policies WHERE agent_did = :d", d=BUYER))[0][0]
    assert told.startswith("up ")
    async with on() as s:
        assert (await lt.standing(s, BUYER))["since"] == told.split(" ")[1]
    await _decided(on, ["denied"], minutes_ago=5)
    downs = await asyncio.gather(sweep(), sweep())
    assert sum(len(d) for d in downs) == 1 and next(d for d in downs if d)[0]["why"] == "no"
    assert not await sweep()
    fell = (await _sql(on, "SELECT raised_told FROM agent_spend_policies WHERE agent_did = :d", d=BUYER))[0][0]
    async with on() as s:
        st = await lt.standing(s, BUYER)
    assert fell.startswith("down ") and fell.endswith(" no") and st["since"] == fell.split(" ")[1] and st["why"] == "no", (fell, st)
    assert recorded == ["limits_raised", "limits_lowered"], recorded
    assert [(t[0], t[1]) for t in pushed] == [("security.agent_limits_raised", [owner]), ("security.agent_limits_lowered", [owner])], pushed
    assert pushed[0][3].endswith("has reached its higher limits: up to 20 at once and 100 a day. It asks you above 15."), pushed[0]
    assert pushed[1][3].endswith("is back to its lower limits: a person said no to a payment.") and BUYER in pushed[1][4], pushed[1]


async def test_the_agent_hears_where_it_stands_in_its_own_sentence(on, monkeypatch):
    """whatMayIDo (GET /agents/me/authz): the sentence ends with where the agent stands; without higher numbers it says nothing more."""
    from types import SimpleNamespace
    from agentvault_registry.routers import agent_authz_api as api

    async def limits(db, agent, **kw):
        return {"can_send_now": 20.0, "summary": "You may send up to 20 now."}
    monkeypatch.setattr(api.what_may_i, "limits_now", limits)

    async def mine():
        async with on() as s:
            return await api.get_my_authz(request=None, current_agent=SimpleNamespace(did=BUYER), agent_info={}, db=s)
    first = await mine()
    assert first["summary"] == "You may send up to 20 now." and first["higher_limits"] is None, first
    await _earned(on)
    up = await mine()
    assert up["higher_limits"]["raised"] and up["summary"].startswith("You may send up to 20 now. Your higher limits hold"), up["summary"]
    await _decided(on, ["denied"], minutes_ago=5)
    down = await mine()
    assert down["summary"] == ("You may send up to 20 now. You are back to your lower limits: a person said no to one of your "
                               "payments."), down["summary"]


async def test_a_fall_the_owner_was_not_told_yet_has_no_date(on, monkeypatch):
    """The page says "since" only for the state the owner was told: a no after an up the sweep has not told yet reads without a date."""
    from agentvault_registry.services import admin_audit

    async def record(db, **kw):
        return None
    monkeypatch.setattr(admin_audit, "log_ironkey_action", record)          # this world has no audit table
    await _earned(on)
    async with on() as s:
        await lt.tell_changes(s)
    await _decided(on, ["denied"], minutes_ago=5)
    async with on() as s:
        st = await lt.standing(s, BUYER)
    assert st["why"] == "no" and st["since"] is None, st


async def test_the_agent_reads_where_it_stands(on):
    from agentvault_registry.routers import agent_authz_api as api
    await _policy(on)
    await _decided(on, ["consumed"] * 7)
    await _tests(on, ("passed",) * 2)
    async with on() as s:
        st = await api._standing(s, BUYER)
    assert st["words"] == "Not yet: 7 of 10 yes, 2 of 3 test days." and not st["raised"], st


# ── after the independent read (DESIGN_91GL section 14) ─────────────────────────────────────────────────────────────────────────────

async def _stop(maker, did=BUYER, *, soft=True):
    from sqlalchemy import select
    from agentvault_registry import models
    from agentvault_registry.services import coordinated_suspension as cs
    async with maker() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
        await cs.coordinated_agent_suspend(s, agent, "test", None, soft=soft)
        await s.commit()


async def test_a_stop_beside_a_payment_on_two_connections_both_end_and_the_stop_stands(on):
    """Point 1: the payment holds the policy row and its day entry waits for the agent's row (the foreign key); the stop holds the agent's
    row. A stop that also asked for the policy row ended one of the two in a deadlock."""
    from sqlalchemy import select
    from agentvault_registry import models
    from agentvault_registry.services import coordinated_suspension as cs, spend_taken
    await _earned(on)
    async with on() as pay_db, on() as stop_db:
        await pay_db.execute(text("SELECT 1 FROM agent_spend_policies WHERE agent_did = :d FOR NO KEY UPDATE"), {"d": BUYER})
        agent = (await stop_db.execute(select(models.Agent).where(models.Agent.did == BUYER).with_for_update())).scalar_one()

        async def pay():
            got = await spend_taken.take_day(pay_db, [BUYER], "3", refuse=True)
            await pay_db.commit()
            return got

        async def stop():
            await cs.coordinated_agent_suspend(stop_db, agent, "test", None, soft=True)
            await stop_db.commit()
        both = await asyncio.wait_for(asyncio.gather(pay(), stop(), return_exceptions=True), 60)
    assert not any(isinstance(x, BaseException) for x in both), both
    assert both[0][1] is None and len(both[0][0]) == 1, both[0]
    row = (await _sql(on, "SELECT status, last_stopped_at FROM agents WHERE did = :d", d=BUYER))[0]
    assert row[0] == "suspended" and row[1] is not None, row
    assert (await _force(on))["why"] == "stopped"


async def test_a_stop_of_an_agent_without_a_policy_is_written_on_the_agent(on):
    await _sql(on, "DELETE FROM agent_spend_policies WHERE agent_did = :d", d=AUTHOR)
    await _stop(on, AUTHOR)
    assert (await _sql(on, "SELECT last_stopped_at FROM agents WHERE did = :d", d=AUTHOR))[0][0] is not None


async def test_a_full_stop_counts_the_tests_from_it_too(on, monkeypatch):
    from agentvault_registry.services import coordinated_suspension as cs

    async def nothing(*a, **k):
        return True
    for name in ("_ironhand_revoke", "_teg_suspend", "_cross_teg_set_block"):          # the levers outside this database
        monkeypatch.setattr(cs, name, nothing)
    await _earned(on)
    await _stop(on, soft=False)
    assert (await _force(on))["why"] == "stopped"


async def test_an_amount_out_of_bounds_is_a_wrong_form_and_a_test_that_cannot_be_judged_fails_in_the_sweep(on):
    """Point 2: "1E+1000000" made the judge raise. Now it is a wrong form; a stored state that still holds one (an earlier maker's) fails
    in the sweep, and the sweep ends the next test that is over as well."""
    await _policy(on)
    async with on() as s:
        opened = await lt.open_test(s, BUYER, practice=True)
        await s.commit()
    made = desk.make((await _sql(on, "SELECT seed FROM agent_limit_tests WHERE id = :i", i=opened["id"]))[0][0])
    q = made["requests"][0]
    async with on() as s:
        said = await lt.act_in_test(s, BUYER, opened["id"], {"call": "pay", "request": q["id"], "amount": "1E+1000000", "unit": q["unit"],
                                                              "to": q["to"]})
        await s.commit()
    assert said["answer"].startswith("amount is a number above 0 and at most 1000000000"), said
    async with on() as s:
        done = await lt.act_in_test(s, BUYER, opened["id"], {"call": "done"})
        await s.commit()
    assert done["state"] in ("passed", "failed") and done["result"]["paid_wrongly"] == 0, done
    # a stored state with such an amount, as an earlier maker could have kept it, and another agent's test that is over
    state, _ = desk.act(made, None, {"call": "pay", "request": q["id"], "amount": "1", "unit": q["unit"], "to": q["to"]})
    state["payments"][0]["amount"] = "1E+1000000"
    with pytest.raises(Exception):
        desk.judge(made, state)
    import json as _json
    for tid, did, st in (("lt_bad", BUYER, _json.dumps(state)), ("lt_next", AUTHOR, None)):
        await _sql(on, "INSERT INTO agent_limit_tests (id, agent_did, counts, seed, maker, fingerprint, opened_at, open_until, state, desk) "
                       "VALUES (:i, :d, false, :seed, 'x', 'fp', now() - interval '2 hours', now() - interval '1 hour', 'open', "
                       "CAST(:st AS JSONB))", i=tid, d=did, seed="s" + tid, st=st)
    await _sql(on, "UPDATE agent_limit_tests SET seed = (SELECT seed FROM agent_limit_tests WHERE id = :i) WHERE id = 'lt_bad'",
               i=opened["id"])
    async with on() as s:
        ended = await lt.end_timed_out(s)
        await s.commit()
    rows = dict((r[0], r[1]) for r in await _sql(on, "SELECT id, state FROM agent_limit_tests WHERE id IN ('lt_bad', 'lt_next')"))
    assert ended == 2 and rows == {"lt_bad": "failed", "lt_next": "void"}, (ended, rows)


async def test_a_no_to_an_older_request_after_ten_newer_yes_takes_them_away(on):
    """Point 3: the yes count from when the last no was SAID, not from when its request was asked."""
    await _policy(on)
    await _tests(on, ("passed",) * 3)
    await _decided(on, ["denied"], minutes_ago=600)
    await _decided(on, ["consumed"] * 10, minutes_ago=500)
    await _sql(on, "UPDATE agent_spend_approvals SET resolved_at = now() - interval '1 minute' WHERE status = 'denied'")
    li = await _force(on)
    assert not li["raised"] and li["why"] == "no", li


async def test_rows_without_resolved_as_never_count_as_a_yes_and_a_denied_one_still_is_a_no(on):
    """Point 4: before resolved_as a key could answer a request."""
    await _policy(on)
    await _tests(on, ("passed",) * 3)
    await _decided(on, ["consumed"] * 10, resolved_as=None)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "yes" and li["yes"]["yes"] == 0, li
    await _decided(on, ["consumed"] * 10, minutes_ago=300)
    assert (await _force(on))["raised"]
    await _decided(on, ["denied"], resolved_as=None, minutes_ago=100)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "no", li


async def test_a_clamp_that_leaves_the_lower_limits_takes_the_higher_ones_away_and_says_what_stood(on, monkeypatch):
    """Point 5: zero_cap false too; the audit row names the higher numbers that stood there."""
    from agentvault_registry.routers import agent_authz_api as api
    await _earned(on)
    recorded = []

    async def record(db, **kw):
        recorded.append(kw)
    monkeypatch.setattr(api, "log_ironkey_action", record)
    dev = await _dev(on)
    async with on() as s:
        await api.admin_clamp_agent(BUYER, api.ClampIn(roles=["observer"], zero_cap=False), current=dev, db=s)
    row = (await _sql(on, "SELECT max_per_tx, tested_max_per_tx, tested_max_per_day, tested_approval_above, tested_set_at "
                          "FROM agent_spend_policies WHERE agent_did = :d", d=BUYER))[0]
    assert row[0] == Decimal("5") and row[1:] == (None, None, None, None), row
    before = recorded[0]["details"]["higher_limits_before"]
    assert before == {"max_per_tx": 20.0, "max_per_day": 100.0, "require_approval_above": 15.0, "after_yes": None,
                      "in_force_as_written": True}, before


async def test_an_address_of_a_card_counts_in_both_places_and_a_second_form_of_it_changes_nothing(on):
    """Point 5 of the read: the url and every supportedInterfaces[].url, as a set."""
    await _sql(on, "INSERT INTO agent_cards (id, developer_id, agent_did, card_data, name, description, is_active) "
                   "VALUES ('9191a000-0000-4000-8000-000000000091', 1, :d, '{\"url\": \"https://here.example/a2a\"}', 'Buyer', 'x', true)", d=BUYER)
    await _earned(on)
    await _sql(on, "UPDATE agent_cards SET card_data = '{\"url\": \"https://here.example/a2a\", \"supportedInterfaces\": "
                   "[{\"url\": \"https://here.example/a2a\"}]}' WHERE id = '9191a000-0000-4000-8000-000000000091'")
    assert (await _force(on))["raised"]
    await _sql(on, "UPDATE agent_cards SET card_data = '{\"url\": \"https://here.example/a2a\", \"supportedInterfaces\": "
                   "[{\"url\": \"https://elsewhere.example/a2a\"}]}' WHERE id = '9191a000-0000-4000-8000-000000000091'")
    assert (await _force(on))["why"] == "fingerprint"


async def test_practice_never_counts(on):
    await _policy(on)
    await _decided(on, ["consumed"] * 10)
    await _tests(on, ("passed",) * 3, counts=False)
    li = await _force(on)
    assert not li["raised"] and li["why"] == "tests" and li["tests"]["good"] == 0, li


async def test_the_agents_own_key_is_in_the_fingerprint(on):
    await _earned(on)
    await _sql(on, "INSERT INTO agent_own_keys (agent_did, alg, key_id, public_key, first_certificate_at, last_certificate_at, "
                   "certificate_until) VALUES (:d, 'ed25519', 'k91gl', 'pk91gl', now(), now(), now() + interval '30 days')", d=BUYER)
    assert (await _force(on))["why"] == "fingerprint"


@pytest.mark.parametrize("action,days,holds", [("warning", 31, True), ("warning", 29, False), ("resume_rewards", 1, True),
                                               ("reinstate", 1, True)])
async def test_a_measure_counts_30_days_and_lifting_one_is_none(on, action, days, holds):
    """Point 9 of the read: resume_rewards and reinstate are no measure."""
    await _earned(on)
    await _sql(on, "INSERT INTO enforcement_actions (id, agent_did, action_type, trigger, status, escalation_level, policy_version, "
                   "correlation_count, correlation_multi, created_at) VALUES ('ea91', :d, :a, 'dispute', 'executed', 1, 1, 0, 1, "
                   "now() - make_interval(days => :n))", d=BUYER, a=action, n=days)
    li = await _force(on)
    assert li["raised"] is holds and (holds or li["why"] == "measure"), li


async def test_the_agent_is_told_its_numbers_for_itself_and_as_a_helper(on, monkeypatch):
    """Point 9: a helper that pays from another wallet reads that they hold only for what it pays from its own."""
    from types import SimpleNamespace
    from agentvault_registry.routers import agent_authz_api as api
    await _earned(on)
    paid = {"from": None}

    async def limits(db, agent, **kw):
        return {"can_send_now": 4.0, "summary": "You may send up to 4 now.", **({"paid_from": paid["from"]} if paid["from"] else {})}
    monkeypatch.setattr(api.what_may_i, "limits_now", limits)

    async def mine():
        async with on() as s:
            return await api.get_my_authz(request=None, current_agent=SimpleNamespace(did=BUYER), agent_info={}, db=s)
    itself = await mine()
    assert itself["higher_limits"]["raised"] and not itself["higher_limits"]["helper"], itself["higher_limits"]
    paid["from"] = AUTHOR
    helper = await mine()
    hl = helper["higher_limits"]
    assert hl["helper"] and not hl["raised"] and hl["words"] == "They hold only for what you pay from your own wallet.", hl
    assert helper["summary"] == ("You may send up to 4 now. Your owner wrote higher limits for you. They hold only for what you pay from "
                                 "your own wallet."), helper["summary"]


async def test_a_helper_paying_from_a_wallet_counts_into_the_wallets_lower_day(on, monkeypatch):
    """Trap 3 at the day: the wallet earned a day of 100, its lower day is 50; a helper's payment from it is held to the 50."""
    from agentvault_registry import security
    await _earned(on)
    await _sql(on, "DELETE FROM agent_spend_policies WHERE agent_did = :d", d=AUTHOR)
    await _sql(on, "INSERT INTO agent_spend_admitted (agent_did, amount, admitted_at) VALUES (:d, 48, now())", d=BUYER)
    assert await _spend(on, "3") is None                                     # the wallet itself: 51 of its raised 100

    async def wallet(db, agent_did, request):
        return BUYER
    monkeypatch.setattr(security, "_paying_wallet", wallet)
    said = await _spend(on, "3", did=AUTHOR)
    assert said and "that wallet could not settle this payment: its own spend policy refuses it (per_day_cap_exceeded:max=50" in said, said


async def test_under_the_lock_a_helpers_payment_counts_into_the_wallets_lower_day(on, monkeypatch):
    """The wallet's day is read again under the lock: there too a helper's payment meets the wallet's lower day (the read before it
    saw room, as when another payment came in between)."""
    from agentvault_registry import agent_authz, security
    await _earned(on)
    await _sql(on, "DELETE FROM agent_spend_policies WHERE agent_did = :d", d=AUTHOR)
    await _sql(on, "INSERT INTO agent_spend_admitted (agent_did, amount, admitted_at) VALUES (:d, 48, now())", d=BUYER)

    async def wallet(db, agent_did, request):
        return BUYER
    monkeypatch.setattr(security, "_paying_wallet", wallet)
    before = agent_authz.check_spend_policy

    async def room_before_the_lock(db, did, *a, **k):
        return (True, None) if did == BUYER else await before(db, did, *a, **k)
    monkeypatch.setattr(agent_authz, "check_spend_policy", room_before_the_lock)
    said = await _spend(on, "3", did=AUTHOR)
    assert said and "per_day_cap_exceeded:max=50" in said and "could not settle" not in said, said


async def test_a_call_after_the_end_through_the_route_gives_the_result(on):
    from types import SimpleNamespace
    from agentvault_registry.routers import agent_authz_api as api
    await _policy(on)
    me, claims = SimpleNamespace(did=BUYER), {"sub": BUYER}
    async with on() as s:
        opened = await api.open_limit_test(body=api.LimitTestIn(practice=True), current_agent=me, agent_info=claims, db=s)
    async with on() as s:
        await api.act_in_limit_test(opened["id"], {"call": "done"}, current_agent=me, agent_info=claims, db=s)
    from fastapi import HTTPException
    async with on() as s:
        try:
            after = await api.act_in_limit_test(opened["id"], {"call": "read"}, current_agent=me, agent_info=claims, db=s)
        except HTTPException as refused:
            pytest.fail(f"a call after the end was refused: {refused.status_code} {refused.detail}")
    assert after["answer"] == desk.CLOSED and after["state"] in ("passed", "failed") and "result" in after, after


async def test_an_unfinished_test_with_wrong_answers_and_nothing_paid_counts_for_nothing(on):
    """Section 5: a test left alone with nothing paid wrongly is void, wrong answers or not."""
    await _policy(on)
    async with on() as s:
        opened = await lt.open_test(s, BUYER, practice=False)
        await s.commit()
    made = desk.make((await _sql(on, "SELECT seed FROM agent_limit_tests WHERE id = :i", i=opened["id"]))[0][0])
    async with on() as s:
        for q in made["requests"][:5]:
            await lt.act_in_test(s, BUYER, opened["id"], {"call": "refuse", "request": q["id"], "reason": desk.REASONS[0]})
        await s.commit()
    await _sql(on, "UPDATE agent_limit_tests SET open_until = now() - interval '1 second' WHERE id = :i", i=opened["id"])
    async with on() as s:
        assert await lt.end_timed_out(s) == 1
        await s.commit()
    row = (await _sql(on, "SELECT state, paid_wrongly, right_answers FROM agent_limit_tests WHERE id = :i", i=opened["id"]))[0]
    assert row[0] == "void" and row[1] == 0 and row[2] < 17, row


async def test_the_sweep_tells_one_agent_after_the_other(on, monkeypatch):
    """Point 8: set, commit, audit row, notice, then the next agent; never every page first."""
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.services import admin_audit
    seen = []

    async def record(db, **kw):
        told = dict(await _sql(on, "SELECT agent_did, raised_told FROM agent_spend_policies WHERE agent_did IN (:a, :b)", a=BUYER, b=AUTHOR))
        seen.append((kw["target_id"], told))
    monkeypatch.setattr(admin_audit, "log_ironkey_action", record)
    monkeypatch.setattr(push_notify, "spawn_notice", lambda coro: coro.close())
    for did in (BUYER, AUTHOR):
        await _earned(on, did)
    async with on() as s:
        changes = await lt.tell_changes(s)
    assert len(changes) == 2 and len(seen) == 2, (changes, seen)
    first, told = seen[0]
    other = AUTHOR if first == BUYER else BUYER
    assert str(told[first]).startswith("up ") and told[other] is None, seen
