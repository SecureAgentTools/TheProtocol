"""V0687 87-GW: the treaty walk's second part, Guild work between two networks (the steps W0 to W16). As in the first part nothing here opens a network connection or runs
docker: the walk is driven against its recorded answers (ModelRig), and the real rig against a layer that takes its calls apart route by route and lets the model answer.
"""
import ast
import inspect
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from test_treaty_walk_v0686_tw import Clock, FakeNet, _rig_with, tw, verdicts

D = Decimal
W = [f"W{n}" for n in range(17)]
BEFORE = W[:9]                                              # what can be walked while the treaty stays
GUILD_WRONG = sorted((name, step) for name, step in tw.WRONG_ANSWERS.items() if step in W)


class Rig(tw.ModelRig):
    """The model, with a diary: what the walk asked, when, and how low the poster's account got."""

    clock, lowest = None, D("1000")

    def __init__(self, **kw):
        super().__init__(**kw)
        self.diary = []

    def note(self, *what):
        self.diary.append((self.clock.t if self.clock else 0.0, *what))

    def asked(self, *what):
        return [e for e in self.diary if e[1:1 + len(what)] == what]

    def withdraw(self, frame, emergency):
        self.note("withdraw", frame, emergency)
        return super().withdraw(frame, emergency)

    def opt_in(self, frame):
        self.note("opt_in", frame)
        return super().opt_in(frame)

    def switch_set(self, frame, name, value):
        self.note("switch", frame, name, value)
        return super().switch_set(frame, name, value)

    def guild_post(self, poster, body):
        out = super().guild_post(poster, body)
        self.lowest = min(self.lowest, self.bal[poster.did])
        self.note("post", out[0], body["title"])
        return out

    def guild_act(self, poster, order_id, act, body=None):
        out = super().guild_act(poster, order_id, act, body)
        self.note(act, out[0], order_id)
        return out

    def guild_there(self, worker, registry, order_id, action, more):
        out = super().guild_there(worker, registry, order_id, action, more)
        self.note(action, out[0], order_id)
        return out

    def held_end(self, frame, order_id, ending, reason):
        out = super().held_end(frame, order_id, ending, reason)
        self.note("held_end", out[0], ending)
        return out


def walk(rig=None, acts=("guild",), **kw):
    """The Guild's part by itself unless the test names the acts."""
    rig, ck, lines = rig or Rig(), Clock(), []
    rig.clock = ck
    w = tw.run_walk(rig, rig.A, rig.B, person=True, auditor_ident=(rig.registry_name(rig.B), "auditor-1"), out=lines.append, sleep=ck.sleep, clock=ck.now, acts=acts, **kw)
    return w, rig, lines


def results(w):
    return {r["id"]: r for r in w.results}


def waited(w, words):
    """The waits whose label has these words."""
    return [x for x in w.waits if words in x["label"]]


def everything_is_back(w, rig, found="off", but=()):
    """No order stands, every agent is retired with nothing left out of an account, the switches read as they were found, and the walk says nothing else (`but`: how the lines
    begin that it does have to say)."""
    assert {o["status"] for o in rig.orders.values()} <= set(tw.ENDED), {k: o["status"] for k, o in rig.orders.items()}
    assert rig.bal == {} and [u[:len(b)] for u, b in zip([u for u in w.undone if "NOT" in u], but, strict=True)] == list(but), w.undone
    assert {rig.sw[(f, n)] for f in (rig.A, rig.B) for n in (tw.A2A_MODE, tw.AUDIT_MODE, tw.GUILD_MODE)} == {found}


# ── the steps ────────────────────────────────────────────────────────────────────────────────────
def test_the_table_names_every_step_of_the_whole_walk_in_its_order_and_with_its_title():
    w, rig, _ = walk(acts=tw.ACTS)
    assert [(r["id"], r["title"]) for r in w.results][1:] == [(sid, title) for sid, _, _, title in tw.STEPS]
    assert set(verdicts(w).values()) == {tw.PASS} and w.exit_code() == 0 and not w.not_walked
    assert [sid for sid, act, _, _ in tw.STEPS if act == "guild"] == W == list(tw.GUILD_EXPECTED)
    everything_is_back(w, rig)


@pytest.mark.parametrize("wrong,step", GUILD_WRONG)
def test_a_wrong_answer_fails_its_own_step_and_every_step_before_it_passes(wrong, step):
    w, _, _ = walk(rig=Rig(wrong=wrong))
    v = verdicts(w)
    assert v[step] == tw.FAIL, (v, results(w)[step])
    assert {v[s] for s in ["P0"] + W[:W.index(step)]} <= {tw.PASS}, v


@pytest.mark.parametrize("step", W)
def test_wrong_takes_the_name_of_a_step_and_each_of_the_seventeen_can_fail(step, capsys):
    assert tw.main(["--recorded", "--acts", "guild", "--wrong", step]) == 1
    assert f"[FAIL] {step} " in capsys.readouterr().out


def test_the_walk_passes_beside_other_peoples_work_under_the_same_treaty():
    w, rig, _ = walk(rig=Rig(foreign_guild=True, lag=1))
    assert set(verdicts(w).values()) == {tw.PASS}, verdicts(w)
    assert "(1, 1, 2, 2) expected" in results(w)["W3"]["got"]                          # the counts of the pages are read as they were before, and one more
    everything_is_back(w, rig)


# one answer of the model is changed, and nothing else: what a step looks at is seen to fail it, one thing at a time
def name_of(rig, args):
    return rig.orders[next(x for x in args if isinstance(x, str) and x in rig.orders)]["title"].rsplit(" ", 1)[-1]


def on(order, change, when=lambda rig, *args: True):
    """The change for one order of the walk alone (W1, O3, ...), and only `when` the question is that one."""
    return lambda out, rig, *args: change(out) if name_of(rig, args) == order and when(rig, *args) else out


def on_page(of, change):
    """The change of one opt-in on the partners page of net-a or net-b."""
    return lambda page, rig, frame: {"opt_ins": [change(page["opt_ins"][0])]} if frame == of else page


def code(n):
    return lambda out: (n, out[1])


def sentence(text):
    return lambda out: (out[0], {"detail": text})


def body(**kw):
    return lambda out: (out[0], {**out[1], **kw})


def stamp(**kw):
    return lambda out: (out[0], {**out[1], "cross_root": {**(out[1].get("cross_root") or {}), **kw}})


def order(**kw):
    return lambda out: {**out, "order": {**out["order"], **kw}}


def bids(**kw):
    return lambda out: {**out, "bids": [{**b, **kw} for b in out["bids"] or [{"id": 0}]]}


def event(kind, **kw):
    return lambda out: {**out, "events": [{**e, "payload": {**e["payload"], **kw}} if e["event_type"] == kind else e for e in out["events"]]}


def rows(**kw):
    return lambda out, rig, *args: [{**x, **kw} for x in out]


def doing(act):
    return lambda rig, *args: act in args


def at_the_end(rig, *args):
    return rig.treaty == "severed"


def after_acts(n):
    """Once the administrators' act was asked for that often: W14 asks first, W15 second."""
    return lambda rig, *args: len(rig.asked("held_end")) == n


def said_to_be_over(out):
    return {**out, "events": out["events"] + [{"event_type": "cancelled", "payload": {"via": "treaty_ended"}}]}


HELD = "the treaty with root-b.example has ended. "
SPOILED = [
    ("W1", "guild_there", on("W1", lambda out: (409, out[1]) if out[0] == 403 else out)),
    ("W1", "guild_there", on("W1", lambda out: (403, {"detail": "Host registry returned 403: not for you"}) if out[0] == 403 else out)),
    ("W1", "guild_there", on("W1", lambda out: (403, {"detail": out[1]["detail"].split(": ", 1)[1]}) if out[0] == 403 else out)),        # refused at home, never asked at A
    ("W1", "guild_order", on("W1", bids(bidder_did="did:theprotocol:somebody"))),
    ("W2", "guild_board", rows(host_root="root-x.example")),
    ("W2", "guild_order", on("W1", lambda out: bids(bidder_did="did:theprotocol:somebody")(out) if out["bids"] else out)),
    ("W2", "guild_there", on("W1", lambda out: (202, out[1]) if out[0] == 200 else out, doing("bid"))),
    ("W3", "guild_act", on("W1", stamp(home_root="root-x.example"), doing("award"))), ("W3", "guild_act", on("W1", stamp(host_root="root-x.example"), doing("award"))),
    ("W3", "guild_act", on("W1", stamp(governing_policy="home_frame"), doing("award"))), ("W3", "guild_act", on("W1", stamp(treaty=None), doing("award"))),
    ("W3", "guild_act", on("W1", body(reservation_id="crr_another"), doing("award"))), ("W3", "guild_act", on("W1", body(reserved_amount="1.2"), doing("award"))),
    ("W3", "guild_act", on("W1", body(reserved_amount=None), doing("award"))), ("W3", "guild_act", on("W1", body(reserved_currency=None), doing("award"))),
    ("W3", "partners", on_page("net-a", lambda o: {**o, "guild_work": {"here": 0, "there": 0}})), ("W3", "partners", on_page("net-b", lambda o: {**o, "guild_work": {"here": 0, "there": 0}})),
    ("W4", "guild_there", on("W1", code(500), doing("submit"))),
    ("W5", "guild_order", on("W1", lambda out: order(status="submitted")(out) if out["order"]["status"] == "settled" else out)),        # paid, and the order does not say so
    ("W5", "guild_order", on("W1", event("settled", fx_route_id=None))), ("W5", "guild_order", on("W1", event("settled", cross_root=None))),
    ("W5", "partners", on_page("net-b", lambda o: {**o, "frames": [{**fr, "inbound": {**fr["inbound"], "work_moved": "0"}} for fr in o["frames"]]})),
    ("W6", "guild_credentials", rows(host_root=None)), ("W6", "guild_credentials", rows(stars=5)), ("W6", "guild_credentials", rows(verified="yes")),
    ("W6", "guild_credentials", lambda out, rig, *args: out * 2), ("W6", "guild_credentials", rows(order_id="gwo_another")),
    ("W7", "guild_there", on("W7", code(409))), ("W7", "guild_there", on("W7", sentence("Host registry returned 403: not for you"))),
    ("W7", "guild_there", on("W7", sentence("collateral stays inside one network"))), ("W7", "guild_order", on("W7", bids(bidder_did="did:theprotocol:somebody"))),
    ("W8", "guild_order", on("W8", event("settled", rail=None))), ("W8", "guild_order", on("W8", lambda out: order(status="submitted")(out) if out["order"]["status"] == "disputed" else out)),
    ("W8", "guild_act", on("W8", code(202), doing("verify"))),
    ("W9", "guild_there", on("W9", code(409))), ("W9", "guild_there", on("W9", sentence("No Guild work starts with net-a.example now. No bid was placed."))),
    ("W9", "guild_there", on("W9", sentence("Host registry returned 403: it opens no new act"))), ("W9", "guild_order", on("W9", bids(bidder_did="did:theprotocol:somebody"))),
    ("W9", "guild_act", on("O4", code(500), doing("award"))), ("W9", "guild_act", on("O4", sentence("the treaty is draining"), doing("award"))), ("W9", "guild_order", on("O4", order(status="awarded"))),
    ("W10", "guild_there", on("O1", code(409), doing("submit"))),
    ("W11", "guild_order", on("O2", event("cancelled", via="deadline"))), ("W11", "guild_order", on("O2", said_to_be_over), "award-stays-after-the-end"),
    ("W12", "guild_order", on("O4", event("bid_withdrawn", bid_id=0))), ("W12", "guild_order", on("O4", bids(status="open"), at_the_end)),
    ("W13", "guild_order", on("O3", order(status="settling"), at_the_end)),
    ("W13", "guild_order", on("O3", order(waits_for_administrator=None))), ("W13", "guild_act", on("O3", code(403), at_the_end)),
    ("W13", "guild_act", on("O3", sentence(HELD), at_the_end)), ("W13", "dispute_queue", rows(endings=["paid"])), ("W13", "dispute_queue", rows(guild_order_id="gwo_another")),
    ("W13", "dispute_queue", rows(kind="dispute")),
    ("W14", "guild_order", on("O3", order(status="settling"), after_acts(1))), ("W14", "held_end", on("O3", code(403), doing("paid"))), ("W14", "held_end", on("O3", sentence(HELD), doing("paid"))),
    ("W15", "guild_order", on("O3", order(status="submitted"), after_acts(2))), ("W15", "held_end", on("O3", code(202), doing("returned"))), ("W15", "partners", on_page("net-a", lambda o: {**o, "guild_work": {"here": o["guild_work"]["here"] + (o["treaty"] == "severed"), "there": 0}})),
    ("W15", "dispute_queue", lambda out, rig, *args: out or [{"kind": "held", "guild_order_id": oid, "endings": ["returned"]} for oid, o in rig.orders.items() if o["title"].endswith("O3")]),
    ("W16", "guild_order", lambda out, rig, *args: order(status="expired")(out) if out["order"]["status"] == "open" and after_acts(2)(rig) else out),      # over, and no bounty came back
    ("W16", "guild_order", on("W9", order(status="open"))), ("W16", "guild_act", on("W9", code(202), doing("cancel"))),
]


@pytest.mark.parametrize("step,method,change,wrong", [(*row, None)[:4] for row in SPOILED], ids=[f"{row[0]}-{row[1]}-{n}" for n, row in enumerate(SPOILED)])
def test_each_thing_a_step_looks_at_can_fail_it(step, method, change, wrong):
    plain = getattr(Rig, method)
    rig = type("Spoiled", (Rig,), {method: lambda self, *args, **kw: change(plain(self, *args, **kw), self, *args)})(wrong=wrong)
    w, _, _ = walk(rig=rig)
    v = verdicts(w)
    assert v[step] == tw.FAIL and {v[s] for s in ["P0"] + W[:W.index(step)]} == {tw.PASS}, (v, results(w)[step])


class Leaks(Rig):
    """Answers as it should, and half a unit moves all the same."""
    to = None

    def leak(self, o):
        self.bal[o[self.to]] += D("0.5")

    def _verify(self, o, body):
        if self.leaks == "W13" and self.treaty == "severed":
            self.leak(o)
        return super()._verify(o, body)

    def held_end(self, frame, order_id, ending, reason):
        if (self.leaks, ending) in (("W14", "paid"), ("W15", "returned")):
            self.leak(self.orders[order_id])
        return super().held_end(frame, order_id, ending, reason)


@pytest.mark.parametrize("to", ["worker_did", "poster_did"])
@pytest.mark.parametrize("step", ["W13", "W14", "W15"])
def test_units_that_move_behind_the_right_answer_fail_the_step_and_stop_the_walk(step, to):
    rig = Leaks()
    rig.leaks, rig.to = step, to
    w, _, _ = walk(rig=rig)
    assert verdicts(w)[step] == tw.FAIL and {verdicts(w)[s] for s in W[:W.index(step)]} == {tw.PASS} and w.stopped == f"{step}: the amount did not fit"


def test_a_bounty_that_does_not_come_back_with_the_sweep_fails_w11():
    class Keeps(Rig):
        def _back(self, o, kept=False, **more):
            super()._back(o, kept=kept or more.get("via") == "treaty_ended", **more)
    w, _, _ = walk(rig=Keeps())
    assert verdicts(w)["W11"] == tw.FAIL and "reads cancelled" in results(w)["W11"]["got"] and w.stopped == "W11: the amount did not fit"


def test_an_act_that_breaks_off_after_it_closed_the_order_is_no_pass():
    class BreaksOff(Rig):
        def held_end(self, frame, order_id, ending, reason):
            if ending == "returned":
                self._back(self.orders[order_id], kept=True)
                return 500, {"detail": "Internal Server Error"}
            return super().held_end(frame, order_id, ending, reason)
    w, _, _ = walk(rig=BreaksOff())
    assert verdicts(w)["W15"] == tw.FAIL and "the order reads cancelled" in results(w)["W15"]["got"]


def refuses(method, code, when, times=10 ** 6):
    """The model, but this call is answered `code` and does nothing, the first `times` times that `when(rig, *args)` holds."""
    plain, left = getattr(Rig, method), [times]

    def call(self, *args):
        if left[0] > 0 and when(self, *args):
            left[0] -= 1
            return code, {"detail": "not today"}
        return plain(self, *args)
    return type("Refuses", (Rig,), {method: call})()


def of(order, act):
    return lambda rig, *args: act in args and name_of(rig, args) == order


def titled(order):
    return lambda rig, poster, body: body["title"].endswith(order)


@pytest.mark.parametrize("method,code,when,step,words", [
    ("guild_post", 503, titled("W1"), "W2", "W1 posted no order"), ("guild_there", 400, doing("bid"), "W3", "W2 made no bid"), ("guild_act", 400, doing("award"), "W4", "W3 made no award"),
    ("guild_there", 400, doing("submit"), "W5", "W4 handed nothing in"), ("guild_post", 503, titled("W8"), "W8", "W7 posted no plain order"),
])
def test_a_step_that_has_nothing_to_go_on_is_not_measured_and_says_what_is_missing(method, code, when, step, words):
    w, _, _ = walk(rig=refuses(method, code, when), keep_treaty=True)
    assert verdicts(w)[step] == tw.NOT_MEASURED and words in results(w)[step]["note"], results(w)[step]


@pytest.mark.parametrize("method,code,when,words", [
    ("guild_there", 503, of("O2", "bid"), "the bid on O2 was answered HTTP 503 not today"), ("guild_act", 400, of("O2", "award"), "the award of O2 was answered HTTP 400 not today"),
    ("guild_there", 500, of("O3", "submit"), "the work of O3 could not be handed in: HTTP 500 not today"),
])
def test_what_keeps_the_treaty_from_being_wound_down_is_said_in_the_registrys_words(method, code, when, words):
    w, rig, _ = walk(rig=refuses(method, code, when, times=1))
    assert results(w)["W9"]["note"] == f"could not be measured: an order that the steps after the withdrawal need could not be prepared: {words}; B has NOT withdrawn"
    assert rig.treaty == "active"
    everything_is_back(w, rig)


def test_an_order_that_can_not_be_cancelled_fails_w16_and_is_named():
    w, rig, _ = walk(rig=refuses("guild_act", 503, of("W9", "cancel")))
    assert verdicts(w)["W16"] == tw.FAIL and "cancelled: W7, O4; NOT cancelled: W9: HTTP 503 not today, it reads open" in results(w)["W16"]["got"]
    assert [u for u in w.undone if "(W9)" in u and "NOT ended" in u]


@pytest.mark.parametrize("refused", [False, True])                       # A's own withdrawal, or the end of the treaty
def test_what_comes_after_the_end_is_not_measured_while_the_treaty_has_not_ended(refused):
    class StaysOn(Rig):
        def withdraw(self, frame, emergency):
            if frame == self.A and emergency is refused:
                raise tw.Unmeasured("the withdrawal answered HTTP 500")
            return super().withdraw(frame, emergency)
    w, rig, _ = walk(rig=StaysOn())
    assert {verdicts(w)[s] for s in W[:11]} == {tw.PASS} and {verdicts(w)[s] for s in W[11:]} == {tw.NOT_MEASURED}
    assert all("the withdrawal answered HTTP 500" in results(w)[s]["note"] for s in W[11:]) and {o["status"] for o in rig.orders.values()} <= set(tw.ENDED)


def test_a_bid_that_stands_from_before_is_not_taken_for_the_answer_to_a_new_one():
    class OneBid(Rig):
        def _at_the_host(self, worker, o, action, more):
            return (409, "You have a bid on this order") if action == "bid" and o["bids"] else super()._at_the_host(worker, o, action, more)
    w, _, _ = walk(rig=OneBid(wrong="bid-off-accepted"))
    assert (verdicts(w)["W1"], verdicts(w)["W2"]) == (tw.FAIL, tw.FAIL) and "HTTP 409" in results(w)["W2"]["got"]


def test_an_order_that_names_no_fee_is_not_judged_and_not_accepted():
    class NoFee(Rig):
        def guild_order(self, frame, order_id):
            out = super().guild_order(frame, order_id)
            out["order"].pop("fee_bps")
            return out
    w, rig, _ = walk(rig=NoFee())
    assert verdicts(w)["W5"] == tw.NOT_MEASURED and "names no Guild fee" in results(w)["W5"]["note"]
    assert not [o for o in rig.orders.values() if any(e["event_type"] == "verified" for e in o["events"])]
    everything_is_back(w, rig)


def test_pages_that_stop_counting_are_not_measured():
    class Stops(Rig):
        def partners(self, frame):
            page = super().partners(frame)
            if any(o["bids"] for o in self.orders.values()):
                page["opt_ins"][0]["guild_work"] = {"here": None, "there": None}
            return page
    w, rig, _ = walk(rig=Stops())
    assert verdicts(w)["W3"] == tw.NOT_MEASURED and "could not count their Guild work" in results(w)["W3"]["note"]


def test_a_registry_that_issues_no_credential_leaves_one_step_not_measured_and_the_walk_goes_on():
    w, rig, _ = walk(rig=Rig(issues_credentials=False), stop_on_fail=True)
    v = verdicts(w)
    assert v.pop("W6") == tw.NOT_MEASURED and set(v.values()) == {tw.PASS} and not w.stopped and w.exit_code() == 1
    assert "issued no credential" in results(w)["W6"]["note"]


# ── the acts can be walked by themselves, and the treaty can be kept ───────────────────────────────
@pytest.mark.parametrize("keep", [False, True])
@pytest.mark.parametrize("acts", [("a2a",), ("audit_grants",), ("guild",), ("a2a", "audit_grants"), ("a2a", "guild"), ("audit_grants", "guild"), tw.ACTS])
def test_any_acts_are_walked_by_themselves_and_the_treaty_is_ended_once_or_not_at_all(acts, keep):
    w, rig, _ = walk(rig=Rig(lag=1), acts=acts, keep_treaty=keep)
    want = [sid for sid, act, after, _ in tw.STEPS if act in acts and not (after and keep)]
    assert list(verdicts(w).items()) == [(sid, tw.PASS) for sid in ["P0"] + want]
    assert [x["id"] for x in w.not_walked] == [sid for sid, _, _, _ in tw.STEPS if sid not in want] and w.exit_code() == 0
    assert [e[2:] for e in rig.asked("withdraw")] == ([] if keep else [(rig.B, False), (rig.A, False), (rig.A, True)])
    assert rig.treaty == ("active" if keep else "severed") and not rig.asked("opt_in")
    everything_is_back(w, rig)


def test_each_act_makes_only_the_agents_it_needs():
    made = []

    class Makes(Rig):
        def new_agent(self, frame, label, fund):
            made.append((frame, label, fund))
            return super().new_agent(frame, label, fund)
    w, rig, _ = walk(rig=Makes(), acts=("audit_grants",))
    assert made == [(rig.B, "carrier", D("0"))] and verdicts(w)["G3"] == tw.PASS
    made.clear()
    walk(rig=Makes(), acts=("a2a", "audit_grants"))
    assert [label for _, label, _ in made] == ["payer", "payee"]                      # the payee carries it then
    made.clear()
    walk(rig=Makes())
    assert made == [(rig.A, "poster", D("20")), (rig.B, "worker", D("0"))]
    made.clear()
    w, _, _ = walk(rig=Makes(audit_off=(rig.B,)), acts=("audit_grants",))
    assert w.stopped.startswith("P0") and not made


def test_the_names_of_the_acts():
    assert tw.named_acts("guild, A2A") == ("a2a", "guild") and tw.named_acts(",".join(tw.ACTS)) == tw.ACTS
    for text, words in (("guild,loans", "not loans"), ("", "a2a, audit_grants, guild"), (" , ", "a2a, audit_grants, guild")):
        with pytest.raises(ValueError, match=words):
            tw.named_acts(text)


def test_the_report_names_the_steps_that_were_not_walked_and_never_counts_them(tmp_path, capsys):
    rep = tmp_path / "r.md"
    assert tw.main(["--recorded", "--acts", "guild", "--keep-treaty", "--report", str(rep)]) == 0
    out, text = capsys.readouterr().out, rep.read_text()
    line = "summary: PASS 10, FAIL 0, NOT MEASURED 0, not run 0; not walked, as asked: 28"
    assert line in out and line in text and "acts: Guild work; the treaty was kept (--keep-treaty)" in text
    for sid, act, after, title in tw.STEPS:
        told = f"{sid} {title} (" + ("--keep-treaty: " if act == "guild" else f"{tw.ACT_WORDS[act]} are not among --acts guild)")
        assert (f"- {told}" in text and f"not walked, as asked: {told}" in out) == (sid not in BEFORE), sid


@pytest.mark.parametrize("args,words", [
    (["--acts", "guild,loans"], "not loans"), (["--acts", ""], "--acts knows"), (["--wrong", "W9", "--keep-treaty"], "the step W9 is not walked"),
    (["--wrong", "settle-pays-nothing", "--acts", "guild"], "the step A4 is not walked"), (["--wrong", "W99"], "invalid choice"),
])
def test_the_command_line_refuses_what_can_not_be_walked(args, words, capsys):
    with pytest.raises(SystemExit) as e:
        tw.main(["--recorded", *args])
    assert e.value.code == 2 and words in capsys.readouterr().err


def test_the_fund_covers_what_the_posters_orders_need_at_once(capsys):
    w, rig, _ = walk(fund="8")
    assert set(verdicts(w).values()) == {tw.PASS} and rig.lowest == D("0.4")           # eight amounts are enough, and not much more than enough
    assert verdicts(walk(fund="7")[0])["W9"] == tw.NOT_MEASURED
    assert tw.main(["--recorded", "--acts", "guild", "--fund", "7.9"]) == 2 and "eight times" in capsys.readouterr().out
    assert tw.main(["--recorded", "--acts", "a2a", "--fund", "7"]) == 0                # the payments by themselves need seven, as before


# ── one treaty ───────────────────────────────────────────────────────────────────────────────────
def test_the_four_orders_exist_before_the_withdrawal_and_new_work_is_asked_for_in_the_same_moment():
    _, rig, _ = walk(acts=tw.ACTS, rig=Rig(lag=1))
    at = [i for i, e in enumerate(rig.diary) if e[1] == "withdraw"]
    titles = [e[3] for e in rig.diary[:at[0]] if e[1] == "post"]
    assert titles == [f"treaty walk: {name}" for name in ("W1", "W7", "W8", "O1", "O2", "O3", "O4")]
    after = rig.diary[at[0]:at[0] + 4]
    assert [e[1:3] for e in after] == [("withdraw", rig.B), ("post", 200), ("bid", 403), ("award", 409)] and len({e[0] for e in after}) == 1     # no second passed


def test_an_order_that_can_not_be_prepared_keeps_the_other_side_from_withdrawing():
    class NoThird(Rig):
        def guild_post(self, poster, body):
            return (503, {"detail": "busy"}) if body["title"].endswith("O3") else super().guild_post(poster, body)
    w, rig, _ = walk(rig=NoThird(), acts=tw.ACTS)
    v = verdicts(w)
    assert rig.treaty == "active" and not rig.asked("withdraw")
    assert {v[s] for s in W[9:] + ["A6", "A7", "G6b"]} == {tw.NOT_MEASURED} and {v[s] for s in BEFORE} == {tw.PASS}
    assert "O3 was not posted" in results(w)["W9"]["note"] and "B has NOT withdrawn" in results(w)["W9"]["note"]
    everything_is_back(w, rig)


def test_the_steps_after_the_end_are_measured_when_the_treaty_ended_by_itself():
    class AtItsSunset(Rig):
        def withdraw(self, frame, emergency):
            if emergency:
                super().withdraw(frame, True)
                raise tw.Unmeasured("the withdrawal answered HTTP 409: the treaty ended at its sunset")
            super().withdraw(frame, False)
    w, rig, _ = walk(rig=AtItsSunset())
    assert {verdicts(w)[s] for s in W[11:]} == {tw.PASS} and rig.treaty == "severed"


# ── the waits ────────────────────────────────────────────────────────────────────────────────────
def test_every_wait_of_the_guilds_steps_has_a_name_a_number_and_its_reason():
    src = inspect.getsource(tw)
    part = src[src.index("# ── Guild work between two networks"):src.index("def preflight(")]
    calls = [n for n in ast.walk(ast.parse(part)) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "wait_for"]
    limits = [c.args[3].id for c in calls if isinstance(c.args[3], ast.Name)]
    named = {"READY_WAIT_S", "BOARD_WAIT_S", "AWARD_WAIT_S", "PAY_WAIT_S", "CONFIRM_WAIT_S", "PAGE_WAIT_S", "SWEEP_WAIT_S"}
    assert len(limits) == len(calls) and set(limits) == named                            # none waits for a bare number, and none of the names is idle
    for name in named:
        line = next(x for x in part.splitlines() if x.startswith(f"{name} ="))
        assert len(line.split("#", 1)[1]) > 40, name
    assert all(any(k.arg == "label" for k in c.keywords) for c in calls)                 # each is printed with the seconds it took


class LateHost(Rig):
    """A's registry is still starting: the first `late` calls of the worker's registry find nobody."""
    late = 3

    def guild_there(self, worker, registry, order_id, action, more):
        if self.late > 0:
            self.late -= 1
            return 502, {"detail": "Host registry unreachable"}
        return super().guild_there(worker, registry, order_id, action, more)


def test_w1_waits_until_the_restarted_registry_answers_and_takes_no_other_answer_for_the_refusal():
    w, _, _ = walk(rig=LateHost())
    assert verdicts(w)["W1"] == tw.PASS and waited(w, "W1: A answers")[0]["seconds"] == 30
    never = LateHost()
    never.late = 1000
    w, _, _ = walk(rig=never)
    assert verdicts(w)["W1"] == tw.FAIL and waited(w, "W1: A answers")[0]["seconds"] >= tw.READY_WAIT_S and "unreachable" in results(w)["W1"]["got"]


def test_w1_asks_for_the_registry_by_the_next_name_when_the_first_is_not_known():
    class ByAddress(Rig):
        def names_at_the_other(self, frame):
            return ["a name nobody knows", self.HOST]
    assert set(verdicts(walk(rig=ByAddress())[0]).values()) == {tw.PASS}

    class NoName(Rig):
        def names_at_the_other(self, frame):
            return []
    w, _, _ = walk(rig=NoName())
    assert verdicts(w)["W1"] == tw.NOT_MEASURED and "registry_name" in results(w)["W1"]["note"]


def test_w2_waits_for_the_board_and_says_when_the_order_never_came():
    w, _, _ = walk(rig=Rig(board_lag=8))
    assert verdicts(w)["W2"] == tw.PASS and waited(w, "W2: ")[0]["seconds"] == 40
    w, _, _ = walk(rig=Rig(board_lag=1000))
    assert verdicts(w)["W2"] == tw.FAIL and "not on B's board after 240 s" in results(w)["W2"]["got"]
    assert {verdicts(w)[s] for s in W[3:]} == {tw.NOT_MEASURED}


def test_w3_asks_for_the_award_again_while_the_other_ledger_keeps_no_room_and_gives_up_in_the_end():
    w, rig, _ = walk(rig=Rig(room_lag=12))
    assert verdicts(w)["W3"] == tw.PASS and "HTTP 200 on ask 13" in results(w)["W3"]["got"] and waited(w, "keeps room")[0]["seconds"] == 120
    w, rig, _ = walk(rig=Rig(room_lag=1000))
    assert verdicts(w)["W3"] == tw.FAIL and "has not read its registry's switches yet" in results(w)["W3"]["got"] and waited(w, "keeps room")[0]["seconds"] >= tw.AWARD_WAIT_S
    assert not rig.asked("award", 200)
    everything_is_back(w, rig)


class SlowPages(Rig):
    """A's page has the other ledger's answer late: a room shows `late` reads after the award, and stays as long after the payment."""
    late, seen = 4, None

    def partners(self, frame):
        page = super().partners(frame)
        if frame != self.A:
            return page
        fresh = page["opt_ins"][0]["frames"][0]["outbound"]["reservations"]
        self.seen = [*(self.seen or []), fresh][-self.late - 1:]
        page["opt_ins"][0]["frames"][0]["outbound"]["reservations"] = self.seen[0]
        return page


def test_the_pages_may_show_a_room_and_its_end_late_but_not_never():
    w, _, _ = walk(rig=SlowPages())
    assert {verdicts(w)[s] for s in W} == {tw.PASS}
    assert waited(w, "W3: both pages")[0]["seconds"] > 0 and waited(w, "W5: the room is gone")[0]["seconds"] > 0

    class Stays(Rig):
        def partners(self, frame):
            page = super().partners(frame)
            if frame == self.A and any(o["status"] == "settled" for o in self.orders.values()):
                page["opt_ins"][0]["guild_work"]["here"] += 1                            # A goes on counting an order that is over
            return page
    w, _, _ = walk(rig=Stays())
    assert verdicts(w)["W5"] == tw.FAIL and waited(w, "W5: the room is gone")[0]["seconds"] >= tw.PAGE_WAIT_S and not w.stopped        # the amounts were right


def test_w7_proves_nothing_while_the_board_is_old():
    class OldBoard(Rig):
        def guild_board(self, frame):
            return [x for x in super().guild_board(frame) if x["title"] == "treaty walk: W1"]
    w, _, _ = walk(rig=OldBoard())
    assert verdicts(w)["W7"] == tw.NOT_MEASURED and "proves nothing" in results(w)["W7"]["note"] and waited(w, "W7: ")[0]["seconds"] >= tw.BOARD_WAIT_S


def test_the_sweep_has_its_minutes_after_the_end():
    w, _, _ = walk(rig=Rig(sweeper_lag=9))
    assert {verdicts(w)[s] for s in W[11:]} == {tw.PASS} and 0 < waited(w, "W11: ")[0]["seconds"] <= tw.SWEEP_WAIT_S


# ── a payment is asked for once while nobody knows what became of it ──────────────────────────────
class Claims(Rig):
    """The accept's payment is under way when the registry answers (or does not answer), and `reads` reads of the order later it has come to an end."""
    reads, pays, answers, once = 3, True, (502, {"detail": "The payment of the Guild order is not confirmed. The order stays `settling` until then."}), None

    def _verify(self, o, body):
        if not body.get("accept") or o["status"] != "submitted" or self.once:
            return super()._verify(o, body)
        self.once, o["status"], o["later"] = o["id"], "settling", (self.reads, body)
        if self.answers is None:
            raise tw.Unmeasured("POST /api/v1/guild/orders did not answer (TimeoutError)")
        return self.answers

    def guild_order(self, frame, order_id):
        o = self.orders[order_id]
        left, body = o.get("later") or (None, None)
        if left is not None and o["status"] == "settling":
            o["later"] = (left - 1, body)
            if left <= 0:
                o["status"] = "submitted"
                if self.pays:
                    super()._verify(o, body)
        return super().guild_order(frame, order_id)


@pytest.mark.parametrize("answers", [Claims.answers, (504, {}), (409, {"detail": "another accept of this order is under way"}), None])
def test_a_payment_that_is_confirmed_later_is_read_and_never_asked_for_again(answers):
    rig = Claims()
    rig.answers = answers
    w, rig, _ = walk(rig=rig)
    assert set(verdicts(w).values()) == {tw.PASS}, verdicts(w)
    assert len([e for e in rig.diary if e[1] == "verify" and e[3] == rig.once]) == (1 if answers else 0)                  # the one that never answered is not in the diary
    assert waited(w, "not confirmed at once")[0]["ok"] and f"HTTP {answers[0] if answers else None}" in results(w)["W5"]["got"]


@pytest.mark.parametrize("status", [502, 504])
def test_an_answer_that_does_not_say_what_became_of_the_payment_is_followed_by_reading(status):
    class Unsure(Rig):
        asks = 0

        def _verify(self, o, body):
            if body.get("accept") and not self.asks:
                self.asks += 1
                o["later"] = 4                                  # the order reads submitted for a while yet: the payment is made behind the answer
                return status, {"detail": "the gateway gave up"}
            return super()._verify(o, body)

        def guild_order(self, frame, order_id):
            o = self.orders[order_id]
            if o.get("later"):
                o["later"] -= 1
                if not o["later"]:
                    super()._verify(o, {"accept": True, "stars": tw.STARS})
            return super().guild_order(frame, order_id)
    w, rig, _ = walk(rig=Unsure())
    assert set(verdicts(w).values()) == {tw.PASS} and f"HTTP {status}" in results(w)["W5"]["got"] and "on ask" not in results(w)["W5"]["got"]


def test_a_payment_that_never_comes_to_an_end_is_left_alone_and_named():
    rig = Claims()
    rig.reads = 10 ** 6
    w, rig, _ = walk(rig=rig)
    assert verdicts(w)["W5"] == tw.FAIL and w.stopped.startswith("W5") and verdicts(w)["W6"] == tw.NOT_RUN
    assert waited(w, "not confirmed at once")[0]["seconds"] >= tw.CONFIRM_WAIT_S and len(rig.asked("verify")) == 1
    told = [u for u in w.undone if "NOT" in u]
    assert len(told) == 3 and "reads settling  <-- NOT ended: its bounty is still in escrow" in told[0] and "nothing the walk can do" in told[0]
    assert all("NOT retired" in u and rig.once in u for u in told[1:]) and len(rig.bal) == 2               # the two agents the order names stay until it is over


def test_a_payment_that_was_taken_back_is_an_answer_and_not_waited_for_any_longer():
    rig = Claims()
    rig.pays = False
    w, rig, _ = walk(rig=rig)
    r = results(w)["W5"]
    assert r["verdict"] == tw.FAIL and "the order reads submitted" in r["got"] and "grew by 0.000000" in r["got"] and waited(w, "not confirmed at once")[0]["seconds"] < 60
    assert len(rig.asked("verify")) == 2                                                   # the accept, and the rejection that ended the order when the walk undid
    everything_is_back(w, rig)


def test_an_accept_that_got_no_answer_and_did_nothing_is_not_repeated():
    class Lost(Rig):
        asks = 0

        def _verify(self, o, body):
            if body.get("accept"):
                self.asks += 1
                raise tw.Unmeasured("POST /api/v1/guild/orders did not answer (TimeoutError)")
            return super()._verify(o, body)
    w, rig, _ = walk(rig=Lost())
    assert verdicts(w)["W5"] == tw.FAIL and rig.asks == 1 and waited(w, "not confirmed at once")[0]["seconds"] >= tw.CONFIRM_WAIT_S
    everything_is_back(w, rig)


@pytest.mark.parametrize("refusal", [403, 409, 429, 503])
@pytest.mark.parametrize("act,step", [("_award", "W3"), ("_verify", "W5")])
def test_every_refusal_that_may_be_over_a_moment_later_is_asked_again_and_no_other_is(act, step, refusal):
    def twice(status):
        class Refuses(Rig):
            left = 2

            def _refuse(self, o, body):
                self.left -= 1
                return (status, {"detail": "not now. Nothing was awarded."}) if self.left >= 0 else getattr(Rig, act)(self, o, body)
        setattr(Refuses, act, Refuses._refuse)
        return walk(rig=Refuses())[0]
    assert verdicts(twice(refusal))[step] == tw.PASS
    got = results(twice(400))[step]
    assert got["verdict"] == tw.FAIL and "HTTP 400" in got["got"] and "on ask 2" not in got["got"] and "on ask 3" not in got["got"]


def test_a_refused_payment_moved_nothing_and_is_asked_for_again():
    w, rig, _ = walk(rig=Rig(payment_lag=5))
    assert verdicts(w)["W5"] == tw.PASS and "HTTP 200 on ask 6" in results(w)["W5"]["got"] and waited(w, "takes the payment")[0]["seconds"] == 50
    w, rig, _ = walk(rig=Rig(payment_lag=1000))
    assert verdicts(w)["W5"] == tw.FAIL and waited(w, "takes the payment")[0]["seconds"] >= tw.PAY_WAIT_S and not waited(w, "not confirmed at once")
    everything_is_back(w, rig)


# ── the amounts are measured where they arrive ───────────────────────────────────────────────────
def test_no_number_is_taken_from_the_registry_that_pays():
    class Boasts(Rig):
        def _verify(self, o, body):
            st, b = super()._verify(o, body)
            return st, dict(b, payout=999, fee=999, reserved_amount="999")
    assert set(verdicts(walk(rig=Boasts())[0]).values()) == {tw.PASS}


def test_without_the_room_on_the_other_page_no_payment_is_asked_for():
    w, rig, _ = walk(rig=Rig(wrong="award-keeps-no-room"))
    assert verdicts(w)["W5"] == tw.NOT_MEASURED and "it was not asked for" in results(w)["W5"]["note"]
    assert verdicts(w)["W6"] == tw.NOT_MEASURED and "W5 paid nothing" in results(w)["W6"]["note"]
    assert {e[2] for e in rig.asked("verify")} == {200} and not [o for o in rig.orders.values() if any(e["event_type"] == "verified" for e in o["events"])]
    everything_is_back(w, rig)


@pytest.mark.parametrize("rate,verdict", [("0.99", tw.PASS), ("0.5", tw.FAIL), ("1.2", tw.FAIL)])
def test_a_rate_that_is_given_narrows_what_the_payment_may_be(rate, verdict):
    assert verdicts(walk(rate=rate)[0])["W5"] == verdict


@pytest.mark.parametrize("factor,verdict", [("1", tw.PASS), ("0.9999", tw.PASS), ("0.99", tw.FAIL), ("1.01", tw.FAIL)])
def test_a_payment_may_drift_with_the_price_by_a_fifth_of_a_percent_and_no_more(factor, verdict):
    class Off(Rig):
        def _pay_worker(self, o, part, fee=D("0")):
            super()._pay_worker(o, part * D(factor), fee)
    assert verdicts(walk(rig=Off())[0])["W5"] == verdict


def test_units_that_leave_the_posters_account_beside_the_bounty_stop_the_walk():
    class Nibbles(Rig):
        def _verify(self, o, body):
            out = super()._verify(o, body)
            if body.get("accept"):
                self.bal[o["poster_did"]] -= D("0.01")
            return out
    w, _, _ = walk(rig=Nibbles())
    assert verdicts(w)["W5"] == tw.FAIL and w.stopped.startswith("W5: the amount did not fit") and "holds 18.990000 (19.000000 expected)" in results(w)["W5"]["got"]


# ── the start check ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("kw,words", [
    (dict(guild_off=("net-b",)), "the Guild is not switched on at net-b"), (dict(no_counts=("net-a",)), "net-a does not count Guild work"), (dict(), "the treaty reads 'draining'"),
])
def test_the_start_check_makes_nothing_when_guild_work_can_not_be_walked(kw, words):
    rig = Rig(**kw)
    if not kw:
        rig.treaty = "draining"
    w, rig, _ = walk(rig=rig)
    assert verdicts(w)["P0"] == tw.FAIL and words in w.stopped and {verdicts(w)[s] for s in W} == {tw.NOT_RUN}
    assert not rig.agents and not rig.orders and not rig.diary and w.exit_code() == 1


def test_the_start_check_asks_nothing_about_an_act_that_is_not_walked():
    both = ("net-a", "net-b")
    for rig, acts in ((Rig(guild_off=both, no_counts=both), ("a2a", "audit_grants")), (Rig(audit_off=both), ("a2a", "guild"))):
        assert set(verdicts(walk(rig=rig, acts=acts)[0]).values()) == {tw.PASS}


# ── the switches ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("found,sets", [
    ("on", [("net-a", "off"), ("net-a", "on")]),
    ("off", [("net-b", "on"), ("net-a", "on"), ("net-b", "off"), ("net-a", "off")]),
    ("unset", [("net-b", "on"), ("net-a", "on"), ("net-b", "unset"), ("net-a", "unset")]),
])
def test_a_registry_is_restarted_only_when_its_switch_has_to_move(found, sets):
    rig = Rig()
    rig.sw.update({(f, tw.GUILD_MODE): found for f in (rig.A, rig.B)})
    w, rig, _ = walk(rig=rig, keep_treaty=True)
    assert [(e[2], e[4]) for e in rig.asked("switch")] == sets and {e[3] for e in rig.asked("switch")} == {tw.GUILD_MODE}
    assert set(verdicts(w).values()) == {tw.PASS} and {rig.sw[(f, tw.GUILD_MODE)] for f in (rig.A, rig.B)} == {found}
    assert sorted(u for u in w.undone if u.startswith("switch")) == [f"switch {tw.GUILD_MODE} at {f}: found {found!r}, now {found!r}" for f in ("net-a", "net-b")]


# ── nothing is left behind ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("wrong,step", [x for x in GUILD_WRONG if x[1] not in ("W0", "W11")])
def test_a_stop_at_any_step_still_ends_every_order_and_gives_everything_back(wrong, step):
    w, rig, _ = walk(rig=Rig(wrong=wrong), stop_on_fail=True, undo_after_stop=True)
    assert w.stopped.startswith(f"{step}:")
    if wrong == "hand-in-not-recorded":                     # this registry never takes the work, so the award stands until its deadline: that is said
        assert [u for u in w.undone if "reads awarded  <-- NOT ended" in u] and len([u for u in w.undone if "NOT retired" in u]) == 2
    else:
        everything_is_back(w, rig, but=["opt-in of net-b NOT renewed"] if step in ("W9", "W10") else ())      # a treaty that winds down can not be opened again: that is said


def prepared(status, rig=None):
    """A walk whose poster has one order that reads `status`, made by the walk's own acts."""
    rig, ck = rig or Rig(), Clock()
    rig.clock = ck
    w = tw.Walk(rig, rig.A, rig.B, out=lambda *_: None, sleep=ck.sleep, clock=ck.now, acts=("guild",))
    for f in (rig.A, rig.B):
        rig.switch_set(f, tw.GUILD_MODE, "on")
    c = {"poster": rig.new_agent(rig.A, "poster", D("20")), "worker": rig.new_agent(rig.B, "worker", D("0")), "host": rig.HOST}
    w.agents += [c["poster"], c["worker"]]
    o = tw.post_order(w, c, "one")
    tw.bring(w, c, o, "submitted" if status == "disputed" else status)
    if status == "disputed":
        rig.guild_act(c["poster"], o["id"], "verify", {"accept": False})
    assert tw.order_status(w, o) == status
    return w, rig, c, o


@pytest.mark.parametrize("treaty", ["active", "draining", "severed"])
@pytest.mark.parametrize("status", ["open", "awarded", "submitted", "disputed"])
def test_an_order_is_ended_from_wherever_it_stands_and_pays_nobody(status, treaty):
    w, rig, c, o = prepared(status, rig=Rig(sweeper_lag=3))
    if treaty != "active":
        rig.withdraw(rig.B, False)
    if treaty == "severed":
        rig.withdraw(rig.A, True)
    assert tw.end_orders(w) == [] and tw.order_status(w, o) in tw.ENDED
    assert rig.balance(c["poster"]) == D("20") and rig.balance(c["worker"]) == 0
    told = [u for u in w.undone if o["id"] in u]
    if (status, treaty) == ("awarded", "severed"):
        assert not told and w.undone == ["1 Guild order(s) of the walk were over already"]                  # the registry's own sweep gave it back
    else:
        assert len(told) == 1 and f"found {status}, " in told[0] and "NOT" not in told[0]
        assert ("given back by an administrator" in told[0]) == (treaty == "severed" and status != "open")           # what was delivered when the treaty ended is theirs to end


@pytest.mark.parametrize("over", ["settled", "cancelled", "expired"])
def test_an_order_that_is_over_is_left_alone(over):
    w, rig, c, o = prepared("open")
    rig.orders[o["id"]]["status"] = over
    rig.diary.clear()
    assert tw.end_orders(w) == [] and not rig.diary and w.undone == ["1 Guild order(s) of the walk were over already"]


def test_the_end_of_an_order_is_said_when_it_could_not_be_reached():
    class Refuses(Rig):
        def _cancel(self, o, body):
            return 503, {"detail": "the escrow is busy"}
    w, rig, c, o = prepared("open", rig=Refuses())
    other = rig.new_agent(rig.A, "another", D("0"))
    w.agents.append(other)
    w.undo()
    told = [u for u in w.undone if o["id"] in u]
    assert told[0] == f"Guild order {o['id']} (one) at net-a: found open, cancelled (HTTP 503 the escrow is busy); it reads open  <-- NOT ended: its bounty is still in escrow"
    assert [u for u in w.undone if u.startswith("agent")] == [told[1], told[2], "agent another-net-a retired at net-a: 0 given back; deleted HTTP 204"]

    class Silent(Rig):
        def guild_order(self, frame, order_id):
            if self.quiet:
                raise tw.Unmeasured("the Guild order answered HTTP 503")
            return super().guild_order(frame, order_id)
        quiet = False
    w, rig, c, o = prepared("awarded", rig=Silent())
    rig.quiet = True
    assert tw.end_orders(w) == [o] and "then: the Guild order answered HTTP 503; it reads None  <-- NOT ended" in w.undone[0]


def test_a_stop_that_leaves_everything_lists_the_orders_that_stand():
    w, rig, _ = walk(rig=Rig(wrong="split-pays-the-whole"), stop_on_fail=True)
    assert w.stopped.startswith("W8") and not w.undone
    listed = [x for x in w.left if x.startswith("Guild order")]
    assert len(listed) == 1 and "(W7) at net-a: left as it is, it reads open" in listed[0]                  # W5's and W8's are over


# ── the real rig ─────────────────────────────────────────────────────────────────────────────────
class ModelNet:
    """The model's two networks behind their routes. Every call of the real rig is taken apart here as the registry's own route takes it (a field a route does not know is an
    error of this test), and the model answers it."""

    ORDER = {"title", "spec", "bounty", "deadline_seconds", "stake_required"}
    TAKES = {"bid": {"target_registry_url", "order_id", "action", "price", "eta_seconds"}, "submit": {"target_registry_url", "order_id", "action", "deliverable"},
             "award": {"bid_id"}, "verify": {"accept", "stars", "feedback"}, "cancel": set(), "resolve": {"worker_share", "note"}, "held": {"ending", "reason"}}

    def __init__(self, rig):
        self.m, self.seen, self.frames = rig, [], {28101: rig.A, 28102: rig.B, 28201: rig.A, 28202: rig.B}

    def __call__(self, method, url, body=None, headers=None, form=False, timeout=30):
        m, (port, path) = self.m, url.removeprefix("http://127.0.0.1:").split("/", 1)
        frame, path, who = self.frames[int(port)], "/" + path, (headers or {}).get("Authorization", "").removeprefix("Bearer ")
        self.seen.append((method, path, body, who, timeout))
        agent, parts, admin = m.agents.get(who), path.split("/")[3:], who == f"admin of {frame}"
        if agent is not None:
            assert agent.frame == frame, f"{agent.label} signed in at {agent.frame} and asks {frame}"
        return self.guild(method, parts, body, frame, agent, admin) if "guild" in parts or "disputes" in parts else self.others(method, path, parts, body, frame, agent, admin)

    def guild(self, method, parts, body, frame, agent, admin):
        m = self.m
        if (method, parts) == ("POST", ["guild", "orders"]):
            assert agent and set(body) <= self.ORDER
            return m.guild_post(agent, body)
        if method == "GET" and parts[:2] == ["guild", "orders"]:
            return 200, m.guild_order(frame, parts[2])
        if (method, parts) == ("GET", ["guild", "network-board"]):
            return 200, {"orders": m.guild_board(frame), "total": 0, "peers_polled": 1}
        if (method, parts) == ("GET", ["guild", "my-credentials"]):
            return 200, {"credentials": m.guild_credentials(agent), "count": 1}
        if (method, parts) == ("POST", ["guild", "cross-registry", "proxy"]):
            assert agent and set(body) == self.TAKES[body["action"]]
            return m.guild_there(agent, body["target_registry_url"], body["order_id"], body["action"], {k: v for k, v in body.items() if k in ("price", "eta_seconds", "deliverable")})
        if method == "POST" and parts[:2] == ["guild", "orders"]:
            assert agent and set(body) <= self.TAKES[parts[3]] and isinstance(body.get("bid_id", 0), int)
            return m.guild_act(agent, parts[2], parts[3], body)
        assert admin, parts
        if method == "POST" and parts[:3] == ["admin", "guild", "orders"] and parts[4:] == ["resolve"]:
            assert set(body) == self.TAKES["resolve"] and isinstance(body["worker_share"], float)
            return m.guild_split(frame, parts[3], body["worker_share"], body["note"])
        if method == "POST" and parts[:4] == ["admin", "treaty", "held", "guild"]:
            assert set(body) == self.TAKES["held"] and 3 <= len(body["reason"]) <= 300
            return m.held_end(frame, parts[4], body["ending"], body["reason"])
        assert (method, parts) == ("GET", ["admin", "disputes", "queue"]), (method, parts)
        return 200, {"items": m.dispute_queue(frame), "counts": {}, "total": 0}

    def others(self, method, path, parts, body, frame, agent, admin):
        m, key = self.m, (method, path.split("?")[0])
        if path == "/health" or path.endswith("/supply-audit"):
            return 200, {"delta": 0.0}
        if key == ("GET", "/api/v1/public/registry-config"):
            return 200, m.public_config(frame)
        if key == ("POST", "/api/v1/auth/login"):
            return 200, {"access_token": ("admin" if body["username"] == "a@b.test" else "somebody") + f" of {frame}"}
        if key == ("POST", "/api/v1/auth/agent/token"):
            return 200, {"access_token": body["username"]}
        if key == ("POST", "/api/v1/onboard/create_agent"):
            label = body["agent_card"]["name"].split("-")[2]
            return 201, {"agent_did": (did := m.new_agent(frame, label, D("0")).did), "client_id": did, "client_secret": "not printed"}
        if agent is not None:
            if key == ("GET", "/api/v1/teg/balance"):
                return 200, {"balance": str(m.balance(agent))}
            if key == ("GET", "/api/v1/a2a-payment/my-tokens"):
                return 200, m.my_tokens(agent)
            if key == ("POST", "/api/v1/teg/send"):
                return m.send(agent, body["receiver_did"], body["amount"])
            return m.a2a(agent, parts[1], body)
        assert admin, key
        if key == ("POST", "/api/v1/onboard/bootstrap/request-token"):
            return 201, {"bootstrap_token": "B"}
        if key == ("POST", "/api/v1/teg/treasury/fund-agent"):
            m.bal[body["target_agent_did"]] += D(body["amount"])
            return 200, {}
        if key == ("POST", "/api/v1/teg/treasury/receive"):
            m.bal[body["source_agent_did"]] -= D(body["amount"])
            return 200, {}
        if method == "DELETE":
            assert m.bal.pop(parts[-1]) == 0
            return 204, {}
        if key == ("GET", "/api/v1/admin/federation/partners"):
            page = m.partners(frame)
            return 200, {"opt_ins": [{"trust_domain": "an-older-root.example", "treaty": "severed", "frames": [], "guild_work": {"here": 7, "there": 7}}] + page["opt_ins"]}
        if key == ("POST", "/api/v1/admin/federation/partners/withdraw"):
            return 200, m.withdraw(frame, body["emergency"]) or {}
        if key == ("GET", "/api/v1/auth/profile"):
            return 200, {"id": 42}
        if key == ("GET", "/api/v1/notifications/feed"):
            return 200, {"entries": m.notifications(frame)}
        if key == ("POST", "/api/v1/audit-passport/read"):
            return m.audit_read(frame, body["registry"], body["grant_id"], body["read"], body.get("agent_did"))
        if key == ("POST", "/api/v1/audit-grants"):
            return m.grant_issue(frame, body, admin=True)
        assert parts[0] == "audit-grants", key
        return m.grant_revoke(frame, parts[1], body["reason"]) if parts[-1] == "revoke" else m.evidence(frame, parts[1]) if parts[-1] == "evidence" else m.grant_get(frame, parts[1])


def real(tmp_path, **kw):
    """The frames file, the network behind it and the switch tool's double, as main() and a direct walk both take them."""
    rig = Rig(**kw)
    sec, net = tmp_path / "admin.json", ModelNet(rig)
    sec.write_text(json.dumps({"admin_email": "a@b.test", "admin_password": "pw-not-printed"}))
    frames = {name: {"base": f"http://127.0.0.1:{n}", "event_store": f"http://127.0.0.1:{n + 100}", "admin_secret": str(sec), "registry_name": rig.registry_name(name), "partner_root": root}
              for name, n, root in ((rig.A, 28101, rig.ROOT_B), (rig.B, 28102, rig.ROOT_A))}

    def tool(args, **_):
        if args[1] == "set":
            rig.switch_set(args[2], *args[3].split("="))
        return SimpleNamespace(returncode=0, stdout=f"done\nSTATE {args[2]} " + " ".join(f"{n}={v}" for (f, n), v in rig.sw.items() if f == args[2]), stderr="")
    return rig, net, frames, tool


CMDS = ("tool read {frame} {name}", "tool set {frame} {name}={value}")


def through_http(tmp_path, acts, **kw):
    rig, net, frames, tool = real(tmp_path, lag=1)
    ck, lines, person = Clock(), [], tmp_path / "person.json"
    rig.clock = ck
    person.write_text(json.dumps({"email": "somebody@b.test", "password": "pw-not-printed"}))
    other = str(person) if acts == ("guild",) else None                                     # Guild work needs the administrators and the two agents: nobody else signs in
    hr = tw.HttpRig({n: tw.FrameCfg(n, d) for n, d in frames.items()}, *CMDS, other, other, call=net, run=tool, sleep=ck.sleep, names_on_port=lambda p: ["sbx-alpha-registry"])
    w = tw.run_walk(hr, rig.A, rig.B, person=True, auditor_ident=(rig.registry_name(rig.B), "42"), out=lines.append, sleep=ck.sleep, clock=ck.now, acts=acts, **kw)
    return w, rig, net, lines


@pytest.mark.parametrize("acts,keep", [(tw.ACTS, False), (("guild",), False), (("guild",), True)])
def test_the_whole_walk_passes_through_the_real_calls(tmp_path, acts, keep):
    w, rig, net, lines = through_http(tmp_path, acts, keep_treaty=keep)
    assert set(verdicts(w).values()) == {tw.PASS}, {k: r for k, r in results(w).items() if r["verdict"] != tw.PASS}
    assert len(w.results) == 1 + len([1 for _, act, after, _ in tw.STEPS if act in acts and not (after and keep)])
    everything_is_back(w, rig)
    assert "not printed" not in "\n".join(lines) + tw.report_text(w) and "pw-not-printed" not in "\n".join(lines) + tw.report_text(w)
    slow = {path.rsplit("/", 1)[-1] for _, path, _, _, timeout in net.seen if timeout == tw.HttpRig.ANSWER_AFTER_PAYMENT_S and not path.startswith("/api/v1/admin/treaty")}
    assert {"verify", "resolve"} <= slow <= {"verify", "resolve", "award", "cancel"}           # a payment gets more than the usual 30 s to answer


def test_the_command_line_walks_the_guild_by_itself_and_signs_nobody_in_as_the_auditor(tmp_path, monkeypatch, capsys):
    rig, net, frames, tool = real(tmp_path)
    f, rep = tmp_path / "frames.json", tmp_path / "r.md"
    f.write_text(json.dumps({"frames": frames}))
    real_rig, ck = tw.HttpRig, Clock()
    monkeypatch.setattr(tw, "HttpRig", lambda fr, *a: real_rig(fr, *a, call=net, run=tool, names_on_port=lambda p: ["sbx-alpha-registry"]))
    monkeypatch.setattr(tw.run_walk, "__defaults__", tuple(ck.sleep if x is tw.time.sleep else ck.now if x is tw.time.monotonic else x for x in tw.run_walk.__defaults__))
    args = ["--frame-a", rig.A, "--frame-b", rig.B, "--frames-file", str(f), "--switch-read-cmd", CMDS[0], "--switch-cmd", CMDS[1], "--keep-treaty", "--report", str(rep)]
    assert tw.main([*args, "--acts", "guild"]) == 0
    out = capsys.readouterr().out
    assert "logins:" not in out and not [s for s in net.seen if s[1].endswith("/auth/profile")] and "acts: Guild work" in rep.read_text()
    assert tw.main(args) == 0 and "the auditor on net-b is the frame admin of net-b" in capsys.readouterr().out


def test_the_names_a_registry_may_be_known_by(tmp_path):
    rig = _rig_with(tmp_path, FakeNet({}), registry_name="Sandbox B")
    assert rig.names_at_the_other("b") == ["Sandbox B"]                                    # this host's loopback is no address for another network
    rig.frames["b"].public_base = "https://sbx-beta.theprotocol.cloud"
    assert rig.names_at_the_other("b") == ["Sandbox B", "https://sbx-beta.theprotocol.cloud"]


@pytest.mark.parametrize("ask,path", [
    (lambda r, ag: r.guild_order("b", "gwo_1"), "/api/v1/guild/orders/gwo_1"), (lambda r, ag: r.guild_board("b"), "/api/v1/guild/network-board"),
    (lambda r, ag: r.guild_credentials(ag), "/api/v1/guild/my-credentials"), (lambda r, ag: r.dispute_queue("b"), "/api/v1/admin/disputes/queue"),
])
@pytest.mark.parametrize("answer", [(503, {"detail": "busy"}), (500, {"order": {}, "orders": [], "credentials": [], "items": []}), (200, {"something": "else"}), (200, [])])
def test_a_read_that_is_not_what_it_should_be_is_not_measured(tmp_path, ask, path, answer):
    net = FakeNet({("POST", "/api/v1/auth/login"): (200, {"access_token": "J"}), ("POST", "/api/v1/auth/agent/token"): (200, {"access_token": "J"}), ("GET", path): answer})
    with pytest.raises(tw.Unmeasured):
        ask(_rig_with(tmp_path, net), tw.Agent("b", "worker", "did:x", "id", "secret"))
    assert ("GET", path) in [s[:2] for s in net.seen]
