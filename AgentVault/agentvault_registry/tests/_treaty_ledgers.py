"""V0686 86-TX: the two ledgers of a payment to a payee on another network, as this registry meets them over HTTP: its own, and that of the partner
root's frame, which keeps reservations by the rules of its own routes (agentvault_teg_layer_mvp: core/fx_reservations, core/fx_peers,
api/v1/endpoints_treasury). Every registry function between the two stays real.

REFUSED holds that ledger's sentences for a move under a reservation, word for word, and REASONS why it closes one: its own tests pin the
same ones (agentvault_teg_layer_mvp/tests/test_fx_reservations_v0686.py::test_the_sentences_a_paying_registry_reads).
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import httpx

RESERVE, COLLECTOR = "@fx_reserve", "@fee_collector"
OWN_BASE, THEIR_BASE = "http://own-teg.example.org:8080", "https://pframe-teg.example.net:8443"

REFUSED = {
    "unknown": "fx/move: this TEG keeps no reservation {rid} for that frame; nothing was moved",
    "closed": "fx/move: reservation {rid} is closed ({why}); nothing was moved",
    "payee": "fx/move: reservation {rid} is kept for another payee; nothing was moved",
    "paid": "fx/move: reservation {rid} was paid already (move {key}); nothing was moved",
    "taken": "fx/move: a move under reservation {rid} is in flight (move {key}); nothing was moved",
    "larger": "fx/move: reservation {rid} keeps {kept} and the move asks {asked}: while the treaty winds down only the amount it keeps moves; "
              "nothing was moved",
}
REASONS = {"released": "released by its frame", "ended": "the treaty with its frame has ended here", "goes_on": "its room goes on as"}
IN_FLIGHT = "fx/move: the move under this key has taken reservation {rid} and is in flight; ask again under the same key"
TREATY_OVER = ("partner's treaty with this frame has ended: its registry stopped every new move here; a move it already made is still answered")


def plain(value: Any) -> str:
    out = format(Decimal(str(value)), "f")
    return (out.rstrip("0").rstrip(".") if "." in out else out) or "0"


class Ledger:
    """Accounts and keyed moves: a key moves once, and its move is answered again."""

    def __init__(self, base: str, accounts: Dict[str, str]):
        self.base = base
        self.accounts = {did: Decimal(v) for did, v in accounts.items()}
        self.moves: Dict[str, Dict[str, Any]] = {}
        self.asked: List[tuple] = []           # (method, path, body)
        self.script: List[Any] = []            # answers (or errors) given before the ledger's own rules, one a request of `script_path`
        self.script_path = ""
        self.silent: Optional[Exception] = None   # while set, no request gets an answer: each one raises it

    def moved(self, reason: Optional[str] = None) -> List[Dict[str, Any]]:
        return [m for m in self.moves.values() if reason is None or m["reason"] == reason]

    def asked_for(self, path: str) -> List[Any]:
        return [body for _m, p, body in self.asked if p == path]

    def answer(self, method: str, path: str, body: Optional[Dict[str, Any]]) -> httpx.Response:
        self.asked.append((method, path, body))
        if self.silent is not None:
            raise self.silent
        if self.script and path == self.script_path:
            said = self.script.pop(0)
            if isinstance(said, Exception):
                raise said
            if callable(said):
                said = said(body)
            if said is not None:
                return said
        if path == "/api/v1/admin/fx/reserve":
            return self.say(200, {"balance": str(self.accounts[RESERVE])})
        if path == "/api/v1/admin/fx/move":
            return self.move(body)
        if path == "/api/v1/admin/fx/move/outcome":   # one leg's read, by its key: a ledger answers its own root's and a named peer's
            moved = self.moves.get(body["idempotency_key"])
            return self.say(200, {"moved": moved is not None, "in_flight": False, "executions": [moved] if moved else []})
        return self.other(method, path, body)

    def other(self, method: str, path: str, body: Any) -> httpx.Response:
        return self.say(404, {"detail": "Not Found"})

    def move(self, b: Dict[str, Any]) -> httpx.Response:
        key = b["idempotency_key"]
        if key in self.moves:
            return self.say(200, {**self.moves[key], "idempotent_replay": True})
        refused = self.refuse_move(b)
        if refused is not None:
            return refused
        amount, src, dst = Decimal(b["amount"]), b["from_did"], b["to_did"]
        if self.accounts.get(src, Decimal("0")) - amount < Decimal(str(b.get("floor") or 0)):
            return self.say(400, {"message": f"fx_reserve solvency gate: balance {self.accounts.get(src)} - {amount} < floor {b.get('floor')}"})
        self.accounts[src] -= amount
        self.accounts[dst] = self.accounts.get(dst, Decimal("0")) + amount
        self.moves[key] = {"transaction_id": f"tx-{len(self.moves) + 1}-{uuid.uuid4().hex[:8]}", "status": "completed", "from_did": src,
                           "to_did": dst, "amount": str(amount), "reason": b.get("reason"), "reservation_id": b.get("reservation_id")}
        return self.say(200, self.moves[key])

    def refuse_move(self, b: Dict[str, Any]) -> Optional[httpx.Response]:
        return None

    @staticmethod
    def say(status: int, body: Any) -> httpx.Response:
        return httpx.Response(status, json=body, request=httpx.Request("POST", "https://ledger.example/"))


class OwnLedger(Ledger):
    """This frame's ledger: its accounts, and what partner frames hold here (GET /fx/peers)."""

    def __init__(self, accounts: Dict[str, str]):
        super().__init__(OWN_BASE, accounts)
        self.peers: List[Dict[str, Any]] = []
        self.held: set = set()                 # accounts whose funds are held

    def other(self, method, path, body):
        if path == "/api/v1/admin/fx/peers":
            return self.say(200, {"window_hours": 24, "peers": self.peers})
        return super().other(method, path, body)

    def refuse_move(self, b):
        if b["from_did"] in self.held:
            return self.say(423, {"message": "the funds of this account are held for a review"})
        return None


class TheirLedger(Ledger):
    """The partner frame's ledger: a cap per 24 hours, reservations, and how the treaty stands on that side."""

    def __init__(self, accounts: Dict[str, str], *, cap: str = "500"):
        super().__init__(THEIR_BASE, accounts)
        self.cap = Decimal(cap)
        self.rows: Dict[str, SimpleNamespace] = {}
        self.treaty, self.until, self.why = "active", None, None
        self.acts_on = {"a2a"}
        self.has_route = True
        self.lets_room_go_on = True            # False: a ledger of the version before, which reads nothing of `renew`
        self.takes_sends = True                # 90-HS; False: the version before, which knows no act "send"
        self.send_limit = 100

    # -- the treaty on that side
    def wind_down(self, until: Optional[dt.datetime]):
        self.treaty, self.until, self.why = "winding_down", until, "partner's treaty with this frame winds down"

    def end_treaty(self):
        self.treaty, self.until, self.why = "ended", None, TREATY_OVER
        for r in self.rows.values():
            if r.state == "open":
                r.state, r.reason = "closed", REASONS["ended"]

    def said_treaty(self):
        return {"state": self.treaty, "until": self.until.isoformat() if self.until else None, "why": self.why}

    # -- its numbers
    @property
    def out(self) -> Decimal:
        return sum((Decimal(m["amount"]) for m in self.moves.values() if m["from_did"] == RESERVE), Decimal("0"))

    @property
    def work_out(self) -> Decimal:   # what a plain send moved is no work
        return sum((Decimal(m["amount"]) for m in self.moves.values()
                    if m["reservation_id"] and getattr(self.rows.get(m["reservation_id"]), "act", None) != "send"), Decimal("0"))

    def reserved(self, act: Optional[str] = None) -> Decimal:
        return sum((r.amount for r in self.rows.values() if r.state in ("open", "taken") and act in (None, r.act)), Decimal("0"))

    def room(self) -> Dict[str, Any]:
        acts = sorted({r.act for r in self.rows.values() if r.state in ("open", "taken")})
        return {"window_hours": 24, "cap": plain(self.cap), "moved": plain(self.out), "work_moved": plain(self.work_out),
                "reserved": plain(self.reserved()), "room": plain(max(Decimal("0"), self.cap - self.out - self.reserved())),
                "reserved_by_act": {a: {"open": sum(1 for r in self.rows.values() if r.act == a and r.state in ("open", "taken")),
                                        "amount": plain(self.reserved(a))} for a in acts}}

    def open_rows(self) -> List[str]:
        return sorted(rid for rid, r in self.rows.items() if r.state == "open")

    # -- its routes
    def other(self, method, path, body):
        if not self.has_route or not path.startswith("/api/v1/admin/fx/reservation"):
            return super().other(method, path, body)
        return self.place(body) if path == "/api/v1/admin/fx/reservation" else self.settle_list(body)

    def place(self, b):
        def no(status, why):
            return self.say(status, {"message": f"fx/reservation: {why}; nothing was reserved"})
        if self.treaty != "active":
            return no(403, self.why)
        send = b["act"] == "send" and self.takes_sends
        if not send and b["act"] not in self.acts_on:
            return no(403, f"this frame does not take {b['act']} work from another network now")
        if b["payee_did"] not in self.accounts:
            return no(404, "the payee holds no account on this TEG")
        amount, rid = Decimal(b["amount"]), b["reservation_id"]
        work = self.cap * Decimal(b["work_share_pct"]) / 100
        head = f"This needs {plain(amount)} of room. The cap here is {plain(self.cap)} in 24 hours"
        if self.out + self.reserved() + amount > self.cap:
            return no(429, f"{head}. The cap leaves {self.room()['room']}")
        if send and sum(1 for r in self.rows.values() if r.act == "send" and r.state in ("open", "taken")) >= self.send_limit:
            return no(429, "too many reservations of plain sends open here")
        if not send and self.work_out + self.reserved() - self.reserved("send") + amount > work:
            return no(429, f"{head}. The part for such work leaves {plain(max(Decimal('0'), work - self.work_out - self.reserved()))}")
        if b.get("act_share_pct") and self.reserved(b["act"]) + amount > work * Decimal(b["act_share_pct"]) / 100:
            return no(429, f"{head}, {plain(self.reserved(b['act']))} of it for {b['act']}")
        self.rows[rid] = SimpleNamespace(act=b["act"], payee=b["payee_did"], amount=amount, state="open", key=None, reason=None, since=None)
        return self.say(200, {"reservation": {"reservation_id": rid, "act": b["act"], "payee_did": b["payee_did"], "amount": plain(amount),
                                              "placed_at": dt.datetime.now(dt.timezone.utc).isoformat(), "state": "open"},
                              "room": self.room(), "treaty": self.said_treaty()})

    def leave_pending(self, body):
        """The move was recorded and its process stopped before it moved the balances."""
        self.rows[body["reservation_id"]].__dict__.update(state="taken", key=body["idempotency_key"], since=dt.datetime.now(dt.timezone.utc))
        raise httpx.ReadTimeout("the process stopped")

    def settle_list(self, b):
        close, holds, renew = list(b.get("close") or []), b.get("holds"), dict(b.get("renew") or {}) if self.lets_room_go_on else {}
        for rid in {*close, *(holds or []), *renew} & set(self.rows):
            r = self.rows[rid]
            if r.state == "taken" and r.since is not None and dt.datetime.now(dt.timezone.utc) - r.since > dt.timedelta(seconds=120):
                r.state = "closed" if self.treaty == "ended" else "open"
        for rid, new in renew.items():
            if rid in self.rows and self.rows[rid].state == "open" and new not in self.rows:
                self.rows[new] = SimpleNamespace(**{**vars(self.rows[rid]), "key": None, "since": None})
                self.rows[rid].state, self.rows[rid].reason = "closed", f"{REASONS['goes_on']} {new}"
        for rid in {*close, *renew}:
            if rid in self.rows and self.rows[rid].state == "open":
                self.rows[rid].state, self.rows[rid].reason = "closed", REASONS["released"]
        named = sorted(set(close) | set(holds or []) | set(renew) | set(renew.values()))
        return self.say(200, {"room": self.room(), "closed": len(close), "forgotten": 0, "treaty": self.said_treaty(), "reservations": {
            rid: ({"state": r.state, "reason": r.reason if r.state == "closed" else None, "move": r.key} if (r := self.rows.get(rid)) else
                  {"state": "unknown", "reason": None, "move": None}) for rid in named}})

    def refuse_move(self, b):
        rid, amount, key = b.get("reservation_id"), Decimal(b["amount"]), b["idempotency_key"]
        if self.treaty != "active" and not (self.treaty == "winding_down" and rid):
            return self.say(403, {"message": f"fx/move: {self.why}; nothing was moved"})
        if b["to_did"] not in self.accounts:
            return self.say(404, {"message": "fx/move: the receiver holds no account on this TEG; nothing was moved"})
        kept = Decimal("0")
        if rid:
            r, why = self.rows.get(rid), None
            if r is not None and r.state == "taken" and r.key == key:
                return self.say(409, {"message": IN_FLIGHT.format(rid=rid)})
            if r is None:
                why = "unknown"
            elif r.state in ("paid", "taken", "closed"):
                why = r.state
            elif r.payee != b["to_did"]:
                why = "payee"
            elif self.treaty == "winding_down" and amount > r.amount:
                why = "larger"
            if why:
                return self.say(403, {"message": REFUSED[why].format(rid=rid, why=getattr(r, "reason", None), key=getattr(r, "key", None),
                                                                     kept=plain(r.amount) if r else "", asked=plain(amount))})
            kept = r.amount
        if self.out + self.reserved() - kept + amount > self.cap:
            return self.say(429, {"message": f"fx/move: the cap on this TEG's FX reserve is {self.cap} per 24 hours; nothing was moved"})
        if rid:
            self.rows[rid].state, self.rows[rid].key = "paid", key
        return None


class Wire:
    """The pooled client every TEG call of the registry goes through: each address is its ledger, and no partner's ledger is ever sent a key."""

    def __init__(self, *ledgers: Ledger):
        self.ledgers = {one.base: one for one in ledgers}
        self.keys: List[tuple] = []

    def _send(self, method, url, headers, body):
        for base, ledger in self.ledgers.items():
            if url.startswith(base):
                self.keys.append((base, (headers or {}).get("Authorization")))
                return ledger.answer(method, url[len(base):], body)
        raise AssertionError(f"a call to no ledger of this test: {method} {url}")

    async def post(self, url, *, json=None, headers=None, timeout=None):
        return self._send("POST", url, headers, json)

    async def get(self, url, *, headers=None, timeout=None):
        return self._send("GET", url, headers, None)


def lost_after(ledger: Ledger):
    """A request that ledger carried out and whose answer never arrived."""
    def _run(body):
        ledger.move(body)
        raise httpx.ReadTimeout("the answer was lost")
    return _run
