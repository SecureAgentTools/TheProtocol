"""V0689 89-HC, point 11 of its design: a burst of requests does not stop a worker.

The routes are async and their sessions synchronous. While `get_db` was a plain generator, FastAPI gave the end of each
session to a thread and waited for the event loop to take it back; with more requests at once than the pool has
connections, every connection waited for that while the next request blocked the loop for the pool's 30 seconds: "QueuePool
limit reached", then 500s. `get_db` is an async generator now: the session is closed on the loop, before anything else runs.

One process, the real routes over ASGI as uvicorn runs them, the service's own engine and pool, a THROWAWAY database
(DATABASE_URL), never a production schema. Runner style (python tests/test_a_burst_of_requests_89hc.py) for the CI job's
"<passed>/<total> passed".
"""
import asyncio
import inspect
import os
import signal
import sys
import threading
import time
from decimal import Decimal

sys.path.insert(0, "/app")
os.environ["AUDITED_BALANCE_ENABLED"] = "false"
os.environ["TEG_HOME_FRAME_GUARD_ENABLED"] = "false"
os.environ.pop("REDIS_URL", None)

import httpx                                                                       # noqa: E402
from fastapi import FastAPI, Request                                               # noqa: E402
from sqlalchemy import text                                                        # noqa: E402

from src.teg_core_service.database import db_session                               # noqa: E402
from src.teg_core_service.database.models import Base, AgentTEGProfile, SystemConfig  # noqa: E402
from src.teg_core_service.core.idempotency import IdempotencyRecord                # noqa: E402,F401  (its table)
import src.teg_core_service.api.v1.endpoints_token as token                        # noqa: E402
import src.teg_core_service.transfer_service_enhanced as tse                       # noqa: E402

A, B, C = ("did:theprotocol:burst-" + x for x in "abc")
FEECOLL = "teg:system:fee_collector"
AT_ONCE = 200


async def _no_event(*a, **k):
    return True


tse._emit_transfer_event = _no_event


def fresh():
    Base.metadata.drop_all(db_session.engine)
    Base.metadata.create_all(db_session.engine)
    db = db_session.SessionLocal()
    try:
        for agent, units in ((A, "500"), (B, "500"), (C, "500"), (FEECOLL, "0")):
            db.add(AgentTEGProfile(agent_id=agent, token_balance=Decimal(units), audited_balance=Decimal(units),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=0,
                                   account_status="active"))
        for key, value in (("fee_collection_address", FEECOLL), ("teg_transfer_fee", "0")):
            db.add(SystemConfig(key=key, value=value))
        db.commit()
    finally:
        db.close()


def app():
    async def who(request: Request):
        return request.headers["x-agent"]

    api = FastAPI()
    api.include_router(token.router, prefix="/token")
    api.dependency_overrides[token.get_current_agent] = who
    return api


def test_the_routes_session_is_closed_on_the_event_loop():
    assert inspect.isasyncgenfunction(db_session.get_db), "a plain generator hands the end of the session to a thread"
    sessions = db_session.open_session()          # who is no route has a plain one
    assert inspect.isgenerator(sessions) and next(sessions).execute(text("SELECT 1")).scalar() == 1
    sessions.close()


def test_200_transfers_at_once_in_one_process_are_all_answered():
    fresh()

    async def burst():
        transport = httpx.ASGITransport(app=app(), raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t", timeout=60) as client:
            pairs = [(A, B), (B, C), (C, A), (B, A), (C, B), (A, C)]
            return await asyncio.gather(*[
                client.post("/token/transfer", json={"receiver_agent_id": pairs[i % 6][1], "amount": "1"},
                            headers={"x-agent": pairs[i % 6][0]}) for i in range(AT_ONCE)])

    # in a thread of its own: a loop that stands in the pool's wait hears no alarm, and its cleanup would stand on
    got = []
    worker = threading.Thread(target=lambda: got.append(asyncio.run(burst())), daemon=True)
    started = time.monotonic()
    worker.start()
    worker.join(40)
    took = time.monotonic() - started
    assert got, f"the worker stands: {AT_ONCE} requests not answered after {took:.0f} s"
    answers = got[0]
    bad = [(r.status_code, r.text[:120]) for r in answers if r.status_code != 200]
    assert not bad, (len(bad), bad[:3])
    assert took < 25, f"{took:.1f} s: a request waited for a connection"
    with db_session.engine.connect() as c:
        units = c.execute(text("SELECT sum(token_balance) FROM agent_teg_profiles")).scalar()
    assert units == Decimal("1500"), units


TESTS = [
    test_200_transfers_at_once_in_one_process_are_all_answered,
    test_the_routes_session_is_closed_on_the_event_loop,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 60 s (a worker that stands is the failure)")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    for t in TESTS:
        signal.alarm(60)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except BaseException as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {str(e)[:400]}")
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.stdout.flush()
    os._exit(1 if failed else 0)   # a run that stood leaves threads waiting on the pool
