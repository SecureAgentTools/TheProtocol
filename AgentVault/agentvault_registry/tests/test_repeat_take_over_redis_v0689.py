"""V0689 89-NT: two presses at once on a kept answer whose send may be repeated: exactly one takes it over.

Against a real Redis, because the take-over is a script that Redis runs (services/idempotency/cache._REPEAT_LUA) and the other tests
stand in for it. It needs a throwaway Redis of its own: IDEMPOTENCY_TEST_REDIS_URL. Its key is random and it removes what it wrote.
"""
import asyncio
import os
import uuid

import pytest
from redis import asyncio as aioredis

from agentvault_registry.background_tasks import leader
from agentvault_registry.services.idempotency import cache

URL = os.environ.get("IDEMPOTENCY_TEST_REDIS_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="needs a throwaway Redis (IDEMPOTENCY_TEST_REDIS_URL)")


def test_two_presses_at_once_and_one_takes_the_kept_send_over(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")
    scope, caller, body, key = "teg.cross-registry-transfer", "agent:did:theprotocol:x:a", {"amount": "1"}, f"test-{uuid.uuid4().hex}"
    send = {"transfer_id": str(uuid.uuid4()), "until": 1.0}

    async def go():
        client = aioredis.from_url(URL, decode_responses=True)
        # both presses must have read the kept answer before either takes it over, or there is no race to lose: each waits at the
        # script until the other one is there
        arrived, both, real = [], asyncio.Event(), client.eval

        async def _eval(script, *args):
            if script == cache._REPEAT_LUA:
                arrived.append(script)
                if len(arrived) == 2:
                    both.set()
                await asyncio.wait_for(both.wait(), 5)
            return await real(script, *args)
        client.eval = _eval

        async def _get():
            return client
        monkeypatch.setattr(leader, "get_redis", _get)

        async def begin():
            return await cache.begin_attempt(scope, key, body, principal=caller)
        try:
            first = await begin()
            first.repeatable = send
            first.mark_dispatched()
            await first.keep_error(503, "the answer was lost (outcome not known)")

            presses = [asyncio.create_task(begin()) for _ in range(2)]
            done, waiting = await asyncio.wait(presses, return_when=asyncio.FIRST_COMPLETED, timeout=5)
            assert len(done) == 1 and len(waiting) == 1
            winner = done.pop().result()
            assert winner.claimed and winner.repeat == send and winner.earlier["status_code"] == 503
            other = waiting.pop()
            await asyncio.sleep(0.5)
            assert not other.done()            # the other one waits for the first: it took nothing over
            await winner.keep_answer({"status": "completed"})
            late = await asyncio.wait_for(other, 10)
            assert not late.claimed and late.replay == {"status": "completed"} and len(arrived) == 2
        finally:
            for name in await client.keys(f"*{key}*"):
                await client.delete(name)
            await client.aclose()

    asyncio.run(go())
