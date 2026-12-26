"""V0687 87-PC (Guild gwo_798036515183a4bb994bb990), point 2: GET /api/v1/federation/licence/verdicts does not drop an active partner
because of the registry's own copy of the peer rows.

The route answered from a copy of the peer rows up to PEER_TRUST_TTL_SECONDS (60 s) old, and judged the age of every partner check
against the clock now. At a 30 s sync interval a partner is active while its check is at most 90 s old (partner_verdict_max_age_seconds):
a copy read 60 s ago that held a check 30 s older than the read named the partner as 90 s old and a little more, while the table said
it had been checked seconds ago. After a restart the two coincide, and one answer lacks the partner (this registry's TEG copies the
answer: its ledger keeps the partner a minute longer, and payments are refused up to two minutes).

The route now reads the rows when its copy is older than ROUTE_PEER_COPY_MAX_AGE_SECONDS (5 s), so a caller cannot make it read more
often than that; every other caller keeps the 60 s TTL; a check that is really old still drops the partner, and a read that fails
keeps the last copy, whose checks go on ageing against the clock.

The route function runs here with fake rows and a fake clock (no database, no network). RED on fd47a08f8790 (the order's base) for 7 of
the 11: the copy of 95 s against a table of 5 s, the floor and its bounds, the two tests of the `max_age` argument, the failed read and
the route's own call. The limit itself, the table that says 95 s, the two edges of the limit and the twenty calls in a second pass there
too (controls: the partner is still dropped when its check is really old, and the rows are still read once).
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from agentvault_registry.core import mtls_auth as ma
from agentvault_registry.routers import federation_licence as route

pytestmark = pytest.mark.asyncio

REAL_REFRESH = ma.refresh_peer_trust_domains      # taken once: a _Table wraps this, never another _Table's wrapper
LOCAL_TD = "sbx-alpha.example.net"
PARTNER_TD = "partner-net.example.org"
PEER_TD = "peer-frame.example.net"
INTERVAL = 30            # the sandbox's sync interval: a partner counts as active while its check is at most 3 x 30 = 90 s old


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", LOCAL_TD)
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", str(INTERVAL))
    monkeypatch.delenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", raising=False)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    for name, empty in (("_PEER_TRUST_EVER_READ", False), ("_PEER_TRUST_READ_AT", 0.0), ("_PEER_TRUST_DOMAINS", frozenset()),
                        ("_PARTNER_TRUST_DOMAINS", frozenset()), ("_PARTNER_BINDING_DOMAINS", frozenset()),
                        ("_BINDING_HOLDS", frozenset()), ("_PEER_TRUST_LAST_ERROR", "")):
        monkeypatch.setattr(ma, name, empty)
    for name in ("_LICENCE_STATE_BY_TD", "_PARTNER_CHECKED_AT", "_DRAINING_CHECKED_AT", "_DRAINING_UNTIL"):
        monkeypatch.setattr(ma, name, {})

    async def _none():
        return None
    monkeypatch.setattr(ma, "refresh_binding_holds", _none)
    monkeypatch.setattr(ma, "refresh_draining_until", _none)


class _Table:
    """The peer rows as the database holds them, a clock, and what the route's reads cost."""

    def __init__(self, monkeypatch, partner_checked_ago_s):
        self.reads, self.clock, self.fail = 0, 1000.0, False
        self.partner_checked_ago_s = partner_checked_ago_s
        real = REAL_REFRESH

        async def _fetch():
            self.reads += 1
            if self.fail:
                raise RuntimeError("database unreachable")
            checked = datetime.now(timezone.utc) - timedelta(seconds=self.partner_checked_ago_s)
            return [("frame", "ACTIVE", PEER_TD, "licensed", datetime.now(timezone.utc)),
                    ("partner", "ACTIVE", PARTNER_TD, "partner", checked)]

        async def _injected(**kw):
            return await real(fetch=_fetch, now=lambda: self.clock, **kw)
        monkeypatch.setattr(ma, "refresh_peer_trust_domains", _injected)
        self.real_refresh = real

    async def route(self):
        return await route.licence_verdicts()


async def test_the_limit_under_test_is_ninety_seconds():
    assert ma.partner_verdict_max_age_seconds() == 90.0


async def test_a_copy_with_a_check_of_95_s_ago_while_the_table_says_5_s_ago_names_the_partner(monkeypatch):
    t = _Table(monkeypatch, partner_checked_ago_s=95)
    first = await t.route()
    assert PARTNER_TD not in first["partner"], "the copy's check is 95 s old: past the 90 s limit, the partner is out"
    t.partner_checked_ago_s = 5            # the cycle ran again: the table says 5 s ago; the registry's copy still says 95
    t.clock += 10                          # ten seconds on: within the 60 s TTL the other callers accept, past the route's 5 s
    second = await t.route()
    assert PARTNER_TD in second["partner"], "the route read the rows again, so the partner is named"
    assert t.reads == 2


async def test_a_table_that_says_95_s_ago_does_not(monkeypatch):
    t = _Table(monkeypatch, partner_checked_ago_s=95)
    await t.route()
    t.clock += 10
    out = await t.route()
    assert PARTNER_TD not in out["partner"], "a check that is really old still drops the partner"
    assert PARTNER_TD in out["refused"], "and it stays on the TEG legs' refused list, as before"


async def test_a_check_just_inside_the_limit_names_the_partner_and_just_outside_does_not(monkeypatch):
    for ago, named in ((85, True), (89, True), (92, False), (400, False)):
        monkeypatch.setattr(ma, "_PEER_TRUST_READ_AT", 0.0)
        t = _Table(monkeypatch, partner_checked_ago_s=ago)
        out = await t.route()
        assert (PARTNER_TD in out["partner"]) is named, (ago, out["partner"])


async def test_the_route_asked_twenty_times_in_a_second_reads_the_rows_once(monkeypatch):
    t = _Table(monkeypatch, partner_checked_ago_s=5)
    for i in range(20):
        t.clock = 1000.0 + i * 0.05
        out = await t.route()
        assert PARTNER_TD in out["partner"]
    assert t.reads == 1


async def test_asked_again_after_the_floor_it_reads_again_and_never_sooner(monkeypatch):
    t = _Table(monkeypatch, partner_checked_ago_s=5)
    await t.route()
    t.clock += ma.ROUTE_PEER_COPY_MAX_AGE_SECONDS - 0.5
    await t.route()
    assert t.reads == 1, "inside the floor: the copy"
    t.clock += 1.0
    await t.route()
    assert t.reads == 2, "past the floor: the rows"


async def test_the_floor_is_never_under_two_seconds_and_never_above_the_ttl(monkeypatch):
    assert 2.0 <= ma.ROUTE_PEER_COPY_MAX_AGE_SECONDS <= ma.PEER_TRUST_TTL_SECONDS


@pytest.mark.parametrize("raw, said", [(None, 5.0), ("", 5.0), ("abc", 5.0), ("nan", 2.0), ("0", 2.0), ("-3", 2.0), ("1.5", 2.0),
                                       ("2", 2.0), ("9", 9.0), ("9.5", 9.5), (" 7 ", 7.0)])
async def test_the_floor_reads_its_variable_five_unset_and_two_at_least(raw, said):
    assert ma.route_peer_copy_max_age_seconds(raw) == said


async def test_the_floor_the_route_asks_is_that_function_on_the_environment():
    import os
    assert ma.ROUTE_PEER_COPY_MAX_AGE_SECONDS == ma.route_peer_copy_max_age_seconds(os.getenv("PEER_TRUST_ROUTE_MAX_AGE_SECONDS"))
    assert ma.ROUTE_PEER_COPY_MAX_AGE_SECONDS < ma.PEER_TRUST_TTL_SECONDS, "a younger copy than the other callers read"


# ── the controls: the other callers keep their minute; a failed read keeps the copy ────────────────────────────────────
async def test_a_caller_that_names_no_age_keeps_the_ttl(monkeypatch):
    t = _Table(monkeypatch, partner_checked_ago_s=5)
    real, reads = t.real_refresh, []

    async def _fetch():
        reads.append(1)
        return [("frame", "ACTIVE", PEER_TD, "licensed", None)]
    await real(fetch=_fetch, now=lambda: 1000.0)
    await real(fetch=_fetch, now=lambda: 1000.0 + ma.PEER_TRUST_TTL_SECONDS - 1)
    assert len(reads) == 1, "the 60 s TTL for a caller that asks for no age"
    await real(fetch=_fetch, now=lambda: 1000.0 + ma.PEER_TRUST_TTL_SECONDS + 1)
    assert len(reads) == 2
    await real(fetch=_fetch, now=lambda: 1000.0 + ma.PEER_TRUST_TTL_SECONDS + 4, max_age=2.0)
    assert len(reads) == 3, "a caller that asks for a younger copy than it has gets rows"


async def test_a_caller_that_asks_for_an_older_age_than_the_ttl_still_gets_the_ttl(monkeypatch):
    t = _Table(monkeypatch, partner_checked_ago_s=5)
    reads = []

    async def _fetch():
        reads.append(1)
        return []
    await t.real_refresh(fetch=_fetch, now=lambda: 10.0)
    await t.real_refresh(fetch=_fetch, now=lambda: 10.0 + ma.PEER_TRUST_TTL_SECONDS + 1, max_age=10_000.0)
    assert len(reads) == 2


async def test_a_read_that_fails_keeps_the_last_copy_and_its_checks_go_on_ageing(monkeypatch):
    t = _Table(monkeypatch, partner_checked_ago_s=5)
    ok = await t.route()
    assert PARTNER_TD in ok["partner"]
    t.fail = True
    t.clock += 10
    answered = await t.route()                      # the route never raises: the copy stands, and says why it is old
    assert answered["last_error"] == "RuntimeError", "the answer is public: the type of the error, never its words (V0688 87-FU)"
    assert "database unreachable" not in json.dumps(answered)
    assert PARTNER_TD in answered["partner"], "the copy's check is still inside the limit"
    # the copy's checks are judged against the clock now: a registry that can no longer read its rows loses the partner on its own
    later = ma.active_partners_from(ma._LICENCE_STATE_BY_TD, ma._PARTNER_CHECKED_AT,
                                    now=datetime.now(timezone.utc) + timedelta(seconds=200), local=LOCAL_TD)
    assert PARTNER_TD not in later


async def test_the_route_asks_for_the_young_copy(monkeypatch):
    calls = []

    async def _spy(**kw):
        calls.append(kw)
        return frozenset()
    monkeypatch.setattr(ma, "refresh_peer_trust_domains", _spy)
    await route.licence_verdicts()
    assert calls == [{"max_age": ma.ROUTE_PEER_COPY_MAX_AGE_SECONDS}]
