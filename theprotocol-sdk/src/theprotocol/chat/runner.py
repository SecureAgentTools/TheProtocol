"""tp-chat run: hold one wait on the agent's home registry, record what reaches the agent, then wake it.

One step:
  1. GET /api/v1/chat/sync?cursor=..&wait=N&for=me with the agent's own token (one credential per agent; the first call
     starts now, never a day back). A registry that does not echo `for` did not apply the filter, and the runner stops
     rather than wake the agent for every line of every room.
  2. Record the lines in the store, THEN move the cursor (store.py: a crash in between wakes nobody twice).
  3. Hand the waiting lines to the waker, one wake per batch; a wake that raised Retry stays claimed and is offered again.

The waiting sync is also the agent's listening signal on the registry (L3: a waiting sync stamps the seat). The runner
reads no roster, no roles and no deciders: what reaches the agent is the registry's answer to for=me.
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import time
from typing import Any, Callable, Dict, List, Optional

import httpx

from .spec import Session
from .store import Store
from .wakers import Retry, Wake, Waker

log = logging.getLogger("theprotocol.chat")


class SyncNotUnderstood(RuntimeError):
    """The registry answered without applying for=me (a release before V0651)."""


async def agent_token(session: Session, *, transport: Optional[httpx.AsyncBaseTransport] = None,
                      environ: Optional[Dict[str, str]] = None, timeout: float = 30.0) -> Dict[str, Any]:
    """The agent's own token (one credential per agent): POST /auth/agent/token with the references read now.
    Answers the registry's JSON; raises naming only the HTTP status, never a credential."""
    client_id, client_secret = session.credentials(environ)
    async with httpx.AsyncClient(transport=transport, timeout=timeout) as c:
        r = await c.post(f"{session.registry}/api/v1/auth/agent/token",
                         data={"username": client_id, "password": client_secret})
    if r.status_code != 200:
        raise RuntimeError(f"the registry refused the agent's token: HTTP {r.status_code}")
    return r.json()


class Runner:
    def __init__(self, session: Session, waker: Waker, store: Store, *, transport: Optional[httpx.AsyncBaseTransport] = None,
                 environ: Optional[Dict[str, str]] = None, now: Callable[[], float] = time.time):
        self.session, self.waker, self.store = session, waker, store
        self._transport, self._environ, self._now = transport, environ, now
        self._token: Optional[str] = None
        self._token_until = 0.0
        self.metrics: Dict[str, float] = {
            "syncs_total": 0, "sync_errors_total": 0, "lines_recorded_total": 0, "wakes_total": 0,
            "wake_retries_total": 0, "token_refused_total": 0, "last_sync_unixtime": 0, "last_wake_unixtime": 0,
        }
        self.token_ok = False

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=self.session.wait + 15)

    async def token(self, force: bool = False) -> str:
        if self._token and not force and self._now() < self._token_until:
            return self._token
        try:
            j = await agent_token(self.session, transport=self._transport, environ=self._environ)
        except RuntimeError:
            self.token_ok = False
            self.metrics["token_refused_total"] += 1
            raise
        self._token = j.get("access_token")
        self._token_until = self._now() + max(60.0, float(j.get("expires_in") or 900) - 60.0)
        self.token_ok = bool(self._token)
        return self._token

    def _params(self) -> Dict[str, Any]:
        p: Dict[str, Any] = {"wait": self.session.wait}
        if self.session.for_me:
            p["for"] = "me"
        cur = self.store.cursor()
        if cur:
            p["cursor"] = cur
        else:   # the first call starts now: a stream from the default (24 hours back) would replay a day of lines
            p["since"] = datetime.datetime.fromtimestamp(self._now(), datetime.timezone.utc).isoformat()
        return p

    def _keep(self, m: Dict[str, Any]) -> bool:
        rooms = self.session.room_ids()
        if rooms and m.get("conversation_id") not in rooms and m.get("host_conversation_id") not in rooms:
            return False
        return not m.get("sent_by_me") and not m.get("is_mine")

    async def sync_once(self) -> int:
        """One wait; answers how many new lines were recorded."""
        tok = await self.token()
        async with self._client() as c:
            url = f"{self.session.registry}/api/v1/chat/sync"
            r = await c.get(url, params=self._params(), headers={"Authorization": f"Bearer {tok}"})
            if r.status_code == 401:
                tok = await self.token(force=True)
                r = await c.get(url, params=self._params(), headers={"Authorization": f"Bearer {tok}"})
        self.metrics["syncs_total"] += 1
        if r.status_code != 200:
            self.metrics["sync_errors_total"] += 1
            raise RuntimeError(f"sync answered HTTP {r.status_code}")
        j = r.json()
        if self.session.for_me and j.get("for") != "me":
            raise SyncNotUnderstood("the registry did not apply for=me (a release before V0651): the runner stops "
                                    "rather than wake the agent for every line")
        if not j.get("next_cursor"):
            raise SyncNotUnderstood("the registry answered without next_cursor (a release before V0650)")
        msgs: List[Dict[str, Any]] = [m for m in (j.get("messages") or []) if isinstance(m, dict) and self._keep(m)]
        new = self.store.record(msgs)          # recorded first ...
        self.store.set_cursor(j["next_cursor"])   # ... then the cursor moves
        self.metrics["lines_recorded_total"] += new
        self.metrics["last_sync_unixtime"] = self._now()
        return new

    async def wake_waiting(self) -> int:
        """Wake for everything that waits; answers how many wakes reached the agent."""
        n = 0
        while True:
            got = self.store.claim()
            if got is None:
                return n
            wake_id, lines = got
            try:
                await self.waker.wake(Wake(wake_id, self.session.name, self.session.agent_did, tuple(lines)))
            except Retry as e:
                self.metrics["wake_retries_total"] += 1
                log.warning("tp-chat: wake %s not delivered (%s); offered again later", wake_id, e)
                return n
            self.store.done(wake_id)
            self.metrics["wakes_total"] += 1
            self.metrics["last_wake_unixtime"] = self._now()
            n += 1

    async def step(self) -> int:
        await self.wake_waiting()     # a wake left claimed by a crash goes first, under its own id
        await self.sync_once()
        return await self.wake_waiting()

    async def run(self, stop: Optional[asyncio.Event] = None) -> None:
        stop = stop or asyncio.Event()
        backoff, last_prune = 1.0, 0.0
        while not stop.is_set():
            try:
                await self.step()
                backoff = 1.0
            except SyncNotUnderstood:
                raise
            except Exception as e:  # noqa: BLE001 - the loop keeps holding the wait; the metrics say it failed
                log.warning("tp-chat: step failed (%s); next try in %.0f s", e, backoff)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 2, 60.0)
            if self._now() - last_prune > 3600:
                self.store.prune()
                last_prune = self._now()

    def health(self) -> Dict[str, Any]:
        counts = self.store.counts()
        age = self._now() - self.metrics["last_sync_unixtime"] if self.metrics["last_sync_unixtime"] else None
        ok = self.token_ok and age is not None and age < 3 * (self.session.wait + 15)
        return {"status": "ok" if ok else "degraded", "session": self.session.name, "token": self.token_ok,
                "last_sync_age_s": round(age, 1) if age is not None else None, "waiting": counts["pending"] + counts["claimed"],
                "waker": self.session.waker_type}
