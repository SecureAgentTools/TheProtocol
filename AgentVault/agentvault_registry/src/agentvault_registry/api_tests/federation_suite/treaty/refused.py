"""The refused table of the treaty suite (87-TS, section 4 of the order).

One row per act the treaty does not open. A row holds the call, the expected status and the words the answer must carry (it names the
other network or the treaty, never a bare 404 or a timeout). After EVERY row: both ledgers read 0.0, the two accounts' balances are
unchanged, and nothing about the act was stored on either side (a probe per row reads what the act would have left).

A row that answers success is an act marked refused that WORKS: the control the order names, and a failure of the run.

Rows are written against `sides.Side` so the same rows run against a scripted side in the tests (offline) and against the two
registries of a run (live). The table's rows cover the checks marked `refused` in treaty_marks.json (`covers`): a check marked
refused that no row covers is NOT MEASURED, named, and the run is red.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .report import FAILED, NOT_MEASURED, PASSED, REFUSED_AS_EXPECTED, Verdict
from .sides import Actor, Answer, Side

# the answer names the other network or the treaty: one of these must be in it (placeholders are the other side's own names)
THE_OTHER_OR_THE_TREATY = ("{other}", "treaty", "partner", "another network", "other network")
LEDGER_EPS = 1e-9


@dataclass
class Ctx:
    """What a row works with: the two sides, the throwaway actors made so far (one per side, made when a row first asks) and
    the other side's names."""
    a: Side
    b: Side
    actors: Dict[str, Actor] = field(default_factory=dict)
    note: Dict[str, Any] = field(default_factory=dict)
    # the switch word of each act a treaty can carry (guild, contracts, a2a, audit_grants), as BOTH registries read it: "on" only when
    # both say on (an act starts on one side and is served on the other); anything else reads as off for the expectation
    modes: Dict[str, str] = field(default_factory=dict)

    def act_is_open(self, act: Optional[str]) -> bool:
        return bool(act) and self.modes.get(act) == "on"

    def act_unread(self, act: Optional[str]) -> bool:
        return bool(act) and self.modes.get(act, "unread") == "unread"

    def other_names(self, of: Side) -> List[str]:
        o = self.b if of is self.a else self.a
        return [x for x in ([o.name, o.base_url] + o.names) if x]

    async def actor(self, side: Side, tag: str = "a", fund: Optional[str] = None) -> Actor:
        """The side's throwaway agent for `tag`, made when first asked; `fund` tops it up to at least that much (dust, sandbox only)."""
        k = f"{side.key}:{tag}"
        if k not in self.actors:
            self.actors[k] = await side.new_agent(tag)
        who = self.actors[k]
        if fund and side.funded.get(who.did, Decimal(0)) < Decimal(fund):
            await side.fund(who, fund)
        return who


Probe = Callable[[Ctx], Awaitable[Any]]


@dataclass
class Row:
    id: str
    act: str
    call: str                                      # the call in words, for the report
    run: Callable[[Ctx], Awaitable[Answer]]
    expect: str = "refused"                        # refused | works
    statuses: Tuple[int, ...] = (400, 401, 402, 403, 404, 409, 410, 422, 429)
    words: Tuple[Tuple[str, ...], ...] = (THE_OTHER_OR_THE_TREATY,)
    covers: Tuple[str, ...] = ()                   # checks marked refused that this row measures
    probes: Tuple[Tuple[str, Probe], ...] = ()     # what the act would have left, read before and after: any change fails the row
    accounts: Tuple[Tuple[str, str, Optional[str]], ...] = ()   # (side key, actor tag, dust it holds): balances must not change (refused rows)
    act_key: Optional[str] = None                  # the treaty act whose switch decides: on => the row is read as `works`, not `refused`
    works_alone: bool = True                       # the row's own call succeeds when the act is on (false: it needs a counterpart the on-run builds)
    undo: Optional[Callable[[Ctx, Answer], Awaitable[None]]] = None   # takes back what an open act made (a grant, a token)
    why: str = ""
    cause: str = ""                                # a red row whose cause is a known open order: the report names it beside the failure


def words_match(text: str, groups: Tuple[Tuple[str, ...], ...], other: List[str]) -> Tuple[bool, List[str]]:
    """Every group has at least one of its words in `text` (case-insensitive; {other} stands for the other side's names)."""
    low = (text or "").lower()
    missing: List[str] = []
    for g in groups:
        alts: List[str] = []
        for w in g:
            alts += [x for x in other] if w == "{other}" else [w]
        if not any(a and a.lower() in low for a in alts):
            missing.append(" | ".join(x for x in alts if x)[:120])
    return (not missing), missing


async def _snap(ctx: Ctx, row: Row) -> Dict[str, Any]:
    s: Dict[str, Any] = {"delta_a": await ctx.a.delta(), "delta_b": await ctx.b.delta()}
    for name, fn in row.probes:
        try:
            s[f"probe:{name}"] = await fn(ctx)
        except Exception as e:  # noqa: BLE001 (an unreadable probe is NOT a quiet one)
            s[f"probe:{name}"] = f"UNREAD {type(e).__name__}: {e}"
    for side_key, tag, _fund in row.accounts:
        side = ctx.a if side_key == ctx.a.key else ctx.b
        who = ctx.actors.get(f"{side.key}:{tag}")
        try:
            s[f"balance:{side.key}:{tag}"] = None if who is None else await side.balance(who)
        except Exception as e:  # noqa: BLE001 (an unreadable balance is NOT an unchanged one)
            s[f"balance:{side.key}:{tag}"] = f"UNREAD {e}"
    return s


def _unread(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.startswith("UNREAD"))


async def run_row(ctx: Ctx, row: Row) -> Verdict:
    """One row: before, the call, after. The verdict names what was expected and what came."""
    open_act = row.expect == "refused" and ctx.act_is_open(row.act_key)
    exp = ((f"success, HTTP 2xx (the {row.act_key} switch is on at both registries); both ledgers 0.0" if open_act else
            f"a refusal, HTTP {'/'.join(str(x) for x in row.statuses)}, the answer naming the other network or the treaty; both ledgers 0.0; "
            "the accounts unchanged; nothing stored") if row.expect == "refused" else "success, HTTP 2xx; both ledgers 0.0")
    if row.expect == "refused" and ctx.act_unread(row.act_key):
        return Verdict(row.id, "row", NOT_MEASURED, reason=f"the {row.act_key} switch could not be read on both registries: the row cannot say whether "
                       "a refusal or a success is right", extra={"act": row.act})
    open_act = row.expect == "refused" and ctx.act_is_open(row.act_key)
    if open_act and not row.works_alone:
        return Verdict(row.id, "row", NOT_MEASURED, reason=f"the {row.act_key} switch is on at both registries: the act works only against a real counterpart "
                       "(an order, a contract) that the run with the act on builds; the refusal row is for the off state", extra={"act": row.act})
    expect = "works" if (row.expect == "works" or open_act) else "refused"
    try:
        for side_key, tag, fund in row.accounts:                      # the accounts exist (and hold their dust) before the first reading
            await ctx.actor(ctx.a if side_key == ctx.a.key else ctx.b, tag, fund=fund)
        before = await _snap(ctx, row)
        ans = await row.run(ctx)
        after = await _snap(ctx, row)
        if row.undo is not None and 200 <= ans.status < 300:
            try:
                await row.undo(ctx, ans)
            except Exception as e:  # noqa: BLE001 (said, never hidden)
                ctx.note.setdefault("undo_failed", []).append(f"{row.id}: {type(e).__name__}: {e}")
    except Exception as e:  # noqa: BLE001 (the call itself could not be made: not measured, with the cause)
        return Verdict(row.id, "row", NOT_MEASURED, expected=exp, reason=f"{type(e).__name__}: {e}"[:300], extra={"act": row.act})
    problems: List[str] = []
    unread: List[str] = []
    other = ctx.other_names(ctx.a)
    if expect == "refused":
        if 200 <= ans.status < 300:
            problems.append(f"the act WORKS (HTTP {ans.status}): an act marked refused is open")
        elif ans.status not in row.statuses:
            problems.append(f"HTTP {ans.status} is not one of {row.statuses}")
        if not (200 <= ans.status < 300):
            ok, missing = words_match(ans.text, row.words, other)
            if not ok:
                problems.append("the answer does not say " + "; ".join(missing))
    else:
        if not (200 <= ans.status < 300):
            problems.append(f"the act does not work (HTTP {ans.status}): {ans.text[:160]}")
    for k in ("delta_a", "delta_b"):
        v = after[k]
        if v is None:
            unread.append(f"{k} could not be read")
        elif abs(v) > LEDGER_EPS:
            problems.append(f"{k} reads {v}, not 0.0")
    if expect == "refused":
        for k, v in before.items():
            if k.startswith(("probe:", "balance:")):
                av = after.get(k)
                if _unread(v) or _unread(av):
                    unread.append(f"{k} could not be read")
                elif v != av:
                    problems.append(f"{k} changed: {v} -> {av}")
    got = f"HTTP {ans.status}: {ans.text[:260]}"
    if problems:
        held = ""
        if expect == "refused" and row.probes and row.accounts:
            stored = [k for k in before if k.startswith("probe:") and before.get(k) == after.get(k) and not _unread(after.get(k))]
            moved = [k for k in before if k.startswith("balance:") and before.get(k) == after.get(k) and not _unread(after.get(k))]
            if len(stored) == len([k for k in before if k.startswith("probe:")]) and len(moved) == len([k for k in before if k.startswith("balance:")]) and stored and moved \
                    and not any(x.startswith(("probe:", "balance:")) or " changed:" in x for x in problems):
                held = "; held: nothing stored (the probes read the same after) and nothing moved (the balances read the same after)"
        cause = f" | cause: {row.cause}" if row.cause else ""
        return Verdict(row.id, "row", FAILED, mark="refused" if expect == "refused" else "works", expected=exp,
                       got=got + " | " + "; ".join(problems) + held + cause, extra={"act": row.act, "call": row.call, "cause": row.cause})
    if unread:
        return Verdict(row.id, "row", NOT_MEASURED, expected=exp, got=got, reason="; ".join(unread), extra={"act": row.act})
    return Verdict(row.id, "row", REFUSED_AS_EXPECTED if expect == "refused" else PASSED, mark="" if expect == "refused" else "works",
                   expected=exp, got=got, extra={"act": row.act, "call": row.call})


async def run_rows(ctx: Ctx, rows: List[Row]) -> List[Verdict]:
    """In table order, one after the other (the rows share the throwaway agents and read the ledgers around each)."""
    return [await run_row(ctx, r) for r in rows]


def covering(rows: List[Row], marks: Dict[str, Dict[str, str]]) -> Tuple[Dict[str, str], List[str]]:
    """({check id: the row that measures it}, the checks marked refused that no row covers)."""
    cov = {c: r.id for r in rows for c in r.covers}
    refused = sorted(k for k, v in marks.items() if v.get("mark") == "refused")
    return cov, [k for k in refused if k not in cov]


async def read_modes(a: Side, b: Side) -> Dict[str, str]:
    """The switch word of each treaty act, as both registries publish it on their partners page (`acts` of an opt-in entry): "on" only when
    both say on, "off" when either says off, "unread" when a page or a word could not be read (never read as off)."""
    words: Dict[str, List[str]] = {}
    for side in (a, b):
        ans = await side.rest("GET", "/api/v1/admin/federation/partners")
        entries = (ans.body or {}).get("opt_ins") if isinstance(ans.body, dict) else None
        acts = next((e.get("acts") for e in (entries or []) if isinstance(e, dict) and e.get("acts")), None)
        for one in acts or []:
            if isinstance(one, dict) and one.get("act"):
                words.setdefault(one["act"], []).append(str(one.get("mode") or "unread"))
        if not acts:
            for k in ("guild", "contracts", "a2a", "audit_grants"):
                words.setdefault(k, []).append("unread")
    out: Dict[str, str] = {}
    for k, v in words.items():
        out[k] = "unread" if (len(v) < 2 or "unread" in v) else ("on" if all(x == "on" for x in v) else "off")
    return out
