"""V0686 86-TX: a partner root's frame holds room in its cap here for a payout it has promised (core/fx_reservations).

With the real admin check, the real FX mover and real sessions, on the harness of test_fx_partner_moves_v0685 (its
certificates, its app, its accounts):
  - room a frame holds reserved counts as taken for its other moves and its other reservations; what it moved in the window
    and what it holds never pass its cap together, also when two of them ask at the same moment;
  - a reservation is given only to a partner root's frame that is active here, for an act this frame's registry has switched
    on, to an agent that holds an account here, out of a reserve that holds the amount, within the shares the paying frame
    names, and not past the number one frame may hold open; the same id with the same values is answered once more;
  - one move may name it: to its payee, once, also under another key; a failed move frees it, a pending one does not; more
    than its amount moves only from free room; a refused payout is a 403, and a 409 only for the very key that took it;
  - while the treaty winds down, only a move that names its reservation runs, up to the reserved amount, and the reserve is
    read only while one is open; a switch turned off later changes nothing for a reservation already given; once the
    treaty has ended nothing new moves, and the frame's reservations are closed;
  - the frame names what it still holds: the others are closed once they are older than ten minutes, never younger ones, and
    never another frame's; it learns what became of each and how the treaty stands on this side, and a treaty that cannot
    be told is not said to have ended;
  - a payout whose process stopped before it moved the balances is written down when its frame names the reservation again,
    and when the payout itself is asked for again, never before 120 seconds: its reservation is free, or closed. One that
    only stood still and goes on after that moves nothing;
  - two stops of this frame's registry at the same moment are both kept;
  - V0687 87-TG: the room of a payout that never arrived goes on under a new id, in one step with the end of that payout: it runs no
    more under whatever key, and nothing takes the room in between; one that was made or is in flight is left as it is; asked
    again it says the same, also while the treaty winds down; after the treaty's end nothing goes on.
Every scenario ends with the sum of all balances it started with.

Through FastAPI against a THROWAWAY Postgres (DATABASE_URL), never a production schema. Runner style
(python tests/test_fx_reservations_v0686.py) for the CI job's "<passed>/<total> passed".

RED on the tree before it: there is no reservation, a move inside the cap takes the room a promised payout needs, and a
payout promised before a wind-down is refused in it.
"""
import asyncio
import json
import os
import signal
import sys
import threading
import time
from decimal import Decimal

sys.path.insert(0, "/app")

import test_fx_partner_moves_v0685 as base                                        # noqa: E402  (sets the env it needs)
from sqlalchemy import text                                                       # noqa: E402

import src.teg_core_service.core.fx_reservations as fr                            # noqa: E402
import src.teg_core_service.core.licence_gate as lg                               # noqa: E402
import src.teg_core_service.core.partner_stop as ps                               # noqa: E402
import src.teg_core_service.database.crud as crud                                 # noqa: E402
from src.teg_core_service.core.error_handling import TEGException                 # noqa: E402

(OWN, PEER, PARTNER, OTHER) = (base.OWN, base.PEER, base.PARTNER, base.OTHER_PARTNER)
(OWN_REG, PEER_REG, PARTNER_REG, OTHER_REG) = (base.OWN_REG, base.PEER_REG, base.PARTNER_REG, base.OTHER_PARTNER_REG)
(AGENT, AGENT2, RESERVE, FEECOLL, TREASURY) = (base.AGENT, base.AGENT2, base.RESERVE, base.FEECOLL, base.TREASURY)
(CLIENT, SessionLocal, engine) = (base.CLIENT, base.SessionLocal, base.engine)
(move, read, balances, total, _ok, _refused, _headers) = (base.move, base.read, base.balances, base.total, base._ok,
                                                          base._refused, base._headers)
ASK, LIST, STOP = ("/api/v1/admin/fx/reservation", "/api/v1/admin/fx/reservations", "/api/v1/admin/licence/partner-stop")
PEERS = "/api/v1/admin/fx/peers"
os.environ["REGISTRY_URL"] = "http://127.0.0.1:9"   # a stop's own read of the registry fails at once here


def live(partner=(PARTNER, OTHER), draining=(), acts=("a2a", "guild"), until=None, age=0.0, **extra):
    """One live read of the registry's verdicts, `age` seconds ago, with the acts it has switched on."""
    async def fetch():
        verdicts = {td: "partner" for td in partner}
        verdicts.update({td: "draining" for td in draining})
        return {"mode": "off", "local_trust_domain": OWN, "refused": [], "partner": list(partner), "draining": list(draining),
                "verdicts": verdicts, "bundle_domains": base.VIEW, "acts_on": list(acts), "draining_until": until or {}, **extra}
    t = time.monotonic() - age
    assert asyncio.run(lg.refresh_once(fetch=fetch, now=lambda: t)), lg._STATE.get("last_error")


def fresh(cap=50, **kw):
    base.seed(peers=f"{PEER}=100,{PARTNER}={cap},{OTHER}=50", partners=f"{PARTNER},{OTHER}")
    lg._STATE.update(acts_on=frozenset(), draining_until={})
    os.environ.pop("TEG_FX_RESERVATIONS_MAX", None)
    live(**kw)


def ask(rid, amount, *, payee=AGENT2, act="guild", work=100, share=None, caller=PARTNER_REG):
    body = {"reservation_id": rid, "act": act, "payee_did": payee, "amount": str(amount), "work_share_pct": str(work)}
    if share is not None:
        body["act_share_pct"] = str(share)
    return CLIENT.post(ASK, headers=_headers(caller), json=body)


def say(close=(), holds=None, caller=PARTNER_REG, **more):
    return CLIENT.post(LIST, headers=_headers(caller), json={"close": list(close), "holds": holds, **more})


def pay(rid, amount, *, to=AGENT2, frm="@fx_reserve", key=None, caller=PARTNER_REG):
    return CLIENT.post(base.MOVE, headers=_headers(caller), json={
        "from_did": frm, "to_did": to, "amount": str(amount), "reason": "fx_swap_credit",
        "idempotency_key": key or f"payout-{next(base._SEQ)}-{rid}", "reservation_id": rid})


def stop(*domains, ended=False, caller=OWN_REG):
    return CLIENT.post(STOP, headers=_headers(caller), json={"trust_domains": list(domains), "ended": ended})


def sql(statement, **params):
    with engine.begin() as c:
        got = c.execute(text(statement), params)
        return got.all() if got.returns_rows else got.rowcount


def rows():
    return {r[0]: r for r in sql("SELECT reservation_id, peer_trust_domain, act, amount, taken_key, closed_at IS NOT NULL, "
                                 "close_reason FROM fx_reservations")}


def room(r):
    n = r.json()["room"]
    return n["moved"], n["reserved"], n["room"]


# ------------------------------------------------------------------------------------------------ asking for room
def test_held_room_is_taken_for_every_other_move_and_reservation():
    fresh(cap=50)
    t0 = total()
    r = ask("res-one-0001", 20)
    _ok(r, "a partner asks for room")
    assert room(r) == ("0", "20", "30"), r.json()
    assert r.json()["reservation"]["state"] == "open" and r.json()["treaty"] == {"state": "active", "until": None, "why": None}
    _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 31), 429, "a plain move took held room", says="holds 20 reserved")
    _refused(ask("res-two-0001", 31), 429, "a second reservation took held room", says="The cap leaves 30")
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 30, key="plain-fits-1"), "a plain move in the free room")
    _refused(ask("res-two-0002", 1), 429, "a reservation past the cap", says="Moved in 24 hours: 30")
    assert set(rows()) == {"res-one-0001"}, rows()
    _ok(pay("res-one-0001", 20), "the payout in its own room")
    assert balances()[AGENT2] == Decimal("50") and total() == t0
    # the control: another frame's room is its own
    _ok(ask("res-other-001", 50, caller=OTHER_REG), "another partner's whole cap")


def test_an_id_is_one_reservation_for_good():
    fresh()
    first, again = ask("res-same-0001", 20), ask("res-same-0001", "20.00")
    _ok(first, "the first ask")
    _ok(again, "the same ask once more")
    assert again.json()["reservation"] == first.json()["reservation"] and room(again) == ("0", "20", "30"), again.json()
    for other, what in ((dict(amount=21), "another amount"), (dict(amount=20, payee=AGENT), "another payee"),
                        (dict(amount=20, act="a2a"), "another act")):
        _refused(ask("res-same-0001", other.pop("amount"), **other), 409, f"the id with {what}", says="kept for another payout")
    _ok(say(close=["res-same-0001"]), "the frame releases it")
    _refused(ask("res-same-0001", 20), 409, "an id used again after its release", says="is closed (released by its frame)")
    _ok(ask("res-paid-0001", 5), "another ask")
    _ok(pay("res-paid-0001", 5), "its payout")
    _refused(ask("res-paid-0001", 5), 409, "an id used again after its payout", says="is paid")
    # the same id of another frame is another reservation
    _ok(ask("res-same-0001", 3, caller=OTHER_REG), "another partner's own id")


def test_who_may_hold_room_here():
    fresh()
    for caller, what in ((OWN_REG, "this frame's own registry"), (PEER_REG, "a same-root peer")):
        _refused(ask("res-who-0001", 1, caller=caller), 403, f"{what} held room", says="only a partner root's frame")
        _refused(say(close=["res-who-0001"], caller=caller), 403, f"{what} used the list", says="only a partner root's frame")
    live(age=10_000)
    _refused(ask("res-who-0002", 1), 403, "room on a stale list", says="s old")
    live(partner=(OTHER,))
    _refused(ask("res-who-0003", 1), 403, "room for a frame that is no active partner", says="no active partner")
    live(partner=(OTHER,), draining=(PARTNER,))
    _refused(ask("res-who-0004", 1), 403, "room while the treaty winds down", says="draining")
    live(acts=("guild",))
    _refused(ask("res-who-0005", 1, act="a2a"), 403, "room for an act this frame has not switched on", says="switched on a2a")
    _ok(ask("res-who-0006", 1, act="guild"), "the control: an act it has switched on")
    os.environ["TEG_FX_PEERS"] = f"{PEER}=100"
    _refused(ask("res-who-0007", 1), 403, "room for a frame without a cap", says="is not an FX peer of this TEG")
    os.environ["TEG_FX_PEERS"] = f"{PARTNER}=0"
    _refused(ask("res-who-0008", 1), 429, "room in a cap of 0", says="The cap here is 0")
    assert set(rows()) == {"res-who-0006"}, rows()


def test_the_acts_switched_on_count_only_from_a_fresh_live_read():
    fresh(acts=())
    _refused(ask("res-act-0001", 1), 403, "room with no act switched on", says="switched on guild")
    for shape in ("guild", {"guild": True}, None, [1, None, "a2a"]):
        live(acts_on=shape)
        _refused(ask("res-act-0002", 1), 403, f"the switches as {shape!r}", says="switched on guild")
    live(acts_on=["Guild "])
    _ok(ask("res-act-0003", 1), "the act named in another case")
    assert lg.act_refusal("guild") is None and "switched on a2a" in lg.act_refusal("a2a")
    live(age=10_000)
    assert "s old" in lg.act_refusal("guild")
    # a copy that was never read live names no act, whatever it says
    lg._STATE["partner_read_at"] = 0.0
    assert "not read" in lg.act_refusal("guild")
    assert lg.status()["acts_on"] == ["a2a", "guild"]


def test_the_switches_are_not_taken_from_the_kept_copy():
    fresh(until={PARTNER: 4102444800})
    kept = lg._content()
    assert "acts_on" not in kept and "draining_until" not in kept, sorted(kept)
    sql("DELETE FROM system_config WHERE key = :k", k=lg.STORE_KEY)
    sql("INSERT INTO system_config (key, value) VALUES (:k, :v)", k=lg.STORE_KEY, v=json.dumps(
        {"mode": "off", "local_trust_domain": OWN, "refused": [], "verdicts": {PEER: "accepted"}, "partner": [PARTNER],
         "acts_on": ["guild"], "draining_until": {PARTNER: 4102444800}}))
    lg._STATE.update(acts_on=frozenset(), draining_until={}, partner_read_at=0.0, loaded_at=0.0, verdicts={})
    real = lg._session_factory
    lg._session_factory = lambda: SessionLocal
    try:
        assert lg.load_stored_verdicts(), "the kept copy was not loaded"
    finally:
        lg._session_factory = real
    assert lg._STATE["verdicts"], "the kept copy says nothing"
    assert not lg._STATE["acts_on"] and not lg._STATE["draining_until"], (lg._STATE["acts_on"], lg._STATE["draining_until"])


def test_the_payee_is_an_agent_with_an_account_here():
    fresh()
    _refused(ask("res-payee-001", 1, payee=f"did:theprotocol:{OWN}:agent-0ne"), 404, "room for an unknown payee",
             says="holds no account")
    for payee, what in ((FEECOLL, "the fee collector"), ("@fee_collector", "the fee collector by its sentinel"),
                        (RESERVE, "the reserve"), (TREASURY, "the treasury"), ("teg:system:other", "a system account")):
        _refused(ask("res-payee-002", 1, payee=payee), 403, f"room for {what}", says="never a system account")
    assert rows() == {}
    # a frame whose treaty is not active learns nothing about an account
    live(partner=(OTHER,))
    _refused(ask("res-payee-003", 1, payee=f"did:theprotocol:{OWN}:agent-0ne"), 403, "an account asked about without a treaty")


def test_the_shares_bound_what_promised_work_may_hold():
    fresh(cap=100)
    _ok(ask("res-share-001", 30, work=50), "work in its share")
    _ok(ask("res-share-002", 20, work=50), "work up to its share")
    _refused(ask("res-share-003", 1, work=50), 429, "work past its share", says="The part for such work leaves 0")
    _ok(pay("res-share-001", 30), "the first payout")
    _refused(ask("res-share-004", 1, work=50), 429, "what such work moved in the window counts", says="30 of it for such work")
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 50, key="share-plain-1"), "a plain move in the rest of the cap")
    sql("UPDATE fx_peer_moves SET moved_at = moved_at - interval '25 hours'")
    r = ask("res-share-005", 30, work=50)
    _ok(r, "a day later the share is free of what was paid")
    assert r.json()["room"]["work_moved"] == "0" and room(r) == ("0", "50", "50"), r.json()
    # one act's own part of the share
    fresh(cap=100)
    _ok(ask("res-share-011", 10, act="a2a", work=50, share=20), "an act up to its own part")
    _refused(ask("res-share-012", "0.5", act="a2a", work=50, share=20), 429, "an act past its own part",
             says="a2a, which may hold 10 at once")
    _ok(ask("res-share-013", 40, act="guild", work=50), "the rest of the share for another act")
    _ok(pay("res-share-011", 10), "the act's payout")
    # its own part bounds what it HOLDS: the paid one no longer counts in it, the share still does
    _refused(ask("res-share-014", 1, act="a2a", work=50, share=20), 429, "the share is used up", says="such work leaves 0")
    _ok(ask("res-share-015", 1, act="a2a", work=60, share=20), "a wider share")


def test_plain_moves_use_the_cap_not_the_share():
    fresh(cap=100)
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 50, key="plain-half-1"), "half of the cap by plain moves")
    r = ask("res-half-0001", 10, work=50)
    _ok(r, "a promise of 10 beside them")
    assert r.json()["room"]["work_moved"] == "0" and room(r) == ("50", "10", "40"), r.json()


def test_a_plain_sends_room_is_under_the_cap_only():
    fresh(cap=200, acts=("guild",))          # 90-HS: nothing switches "send": the swap itself is open to this partner
    _ok(ask("res-send-0001", 120, act="send", work=25), "a plain send past the share for work")
    _ok(ask("res-send-w001", 40, work=25), "work keeps its whole share beside an open send")
    _refused(ask("res-send-0002", 41, act="send", work=25), 429, "a send past the cap", says="The cap leaves 40")
    _ok(pay("res-send-0001", 120), "the send's own move")
    _ok(pay("res-send-w001", 40), "the work's payout")
    r = ask("res-send-w002", 10, work=25)
    _ok(r, "what sends moved does not count as work")
    assert r.json()["room"]["work_moved"] == "40" and room(r) == ("160", "10", "30"), r.json()
    _refused(ask("res-send-w003", 1, work=25), 429, "the share itself still holds", says="The part for such work leaves 0")


def test_plain_sends_have_an_upper_limit_of_their_own():
    fresh(cap=200)
    os.environ["TEG_FX_SEND_RESERVATIONS_MAX"] = "2"
    try:
        _ok(ask("res-lim-s001", 1, act="send"), "the first send")
        _ok(ask("res-lim-s002", 1, act="send"), "the second send")
        _refused(ask("res-lim-s003", 1, act="send"), 429, "a third send", says="2 reservations of plain sends open here")
        _ok(ask("res-lim-w001", 1, work=50), "work is not shut out by them")
        _ok(ask("res-lim-s001", 1, act="send"), "the same one asked again is answered again")
    finally:
        os.environ.pop("TEG_FX_SEND_RESERVATIONS_MAX", None)


def test_the_reserve_must_hold_the_amount_now():
    fresh(cap=5000)
    _refused(ask("res-pool-0001", 1001), 409, "room for more than the reserve holds", says="does not hold 1001 now")
    _ok(ask("res-pool-0002", 1000), "room for what it holds")
    assert balances()[RESERVE] == Decimal("1000"), "a reservation moved something"


def test_a_frame_holds_a_bounded_number_open():
    fresh()
    os.environ["TEG_FX_RESERVATIONS_MAX"] = "2"
    try:
        _ok(ask("res-max-0001", 1), "the first")
        _ok(ask("res-max-0002", 1), "the second")
        _refused(ask("res-max-0003", 1), 429, "a third", says="at most 2 are kept")
        _ok(ask("res-max-0001", 1), "the first asked again")
        _ok(say(close=["res-max-0001"]), "one is released")
        _ok(ask("res-max-0003", 1), "the third in its place")
        _ok(ask("res-max-0001", 1, caller=OTHER_REG), "another frame's own count")
    finally:
        os.environ.pop("TEG_FX_RESERVATIONS_MAX", None)
    # never more than one list can name, never none
    for said, most in (("many", fr.MAX_OPEN_DEFAULT), ("0", 1), ("2000", 2000), ("2001", fr.MAX_IDS)):
        os.environ["TEG_FX_RESERVATIONS_MAX"] = said
        try:
            assert fr.max_open() == most, (said, fr.max_open())
        finally:
            os.environ.pop("TEG_FX_RESERVATIONS_MAX", None)
    assert (fr.max_open(), fr.MAX_IDS) == (500, 2000)


def test_a_malformed_ask_is_refused():
    fresh()
    for body in ({"reservation_id": "short"}, {"reservation_id": "x" * 65}, {"reservation_id": "has space 1"},
                 {"amount": "0"}, {"amount": "-1"}, {"amount": "0.0000000000000000001"}, {"work_share_pct": "0"},
                 {"work_share_pct": "101"}, {"act_share_pct": "0"}, {"act": "A2A!"}):
        sent = {"reservation_id": "res-form-0001", "act": "guild", "payee_did": AGENT2, "amount": "1", "work_share_pct": "50"}
        r = CLIENT.post(ASK, headers=_headers(PARTNER_REG), json={**sent, **body})
        _refused(r, 422, f"an ask with {body}")
    one, two, new = "res-form-0002", "res-form-0003", "res-form-0004"
    for body in ({"close": ["short"]}, {"holds": ["x" * 65]}, {"holds": ["res-%06d" % i for i in range(fr.MAX_IDS + 1)]},
                 {"renew": {"short": new}}, {"renew": {one: "short"}}, {"renew": {one: "res form 0004"}}, {"renew": {one: "x" * 65}},
                 {"renew": {one: one}}, {"renew": {one: two, two: new}}, {"renew": {one: new, two: new}}, {"renew": [one]},
                 {"renew": {"res-%06d" % i: "new-%06d" % i for i in range(fr.MAX_RENEWED + 1)}}):
        _refused(CLIENT.post(LIST, headers=_headers(PARTNER_REG), json=body), 422, f"a list with {str(body)[:40]}")
    assert rows() == {}


def _both(first, second):
    """Run `first` and, once it holds the frame's lock (it sets the event), `second`; both must end."""
    done, entered = {}, threading.Event()

    def run(name, fn):
        try:
            done[name] = fn(entered)
        except Exception as exc:  # noqa: BLE001
            done[name] = exc

    a = threading.Thread(target=run, args=("first", first), daemon=True)
    b = threading.Thread(target=run, args=("second", second), daemon=True)
    a.start()
    assert entered.wait(15), done
    b.start()
    a.join(30)
    b.join(30)
    assert not a.is_alive() and not b.is_alive(), done
    return done["first"], done["second"]


def _place(rid, amount, pool=lambda: Decimal("1000"), act="guild", payee=AGENT2):
    db = SessionLocal()
    try:
        return fr.place(db, PARTNER_REG, Decimal("50"), reservation_id=rid, act=act, payee=payee, amount=Decimal(amount),
                        work_share_pct=Decimal("100"), act_share_pct=None, reserve=RESERVE, pool_balance=pool)
    finally:
        db.rollback()
        db.close()


def test_two_asks_at_the_same_moment_share_the_last_room_once():
    """For two acts and two payees: the room is the frame's."""
    fresh(cap=50)

    def slow(entered):
        def pool():
            entered.set()
            time.sleep(1.5)
            return Decimal("1000")
        return _place("res-race-0001", 30, pool)

    first, second = _both(slow, lambda _e: _place("res-race-0002", 30, act="a2a", payee=AGENT))
    assert isinstance(first, dict), first
    assert isinstance(second, TEGException) and second.status_code == 429, second
    assert set(rows()) == {"res-race-0001"}, rows()


def test_a_move_and_an_ask_at_the_same_moment_share_the_last_room_once():
    fresh(cap=50)
    t0 = total()
    real = fr.reserved_total

    def slow(entered):
        def reserved(*a, **k):
            out = real(*a, **k)
            entered.set()
            time.sleep(1.5)
            return out
        fr.reserved_total = reserved
        try:
            return move(PARTNER_REG, "@fx_reserve", AGENT2, 30, key="race-move-0001")
        finally:
            fr.reserved_total = real

    first, second = _both(slow, lambda _e: _place("res-race-0003", 30))
    _ok(first, "the move that came first")
    assert isinstance(second, TEGException) and second.status_code == 429, second
    assert rows() == {} and total() == t0


# ------------------------------------------------------------------------------------------------ paying out of it
def test_a_reservation_pays_once_under_whatever_key():
    fresh(cap=50)
    t0 = total()
    _ok(ask("res-pay-0001", 20), "the ask")
    first = pay("res-pay-0001", 18, key="payout-key-1")
    _ok(first, "its payout")
    _refused(pay("res-pay-0001", 1, key="payout-key-2"), 403, "a second payout under another key", says="was paid already")
    again = pay("res-pay-0001", 18, key="payout-key-1")
    _ok(again, "the first key once more")
    assert again.json()["idempotent_replay"] is True and again.json()["transaction_id"] == first.json()["transaction_id"]
    r = say()
    assert room(r) == ("18", "0", "32") and r.json()["room"]["work_moved"] == "18", r.json()
    assert balances()[AGENT2] == Decimal("18") and total() == t0
    assert base.attributed() == {"payout-key-1": PARTNER}


def test_a_failed_move_frees_its_reservation_and_a_pending_one_does_not():
    fresh(cap=50)
    _ok(ask("res-fail-0001", 50), "the ask for the whole cap")
    _ok(pay("res-fail-0001", 50, key="payout-fail-1"), "its payout")
    sql("UPDATE teg_transactions SET status = 'pending' WHERE attached_message = 'fxref:payout-fail-1'")
    _refused(pay("res-fail-0001", 50, key="payout-fail-2"), 403, "a second move beside one in flight", says="is in flight")
    r = say(holds=["res-fail-0001"])
    assert r.json()["reservations"]["res-fail-0001"] == {"state": "taken", "reason": None, "move": "payout-fail-1"}, r.json()
    assert room(r) == ("50", "0", "0"), r.json()
    sql("UPDATE teg_transactions SET status = 'failed' WHERE attached_message = 'fxref:payout-fail-1'")
    r = say(holds=["res-fail-0001"])
    assert r.json()["reservations"]["res-fail-0001"]["state"] == "open" and room(r) == ("0", "50", "0"), r.json()
    assert r.json()["room"]["work_moved"] == "0", "a payout that failed counts as work that moved"
    _ok(pay("res-fail-0001", 50, key="payout-fail-2"), "the payout tried again after its move failed")
    assert rows()["res-fail-0001"][4] == "payout-fail-2"


def test_a_move_that_does_not_fit_its_reservation_is_refused():
    fresh(cap=50)
    before = total()
    _ok(ask("res-fit-0001", 20), "the ask")
    _refused(pay("res-fit-0001", 5, to=AGENT), 403, "another payee", says="another payee")
    _refused(pay("res-fit-0001", 5, to="@fee_collector"), 403, "the fee collector under a reservation", says="another payee")
    _refused(pay("res-none-0001", 5), 403, "an id this TEG does not keep", says="keeps no reservation")
    _refused(pay("res-fit-0001", 5, caller=OTHER_REG), 403, "another frame's reservation", says="keeps no reservation")
    _refused(pay("res-fit-0001", 5, frm=AGENT, to="@fx_reserve"), 403, "a move into the reserve under a reservation")
    _refused(pay("res-fit-0001", 5, caller=OWN_REG), 403, "this frame's own registry under a reservation",
             says="only a partner root's frame pays")
    _refused(pay("res-fit-0001", 5, caller=PEER_REG), 403, "a same-root peer under a reservation",
             says="only a partner root's frame pays")
    _ok(say(close=["res-fit-0001"]), "the release")
    _refused(pay("res-fit-0001", 5), 403, "a closed reservation", says="is closed (released by its frame)")
    assert balances()[AGENT2] == Decimal("0") and balances()[AGENT] == Decimal("100") and total() == before
    assert base.transactions() == 0 and base.attributed() == {}


def test_the_same_payout_twice_at_the_same_moment_is_asked_again_under_its_key():
    """The second attempt looked its key up before the first one's row was there and then waits at the frame's lock: the
    reservation is taken by its own key, so the answer is a 409 (that attempt may still complete), never a refusal."""
    fresh(cap=50)
    t0 = total()
    _ok(ask("res-twice-001", 20), "the ask")
    real = fr.reserved_total

    def slow(entered):
        def reserved(*a, **k):
            out = real(*a, **k)
            if not entered.is_set():
                entered.set()
                time.sleep(1.5)
            return out
        fr.reserved_total = reserved
        try:
            return pay("res-twice-001", 20, key="twice-key-001")
        finally:
            fr.reserved_total = real

    first, second = _both(slow, lambda _e: pay("res-twice-001", 20, key="twice-key-001"))
    _ok(first, "the attempt that came first")
    _refused(second, 409, "the same payout beside it", says="ask again under the same key")
    assert "nothing was moved" not in str(second.json()), second.json()
    again = pay("res-twice-001", 20, key="twice-key-001")
    _ok(again, "asked again")
    assert again.json()["idempotent_replay"] is True and again.json()["transaction_id"] == first.json()["transaction_id"]
    assert balances()[AGENT2] == Decimal("20") and total() == t0 and base.transactions() == 1


def test_what_a_refused_payout_is_told():
    """Each refusal of core/fx_reservations.move_refusal: 409 only for the key that took the reservation itself, 403 for all
    the others, so the paying frame's first leg goes back at once."""
    row = fr.Row("res-told-0001", "guild", AGENT2, Decimal("20"), None, None, None, None, False, False)
    fits = dict(key="told-key-001", payee=AGENT2, amount=Decimal("20"), winding_down=True)

    def told(**kw):
        base_row, ask_ = kw.pop("row", row), {**fits, **kw}
        return fr.move_refusal(base_row, "res-told-0001", **ask_)

    import dataclasses
    of = lambda **kw: dataclasses.replace(row, **kw)                                       # noqa: E731
    assert told() is None
    assert told(amount=Decimal("21"), winding_down=False) is None                          # past it: the cap decides
    for (status, says), got in (
            ((403, "keeps no reservation res-told-0001 for that frame"), told(row=None)),
            ((409, "is in flight; ask again under the same key"), told(row=of(taken_key="told-key-001", live=True))),
            ((409, "is done; ask again under the same key"), told(row=of(taken_key="told-key-001", live=True, paid=True))),
            ((409, "is in flight; ask again"), told(row=of(taken_key="told-key-001", live=True, closed_at="now", close_reason=fr.TREATY_ENDED))),
            ((403, "is in flight (move other-key-01)"), told(row=of(taken_key="other-key-01", live=True))),
            ((403, "was paid already (move other-key-01)"), told(row=of(taken_key="other-key-01", live=True, paid=True))),
            ((403, f"is closed ({fr.TREATY_ENDED})"), told(row=of(closed_at="now", close_reason=fr.TREATY_ENDED))),
            ((403, "is kept for another payee"), told(payee=AGENT)),
            ((403, "only the amount it keeps moves"), told(amount=Decimal("20.01")))):
        assert got and got[0] == status and says in got[1], (status, says, got)
    # a move that failed under this key left the reservation open: the key may take it again
    assert told(row=of(taken_key="told-key-001")) is None


# what a paying registry reads: its own tests stand in for this ledger with the same sentences (agentvault_registry/tests/_treaty_ledgers.py,
# REFUSED, REASONS and IN_FLIGHT), so a changed one changes there too
REASONS = {"released": "released by its frame", "ended": "the treaty with its frame has ended here", "goes_on": "its room goes on as"}
REFUSED = {
    "unknown": "fx/move: this TEG keeps no reservation {rid} for that frame; nothing was moved",
    "closed": "fx/move: reservation {rid} is closed ({why}); nothing was moved",
    "payee": "fx/move: reservation {rid} is kept for another payee; nothing was moved",
    "paid": "fx/move: reservation {rid} was paid already (move {key}); nothing was moved",
    "taken": "fx/move: a move under reservation {rid} is in flight (move {key}); nothing was moved",
    "larger": "fx/move: reservation {rid} keeps {kept} and the move asks {asked}: while the treaty winds down only the amount it keeps moves; "
              "nothing was moved",
}
IN_FLIGHT = "fx/move: the move under this key has taken reservation {rid} and is in flight; ask again under the same key"


def test_the_sentences_a_paying_registry_reads():
    assert REASONS == {"released": fr.RELEASED, "ended": fr.TREATY_ENDED, "goes_on": fr.GOES_ON}
    fresh(cap=50)
    rid, told = "res-read-0001", {}

    def refused(name, r, status=403):
        assert r.status_code == status, (name, r.status_code, r.text)
        told[name] = r.json().get("message") or r.json()["detail"]   # the service's error body names it `message`, this bare app `detail`
    refused("unknown", pay(rid, 5))
    _ok(ask(rid, 20), "the ask")
    refused("payee", pay(rid, 5, to=AGENT))
    _ok(pay(rid, 20, key="read-key-001"), "its payout")
    refused("paid", pay(rid, 20, key="read-key-002"))
    sql("UPDATE teg_transactions SET status = 'pending' WHERE attached_message = 'fxref:read-key-001'")
    refused("taken", pay(rid, 20, key="read-key-002"))
    row = fr.Row(rid, "guild", AGENT2, Decimal("20"), None, "read-key-001", None, None, True, False)
    status, under_its_key = fr.move_refusal(row, rid, key="read-key-001", payee=AGENT2, amount=Decimal("20"), winding_down=False)
    assert (status, f"fx/move: {under_its_key}") == (409, IN_FLIGHT.format(rid=rid)), under_its_key
    sql("UPDATE teg_transactions SET status = 'failed' WHERE attached_message = 'fxref:read-key-001'")
    live(partner=(OTHER,), draining=(PARTNER,))
    refused("larger", pay(rid, 21))
    _ok(say(close=[rid]), "the release")
    refused("closed", pay(rid, 20))
    values = dict(rid=rid, why=fr.RELEASED, key="read-key-001", kept="20", asked="21")
    assert told == {name: sentence.format(**values) for name, sentence in REFUSED.items()}, told


def test_more_than_the_reserved_amount_moves_only_from_free_room():
    fresh(cap=50)
    _ok(ask("res-more-0001", 20), "the ask")
    _ok(ask("res-more-0002", 25), "another payout's")
    named = os.environ["TEG_FX_PEERS"]
    os.environ["TEG_FX_PEERS"] = named.replace(f"{PARTNER}=50", f"{PARTNER}=30")
    assert room(say()) == ("0", "45", "0"), "a cap below what is held leaves no room, and never less than none"
    os.environ["TEG_FX_PEERS"] = named
    _refused(pay("res-more-0001", 26), 429, "a payout into another payout's room", says="holds 25 reserved")
    _ok(pay("res-more-0001", 25), "a payout that uses the free room as well")
    _ok(pay("res-more-0002", 25), "the other payout in full")
    assert balances()[AGENT2] == Decimal("50")


# ------------------------------------------------------------------------------------------------ the wind-down
def _in_a_wind_down(begin):
    """Four asks while the treaty is active; then `begin` starts the wind-down: what runs and what does not."""
    fresh(cap=100)
    t0 = total()
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 5, key="drain-plain-1"), "a plain move before")
    for rid, amount in (("res-drain-001", 20), ("res-drain-002", 10), ("res-drain-003", 10)):
        _ok(ask(rid, amount), f"{rid} before")
    begin()
    _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 1), 403, "a plain move in the wind-down")
    _refused(move(PARTNER_REG, "@fx_reserve", "@fee_collector", 1), 403, "a fee leg in the wind-down")
    _refused(ask("res-drain-009", 1), 403, "a new reservation in the wind-down")
    _refused(pay("res-drain-001", 20, to=AGENT), 403, "another payee in the wind-down", says="another payee")
    _refused(pay("res-drain-001", "20.01"), 403, "more than its amount in the wind-down", says="only the amount it keeps")
    _ok(read(PARTNER_REG), "the reserve read while a payout is open")
    _ok(pay("res-drain-001", 20), "the payout promised before")
    _refused(pay("res-drain-001", 1), 403, "a second payout of it", says="was paid already")
    again = move(PARTNER_REG, "@fx_reserve", AGENT2, 5, key="drain-plain-1")
    _ok(again, "the replay of a move made before")
    assert again.json()["idempotent_replay"] is True
    # an act switched off on this side later: what was given is kept, what is new is refused
    _ok(pay("res-drain-002", 10), "the second payout")
    _ok(read(PARTNER_REG), "the reserve read while one is still open")
    _ok(pay("res-drain-003", 10), "the last one")
    _refused(read(PARTNER_REG), 403, "the reserve read with nothing open")
    assert balances()[AGENT2] == Decimal("45") and total() == t0


def test_while_the_treaty_winds_down_only_promised_payouts_move():
    _in_a_wind_down(lambda: live(partner=(OTHER,), draining=(PARTNER,), acts=()))


def test_a_stop_counts_as_the_wind_down_before_the_lists_say_so():
    def begin():
        _ok(stop(PARTNER), "this frame's registry stops the partner")
        assert PARTNER in lg._STATE["partner"], "the live list still names it active"
    _in_a_wind_down(begin)


def test_a_switch_turned_off_keeps_what_was_given():
    fresh()
    _ok(ask("res-off-0001", 10), "the ask while the act is on")
    live(acts=())
    _refused(ask("res-off-0002", 10), 403, "a new one with the act off", says="switched on guild")
    r = say(holds=["res-off-0001"])
    assert r.json()["reservations"]["res-off-0001"]["state"] == "open" and r.json()["treaty"]["state"] == "active", r.json()
    _ok(pay("res-off-0001", 10), "the payout promised before")


def test_a_treaty_that_cannot_be_told_moves_nothing():
    fresh()
    _ok(ask("res-tell-0001", 10), "the ask")
    for setup, what in ((lambda: live(age=10_000), "a stale list"),
                        (lambda: live(partner=(OTHER,)), "a list that names it neither active nor winding down"),
                        (lambda: live(partner=(OTHER,), draining=(PARTNER,), age=10_000), "a stale wind-down")):
        setup()
        _refused(pay("res-tell-0001", 10), 403, f"a promised payout under {what}")
        _refused(read(PARTNER_REG), 403, f"the reserve read under {what}")
    live()
    for key in ("partner_moves_ended", "partner_moves_stopped"):
        sql("INSERT INTO system_config (key, value) VALUES (:k, 'not json')", k=key)
        _refused(pay("res-tell-0001", 10), 403, f"a promised payout while {key} cannot be read", says="could not be read")
        sql("UPDATE system_config SET value = '{}' WHERE key = :k", k=key)
    _ok(pay("res-tell-0001", 10), "the payout once the list reads again")


def test_once_the_treaty_has_ended_nothing_new_moves_and_the_room_is_gone():
    fresh(cap=50)
    t0 = total()
    _ok(ask("res-end-0001", 10), "the ask")
    _ok(ask("res-end-0002", 10), "another")
    _ok(ask("res-end-0001", 10, caller=OTHER_REG), "another partner's")
    _ok(pay("res-end-0002", 10, key="end-paid-1"), "a payout before the end")
    _refused(stop(PARTNER, ended=True, caller=PARTNER_REG), 403, "a partner placed a stop")
    r = stop(PARTNER.upper(), ended=True)
    _ok(r, "this frame's registry ends it")
    assert list(r.json()["ended"]) == [PARTNER] and list(r.json()["stopped"]) == [PARTNER], r.json()
    assert r.json()["ended"][PARTNER] - time.time() >= ps.floor_seconds() - 5
    _refused(pay("res-end-0001", 10), 403, "a promised payout after the end", says="has ended")
    _refused(read(PARTNER_REG), 403, "the reserve read after the end", says="has ended")
    _refused(ask("res-end-0003", 1), 403, "a new reservation after the end", says="has ended")
    again = pay("res-end-0002", 10, key="end-paid-1")
    _ok(again, "the replay of a payout made before")
    assert again.json()["idempotent_replay"] is True
    said = say(holds=["res-end-0001", "res-end-0002"])
    _ok(said, "the frame still learns what became of them")
    assert said.json()["treaty"]["state"] == "ended" and "has ended" in said.json()["treaty"]["why"], said.json()
    assert said.json()["reservations"] == {
        "res-end-0001": {"state": "closed", "reason": fr.TREATY_ENDED, "move": None},
        "res-end-0002": {"state": "paid", "reason": None, "move": "end-paid-1"}}, said.json()
    # the control: the other partner's reservation is its own
    _ok(pay("res-end-0001", 10, caller=OTHER_REG), "another partner's payout")
    assert balances()[AGENT2] == Decimal("20") and total() == t0
    # the stop's own end: what was closed stays closed
    sql("UPDATE system_config SET value = :v WHERE key IN ('partner_moves_ended', 'partner_moves_stopped')",
        v='{"%s": %d}' % (PARTNER, int(time.time()) - 1))
    _refused(pay("res-end-0001", 10), 403, "a closed reservation under a new treaty", says=fr.TREATY_ENDED)


def test_a_plain_stop_closes_no_reservation():
    fresh()
    _ok(ask("res-plain-001", 10), "the ask")
    r = stop(PARTNER)
    _ok(r, "a stop for a wind-down")
    assert r.json()["ended"] == {} and rows()["res-plain-001"][5] is False, (r.json(), rows())


def test_two_stops_at_the_same_moment_are_both_kept():
    """Each adds its frames to one list: the second one waits for the first and adds to what it wrote."""
    fresh()
    real = ps._read

    def slow(entered):
        def read_then_wait(*a, **k):
            out = real(*a, **k)
            entered.set()
            time.sleep(1.5)
            return out
        ps._read = read_then_wait
        try:
            return stop(PARTNER, ended=ended)
        finally:
            ps._read = real

    for ended, kind in ((False, "stopped"), (True, "ended")):
        _ok(stop("first.example.net", ended=ended), "the list has its row")
        first, second = _both(slow, lambda _e: stop(OTHER, ended=ended))
        _ok(first, f"the first {kind}")
        _ok(second, f"the second {kind}")
        db = SessionLocal()
        try:
            kept = real(db, ps.ENDED_KEY if ended else ps.STORE_KEY)
        finally:
            db.close()
        assert set(kept) == {"first.example.net", PARTNER, OTHER}, (kind, kept)


def test_no_reservation_is_placed_behind_a_stop_that_ended_the_treaty():
    """The route asked before the stop came; the step that writes asks again under the frame's lock."""
    fresh()
    real, seen = fr.standing, []

    def first_then_real(db, caller):
        seen.append(caller)
        return (fr.ACTIVE, None) if len(seen) == 1 else real(db, caller)

    _ok(stop(PARTNER, ended=True), "the treaty ends")
    fr.standing = first_then_real
    try:
        _refused(ask("res-late-0001", 1), 403, "room placed behind the stop", says="has ended")
    finally:
        fr.standing = real
    assert len(seen) == 2 and rows() == {}, (seen, rows())


# ------------------------------------------------------------------------------------------------ the frame's own list
def test_the_list_closes_what_the_frame_no_longer_holds():
    fresh()
    for i in (1, 2, 3, 4, 5):
        _ok(ask(f"res-list-000{i}", 5), f"ask {i}")
    _ok(ask("res-list-0001", 5, caller=OTHER_REG), "another partner's")
    _ok(pay("res-list-0004", 5, key="list-paid-1"), "one payout")
    sql("UPDATE fx_reservations SET placed_at = now() - interval '11 minutes' WHERE reservation_id <> 'res-list-0003'")
    r = say()
    assert (r.json()["closed"], r.json()["forgotten"], r.json()["reservations"]) == (0, 0, {}), r.json()
    r = say(close=["res-list-0001"], holds=["res-list-0001", "res-list-0004", "res-list-0005", "res-list-none"])
    _ok(r, "the whole list")
    assert (r.json()["closed"], r.json()["forgotten"]) == (1, 1), r.json()
    assert r.json()["reservations"] == {
        "res-list-0001": {"state": "closed", "reason": fr.RELEASED, "move": None},
        "res-list-0004": {"state": "paid", "reason": None, "move": "list-paid-1"},
        "res-list-0005": {"state": "open", "reason": None, "move": None},          # as old as the others, and on the list
        "res-list-none": {"state": "unknown", "reason": None, "move": None}}, r.json()
    got = {k: (v[5], v[6]) for k, v in rows().items()}
    by_frame = {(r[0], r[1]): r[2] for r in sql("SELECT peer_trust_domain, reservation_id, close_reason FROM fx_reservations")}
    assert by_frame[(PARTNER, "res-list-0002")] == fr.NOT_HELD, by_frame       # old, and not on the list
    assert by_frame[(PARTNER, "res-list-0003")] is None, by_frame              # not on the list, and younger than ten minutes
    assert by_frame[(OTHER, "res-list-0001")] is None, by_frame                # another frame's own
    assert by_frame[(PARTNER, "res-list-0004")] == fr.WAS_PAID, (by_frame, got)
    assert room(r) == ("5", "10", "35"), r.json()
    r = say(holds=["res-list-0005"])
    assert r.json()["forgotten"] == 0, "a reservation younger than ten minutes was closed"
    sql("UPDATE fx_reservations SET placed_at = now() - interval '11 minutes' WHERE reservation_id = 'res-list-0003'")
    assert say(holds=["res-list-0005"]).json()["forgotten"] == 1
    # the treaty's end closes what is open, and leaves why the others were closed
    _ok(stop(PARTNER, ended=True), "the treaty ends")
    got = {rid: row[6] for rid, row in rows().items()}
    assert (got["res-list-0002"], got["res-list-0003"], got["res-list-0005"]) == (fr.NOT_HELD, fr.NOT_HELD, fr.TREATY_ENDED), got


def _placing(rid):
    """An ask that is still being written when the other call comes: it holds the frame's lock, and no other transaction sees its row."""
    def slow(entered):
        def pool():
            entered.set()
            time.sleep(1.5)
            return Decimal("1000")
        return _place(rid, 5, pool)
    return slow


def test_a_list_waits_for_an_ask_that_is_still_being_written():
    """A frame that had no answer to its ask names it as released: the row it did not see yet is closed, never left open behind the list."""
    fresh()
    placed, listed = _both(_placing("res-late-0011"), lambda _e: say(close=["res-late-0011"]))
    assert isinstance(placed, dict), placed
    assert listed.json()["reservations"]["res-late-0011"] == {"state": "closed", "reason": fr.RELEASED, "move": None}, listed.json()


def test_the_treatys_end_waits_for_an_ask_that_is_still_being_written():
    fresh()
    placed, ended = _both(_placing("res-late-0012"), lambda _e: stop(PARTNER, ended=True))
    assert isinstance(placed, dict), placed
    _ok(ended, "the treaty ends")
    assert (rows()["res-late-0012"][5], rows()["res-late-0012"][6]) == (True, fr.TREATY_ENDED), rows()


def test_a_payout_in_flight_is_left_to_its_move():
    fresh()
    _ok(ask("res-fly-0001", 5), "the ask")
    _ok(pay("res-fly-0001", 5, key="fly-0001"), "its payout")
    sql("UPDATE teg_transactions SET status = 'pending' WHERE attached_message = 'fxref:fly-0001'")
    sql("UPDATE fx_reservations SET placed_at = now() - interval '1 hour'")
    r = say(close=["res-fly-0001"], holds=[])
    assert r.json()["closed"] == 0 and r.json()["forgotten"] == 0, r.json()
    assert r.json()["reservations"]["res-fly-0001"]["state"] == "taken" and rows()["res-fly-0001"][5] is False, r.json()
    # the treaty's end closes it as well, and what became of it is still the move's to say: `closed` means that no move took it
    _ok(stop(PARTNER, ended=True), "this frame's registry ends the treaty")
    assert rows()["res-fly-0001"][5] is True, rows()
    for status, said in (("pending", {"state": "taken", "reason": None, "move": "fly-0001"}),
                         ("completed", {"state": "paid", "reason": None, "move": "fly-0001"}),
                         ("failed", {"state": "closed", "reason": fr.TREATY_ENDED, "move": None})):
        sql("UPDATE teg_transactions SET status = :s WHERE attached_message = 'fxref:fly-0001'", s=status)
        assert say(close=["res-fly-0001"]).json()["reservations"]["res-fly-0001"] == said, status


def test_a_payout_whose_process_stopped_is_written_down_when_its_reservation_is_named():
    fresh()
    ids = [f"res-stop-000{i}" for i in (1, 2, 3, 4)]
    for rid in ids:
        _ok(ask(rid, 5), rid)
        _ok(pay(rid, 5, key=f"key-{rid}"), f"the payout of {rid}")
    sql("UPDATE teg_transactions SET status = 'pending', timestamp = now() - interval '3 minutes' WHERE attached_message LIKE 'fxref:key-res-stop-%'")
    sql("UPDATE teg_transactions SET timestamp = now() - interval '110 seconds' WHERE attached_message = 'fxref:key-res-stop-0003'")

    def moves():
        return [tuple(r) for r in sql("SELECT status, error_message FROM teg_transactions WHERE attached_message LIKE 'fxref:key-res-stop-%' "
                                      "ORDER BY attached_message")]
    pending, down = ("pending", None), ("failed", "stale pending fxref leg written down (no balance movement)")
    r = say(close=["res-stop-0001"], holds=["res-stop-0001"], caller=OTHER_REG)
    assert r.json()["reservations"]["res-stop-0001"]["state"] == "unknown" and moves() == [pending] * 4, (r.json(), moves())   # another frame's
    r = say(close=["res-stop-0001"], holds=["res-stop-0002", "res-stop-0003"])
    _ok(r, "the list")
    assert r.json()["reservations"] == {
        "res-stop-0001": {"state": "closed", "reason": fr.RELEASED, "move": None},
        "res-stop-0002": {"state": "open", "reason": None, "move": None},
        "res-stop-0003": {"state": "taken", "reason": None, "move": "key-res-stop-0003"}}, r.json()
    assert moves() == [down, down, pending, pending], moves()   # the fourth is not named
    assert (room(r), r.json()["room"]["reserved_by_act"]) == (("10", "5", "35"), {"guild": {"open": 1, "amount": "5"}}), r.json()
    _ok(pay("res-stop-0002", 5, key="key-again-0002"), "the payout under another key")
    # the same rule where the payout itself is asked for again
    _refused(pay("res-stop-0003", 5, key="key-res-stop-0003"), 409, "a payout that may be running", says="in flight")
    assert moves()[2] == pending, moves()
    _ok(pay("res-stop-0004", 5, key="key-res-stop-0004"), "the stopped payout asked for again under its own key")
    assert moves()[3:] in ([down, ("completed", None)], [("completed", None), down]), moves()


def _standing_still(rid, amount, key):
    """The payout of `rid`, held between its two commits: its row is pending and the balances have not moved. Returns (its thread, the
    event that lets it go on, what it answered)."""
    real, held, go_on, out = crud.TransactionCRUD.create_transfer, threading.Event(), threading.Event(), {}

    def slow(*a, **k):
        txn = real(*a, **k)
        held.set()
        assert go_on.wait(60)
        return txn

    def run():
        try:
            out["answer"] = pay(rid, amount, key=key)
        except Exception as exc:  # noqa: BLE001
            out["answer"] = exc
    crud.TransactionCRUD.create_transfer = staticmethod(slow)
    try:
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        assert held.wait(20), out
    finally:
        crud.TransactionCRUD.create_transfer = staticmethod(real)
    return thread, go_on, out


def test_a_payout_written_down_while_it_stood_still_moves_nothing_afterwards():
    """The list has said that it moved nothing, or the payout has run again under its key: what still stands moves nothing more."""
    fresh(cap=50)
    t0 = total()
    for rid in ("res-still-0001", "res-still-0002"):
        _ok(ask(rid, 10), rid)
    held = [_standing_still(f"res-still-000{i}", 10, f"still-000{i}") for i in (1, 2)]
    sql("UPDATE teg_transactions SET timestamp = now() - interval '121 seconds' WHERE attached_message LIKE 'fxref:still-%'")
    r = say(close=["res-still-0001"])
    assert r.json()["reservations"]["res-still-0001"] == {"state": "closed", "reason": fr.RELEASED, "move": None}, r.json()
    _ok(pay("res-still-0002", 10, key="still-0002"), "the second payout asked for again under its own key")
    for thread, go_on, out in held:
        go_on.set()
        thread.join(30)
        _refused(out["answer"], 400, "a payout that went on after it was written down", says="written down as failed while it waited")
    assert balances()[AGENT2] == Decimal("10") and total() == t0, balances()
    assert sorted(tuple(m) for m in sql("SELECT attached_message, status FROM teg_transactions WHERE attached_message LIKE 'fxref:still-%'")) == [
        ("fxref:still-0001", "failed"), ("fxref:still-0002", "completed"), ("fxref:still-0002", "failed")]
    said = say(holds=["res-still-0001", "res-still-0002"]).json()["reservations"]
    assert (said["res-still-0001"]["state"], said["res-still-0002"]["state"]) == ("closed", "paid"), said


def test_a_payout_that_completed_stays_paid_however_old_it_is():
    fresh()
    t0 = total()
    _ok(ask("res-done-0001", 5), "the ask")
    _ok(pay("res-done-0001", 5, key="done-0001"), "its payout")
    sql("UPDATE teg_transactions SET timestamp = now() - interval '2 hours' WHERE attached_message = 'fxref:done-0001'")
    r = say(close=["res-done-0001"], holds=["res-done-0001"])
    assert r.json()["reservations"]["res-done-0001"] == {"state": "paid", "reason": None, "move": "done-0001"}, r.json()
    assert [tuple(m) for m in sql("SELECT status, error_message FROM teg_transactions WHERE attached_message = 'fxref:done-0001'")] == [
        ("completed", None)]
    _refused(pay("res-done-0001", 5, key="done-0002"), 403, "a second payout of one reservation", says="was paid already")
    assert balances()[AGENT2] == Decimal("5") and total() == t0


def test_the_list_says_how_the_treaty_stands_here():
    fresh()
    live(partner=(OTHER,), draining=(PARTNER,), until={PARTNER.upper(): 4102444800, "x": "soon", OTHER: True})
    r = say()
    assert r.json()["treaty"]["state"] == "winding_down" and r.json()["treaty"]["until"] == "2100-01-01T00:00:00+00:00", r.json()
    assert lg.draining_until(OTHER) is None and lg.draining_until(PARTNER) == 4102444800.0
    live(partner=(OTHER,), draining=(PARTNER,), draining_until="never")
    assert say().json()["treaty"]["until"] is None
    live()
    _ok(stop(PARTNER), "a stop before the lists say so")
    r = say()
    assert r.json()["treaty"]["state"] == "winding_down" and r.json()["treaty"]["until"] is None, r.json()
    sql("DELETE FROM system_config WHERE key = 'partner_moves_stopped'")
    # what cannot be told is no end: the list is answered, the state says so, and its reason is named
    _ok(ask("res-told-0009", 1), "an ask while the treaty is active")
    for setup, says in ((lambda: live(partner=(OTHER,)), "no active partner"), (lambda: live(age=10_000), "s old"),
                        (lambda: lg._STATE.update(partner_read_at=0.0), "not read")):
        live()
        setup()
        said = say(holds=["res-told-0009"])
        _ok(said, f"the list while the treaty cannot be told ({says})")
        assert said.json()["treaty"]["state"] == "unknown" and says in said.json()["treaty"]["why"], said.json()
        assert said.json()["treaty"]["until"] is None and said.json()["reservations"]["res-told-0009"]["state"] == "open"
        _refused(pay("res-told-0009", 1), 403, f"a payout while the treaty cannot be told ({says})")
    live()
    sql("INSERT INTO system_config (key, value) VALUES ('partner_moves_ended', 'not json')")
    said = say(holds=["res-told-0009"])
    _ok(said, "the list while the stop list cannot be read")
    assert said.json()["treaty"]["state"] == "unknown" and "could not be read" in said.json()["treaty"]["why"], said.json()
    assert said.json()["reservations"]["res-told-0009"]["state"] == "open", said.json()
    sql("DELETE FROM system_config WHERE key = 'partner_moves_ended'")
    _ok(stop(PARTNER, ended=True), "this frame's registry ends it")
    live(partner=(OTHER,), draining=(PARTNER,), until={PARTNER: 4102444800})   # a copy that still names the end the wind-down would have had
    said = say(holds=["res-told-0009"])
    assert (said.json()["treaty"]["state"], said.json()["treaty"]["until"]) == ("ended", None), said.json()
    assert said.json()["reservations"]["res-told-0009"] == {"state": "closed", "reason": fr.TREATY_ENDED, "move": None}, said.json()
    os.environ["TEG_FX_PEERS"] = f"{PEER}=100"
    _refused(say(), 403, "a frame without a cap any more", says="is not an FX peer of this TEG")


# ------------------------------------------------------------------------------------------------ a payout that never arrived
def _goes_on(old, new, **kw):
    """What a paying registry asks before it gives the units of a payout back (agentvault_registry services/cross_root_reservations.credit_of_swap)."""
    return say(close=[old], renew={old: new}, **kw)


UNKNOWN = {"state": "unknown", "reason": None, "move": None}
STILL_OPEN = {"state": "open", "reason": None, "move": None}


def _went_on(new):
    return {"state": "closed", "reason": f"its room goes on as {new}", "move": None}


def test_the_room_of_a_payout_that_never_arrived_goes_on_and_that_payout_is_dead():
    fresh(cap=50)
    t0, old, new = total(), "res-gone-0001", "res-gone-0002"
    _ok(ask(old, 20), "the ask")
    _ok(ask("res-gone-0009", 5), "another payout's")
    sql("UPDATE fx_reservations SET placed_at = now() - interval '1 hour'")
    said = [_goes_on(old, new) for _ in range(3)]
    for r in said:
        _ok(r, "the question, and the same question again")
        assert r.json()["reservations"] == {old: _went_on(new), new: STILL_OPEN}, r.json()
        assert room(r) == ("0", "25", "25") and r.json()["room"]["reserved_by_act"] == {"guild": {"open": 2, "amount": "25"}}, r.json()
    assert [(r.json()["renewed"], r.json()["closed"]) for r in said] == [(1, 0), (0, 0), (0, 0)]
    assert [tuple(r) for r in sql("SELECT act, payee_did, amount, taken_key, closed_at, placed_at > now() - interval '1 minute' FROM fx_reservations "
                                  "WHERE reservation_id = :i", i=new)] == [("guild", AGENT2, Decimal("20"), None, None, True)]
    late = "fx/move: " + REFUSED["closed"].removeprefix("fx/move: ").format(rid=old, why=f"its room goes on as {new}")
    for key in ("gone-key-0001", "gone-key-0002"):
        _refused(pay(old, 20, key=key), 403, "the payout that never arrived, late or under another key", says=late)
    _refused(pay(new, 20, to=AGENT), 403, "the room for another payee", says="another payee")
    _ok(pay(new, 20, key="gone-key-0003"), "the payout made again")
    _refused(pay(new, 20, key="gone-key-0004"), 403, "and once more", says="was paid already")
    _refused(pay(old, 20, key="gone-key-0001"), 403, "the late one after it", says=late)
    assert balances()[AGENT2] == Decimal("20") and base.transactions() == 1 and total() == t0
    assert _goes_on(old, new).json()["reservations"] == {old: _went_on(new), new: {"state": "paid", "reason": None, "move": "gone-key-0003"}}


def test_a_payout_that_was_made_or_is_in_flight_is_left_as_it_is():
    fresh()
    old, new = "res-made-0001", "res-made-0002"
    _ok(ask(old, 5), "the ask")
    _ok(pay(old, 5, key="made-0001"), "its payout")
    for status, state in (("pending", "taken"), ("completed", "paid")):
        sql("UPDATE teg_transactions SET status = :s WHERE attached_message = 'fxref:made-0001'", s=status)
        r = _goes_on(old, new)
        assert r.json()["reservations"] == {old: {"state": state, "reason": None, "move": "made-0001"}, new: UNKNOWN}, r.json()
        assert (r.json()["renewed"], r.json()["closed"]) == (0, 0) and set(rows()) == {old}, (r.json(), rows())
    _ok(ask("res-made-0003", 5), "another ask")
    _ok(pay("res-made-0003", 5, key="made-0003"), "its payout")
    sql("UPDATE teg_transactions SET status = 'failed' WHERE attached_message = 'fxref:made-0003'")
    assert _goes_on("res-made-0003", "res-made-0004").json()["reservations"]["res-made-0004"] == STILL_OPEN, "one that failed never arrived"


def test_while_the_treaty_winds_down_the_room_goes_on_and_after_its_end_nothing_does():
    fresh(cap=50)
    t0 = total()
    for i in (1, 2, 3):
        _ok(ask(f"res-wind-000{i}", 10), f"ask {i}")
    live(partner=(OTHER,), draining=(PARTNER,), acts=())
    r = _goes_on("res-wind-0001", "res-wind-0011")
    assert r.json()["reservations"]["res-wind-0011"] == STILL_OPEN and r.json()["treaty"]["state"] == "winding_down", r.json()
    _refused(ask("res-wind-0009", 1), 403, "new room in the wind-down")
    _refused(pay("res-wind-0011", "10.01"), 403, "more than its amount", says="only the amount it keeps")
    _ok(pay("res-wind-0011", 10), "the payout made again in the wind-down")
    assert _goes_on("res-wind-0002", "res-wind-0012").json()["renewed"] == 1
    _ok(stop(PARTNER, ended=True), "the treaty ends")
    over = {"state": "closed", "reason": fr.TREATY_ENDED, "move": None}
    assert _goes_on("res-wind-0003", "res-wind-0013").json()["reservations"] == {"res-wind-0003": over, "res-wind-0013": UNKNOWN}
    assert _goes_on("res-wind-0002", "res-wind-0012").json()["reservations"] == {"res-wind-0002": _went_on("res-wind-0012"), "res-wind-0012": over}
    _refused(pay("res-wind-0012", 10), 403, "a payout after the end", says="has ended")
    assert balances()[AGENT2] == Decimal("10") and total() == t0


def test_a_payout_and_the_question_about_it_at_the_same_moment():
    """Whichever has the frame's lock first: the payout is made and no room goes on, or the room goes on and the payout moves nothing."""
    import src.teg_core_service.core.move_replay as replay
    fresh(cap=50)
    t0 = total()
    for rid in ("res-meet-0001", "res-meet-0002"):
        _ok(ask(rid, 10), rid)

    def held_at(module, name, call):
        """`call`, standing still under the frame's lock right after module.name has answered."""
        real = getattr(module, name)

        def run(entered):
            def then_wait(*a, **k):
                out = real(*a, **k)
                if not entered.is_set():
                    entered.set()
                    time.sleep(1.5)
                return out
            setattr(module, name, then_wait)
            try:
                return call()
            finally:
                setattr(module, name, real)
        return run

    paid, asked = _both(held_at(fr, "reserved_total", lambda: pay("res-meet-0001", 10, key="meet-key-0001")),
                        lambda _e: _goes_on("res-meet-0001", "res-meet-0011"))
    _ok(paid, "the payout that came first")
    said = asked.json()["reservations"]
    assert said["res-meet-0001"]["state"] in ("taken", "paid") and said["res-meet-0011"] == UNKNOWN, said
    asked, paid = _both(held_at(replay, "write_down_stale", lambda: _goes_on("res-meet-0002", "res-meet-0012")),
                        lambda _e: pay("res-meet-0002", 10, key="meet-key-0002"))
    assert asked.json()["reservations"]["res-meet-0012"] == STILL_OPEN, asked.json()
    _refused(paid, 403, "the payout that came second", says="is closed (its room goes on as res-meet-0012)")
    assert balances()[AGENT2] == Decimal("10") and base.transactions() == 1 and total() == t0


def test_a_payout_whose_process_stopped_is_written_down_and_its_room_goes_on():
    fresh(cap=50)
    t0, old, new = total(), "res-halt-0001", "res-halt-0002"
    _ok(ask(old, 10), "the ask")
    thread, go_on, out = _standing_still(old, 10, "halt-0001")
    assert _goes_on(old, new).json()["reservations"] == {old: {"state": "taken", "reason": None, "move": "halt-0001"}, new: UNKNOWN}
    sql("UPDATE teg_transactions SET timestamp = now() - interval '121 seconds' WHERE attached_message = 'fxref:halt-0001'")
    assert _goes_on(old, new).json()["reservations"] == {old: _went_on(new), new: STILL_OPEN}
    go_on.set()
    thread.join(30)
    _refused(out["answer"], 400, "a payout that went on after it was written down", says="written down as failed while it waited")
    _ok(pay(new, 10), "the payout made again")
    assert balances()[AGENT2] == Decimal("10") and total() == t0, balances()


def test_the_room_that_went_on_is_a_reservation_like_any_other():
    fresh()
    for i in (1, 2, 3):
        _ok(ask(f"res-like-000{i}", 5), f"ask {i}")
        assert _goes_on(f"res-like-000{i}", f"res-like-001{i}").json()["renewed"] == 1
    sql("UPDATE fx_reservations SET placed_at = now() - interval '11 minutes' WHERE reservation_id <> 'res-like-0013'")
    r = say(holds=["res-like-0011"])          # named, and kept; not named, and old; not named yet, and young
    assert r.json()["forgotten"] == 1 and rows()["res-like-0012"][6] == fr.NOT_HELD, (r.json(), rows())
    assert r.json()["room"]["reserved_by_act"] == {"guild": {"open": 2, "amount": "10"}}, r.json()
    assert _goes_on("res-like-0011", "res-like-0021").json()["reservations"] == {"res-like-0011": _went_on("res-like-0021"), "res-like-0021": STILL_OPEN}
    # an id is used once: another reservation's own is not written over, and the old one is closed all the same
    r = _goes_on("res-like-0013", "res-like-0021")
    assert r.json()["reservations"] == {"res-like-0013": {"state": "closed", "reason": fr.RELEASED, "move": None}, "res-like-0021": STILL_OPEN}, r.json()
    assert (r.json()["renewed"], r.json()["closed"], r.json()["room"]["reserved"]) == (0, 1, "5"), r.json()


def test_a_frame_lets_only_its_own_room_go_on():
    fresh()
    _ok(ask("res-mine-0001", 5), "the ask")
    before = rows()
    r = _goes_on("res-mine-0001", "res-mine-0002", caller=OTHER_REG)
    assert r.json()["reservations"] == {"res-mine-0001": UNKNOWN, "res-mine-0002": UNKNOWN} and rows() == before, r.json()
    for caller in (OWN_REG, PEER_REG):
        _refused(_goes_on("res-mine-0001", "res-mine-0002", caller=caller), 403, "a caller that holds no room here", says="only a partner root's frame")
    assert rows() == before


def test_this_frames_registry_reads_what_each_frame_holds():
    fresh()
    _ok(ask("res-peers-001", 7, act="a2a"), "the ask")
    _ok(ask("res-peers-002", 8), "another")
    _ok(ask("res-peers-003", 2), "a third")
    _ok(pay("res-peers-003", 2), "its payout")
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 1), "a plain move")
    sql("UPDATE fx_reservations SET placed_at = now() - interval '1 hour' WHERE reservation_id = 'res-peers-002'")
    r = CLIENT.get(PEERS, headers=_headers(OWN_REG))
    _ok(r, "this frame's registry reads the FX peers")
    got = {e["trust_domain"]: e for e in r.json()["peers"]}
    mine = got[PARTNER]
    assert (mine["cap"], mine["used"], mine["work_moved"], mine["reserved"], mine["room"]) == ("50", "3", "2", "15", "32"), mine
    assert [(o["reservation_id"], o["act"], o["payee_did"], o["amount"]) for o in mine["open"]] == [
        ("res-peers-002", "guild", AGENT2, "8"), ("res-peers-001", "a2a", AGENT2, "7")], mine
    assert got[PEER]["open"] == [] and got[PEER]["reserved"] == "0", got[PEER]


def test_a_frame_off_the_fx_routes_is_told_which_it_may_call():
    fresh()
    for method, path in (("GET", ASK), ("GET", LIST), ("POST", f"{LIST}/x"), ("DELETE", ASK)):
        r = CLIENT.request(method, path, headers=_headers(PARTNER_REG))
        _refused(r, 403, f"{method} {path}", says="the two reservation routes")


def test_the_migration_makes_the_models_table_and_replays_cleanly():
    import importlib.util
    from pathlib import Path
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    fresh()
    shape = ("SELECT column_name, data_type, is_nullable, character_maximum_length, numeric_precision, numeric_scale "
             "FROM information_schema.columns WHERE table_name = 'fx_reservations' ORDER BY column_name")
    indexes = "SELECT indexname FROM pg_indexes WHERE tablename = 'fx_reservations' ORDER BY indexname"
    checks = ("SELECT conname FROM pg_constraint WHERE conrelid = 'fx_reservations'::regclass AND contype IN ('c', 'p') "
              "ORDER BY conname")
    of_the_model = sql(shape), sql(indexes), sql(checks)
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0014_fx_reservations.py"
    spec = importlib.util.spec_from_file_location("teg_migration_0014", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0014_fx_reservations" and mod.down_revision == "0013_forensic_journal_index"
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
            mod.upgrade()
            mod.upgrade()   # every boot replays the migrations after 0001 (migration_bridge.py)
    assert (sql(shape), sql(indexes), sql(checks)) == of_the_model, (sql(shape), sql(indexes), sql(checks), of_the_model)
    _ok(ask("res-mig-0001", 1), "an ask on the migration's table")


TESTS = [fn for name, fn in sorted(globals().items(), key=lambda kv: getattr(kv[1], "__code__", None).co_firstlineno
                                   if callable(kv[1]) and hasattr(kv[1], "__code__") else 0)
         if name.startswith("test_") and callable(fn)]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 90 s (a hang is the failure)")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    for t in TESTS:
        signal.alarm(90)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {str(e)[:400]}")
            traceback.print_exc()
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
