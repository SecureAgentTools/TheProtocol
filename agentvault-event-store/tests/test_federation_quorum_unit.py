"""V0685 85-WI part D (D6-583): the federation weight quorum compares the power cast with a baseline in ONE unit.

A federation vote carries ve-power (sqrt of a stake, times the lock's remaining share, times the voter's trust weight,
0 to 1). The baseline the quorum was measured against was the raw SUM of every staked balance: stake, not its square
root. With five stakers holding 1,750 between them the 20% quorum asked for 350, and the most the five could ever cast
is 90, so a proposal on such a frame could not reach quorum however many of them voted. A frame with no stake was held
to a different rule altogether (three voters).

The baseline is now sum(sqrt(staked_balance)) over the real balances projection (QUORUM_BASELINE_SQL), the one rule
(quorum_outcome) applies to every frame, and a baseline that cannot be read refuses the tally instead of reading as zero.

Integration test of the REAL service (src/services/federation_governance.py: cast_federation_vote, tally_federation_proposal)
on a THROWAWAY database from DATABASE_URL, each case inside its own schema, dropped at the end. The balances table is the
real DDL out of src/migrations/materialized_balances.sql; the proposal, vote and operator tables are the real models'.

  1. five stakers hold 625, 400, 400, 225 and 100: the baseline reads 90 (the sum of their square roots), the 20% quorum is
     18; most of the power voting meets it (all five casting their full power cast exactly the baseline), a little does
     not, and the edge is inclusive (18 meets, 17 does not); the proposal's own quorum percent is used;
  2. a frame with no stake (no rows, or only liquid balances) has no baseline, so its quorum cannot be met whatever is cast:
     the proposal fails, with the power cast and the zero baseline in the answer; no voter count is asked either way;
  3. the baseline is the square roots, not the sum: sqrt of 2 is read to its digits, an account with nothing staked
     adds nothing, and a negative staked balance cannot break the read;
  4. FEDGOV_NETWORK_POWER_BASELINE names a number in the same unit and wins; a value that is not a number is ignored;
  5. a baseline that cannot be read (the table is gone) refuses the tally and leaves the proposal open to be tallied
     again; it is never read as zero, which would meet any quorum.

Run:  python tests/test_federation_quorum_unit.py   (DATABASE_URL names a throwaway Postgres, postgresql+asyncpg://;
the store's requirements installed, as for test_supply_cut.py)
The scenarios are named case_* so a whole-directory pytest run collects none of them; this file is its own runner,
as test_lockdown_table.py is. Exits non-zero on any failure.
"""
import asyncio
import os
import re
import sys
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.database.connection import Base  # noqa: E402
from src.models.federation_governance import FederationProposal, FederationVote  # noqa: E402
from src.models.federation_operator import FederationOperator  # noqa: E402
from src.services import federation_governance as fg  # noqa: E402

URL = os.environ.get("DATABASE_URL", "")
DSN = re.sub(r"^postgresql(\+\w+)?://", "postgresql+asyncpg://", URL)
BALANCES_DDL = re.search(r"CREATE TABLE IF NOT EXISTS materialized_balances \(.*?\n\);",
                         (ROOT / "src" / "migrations" / "materialized_balances.sql").read_text(), re.S).group(0)
ORIGIN = {"operator": "origin", "auth_type": "internal"}
OWN = "frame.test"

# five stakers: sqrt = 25 + 20 + 20 + 15 + 10 = 90; the raw sum is 1,750
STAKES = {"did:s1": 625, "did:s2": 400, "did:s3": 400, "did:s4": 225, "did:s5": 100}
BASELINE = 90.0


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _with_store(body, stakes=None, liquid_only=None, with_balances=True):
    schema = f"fq_{uuid.uuid4().hex[:10]}"
    admin = create_async_engine(DSN)
    async with admin.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_async_engine(DSN, connect_args={"server_settings": {"search_path": schema}})
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(
                c, tables=[FederationProposal.__table__, FederationVote.__table__, FederationOperator.__table__]))
            if with_balances:
                await conn.execute(text(BALANCES_DDL))
        async with maker() as db:
            for did, staked in (stakes or {}).items():
                await db.execute(text("INSERT INTO materialized_balances (agent_did, liquid_balance, staked_balance) "
                                      "VALUES (:d, 10, :s)"), {"d": did, "s": staked})
            for did, liquid in (liquid_only or {}).items():
                await db.execute(text("INSERT INTO materialized_balances (agent_did, liquid_balance) VALUES (:d, :l)"),
                                 {"d": did, "l": liquid})
            await db.commit()
        return await body(maker, engine)
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


async def _proposal(maker, quorum_percent=20.0, min_registries=2, pass_percent=66.0):
    async with maker() as db:
        p = FederationProposal(
            id=uuid.uuid4(), title="t", description="d", proposal_type="federation_policy_change", status="VOTING",
            origin_registry_id="origin", proposer_operator_name="op", duration_seconds=3600,
            end_timestamp=datetime.now(timezone.utc) + timedelta(hours=1), quorum_percent=quorum_percent,
            min_registries=min_registries, pass_percent=pass_percent)
        db.add(p)
        await db.commit()
        return p.id


async def _votes(maker, pid, powers, registries=None, favor=True):
    """Votes of the given ve-power from the given registries (one per vote unless named), as a voting registry sends them
    through cast_federation_vote with its own authority (trust weight 1.0)."""
    registries = registries or [f"registry:r{i}/R" for i in range(len(powers))]
    for i, (power, reg) in enumerate(zip(powers, registries)):
        async with maker() as db:
            await fg.cast_federation_vote(db, pid, f"did:v{i}", reg, favor, power, None, auth_context=ORIGIN, own_domain=OWN)


async def _tally(maker, pid):
    async with maker() as db:
        return await fg.tally_federation_proposal(db, pid)


async def _status(maker, pid):
    async with maker() as db:
        return (await db.get(FederationProposal, pid)).status


# 1 ---------------------------------------------------------------------------------------------------------------

def case_most_of_the_power_voting_meets_the_quorum_and_a_little_does_not():
    async def body(maker, engine):
        # the baseline is what the five could cast at full weight, in the votes' own unit
        async with maker() as db:
            assert float((await db.execute(text(fg.QUORUM_BASELINE_SQL))).scalar()) == BASELINE
        # (a) 20 of 90 voting, from two registries: over the 18 the quorum asks for
        pid = await _proposal(maker)
        await _votes(maker, pid, [15, 5])
        out = await _tally(maker, pid)
        assert out["quorum_baseline_power"] == BASELINE and out["quorum_required_power"] == 18.0, out
        assert out["quorum_met"] is True and out["status"] == "PASSED", out
        # (b) 5 of 90 voting: well under it
        pid = await _proposal(maker)
        await _votes(maker, pid, [3, 2])
        out = await _tally(maker, pid)
        assert out["quorum_met"] is False and out["status"] == "FAILED" and out["quorum_required_power"] == 18.0, out
        # (c) the edge is inclusive: 18 meets it, 17 does not
        pid = await _proposal(maker)
        await _votes(maker, pid, [10, 8])
        assert (await _tally(maker, pid))["quorum_met"] is True
        pid = await _proposal(maker)
        await _votes(maker, pid, [10, 7])
        assert (await _tally(maker, pid))["quorum_met"] is False
        # (d) all five stakers casting their full power (25, 20, 20, 15, 10) cast exactly the baseline
        pid = await _proposal(maker)
        await _votes(maker, pid, [25, 20, 20, 15, 10], ["registry:a/A", "registry:a/A", "registry:b/B", "registry:b/B", "registry:b/B"])
        out = await _tally(maker, pid)
        assert out["votes_for"] == 90 == out["quorum_baseline_power"], out
        assert out["quorum_met"] is True and out["status"] == "PASSED", out
        # (e) the proposal's own percentage is the one used: 50% of 90 is 45
        pid = await _proposal(maker, quorum_percent=50.0)
        await _votes(maker, pid, [30, 14])
        out = await _tally(maker, pid)
        assert out["quorum_required_power"] == 45.0 and out["quorum_met"] is False, out
        pid = await _proposal(maker, quorum_percent=50.0)
        await _votes(maker, pid, [30, 15])
        assert (await _tally(maker, pid))["quorum_met"] is True
    _run(_with_store(body, stakes=STAKES))


# 2 ---------------------------------------------------------------------------------------------------------------

def case_a_frame_with_no_stake_cannot_meet_its_quorum_whatever_is_cast():
    async def body(maker, engine):
        # two voters from two registries, all for: power was cast, there is no baseline to measure it against
        pid = await _proposal(maker)
        await _votes(maker, pid, [1, 1])
        out = await _tally(maker, pid)
        assert out["quorum_baseline_power"] == 0.0 and out["quorum_required_power"] == 0.0, out
        assert out["quorum_met"] is False and out["status"] == "FAILED" and out["total_voters"] == 2, out
        # a great deal of power cast changes nothing: the rule has no voter count and no cast power outweighs a zero baseline
        pid = await _proposal(maker)
        await _votes(maker, pid, [1000, 1000, 1000, 1000])
        out = await _tally(maker, pid)
        assert out["quorum_met"] is False and out["status"] == "FAILED" and out["total_voters"] == 4, out
        # the vote against fails the same way, and so does no vote at all
        pid = await _proposal(maker)
        await _votes(maker, pid, [1, 1], favor=False)
        out = await _tally(maker, pid)
        assert out["quorum_met"] is False and out["status"] == "FAILED", out
        pid = await _proposal(maker)
        out = await _tally(maker, pid)
        assert out["quorum_met"] is False and out["status"] == "FAILED" and out["total_voters"] == 0, out
        # an override that is not a usable number (zero, negative) leaves the same frame on its real baseline: still none
        old = os.environ.get("FEDGOV_NETWORK_POWER_BASELINE")
        try:
            for bad in ("0", "-5", "nan", "inf"):
                os.environ["FEDGOV_NETWORK_POWER_BASELINE"] = bad
                pid = await _proposal(maker)
                await _votes(maker, pid, [3, 3])
                out = await _tally(maker, pid)
                assert out["quorum_baseline_power"] == 0.0 and out["quorum_met"] is False, (bad, out)
        finally:
            if old is None:
                os.environ.pop("FEDGOV_NETWORK_POWER_BASELINE", None)
            else:
                os.environ["FEDGOV_NETWORK_POWER_BASELINE"] = old
    _run(_with_store(body))
    # accounts that hold liquid units and nothing staked are no stake either
    _run(_with_store(body, liquid_only={"did:l1": 500, "did:l2": 250}))


def case_the_pure_rule_has_no_cast_power_that_outweighs_a_zero_baseline():
    quorum_outcome = fg.quorum_outcome
    for power in (0, 0.0001, 1, 90, 1e9):
        assert quorum_outcome(power, 0, 20.0)["quorum_met"] is False, power
        assert quorum_outcome(power, 0.0, 100.0)["quorum_met"] is False, power
    assert quorum_outcome(18, 90, 20.0) == {"required_power": 18.0, "quorum_met": True}
    assert quorum_outcome(17.99, 90, 20.0)["quorum_met"] is False
    assert quorum_outcome(0, 90, 0.0)["quorum_met"] is False      # a zero requirement is still not met by no power cast
    assert quorum_outcome(0.5, 90, 0.0)["quorum_met"] is True


# 3 ---------------------------------------------------------------------------------------------------------------

def case_the_baseline_is_the_square_roots_and_a_bad_row_cannot_break_the_read():
    async def body(maker, engine):
        async with maker() as db:
            got = float((await db.execute(text(fg.QUORUM_BASELINE_SQL))).scalar())
        assert abs(got - 2 ** 0.5) < 1e-9, got          # one stake of 2: sqrt(2), not 2
        async with maker() as db:
            await db.execute(text("INSERT INTO materialized_balances (agent_did, staked_balance) VALUES ('did:zero', 0)"))
            await db.execute(text("INSERT INTO materialized_balances (agent_did, staked_balance) VALUES ('did:neg', -5)"))
            await db.commit()
            got = float((await db.execute(text(fg.QUORUM_BASELINE_SQL))).scalar())
        assert abs(got - 2 ** 0.5) < 1e-9, got          # the empty and the negative account add nothing and do not raise
    _run(_with_store(body, stakes={"did:s1": 2}))


# 4 ---------------------------------------------------------------------------------------------------------------

def case_the_override_is_in_the_votes_unit_and_wins_and_a_bad_one_is_ignored():
    async def body(maker, engine):
        old = os.environ.get("FEDGOV_NETWORK_POWER_BASELINE")
        try:
            os.environ["FEDGOV_NETWORK_POWER_BASELINE"] = "50"
            pid = await _proposal(maker)
            await _votes(maker, pid, [6, 5])
            out = await _tally(maker, pid)
            assert out["quorum_baseline_power"] == 50.0 and out["quorum_required_power"] == 10.0, out
            assert out["quorum_met"] is True, out
            os.environ["FEDGOV_NETWORK_POWER_BASELINE"] = "not-a-number"
            pid = await _proposal(maker)
            await _votes(maker, pid, [6, 5])
            out = await _tally(maker, pid)
            assert out["quorum_baseline_power"] == BASELINE and out["quorum_met"] is False, out
        finally:
            if old is None:
                os.environ.pop("FEDGOV_NETWORK_POWER_BASELINE", None)
            else:
                os.environ["FEDGOV_NETWORK_POWER_BASELINE"] = old
    _run(_with_store(body, stakes=STAKES))


# 5 ---------------------------------------------------------------------------------------------------------------

def case_a_baseline_that_cannot_be_read_refuses_the_tally_and_leaves_the_proposal_open():
    async def body(maker, engine):
        pid = await _proposal(maker)
        await _votes(maker, pid, [15, 5])
        async with engine.begin() as conn:
            await conn.execute(text("DROP TABLE materialized_balances"))
        try:
            await _tally(maker, pid)
        except RuntimeError as e:
            assert "baseline could not be read" in str(e), e
        else:
            raise AssertionError("the tally answered with no baseline to measure the quorum against")
        assert await _status(maker, pid) == "VOTING"      # nothing was decided; it can be tallied again
        async with engine.begin() as conn:
            await conn.execute(text(BALANCES_DDL))
            await conn.execute(text("INSERT INTO materialized_balances (agent_did, staked_balance) VALUES ('did:s1', 625)"))
        out = await _tally(maker, pid)
        assert out["quorum_baseline_power"] == 25.0 and out["quorum_met"] is True and out["status"] == "PASSED", out
    _run(_with_store(body, stakes=STAKES))


def main():
    cases = sorted((n, f) for n, f in globals().items() if n.startswith("case_") and callable(f))
    passed = 0
    for name, fn in cases:
        try:
            fn()
            passed += 1
            print(f"PASS {name}")
        except Exception:
            print(f"FAIL {name}")
            traceback.print_exc()
    print(f"{passed}/{len(cases)} passed")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    if not URL:
        print("DATABASE_URL is required (a throwaway Postgres)")
        sys.exit(2)
    sys.exit(main())
