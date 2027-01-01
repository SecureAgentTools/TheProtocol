"""V0663 (agent workflows): a workflow is a parent record over Guild orders.

The rails are the Guild's: every step is an ordinary Guild order posted by the workflow's owner, escrowed by the Guild when it
posts (rule 14: no new money path). So the escrow is PER ORDER: funds lock step by step, not all at once. This module adds
(1) the records, (2) the ruleset check at bid and award (`gate`, deny-only, before any escrow), and (3) `advance`, which reads
each step's order, records the hash of a settled step's output and its receipt, and posts the next step. Nothing here moves
money itself and nothing runs on a timer: the owner (or the console) calls advance.

Pure rules, the receipt chain and the ruleset hash: services/workflow_rules.py.

V0677 77-WF1 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF1): a workflow can belong to an organization. Its run posts each
step through the organization's door, routers/org_commission.commission_post, the one function the door's own route posts through:
the treasury is the poster, the door's checks and limits apply at EVERY post, the Idempotency-Key is derived from the workflow and the
step (`door_key`), and the commissioner is the agent that started the run (its first advance), which must be able to commission for the
organization at the moment of each post. A refused post parks its step with the registry's own sentence, and advance never posts a
parked step again (no retry loop). Each step's order carries the run's room, where the run keeps one live card
(services/workflow_live_card.py). Nothing here awards, verifies or pays. An agent's own workflow behaves exactly as before.
Switch: ORG_WORKFLOWS_ENABLED, off unless set.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
from decimal import Decimal
from typing import Any, Optional

import httpx
from fastapi import HTTPException, status
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.services import workflow_rules as wr

logger = logging.getLogger(__name__)

MAX_STEPS = 12
# V0677 77-WF2
SKIPPED_OUTPUT = {"skipped": True}       # what a skipped step's receipt attests: it was skipped, by an act, with no output
NO_PASS = ("its order settled through its dispute's resolution, which is no pass: post the step again, or skip it, to go on")
ORG_MAX_STEPS_DEFAULT, ORG_MAX_STEPS_BOUNDS = 12, (1, 50)


def org_max_steps() -> int:
    """V0677 77-WF2: the most steps an organization's run may have (ORG_WORKFLOW_MAX_STEPS, 12 unless set, 1 to 50); an agent's own
    workflow keeps MAX_STEPS."""
    try:
        n = int(os.getenv("ORG_WORKFLOW_MAX_STEPS") or ORG_MAX_STEPS_DEFAULT)
    except ValueError:
        n = ORG_MAX_STEPS_DEFAULT
    return max(ORG_MAX_STEPS_BOUNDS[0], min(ORG_MAX_STEPS_BOUNDS[1], n))
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_ENDED = ("cancelled", "refunded", "expired")


def _j(v: Any) -> Any:
    """A JSON column read through a raw statement may arrive as text."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def _bad(msg: str, code: int = status.HTTP_422_UNPROCESSABLE_ENTITY) -> HTTPException:
    return HTTPException(code, detail=msg)


async def _load_workflow(db: AsyncSession, wid: str) -> dict:
    row = (await db.execute(text("SELECT * FROM agent_workflows WHERE id=:i"), {"i": wid})).mappings().first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    w = dict(row)
    w["ruleset"] = _j(w["ruleset"]) or {}
    return w


async def _load_steps(db: AsyncSession, wid: str) -> list[dict]:
    rows = (await db.execute(text("SELECT * FROM agent_workflow_steps WHERE workflow_id=:i ORDER BY position"),
                             {"i": wid})).mappings().all()
    out = []
    for r in rows:
        s = dict(r)
        s["ruleset"] = _j(s["ruleset"]) or {}
        out.append(s)
    return out


def _step_view(s: dict, order: Optional[dict]) -> dict:
    return {
        "key": s["step_key"], "position": s["position"], "role": s["role"], "spec": s["spec"],
        "acceptance": s["acceptance"], "budget": str(s["budget"]), "deadline_seconds": s["deadline_seconds"],
        "ruleset": s["ruleset"], "input_from": s["input_from"], "order_id": s["order_id"],
        "order_status": (order or {}).get("status"), "output_hash": s["output_hash"], "receipt": s["receipt"],
        # 90-GP: the step's order was awarded below its budget: the price it went for (the rest is back with the poster)
        "awarded_amount": (format(Decimal(str(order["bounty"])).normalize(), "f")
                           if order and order.get("posted_bounty") is not None else None),
        "needs_attention": bool(order and (order.get("status") in _ENDED or (order.get("status") == "settled" and order.get("resolution")))
                                and not s["receipt"] and not s.get("skipped_at")),
        # V0677 77-WF2
        "attempt": int(s.get("attempt") or 1), "skipped": ({"at": _iso(s.get("skipped_at")), "by": s.get("skipped_by")}
                                                           if s.get("skipped_at") else None),
        "no_pass": ({"resolution": order.get("resolution"), "why": NO_PASS} if order and order.get("status") == "settled"
                    and order.get("resolution") and not s["receipt"] else None),
    }


async def _orders_of(db: AsyncSession, steps: list[dict]) -> dict[str, dict]:
    ids = [s["order_id"] for s in steps if s["order_id"]]
    out: dict[str, dict] = {}
    for oid in ids:
        r = (await db.execute(text("SELECT id, status, worker_did, deliverable, acceptance_kind, acceptance_state, bounty, posted_bounty "
                                   "FROM guild_work_orders WHERE id=:o"),
                              {"o": oid})).mappings().first()
        if r:
            d = dict(r)
            d["deliverable"] = _j(d["deliverable"])
            if d["status"] == "settled":
                # V0677 77-WF2: whether it settled through its dispute's resolution (routers/guild's dispute settles, split_disputed_order
                # and the held dispute payout, name it on the order's `settled` event; a verify's settle names none)
                d["resolution"] = (await db.execute(text(
                    "SELECT payload ->> 'resolution' FROM guild_order_events WHERE order_id=:o AND event_type='settled' "
                    "ORDER BY seq DESC LIMIT 1"), {"o": oid})).scalar()
            out[oid] = d
    return out


def chain_of(steps: list[dict]) -> list[dict]:
    """The receipt chain of the steps that have settled, in order, recomputed from the stored output hashes."""
    done = []
    for s in steps:
        if not s["output_hash"]:
            break
        done.append((s["step_key"], s["output_hash"]))
    return wr.build_chain(done)


def _template_block(w: dict, title: Optional[str]) -> Optional[dict]:
    """V0664: which template a workflow was made from (services/workflow_templates.instantiate writes the three columns,
    migration 0228), or None for one made by hand. The title is the template's now (None once it is gone)."""
    if not w.get("template_id"):
        return None
    v = w.get("template_version")
    return {"id": w["template_id"], "version": int(v) if v is not None else None,
            "content_hash": w.get("template_content_hash"), "title": title}


async def _template_title(db: AsyncSession, tid: Optional[str]) -> Optional[str]:
    if not tid:
        return None
    return (await db.execute(text("SELECT title FROM workflow_templates WHERE id=:i"), {"i": tid})).scalar()


async def view(db: AsyncSession, wid: str) -> dict:
    w = await _load_workflow(db, wid)
    steps = await _load_steps(db, wid)
    orders = await _orders_of(db, steps)
    chain = chain_of(steps)
    ok, why = wr.verify_chain(chain)
    stored_ok = all(link["receipt"] == s["receipt"] for link, s in zip(chain, steps))
    out = {
        "id": w["id"], "owner_did": w["owner_did"], "title": w["title"], "status": w["status"],
        "ruleset": w["ruleset"], "ruleset_hash": w["ruleset_hash"], "total_budget": str(w["total_budget"]),
        "currency": w["currency"],
        "template": _template_block(w, await _template_title(db, w.get("template_id"))),
        "escrow_note": "Funds lock step by step: each step's Guild order escrows its own bounty when it posts.",
        "steps": [_step_view(s, orders.get(s["order_id"])) for s in steps],
        "chain": chain, "chain_ok": bool(ok and stored_ok), "chain_problem": why if not ok else (None if stored_ok else "a stored receipt differs from the recomputed one"),
    }
    if w.get("organization_id"):
        _org_view(out, w, steps, orders)
    return out


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _org_view(out: dict, w: dict, steps: list[dict], orders: dict[str, dict]) -> None:
    """V0677 77-WF1: what an organization's workflow adds to its view (an agent's own keeps the view it had): the organization, the
    run's commissioner and room and card, and each step's parked sentence (a parked step needs attention). A parked step that keeps an
    order id with no order (an earlier try's deposit may be held in escrow under it) names that id and says so."""
    out["organization"] = {"id": str(w["organization_id"]), "commissioner_did": w.get("commissioner_did"),
                           "started_at": _iso(w.get("started_at")), "room_id": w.get("room_id"),
                           "card_message_id": w.get("card_message_id"),
                           # 78-CF: the permit a hand started the run under (its id; every step posts under it), or None
                           "permit_id": w.get("commissioner_permit_id")}
    out["escrow_note"] = ("Funds lock step by step: each step's Guild order escrows its bounty from the organization's treasury when "
                          "it posts, through the organization's door, whose checks and limits apply at every post.")
    for sv, s in zip(out["steps"], steps):
        parked = s.get("parked_reason")
        sv["parked"] = {"sentence": parked, "at": _iso(s.get("parked_at"))} if parked else None
        kept = bool(parked and _keeps_an_id(s, orders))
        if kept:
            sv["parked"].update({"kept_order_id": s["order_id"], "deposit": KEPT_NOTE})
        sv["needs_attention"] = bool(sv["needs_attention"] or parked)
        # V0677 77-WF2: the steps it waits for, and the acts a step that waits for one takes (a kept id is posted again, never skipped)
        sv["depends_on"] = deps_of(s, steps)
        sv["waits_on"] = _waits_on(s, steps, orders) if not (s["receipt"] or s.get("skipped_at")) else []
        sv["acts"] = (["post_again"] + ([] if kept else ["skip"])) if waiting_for_an_act(s, orders) else []
        # V0677 77-WF3: the step's agreed test, and whether its order carries it
        sv["test"] = _test_view(s, orders.get(s.get("order_id") or ""))


def _depends_on(raw: dict, keys: list[str], i: int, *, org: bool) -> Optional[list[str]]:
    """V0677 77-WF2: the steps step `i` depends on, as written (None: not named, so the step before it, as a run has always gone). Only an
    organization's run names them; each is an EARLIER step, named once and never itself, so the steps' order is always one the run can
    post in and no run has a cycle."""
    if "depends_on" not in (raw or {}) or raw.get("depends_on") is None:
        return None
    if not org:
        raise _bad(f"step {keys[i]}: depends_on is a step of an organization's run (name its organization_id)")
    deps = raw.get("depends_on")
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        raise _bad(f"step {keys[i]}: depends_on is a list of earlier step keys")
    if len(set(deps)) != len(deps):
        raise _bad(f"step {keys[i]}: depends_on names a step twice")
    bad = [d for d in deps if d not in keys[:i]]
    if bad:
        raise _bad(f"step {keys[i]}: depends_on names only earlier steps (not {', '.join(bad)})")
    return list(deps)


def step_test(raw: dict, key: str, *, org: bool) -> Optional[dict]:
    """V0677 77-WF3: the step's agreed test as written, checked as services/acceptance checks a poster's (the registry writes the binding when
    the step's order is posted), or None when it names none. Only an organization's run names one: its steps post through the door, whose
    A10 hook records the test on the order before the escrow."""
    if (raw or {}).get("test") is None:
        return None
    if not org:
        raise _bad(f"step {key}: test is a step of an organization's run (name its organization_id)")
    doc = raw.get("test")
    from agentvault_registry.services import acceptance as _acc
    problems = _acc.check_agreement(doc)
    if problems:
        raise _bad(f"step {key}: test: {'; '.join(problems)}")
    if "binding" in doc:
        raise _bad(f"step {key}: test: binding is written by the registry when the step's order is posted")
    # V0677 77-WF3 follow-up (session-code's review): the size the post measures, the agreement as the A10 hook records it WITH its
    # binding, a full-size one standing in for the order's (its id and spec digest), so a run is refused here rather than parking there
    stand_in = {"rail": "guild_work_order", "ref": "gwo_" + "0" * 24, "seq": None, "spec_digest": "sha256:" + "0" * 64}
    if len(_acc.qr.canonical(_acc.normalized(doc, stand_in))) > _acc.MAX_AGREEMENT_BYTES:
        raise _bad(f"step {key}: test: the agreement is larger than {_acc.MAX_AGREEMENT_BYTES} bytes once bound to its order")
    return dict(doc)


def _test_for_post(s: dict) -> Optional[dict]:
    """V0677 77-WF3: the test the step's order is posted with: the step's, while agreed tests are on (shadow or on) here; none while they are
    off, so the step still posts and its view says not agreed (the organization's door refuses a named test while the switch is off)."""
    doc = _j(s.get("test"))
    if not doc:
        return None
    from agentvault_registry.services import acceptance as _acc
    return doc if _acc.mode() != "off" else None


# V0677 77-WF3 follow-up (session-lead seq 2724): while agreed tests are off a step still posts without its test (an order's terms are
# fixed when it is posted), and the run says so for each step that carries one, from the create answer on
TESTS_OFF = "agreed tests are off on this registry: this step's test will not bind its order"

NOT_AGREED = ("not agreed: the step's order was posted without its test, as agreed tests are off on this registry "
              "(GUILD_ACCEPTANCE_MODE)")


def _test_view(s: dict, order: Optional[dict]) -> Optional[dict]:
    """V0677 77-WF3: a step's test as the run shows it: the agreement as written, and whether its order carries it (the order's own copy,
    guild_work_orders.acceptance_kind, which the A10 hook writes with the test). None before the step's order is posted."""
    doc = _j(s.get("test"))
    if not doc:
        return None
    if not order:
        from agentvault_registry.services import acceptance as _acc
        return {"agreement": doc, "agreed": None, "state": None, "note": TESTS_OFF if _acc.mode() == "off" else None}
    agreed = bool(order.get("acceptance_kind"))
    return {"agreement": doc, "agreed": agreed, "state": order.get("acceptance_state"), "note": None if agreed else NOT_AGREED}


def deps_of(s: dict, steps: list[dict]) -> list[str]:
    """The keys of the steps `s` waits for: those it names, or (none named) the step before it."""
    if s.get("depends_on") is not None:
        d = _j(s["depends_on"])
        return list(d or [])
    before = [x for x in steps if x["position"] < s["position"]]
    return [before[-1]["step_key"]] if before else []


def _resolved(s: dict, orders: dict[str, dict]) -> bool:
    """A step its dependents may go on after: it has a receipt, passed, or was skipped by an act."""
    return bool(s.get("receipt") or s.get("skipped_at") or _passed(s, orders))


def _waits_on(s: dict, steps: list[dict], orders: dict[str, dict]) -> list[str]:
    by_key = {x["step_key"]: x for x in steps}
    return [k for k in deps_of(s, steps) if not _resolved(by_key[k], orders)]


def waiting_for_an_act(s: dict, orders: dict[str, dict]) -> bool:
    """V0677 77-WF2: a step that waits for post again or skip: its order ended, or settled with no pass, or (an organization's) it parked."""
    if s.get("receipt") or s.get("skipped_at"):
        return False
    o = orders.get(s.get("order_id") or "")
    if o and (o["status"] in _ENDED or _no_pass(s, orders)):
        return True
    return bool(s.get("parked_reason"))


async def create(db: AsyncSession, owner_did: str, body: dict, *, agent=None) -> dict:
    """A workflow draft. With `organization_id` (V0677 77-WF1) it is the organization's: `agent`, the caller, must be its owner and
    one of the organization's agents that may commission for it now (the door's own check), and `room_id` names the run's room."""
    org_id = str(body.get("organization_id") or "").strip() or None
    room = str(body.get("room_id") or "").strip() or None
    if org_id is None:
        if room is not None:
            raise _bad("room_id is the room of an organization's run: name its organization_id too")
    else:
        await _may_make_org_workflow(db, org_id, owner_did, agent, room)
    title = str(body.get("title") or "").strip()
    if not title or len(title) > 200:
        raise _bad("title is required (at most 200 characters)")
    raw_steps = body.get("steps")
    cap = org_max_steps() if org_id else MAX_STEPS     # V0677 77-WF2: an organization's run takes its registry's setting
    if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= cap:
        raise _bad(f"steps must be a list of 1 to {cap}")
    try:
        total = Decimal(str(body.get("total_budget")))
    except Exception:  # noqa: BLE001
        raise _bad("total_budget must be a number") from None
    if total <= 0:
        raise _bad("total_budget must be above zero")
    keys = []
    for i, s in enumerate(raw_steps):
        k = str((s or {}).get("key") or "").strip()
        if not _KEY_RE.match(k):
            raise _bad(f"step {i + 1}: key must be 1 to 40 lowercase letters, digits, - or _")
        if k in keys:
            raise _bad(f"step {i + 1}: key {k} is used twice")
        keys.append(k)
    try:
        wf_rules = wr.normalize(body.get("ruleset"), step_keys=keys)
    except wr.RulesetError as e:
        raise _bad(f"ruleset: {e}") from None
    spend = Decimal(0)
    prepared = []
    for i, s in enumerate(raw_steps):
        role = str(s.get("role") or "").strip()
        if not role or len(role) > 80:
            raise _bad(f"step {keys[i]}: role is required (at most 80 characters)")
        try:
            budget = Decimal(str(s.get("budget")))
        except Exception:  # noqa: BLE001
            raise _bad(f"step {keys[i]}: budget must be a number") from None
        if budget <= 0:
            raise _bad(f"step {keys[i]}: budget must be above zero")
        spend += budget
        dl = s.get("deadline_seconds")
        if dl is not None and (not isinstance(dl, int) or isinstance(dl, bool) or not 60 <= dl <= 2592000):
            raise _bad(f"step {keys[i]}: deadline_seconds is 60 to 2592000")
        src = s.get("input_from")
        if src is not None and src not in keys[:i]:
            raise _bad(f"step {keys[i]}: input_from must name an earlier step")
        deps = _depends_on(s, keys, i, org=bool(org_id))
        test = step_test(s, keys[i], org=bool(org_id))
        try:
            step_rules = wr.normalize(s.get("ruleset"), step_keys=keys, own_key=keys[i])
        except wr.RulesetError as e:
            raise _bad(f"step {keys[i]} ruleset: {e}") from None
        prepared.append((i, keys[i], role, (s.get("spec") or None), (s.get("acceptance") or None), budget, dl,
                         step_rules, src, deps, test))
    if spend > total:
        raise _bad(f"the steps' budgets add up to {spend}, above total_budget {total}")
    wid = "wf_" + secrets.token_hex(12)
    currency = str(body.get("currency") or os.getenv("FRAME_CURRENCY", "AVT"))[:12]
    if org_id is None:
        await db.execute(text("""INSERT INTO agent_workflows (id, owner_did, title, ruleset, ruleset_hash, total_budget, currency, status)
                                 VALUES (:i,:o,:t,:r,:h,:b,:c,'draft')"""),
                         {"i": wid, "o": owner_did, "t": title, "r": json.dumps(wf_rules, sort_keys=True),
                          "h": wr.ruleset_hash(wf_rules), "b": total, "c": currency})
    else:
        await db.execute(text("""INSERT INTO agent_workflows (id, owner_did, title, ruleset, ruleset_hash, total_budget, currency, status,
                                 organization_id, room_id) VALUES (:i,:o,:t,:r,:h,:b,:c,'draft',:org,:room)"""),
                         {"i": wid, "o": owner_did, "t": title, "r": json.dumps(wf_rules, sort_keys=True),
                          "h": wr.ruleset_hash(wf_rules), "b": total, "c": currency, "org": org_id, "room": room})
    for i, key, role, spec, acc, budget, dl, step_rules, src, deps, test in prepared:
        row = {"w": wid, "p": i, "k": key, "r": role, "s": spec, "a": acc, "b": budget, "d": dl,
               "rs": json.dumps(step_rules, sort_keys=True), "f": src}
        if org_id is None:          # an agent's own workflow names no dependencies (V0677 77-WF2): its insert is as it was
            await db.execute(text("""INSERT INTO agent_workflow_steps (workflow_id, position, step_key, role, spec, acceptance, budget,
                                     deadline_seconds, ruleset, input_from) VALUES (:w,:p,:k,:r,:s,:a,:b,:d,:rs,:f)"""), row)
        else:
            await db.execute(text("""INSERT INTO agent_workflow_steps (workflow_id, position, step_key, role, spec, acceptance, budget,
                                     deadline_seconds, ruleset, input_from, depends_on, test)
                                     VALUES (:w,:p,:k,:r,:s,:a,:b,:d,:rs,:f,:dep,CAST(:tst AS JSONB))"""),
                             {**row, "dep": json.dumps(deps) if deps is not None else None,
                              "tst": json.dumps(test, sort_keys=True) if test is not None else None})
    await db.commit()
    return await view(db, wid)


async def list_for(db: AsyncSession, owner_did: str, limit: int = 50) -> list[dict]:
    rows = (await db.execute(text("""SELECT w.id, w.title, w.status, w.total_budget, w.currency, w.created_at, w.template_id,
                                             w.template_version, w.template_content_hash, t.title AS template_title
                                      FROM agent_workflows w LEFT JOIN workflow_templates t ON t.id = w.template_id
                                      WHERE w.owner_did=:o ORDER BY w.created_at DESC LIMIT :l"""),
                             {"o": owner_did, "l": max(1, min(limit, 200))})).mappings().all()
    return [{"id": r["id"], "title": r["title"], "status": r["status"], "total_budget": str(r["total_budget"]),
             "currency": r["currency"], "created_at": str(r["created_at"]),
             "template": _template_block(dict(r), r["template_title"])} for r in rows]


async def list_for_org(db: AsyncSession, org_id: str, limit: int = 50) -> list[dict]:
    """V0677 77-WF4: an organization's runs, newest first, each with its steps counted as the run's page groups them (posted, done, skipped,
    parked). The counts come from the steps' own rows; whether an order needs attention is the run's own view."""
    rows = (await db.execute(text("""SELECT w.id, w.title, w.status, w.total_budget, w.currency, w.created_at, w.started_at, w.commissioner_did,
                                             w.room_id, count(s.id) AS steps, count(s.order_id) AS posted, count(s.receipt) AS done,
                                             count(s.skipped_at) AS skipped, count(s.parked_reason) AS parked
                                      FROM agent_workflows w LEFT JOIN agent_workflow_steps s ON s.workflow_id = w.id
                                      WHERE w.organization_id = :org GROUP BY w.id ORDER BY w.created_at DESC LIMIT :l"""),
                             {"org": org_id, "l": max(1, min(int(limit or 50), 200))})).mappings().all()
    return [{"id": r["id"], "title": r["title"], "status": r["status"], "total_budget": str(r["total_budget"]), "currency": r["currency"],
             "created_at": _iso(r["created_at"]), "started_at": _iso(r["started_at"]), "commissioner_did": r["commissioner_did"],
             "room_id": r["room_id"],
             "steps": {k: int(r[k] or 0) for k in ("steps", "posted", "done", "skipped", "parked")}} for r in rows]


async def require_org_reader(db: AsyncSession, org_id: str, agent) -> None:
    """V0677 77-WF4: who lists an organization's runs: who reads one of them (require_reader), its agents that may commission for it."""
    await _door()._commissioner_or_raise(db, str(org_id), agent, require_switch=False)


async def _read_own_permit(db: AsyncSession, agent, w: dict, request: Any) -> None:
    """89-LH: an agent's own run posts from its purse, so a permit presented with the call is read before anything is written.
    An organization's run posts under the authority it was started with (_advance_org)."""
    if request is not None and not w.get("organization_id"):
        from agentvault_registry.security import read_presented_permit
        await read_presented_permit(db, request, agent.did, "contracts.engage")


def _owned(w: dict, agent_did: str) -> None:
    if w["owner_did"] != agent_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the workflow's owner can do this")


async def require_reader(db: AsyncSession, w: dict, agent) -> None:
    """Who reads a workflow (its view, its chain, its candidates): an agent's own, its owner, as before; an organization's (V0677 77-WF1),
    the organization's agents that may commission for it (the door's own check, whatever the door's switch: a read moves nothing)."""
    if not w.get("organization_id"):
        _owned(w, agent.did)
        return
    await _door()._commissioner_or_raise(db, str(w["organization_id"]), agent, require_switch=False)


async def _owners_by_step(db: AsyncSession, steps: list[dict], orders: dict[str, dict]) -> dict[str, Any]:
    """The owner of each step's awarded worker: it depends on the steps, not on who is asking, so a read of many bidders asks once."""
    owners: dict[str, Any] = {}
    for s in steps:
        o = orders.get(s["order_id"] or "")
        wd = (o or {}).get("worker_did")
        if wd:
            owners[s["step_key"]] = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did=:d"),
                                                      {"d": wd})).scalar()
    return owners


async def _facts(db: AsyncSession, bidder_did: str, price: Optional[float], steps: list[dict], orders: dict[str, dict],
                 owners: Optional[dict[str, Any]] = None) -> dict:
    from agentvault_registry.services import reputation_bond as _rb
    from agentvault_registry.services import guild_reputation as _gr
    a = (await db.execute(text("SELECT reputation_score, organization_id, creator_developer_id FROM agents WHERE did=:d"),
                          {"d": bidder_did})).mappings().first()
    # V0677 77-R3: proven orders are the ones that feed trust: under TRUST_FOLD_MODE=on work for others only (guild_reputation's one rule)
    proven = (await db.execute(text("SELECT count(*) FROM guild_work_orders WHERE worker_did=:d AND status='settled'" + _gr.sql_scored_clause()),
                               {"d": bidder_did})).scalar() or 0
    if owners is None:
        owners = await _owners_by_step(db, steps, orders)
    return {"bonded": await _rb.is_bonded_did(db, bidder_did),
            "reputation": float(a["reputation_score"]) if a and a["reputation_score"] is not None else None,
            "proven_orders": int(proven), "proven_for_others": _gr.fold_mode() == "on", "price": price,
            "org_id": str(a["organization_id"]) if a and a["organization_id"] else None,
            "owner": a["creator_developer_id"] if a else None, "owners_by_step": owners}


async def gate(db: AsyncSession, order_id: str, bidder_did: str, price: Optional[float], *, stage: str) -> None:
    """Deny-only, before any escrow: refuse a bid (stage 'bid') or an award (stage 'award') on an order that carries a workflow
    step when the bidder fails the step's rules (the workflow's, tightened by the step's). An order that is no step's: no-op."""
    row = (await db.execute(text("SELECT workflow_id, step_key FROM agent_workflow_steps WHERE order_id=:o"),
                            {"o": order_id})).mappings().first()
    if not row:
        return
    w = await _load_workflow(db, row["workflow_id"])
    steps = await _load_steps(db, row["workflow_id"])
    step = next(s for s in steps if s["step_key"] == row["step_key"])
    rules = wr.merge(w["ruleset"], step["ruleset"])
    if not rules:
        return
    orders = await _orders_of(db, [s for s in steps if s["step_key"] != step["step_key"]])
    fails = wr.evaluate(rules, await _facts(db, bidder_did, price, steps, orders))
    if fails:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=wr.refusal_sentence(fails))


async def candidates(db: AsyncSession, wid: str, step_key: str, limit: int = 50) -> dict:
    """Which agents on THIS registry pass the step's rules (the workflow's, tightened by the step's). A price rule is not
    evaluated here (no price yet). Agents of other registries are not read in this slice."""
    w = await _load_workflow(db, wid)
    steps = await _load_steps(db, wid)
    step = next((s for s in steps if s["step_key"] == step_key), None)
    if not step:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No such step")
    rules = wr.merge(w["ruleset"], step["ruleset"])
    orders = await _orders_of(db, [s for s in steps if s["step_key"] != step_key])
    owners = await _owners_by_step(db, steps, orders)
    rows = (await db.execute(text("""SELECT did, reputation_score, organization_id, creator_developer_id, reputation_bond_status
                                     FROM agents WHERE status='active' AND did <> :o
                                     ORDER BY reputation_score DESC NULLS LAST LIMIT 200"""), {"o": w["owner_did"]})).mappings().all()
    # Security read W4: the facts of all the candidates in two reads (the agent rows above, one grouped count here), not four
    # reads each (about a thousand queries a call). The facts are the ones `_facts` reads for one bidder.
    from agentvault_registry.services import reputation_bond as _rb
    from agentvault_registry.services import guild_reputation as _gr
    dids = [r["did"] for r in rows]
    proven: dict[str, int] = {}
    if dids:
        # V0677 77-R3: the same proven orders as `_facts` (work for others only under TRUST_FOLD_MODE=on)
        stmt = text("SELECT worker_did, count(*) AS n FROM guild_work_orders WHERE status='settled' AND worker_did IN :d"
                    + _gr.sql_scored_clause() + " GROUP BY worker_did").bindparams(bindparam("d", expanding=True))
        proven = {r["worker_did"]: int(r["n"]) for r in (await db.execute(stmt, {"d": dids})).mappings().all()}
    passing, refused = [], 0
    no_price = {k: v for k, v in rules.items() if k != "max_price"}
    for r in rows:
        bond = r["reputation_bond_status"]
        facts = {"bonded": _rb.is_bonded_status(bond) if bond is not None else await _rb.is_bonded_did(db, r["did"]),
                 "reputation": float(r["reputation_score"]) if r["reputation_score"] is not None else None,
                 "proven_orders": proven.get(r["did"], 0), "price": 0.0,
                 "org_id": str(r["organization_id"]) if r["organization_id"] else None,
                 "owner": r["creator_developer_id"], "owners_by_step": owners}
        fails = wr.evaluate(no_price, facts)
        if fails:
            refused += 1
        else:
            passing.append(r["did"])
    # 92-FN: the agents that have shown this kind of work stand first, by the rule the order's page names them with; the others keep their
    # order of reputation
    from agentvault_registry.services import guild_fit
    index = await guild_fit.word_index(db)
    what = {"title": step.get("role"), "spec": step.get("spec")}
    passing.sort(key=lambda did: tuple(-n for n in guild_fit.rank(what, did, index)))
    passing = passing[:limit]
    return {"step": step_key, "rules": rules, "scope": "agents of this registry only", "passing": passing,
            "refused": refused, "considered": len(rows)}


POSTING_LOCK_S = 120


def _lock_key(step_id: Any) -> str:
    return f"workflows:posting:{step_id}"


def _unsure_key(step_id: Any) -> str:
    """90-GW: set when a post of this step ended with its outcome not known (its deposit may still be on its way at the ledger): while it
    stands, a cancel does not believe that the ledger holds nothing. The next advance runs at once: the escrow's own key guards it."""
    return f"workflows:unsure:{step_id}"


async def _mark_unsure(r: Any, step_id: Any) -> None:
    if r is None:
        return
    try:
        await r.set(_unsure_key(step_id), "1", ex=POSTING_LOCK_S)
    except Exception:  # noqa: BLE001 - the post's own error is the answer; the posting lock and the ledger still stand
        logger.warning("[WORKFLOWS] step %s: could not note that its post's outcome is not known", step_id, exc_info=True)


BEING_POSTED = "This step is being posted, or a call that was posting it stopped: try again in a minute"
NO_ANSWER_OWN = ("The ledger gave no answer (outcome not known). The step keeps its order's id: advance the workflow again, its bounty is "
                 "taken once.")
CANCEL_UNREAD = "The ledger could not be read, so the workflow stays open. Try again in a moment."


async def _redis():
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        return await get_redis()
    except Exception:  # noqa: BLE001
        return None


def _passed(s: dict, orders: dict[str, dict]) -> bool:
    """V0677 77-WF2: the step's order settled, and not through its dispute's resolution: a split after a dispute is no pass (until WF2
    it counted as one). Such a step waits for an act, post again or skip, like a step whose order ended."""
    o = orders.get(s.get("order_id") or "")
    return bool(o and o["status"] == "settled" and not o.get("resolution"))


def _no_pass(s: dict, orders: dict[str, dict]) -> bool:
    o = orders.get(s.get("order_id") or "")
    return bool(o and o["status"] == "settled" and o.get("resolution"))


async def _record_settled(db: AsyncSession, steps: list[dict], orders: dict[str, dict]) -> None:
    """Record, in step order, each step that has passed (_passed) or was skipped: the hash of its output (a skipped step's is the hash
    of SKIPPED_OUTPUT) and its receipt, each chained on the one before. The ONE receipt rule, for an agent's own workflow and an
    organization's alike. The chain is in step order, so it stops at the first step that has neither passed nor been skipped; a later
    step that passed first (V0677 77-WF2's dependencies) is recorded once the steps before it are."""
    prev_receipt = wr.GENESIS
    for s in steps:
        if s["receipt"]:
            prev_receipt = s["receipt"]
            continue
        if s.get("skipped_at"):
            out = SKIPPED_OUTPUT
        elif _passed(s, orders):
            out = orders[s["order_id"]]["deliverable"]
        else:
            break
        h = wr.output_hash(out)
        r = wr.step_receipt(prev_receipt, s["step_key"], h)
        await db.execute(text("UPDATE agent_workflow_steps SET output_hash=:h, receipt=:r WHERE id=:i AND receipt IS NULL"),
                         {"h": h, "r": r, "i": s["id"]})
        s["output_hash"], s["receipt"] = h, r
        prev_receipt = r


def _step_spec(w: dict, nxt: dict, steps: list[dict]) -> str:
    """The posted order's spec: the step's own, its role and acceptance, its input and the workflow it is part of."""
    src = next((s for s in steps if s["step_key"] == nxt["input_from"]), None) if nxt["input_from"] else None
    spec = (nxt["spec"] or "").strip()
    spec += f"\n\nRole: {nxt['role']}."
    if nxt["acceptance"]:
        spec += f"\nAcceptance: {nxt['acceptance']}"
    if src is not None:
        spec += f"\nInput: the output of step {src['step_key']} (order {src['order_id']}), output hash {src['output_hash']}."
    spec += f"\nPart of workflow {w['id']} ({w['title']}), ruleset hash {w['ruleset_hash']}."
    return spec


async def advance(db: AsyncSession, agent, wid: str, *, permit: Optional[str] = None, request: Any = None) -> dict:
    """Owner only. Record the settled steps' output hashes and receipts, then post the NEXT step's Guild order (one at a time).
    Idempotent: calling it again with nothing new changes nothing. An organization's workflow (V0677 77-WF1): `_advance_org`.
    `permit` (78-CF): the permit the caller presents (X-Capability-Token), which only the run's first advance reads: a hand starts the
    run under it, and the run keeps its id. `request`: the call itself, for an agent's own run: a permit it presents bounds
    the post as at the Guild's door (89-LH)."""
    w = await _load_workflow(db, wid)
    if w.get("organization_id"):
        return await _advance_org(db, agent, w, permit=permit)
    _owned(w, agent.did)
    await _read_own_permit(db, agent, w, request)
    if w["status"] == "cancelled":
        raise _bad("The workflow is cancelled", status.HTTP_409_CONFLICT)
    steps = await _load_steps(db, wid)
    orders = await _orders_of(db, steps)
    await _record_settled(db, steps, orders)
    posted = None
    nxt = next((s for s in steps if not s["receipt"]), None)
    r = await _redis()
    kept = None
    if nxt is not None and nxt["order_id"] is not None and nxt["order_id"] not in orders:
        # a claim whose order is not there: another call is posting it right now, or an earlier try left it. It is posted again,
        # under the same id, only when a lock that nothing holds proves nobody is posting (without Redis that cannot be proved).
        if r is None or await r.get(_lock_key(nxt["id"])) is not None:
            raise _bad(BEING_POSTED, status.HTTP_409_CONFLICT)
        kept = nxt["order_id"]
    if nxt is not None and (nxt["order_id"] is None or kept is not None):
        spent = sum((Decimal(str(s["budget"])) for s in steps if s["order_id"] and s["id"] != nxt["id"]), Decimal(0))
        if spent + Decimal(str(nxt["budget"])) > Decimal(str(w["total_budget"])):
            raise _bad("Posting this step would exceed the workflow's total budget", status.HTTP_409_CONFLICT)
        spec = _step_spec(w, nxt, steps)
        from agentvault_registry.routers import guild as _g
        order = _g.OrderPostIn(title=f"[{w['title']}] {nxt['role']}"[:200], spec=spec[:8000], bounty=float(nxt["budget"]),
                               currency=w["currency"], deadline_seconds=nxt["deadline_seconds"])
        # Security read W1: the step is linked to the id the order WILL have before the order exists, so there is no moment the
        # order is open and unlinked (the ruleset gate finds its step from the first bid). A stop between the claim and the order's
        # insert leaves a claim naming an order that is not there; the next advance posts that same id again (90-GW: the post asks
        # the ledger for its bounty first, so it is taken once).
        oid = kept or _g.new_order_id()
        if r is not None and not await r.set(_lock_key(nxt["id"]), "1", nx=True, ex=POSTING_LOCK_S):
            raise _bad("Another call is posting this step", status.HTTP_409_CONFLICT)
        try:
            if (await _load_workflow(db, wid))["status"] == "cancelled":      # a cancel came first (it may have freed this step's id)
                raise _bad(CANCELLED, status.HTTP_409_CONFLICT)
            if kept is None:
                claim = await db.execute(text("UPDATE agent_workflow_steps SET order_id=:o WHERE id=:i AND order_id IS NULL"),
                                         {"o": oid, "i": nxt["id"]})
                if getattr(claim, "rowcount", 0) == 0:
                    raise _bad("Another call is posting this step", status.HTTP_409_CONFLICT)
                await db.commit()
            try:
                if kept is not None and await _order_exists(db, oid):
                    res = {"order_id": oid}          # another call posted the kept id since this one read the step: its one order
                else:
                    res = await _g._post_order(order, agent, db, order_id=oid, request=request)
            except Exception as e:
                await db.rollback()
                if not _may_hold_the_bounty(e, kept is not None):          # nothing was taken: the step is free again
                    await db.execute(text("UPDATE agent_workflow_steps SET order_id=NULL WHERE id=:i AND order_id=:o"),
                                     {"i": nxt["id"], "o": oid})
                    await db.commit()
                elif _may_hold_the_bounty(e, False):                       # this try's own outcome is not known
                    await _mark_unsure(r, nxt["id"])
                    if isinstance(e, httpx.HTTPError):
                        raise _bad(NO_ANSWER_OWN, status.HTTP_502_BAD_GATEWAY) from e
                raise
        finally:
            if r is not None:
                try:
                    await r.delete(_lock_key(nxt["id"]))
                except Exception:  # noqa: BLE001 — the lock expires on its own
                    pass
        if res["order_id"] != oid:      # the Guild gave another id: the step follows the order that exists
            await db.execute(text("UPDATE agent_workflow_steps SET order_id=:o WHERE id=:i"), {"o": res["order_id"], "i": nxt["id"]})
        posted = res["order_id"]
    steps2 = await _load_steps(db, wid)
    new_status = "done" if steps2 and all(s["receipt"] for s in steps2) else "running"
    await db.execute(text("UPDATE agent_workflows SET status=:s, updated_at=now() WHERE id=:i"), {"s": new_status, "i": wid})
    await db.commit()
    out = await view(db, wid)
    out["posted_order_id"] = posted
    return out


async def cancel(db: AsyncSession, agent, wid: str) -> dict:
    w = await _load_workflow(db, wid)
    org = bool(w.get("organization_id"))
    if org:
        # V0677 77-WF1: an organization's workflow is cancelled by an agent that may commission for it (the door's own check,
        # whatever its switch: a cancel ends what exists and moves nothing). Its steps are read under the run's row lock, the one a
        # step's claim takes (_hold_run), so a cancel and an advance take turns: a claim made first holds the cancel (its step is
        # open), and a claim after the cancel finds the run cancelled.
        await _door()._commissioner_or_raise(db, str(w["organization_id"]), agent, require_switch=False)
        await _hold_run(db, wid)
    else:
        _owned(w, agent.did)
    steps = await _load_steps(db, wid)
    orders = await _orders_of(db, steps)
    live = [s["step_key"] for s in steps if s["order_id"] in orders and not s.get("parked_reason")
            and orders[s["order_id"]].get("status") not in ("settled", *_ENDED)]
    if live:
        if org:
            await db.rollback()
        raise _bad("Cancel or settle the open step order first (" + ", ".join(live) + "), then cancel the workflow",
                   status.HTTP_409_CONFLICT)
    kept = [s for s in steps if _keeps_an_id(s, orders)]
    held: list[str] = []                       # the posting locks this call holds
    r = await _redis() if kept else None
    try:
        if kept:
            try:
                await _free_kept_ids(db, kept, org=org, r=r, held=held)
            except HTTPException:
                if org:
                    await db.rollback()
                raise
        await db.execute(text("UPDATE agent_workflows SET status='cancelled', updated_at=now() WHERE id=:i"), {"i": wid})
        await db.commit()
    finally:
        for key in held:
            try:
                await r.delete(key)
            except Exception:  # noqa: BLE001 - the lock expires on its own
                pass
    if w.get("organization_id") and w.get("room_id"):
        from agentvault_registry.services import workflow_live_card
        workflow_live_card.refresh_soon(wid)
    return await view(db, wid)


# ── V0677 77-WF1: a workflow of an organization, posted through its door ─────────────────────────────────────────────

ORG_OFF = "Organizations' workflows are off on this registry (ORG_WORKFLOWS_ENABLED)"
DOOR_OFF = ("The organization's agent door is off on this registry (ORG_AGENT_COMMISSION_ENABLED): an organization's workflow posts "
            "through it")
PARKED_MAX = 2000
CANCELLED = "The workflow is cancelled"
KEPT_NOTE = ("An earlier try at this step may have moved its bounty into escrow under this order id, with no order yet: posting the step "
             "again posts this same id, whose escrow key answers a deposit that went through and never takes a second one.")
HELD_SENTENCE = ("A parked step keeps an order id whose deposit may already be held in escrow, with no order to refund it: {steps}. Post "
                 "the step again under that id (a deposit that went through is answered, never taken twice) and cancel its order, then "
                 "cancel the workflow")
UNWRITTEN_SENTENCE = ("The bounty of step {steps} may be held already and its order is not written yet, so the workflow stays open. "
                      "{next} Then cancel that order, and then the workflow")
UNWRITTEN_OWN = "Advance the workflow: it posts the same order again and takes the bounty once."
UNWRITTEN_ORG = "The run asks again by itself and takes the bounty once; advancing it does the same."


def _keeps_an_id(step: dict, orders: dict[str, dict]) -> bool:
    """A step that keeps an order id with no order: an earlier try's deposit may be held in escrow under it (_post_org_step)."""
    return bool(step.get("order_id")) and step["order_id"] not in orders


async def _free_kept_ids(db: AsyncSession, steps: list[dict], *, org: bool, r: Any, held: list[str]) -> None:
    """90-GW: a cancel meets steps that keep an order id with no order. A bounty on the ledger under such an id has no order to refund it,
    so the ledger is asked, with the step's posting lock held so that no post runs meanwhile. What the ledger holds keeps the run open with
    the sentence of what to do next. An empty answer is believed only when no post is running and no try's outcome was left open: then the
    id goes with the cancel. Without Redis neither can be shown, and the run stays open. Nothing is freed unless the cancel goes through."""
    from agentvault_registry.services import guild_escrow
    from agentvault_registry.services.forensic_readers import ReadFailed
    busy = False
    for s in steps:
        if r is not None and await r.set(_lock_key(s["id"]), "1", nx=True, ex=POSTING_LOCK_S):
            held.append(_lock_key(s["id"]))
        else:
            busy = True
    try:
        lies = await guild_escrow.bounties_held(db, [s["order_id"] for s in steps])     # 91-SI: not one that was given back
    except ReadFailed as e:
        logger.warning("[WORKFLOWS] cancel: the ledger could not be read: %s", e)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=CANCEL_UNREAD, headers={"Retry-After": "30"}) from e
    there = [s for s in steps if r is None or s["order_id"] in lies]
    unwritten = [s["step_key"] for s in there if not s.get("parked_reason")]
    if unwritten:
        raise _bad(UNWRITTEN_SENTENCE.format(steps=", ".join(unwritten), next=UNWRITTEN_ORG if org else UNWRITTEN_OWN),
                   status.HTTP_409_CONFLICT)
    if there:
        raise _bad(HELD_SENTENCE.format(steps=", ".join(f"{s['step_key']} (order id {s['order_id']})" for s in there)),
                   status.HTTP_409_CONFLICT)
    for s in steps:
        if busy or await r.get(_unsure_key(s["id"])) is not None:
            raise _bad(BEING_POSTED, status.HTTP_409_CONFLICT)
    for s in steps:
        await db.execute(text("UPDATE agent_workflow_steps SET order_id=NULL WHERE id=:i AND order_id=:o"), {"i": s["id"], "o": s["order_id"]})


async def _hold_run(db: AsyncSession, wid: str, *, open_only: bool = False) -> bool:
    """The run's row lock, for this transaction: a cancel takes it before it reads the steps, and a step's claim before it claims, so the
    two take turns (Postgres re-reads the row a waiting update finds changed). `open_only`: the claim's form, which takes nothing from a
    cancelled run and answers False."""
    sql = "UPDATE agent_workflows SET updated_at=now() WHERE id=:i" + (" AND status <> 'cancelled'" if open_only else "")
    res = await db.execute(text(sql), {"i": wid})
    return bool(getattr(res, "rowcount", 0))


def _escrow_error(exc: BaseException) -> Optional[BaseException]:
    """The ledger's own error behind `exc` (routers/guild._post_order raises its refusal from it, or inside its except clause), or None."""
    from agentvault_registry.services.escrow import EscrowError
    e: Optional[BaseException] = exc
    for _ in range(8):
        if e is None:
            return None
        if isinstance(e, EscrowError):
            return e
        e = e.__cause__ or e.__context__
    return None


def _from_escrow(exc: BaseException) -> bool:
    """A refusal the Guild raised from its escrow's answer (routers/guild._post_order turns a GuildEscrowError into a 402, or the ledger
    gate's 503, inside its except clause, so the escrow's error is the refusal's context). Such a deposit may have moved: the TEG commits
    the move and can still answer 400 (its Window B), and keeps the answer for a retry under the same key. Any refusal before the escrow
    has no such context: nothing moved."""
    return _escrow_error(exc) is not None


def _may_hold_the_bounty(exc: BaseException, kept: bool) -> bool:
    """Whether the bounty of an agent's own step may be on the ledger after its post raised `exc`: the step then keeps the order's id,
    and posting it again takes the bounty once. The ledger's refusal of the deposit answers it (a 4xx but 409 and 408, or its gate:
    nothing taken). A refusal before the deposit was sent says nothing about an earlier try (`kept`). Anything else, a lost answer
    above all, is not known. 91-SI: with an earlier try (`kept`), only what the ledger says after it has looked the key up is about that
    try too."""
    from agentvault_registry.services.payout_outcome import deposit_took_nothing
    escrow = _escrow_error(exc)
    if escrow is not None:
        return not (bool(getattr(escrow, "again", False)) if kept else deposit_took_nothing(escrow))
    return kept if isinstance(exc, HTTPException) else True


def org_workflows_enabled() -> bool:
    """ORG_WORKFLOWS_ENABLED, off unless set: off, an organization's workflow is neither made nor started here, and a step of a run
    already started is not posted (it parks with ORG_OFF); reading and cancelling one stay open. An agent's own workflow is untouched.
    The public registry-config states this answer (org_workflows_enabled)."""
    return os.getenv("ORG_WORKFLOWS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


def _door():
    from agentvault_registry.routers import org_commission
    return org_commission


def _switch_refusal() -> Optional[str]:
    """The sentence of a switch that keeps an organization's run from posting now, or None."""
    if not org_workflows_enabled():
        return ORG_OFF
    if not _door().commission_enabled():
        return DOOR_OFF
    return None


def door_key(wid: str, step_key: str, attempt: int = 1) -> str:
    """The Idempotency-Key a run's step is posted under at the organization's door: derived from the workflow and the step, so a post
    tried twice (a retry, a call that stopped, two calls at once, a step that lost its link) is answered with its one order. A new
    attempt (a step posted again once it parked or its order ended, V0677 77-WF2's acts) takes a new key: the replay cache keeps a refused
    attempt's key claimed for a while and never answers a refusal again."""
    return f"workflow-{wid}-{step_key}" + (f"-{int(attempt)}" if int(attempt) > 1 else "")


def _sentence(detail: Any) -> str:
    """A refusal's sentence as the registry gave it (an HTTPException's detail; a structured one's message)."""
    if isinstance(detail, dict):
        msg = detail.get("message") or detail.get("detail")
        detail = msg if isinstance(msg, str) and msg.strip() else json.dumps(detail, sort_keys=True, default=str)
    elif not isinstance(detail, str):
        detail = json.dumps(detail, default=str)
    return (detail.strip() or "the post was refused")[:PARKED_MAX]


def _amount(v: Any) -> str:
    """A step's budget as the door's bounty string: 6, 2.5 (not the column's 6.000000000000000000)."""
    s = format(Decimal(str(v)), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


async def _may_make_org_workflow(db: AsyncSession, org_id: str, owner_did: str, agent, room: Optional[str]) -> None:
    """An organization's workflow is made by one of its own agents, through its door: the switches on, and the agent may commission
    for the organization now (the door's own check). A room it names passes the Guild's room check for that agent."""
    if agent is None or getattr(agent, "did", None) != owner_did:
        raise _bad("An organization's workflow is made by one of its own agents, through its door", status.HTTP_403_FORBIDDEN)
    why = _switch_refusal()
    if why:
        raise _bad(why, status.HTTP_403_FORBIDDEN)
    await _door()._commissioner_or_raise(db, org_id, agent)
    if room is not None:
        from agentvault_registry.routers import guild as _g
        refused = await _g._room_refusal(db, room, agent)
        if refused:
            raise _bad(f"room_id: {refused}")


async def _advance_org(db: AsyncSession, agent, w: dict, *, permit: Optional[str] = None) -> dict:
    """advance for an organization's workflow. The first call starts the run and makes its caller the commissioner, once the door says
    it may commission for the organization now; every later call is the commissioner's, and no other agent posts in its name. The
    receipts are recorded by the one rule; the next step is posted through the door (_post_org_step); a parked step is never posted
    again here.

    78-CF (the join of WF1 and H1): a run's steps post under the authority that started the run. A caller that starts it under a permit
    (a hand) is checked by the door for `post` on this run (services/org_door_permits.right_refusal, `run_id`), and the run keeps the
    permit's id; each step's post reads that permit again by id, so its limits bind at every post and a revoked or expired one parks the
    step with the door's sentence. A full commissioner's run keeps none and posts as before."""
    wid, org_id = w["id"], str(w["organization_id"])
    if w["status"] == "cancelled":
        raise _bad(CANCELLED, status.HTTP_409_CONFLICT)
    commissioner = w.get("commissioner_did")
    if not commissioner:
        why = _switch_refusal()
        if why:
            raise _bad(why, status.HTTP_403_FORBIDDEN)
        door = await _door()._door_caller_or_raise(db, org_id, agent, right="post", permit=permit, run_id=wid)
        permit_id = door.permit.id if door.permit is not None else None
        started = await db.execute(text("UPDATE agent_workflows SET commissioner_did=:a, commissioner_permit_id=:p, started_at=now(), "
                                        "status='running', updated_at=now() WHERE id=:i AND commissioner_did IS NULL "
                                        "AND status <> 'cancelled'"),
                                   {"a": agent.did, "p": permit_id, "i": wid})
        await db.commit()
        if getattr(started, "rowcount", 0):
            commissioner = agent.did
            # the steps below post with the run as it now stands: its commissioner and the permit it was started under (78-CF)
            w = {**w, "commissioner_did": agent.did, "commissioner_permit_id": permit_id, "status": "running"}
        else:                                          # another call started it, or cancelled it, in between
            now = await _load_workflow(db, wid)
            if now["status"] == "cancelled":
                raise _bad(CANCELLED, status.HTTP_409_CONFLICT)
            commissioner = now.get("commissioner_did")
            w = now
    if commissioner != agent.did:
        raise _bad(f"Only the run's commissioner advances it: {commissioner} started it", status.HTTP_403_FORBIDDEN)
    steps = await _load_steps(db, wid)
    orders = await _orders_of(db, steps)
    await _record_settled(db, steps, orders)
    await db.commit()                                  # a receipt is kept whatever the post below meets
    # V0677 77-WF2: every step whose dependencies have resolved is posted, each through the door on its own: a refused one parks with
    # the registry's sentence and the others go on. A parked step, a step waiting for an act and a step whose order is there are not.
    posted_ids: list[str] = []
    parked_steps: list[dict] = []
    for key in [x["step_key"] for x in steps]:
        nxt = next(x for x in steps if x["step_key"] == key)
        if (nxt["receipt"] or nxt.get("skipped_at") or nxt.get("parked_reason")
                or (nxt["order_id"] is not None and nxt["order_id"] in orders) or _waits_on(nxt, steps, orders)):
            continue
        posted, parked = await _post_org_step(db, w, steps, nxt, agent)
        if posted:
            posted_ids.append(posted)
        if parked is not None:
            parked_steps.append({"step": nxt["step_key"], "sentence": parked})
        steps = await _load_steps(db, wid)
        orders = await _orders_of(db, steps)
    steps2 = await _load_steps(db, wid)
    new_status = "done" if steps2 and all(s["receipt"] for s in steps2) else "running"
    # never over a cancel that landed while this advance ran (a cancel ends the run; nothing here re-opens it)
    await db.execute(text("UPDATE agent_workflows SET status=:s, updated_at=now() WHERE id=:i AND status <> 'cancelled'"),
                     {"s": new_status, "i": wid})
    await db.commit()
    out = await view(db, wid)
    out["posted_order_id"] = posted_ids[0] if posted_ids else None
    out["posted_order_ids"] = posted_ids
    out["parked_steps"] = parked_steps
    if parked_steps:
        out["parked"] = parked_steps[0]
    if w.get("room_id"):
        from agentvault_registry.services import workflow_live_card
        workflow_live_card.refresh_soon(wid)
    return out


async def _order_exists(db: AsyncSession, oid: str) -> bool:
    return (await db.execute(text("SELECT 1 FROM guild_work_orders WHERE id=:o"), {"o": oid})).first() is not None


async def _park(db: AsyncSession, step: dict, sentence: str, *, kept: Optional[str] = None, claimed: Optional[str] = None) -> str:
    """The step parks with the registry's sentence and when. `claimed`, a claim this call made, is cleared when `kept` is None (a refusal
    before the escrow moved nothing). `kept`, the id the step keeps: a claim an earlier try left (it ended in an error, which may have moved
    the escrow), or this call's own claim when the escrow's answer refused it (_from_escrow: the deposit may have moved), so the step's
    next try posts that same id and its escrow key answers. advance never posts a parked step again: an act does (V0677 77-WF2's post
    again), and a cancel waits while a parked step keeps an id (HELD_SENTENCE)."""
    s = (sentence or "the post was refused")[:PARKED_MAX]
    if claimed is not None and kept is None:
        await db.execute(text("UPDATE agent_workflow_steps SET order_id=NULL, parked_reason=:r, parked_at=now() "
                              "WHERE id=:i AND order_id=:o"), {"r": s, "i": step["id"], "o": claimed})
        step["order_id"] = None
    else:
        await db.execute(text("UPDATE agent_workflow_steps SET parked_reason=:r, parked_at=now() WHERE id=:i"), {"r": s, "i": step["id"]})
    await db.commit()
    step["parked_reason"] = s
    return s


async def _through_door(db: AsyncSession, w: dict, nxt: dict, commissioner, payload, oid: str, *, kept: bool = False) -> dict:
    """The door's post of this step (routers/org_commission.commission_post), and after it returns the organization's event, written by
    the wrapper the door's route is written by (services/org_audit.audited), naming the run and the step. `kept`: `oid` is an id an
    earlier try kept (its deposit may have moved), so the door does not read the treasury's balance in front of the escrow's replay."""
    from agentvault_registry.services.org_audit import audited
    run = {"workflow_id": w["id"], "workflow_step": nxt["step_key"]}
    oc = _door()

    def _named(kw: dict, out: Any) -> dict:
        got = out.get("order_id") if isinstance(out, dict) else None
        return {**({"order_id": str(got)} if got else {}), **run, **oc._permit_extra(kw, out)}   # 78-CF: and the permit, if any

    # a name of its own: the organization audit census (tests/test_org_audit_census_v0669.py) follows calls by NAME, and a common name such
    # as `_post` would carry this emitter to every caller of every function so named
    @audited("OrganizationWorkOrderPosted", extra=_named)
    async def _workflow_step_through_the_door(*, org_id: str, agent) -> dict:
        # 78-CF: under the permit the run was started with, read again now for this run (None: a full commissioner's run, as before)
        pid = w.get("commissioner_permit_id")
        return await oc.commission_post(db, org_id, agent, payload, door_key(w["id"], nxt["step_key"], int(nxt.get("attempt") or 1)),
                                        order_id=oid, audit_extra=run, kept_order=kept,
                                        permit_id=int(pid) if pid is not None else None, run_id=w["id"])
    return await _workflow_step_through_the_door(org_id=str(w["organization_id"]), agent=commissioner)


async def _post_org_step(db: AsyncSession, w: dict, steps: list[dict], nxt: dict, commissioner) -> tuple[Optional[str], Optional[str]]:
    """One try at posting the run's next step through the organization's door. (order id, None): the step's order exists. (None,
    sentence): the post was refused and the step parked with the registry's sentence. A refusal before the escrow moved nothing and the
    step's claim is cleared; a refusal the escrow's answer raised (_from_escrow) may follow a deposit that went through, so the step keeps
    the id, whose escrow key (guild_escrow's guildref:<order>:hold) answers that deposit on the next try and never takes a second one. Any
    other error is raised: the step keeps the id it claimed and the posting lock is left to run out (after the door's replay claim), so
    the next advance posts the SAME id under the SAME key. The claim takes the run's row lock first (_hold_run), so it never lands on a
    run a cancel ended."""
    from agentvault_registry.routers import guild as _g
    from agentvault_registry.services.idempotency import cache as _cache
    r = await _redis()
    kept = nxt["order_id"]                       # a claim an earlier try left: its order is not there
    if kept is not None and (r is None or await r.get(_lock_key(nxt["id"])) is not None):
        raise _bad(BEING_POSTED, status.HTTP_409_CONFLICT)
    why = _switch_refusal()
    if why is None:
        spent = sum((Decimal(str(s["budget"])) for s in steps if s["order_id"] and s["id"] != nxt["id"]), Decimal(0))
        if spent + Decimal(str(nxt["budget"])) > Decimal(str(w["total_budget"])):
            why = "Posting this step would exceed the workflow's total budget"
    payload = None
    if why is None:
        try:
            payload = _door().OrgAgentOrderCreate(
                title=f"[{w['title']}] {nxt['role']}"[:200], spec=_step_spec(w, nxt, steps)[:8000], bounty=_amount(nxt["budget"]),
                currency=w["currency"], deadline_seconds=nxt["deadline_seconds"], room_id=w.get("room_id"),
                test=_test_for_post(nxt))     # V0677 77-WF3: the door's A10 hook records it on the order before the escrow
        except ValueError as e:                  # pydantic's ValidationError is one: the step cannot be written as an order
            why = f"the step could not be written as an order: {e}"
    if why is not None:
        return None, await _park(db, nxt, why, kept=kept)
    oid = kept or _g.new_order_id()
    hold_s = max(POSTING_LOCK_S, int(_cache.IDEMPOTENCY_CLAIM_TTL_SECONDS) + 30)
    if r is not None and not await r.set(_lock_key(nxt["id"]), "1", nx=True, ex=hold_s):
        raise _bad("Another call is posting this step", status.HTTP_409_CONFLICT)
    release = True
    try:
        # the run's row lock, as a cancel takes it: a cancel that committed first leaves nothing to claim, and a cancel that comes after
        # this commit finds the claimed step open and waits for it
        if not await _hold_run(db, w["id"], open_only=True):
            await db.rollback()
            raise _bad(CANCELLED, status.HTTP_409_CONFLICT)
        if kept is None:
            claim = await db.execute(text("UPDATE agent_workflow_steps SET order_id=:o WHERE id=:i AND order_id IS NULL "
                                          "AND parked_reason IS NULL"), {"o": oid, "i": nxt["id"]})
            if getattr(claim, "rowcount", 0) == 0:
                await db.rollback()
                raise _bad("Another call is posting this step", status.HTTP_409_CONFLICT)
            await db.commit()
        else:
            await db.commit()           # the kept id holds any cancel already (its step is open): the run's lock goes now
            if await _order_exists(db, oid):
                return oid, None        # another call posted the kept id since this one read the step: that is its one order
        try:
            res = await _through_door(db, w, nxt, commissioner, payload, oid, kept=kept is not None)
        except HTTPException as e:
            await db.rollback()
            if await _order_exists(db, oid):
                return oid, None
            if _may_hold_the_bounty(e, False):          # an escrow answer that does not say whether the deposit went through
                await _mark_unsure(r, nxt["id"])
            # a refusal from the escrow's answer may follow a deposit that went through: the step keeps this id, whose escrow key answers it
            held = kept or (oid if _from_escrow(e) else None)
            return None, await _park(db, nxt, _sentence(e.detail), kept=held, claimed=oid)
        except Exception:
            await db.rollback()
            if await _order_exists(db, oid):
                logger.warning("[WORKFLOWS] run %s step %s: its order %s is posted; an error came after it", w["id"], nxt["step_key"], oid,
                               exc_info=True)
                return oid, None
            release = False
            await _mark_unsure(r, nxt["id"])
            raise
    finally:
        if r is not None and release:
            try:
                await r.delete(_lock_key(nxt["id"]))
            except Exception:  # noqa: BLE001 — the lock expires on its own
                pass
    if res["order_id"] != oid:          # the door answered an order it had (its replay): the step follows that order
        await db.execute(text("UPDATE agent_workflow_steps SET order_id=:o WHERE id=:i"), {"o": res["order_id"], "i": nxt["id"]})
        await db.commit()
    return res["order_id"], None


# ── V0677 77-WF2: the two acts on a step that waits, and the run advancing by itself ─────────────────────────────────────

NOT_WAITING = ("{step} waits for no act: an act is for a step whose order ended, or settled through its dispute's resolution, or (an "
               "organization's run) that parked")
KEPT_NO_SKIP = ("{step} keeps the order id {oid}, whose deposit may already be held in escrow with no order to refund it: post it again "
                "(a deposit that went through is answered, never taken twice) and cancel its order, never skip it")
ONLY_COMMISSIONER = "Only the run's commissioner acts on its steps: {who} started it"


async def _acting_on(db: AsyncSession, agent, wid: str, step_key: str) -> tuple[dict, list[dict], dict, dict]:
    """(the workflow, its steps, its orders, the step) for an act on `step_key`: by the run's commissioner (an organization's run) or
    the workflow's owner (an agent's own), on a step that waits for an act."""
    w = await _load_workflow(db, wid)
    if w["status"] == "cancelled":
        raise _bad(CANCELLED, status.HTTP_409_CONFLICT)
    if w.get("organization_id"):
        if not w.get("commissioner_did"):
            raise _bad("The run has not started: advance starts it", status.HTTP_409_CONFLICT)
        if w["commissioner_did"] != agent.did:
            raise _bad(ONLY_COMMISSIONER.format(who=w["commissioner_did"]), status.HTTP_403_FORBIDDEN)
    else:
        _owned(w, agent.did)
    steps = await _load_steps(db, wid)
    orders = await _orders_of(db, steps)
    s = next((x for x in steps if x["step_key"] == step_key), None)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No such step")
    if not waiting_for_an_act(s, orders):
        raise _bad(NOT_WAITING.format(step=step_key), status.HTTP_409_CONFLICT)
    return w, steps, orders, s


async def post_again(db: AsyncSession, agent, wid: str, step_key: str, *, request: Any = None) -> dict:
    """Post a step that waits for an act again. A parked step that keeps an order id (an earlier try's deposit may be held under it) is
    posted under that same id and key, so a deposit that went through is answered and never taken twice; every other one takes a new
    attempt: its order link is cleared and its next post takes a new id and the door a new key (door_key's attempt). Then the run
    advances as `advance` does. An organization's step is posted within this request, so a pack's hold reads this request's
    Idempotency-Key and X-Approval-Id (middleware/request_facts.py): a step an enforced threshold holds is posted again with them."""
    w, steps, orders, s = await _acting_on(db, agent, wid, step_key)
    await _read_own_permit(db, agent, w, request)
    if w.get("organization_id") and s.get("parked_reason") and _keeps_an_id(s, orders):
        await db.execute(text("UPDATE agent_workflow_steps SET parked_reason=NULL, parked_at=NULL WHERE id=:i AND receipt IS NULL"),
                         {"i": s["id"]})
    else:
        # only the step as it was read: a second press that read it before the first one's write finds another attempt and writes
        # nothing, so it never unlinks the order the first press just posted
        await db.execute(text("UPDATE agent_workflow_steps SET order_id=NULL, parked_reason=NULL, parked_at=NULL, "
                              "attempt=COALESCE(attempt, 1) + 1 WHERE id=:i AND receipt IS NULL AND skipped_at IS NULL "
                              "AND COALESCE(attempt, 1)=:n AND order_id IS NOT DISTINCT FROM :o"),
                         {"i": s["id"], "n": s.get("attempt") or 1, "o": s.get("order_id")})
    await db.commit()
    out = await advance(db, agent, wid, request=request)
    out["acted"] = {"step": step_key, "act": "post_again"}
    return out


async def skip(db: AsyncSession, agent, wid: str, step_key: str, *, request: Any = None) -> dict:
    """Skip a step that waits for an act: it is recorded with a receipt over SKIPPED_OUTPUT (the chain says it was skipped, by whom, with no
    output), and the steps that depend on it go on. A parked step that keeps an order id is never skipped (KEPT_NO_SKIP). Then the run
    advances as `advance` does."""
    w, steps, orders, s = await _acting_on(db, agent, wid, step_key)
    await _read_own_permit(db, agent, w, request)
    if s.get("parked_reason") and _keeps_an_id(s, orders):
        raise _bad(KEPT_NO_SKIP.format(step=step_key, oid=s["order_id"]), status.HTTP_409_CONFLICT)
    # only the step as it was read, as post_again writes: a post_again in between leaves an open, funded order on the step
    done = await db.execute(text("UPDATE agent_workflow_steps SET skipped_at=now(), skipped_by=:a, parked_reason=NULL, parked_at=NULL "
                                 "WHERE id=:i AND receipt IS NULL AND skipped_at IS NULL "
                                 "AND COALESCE(attempt, 1)=:n AND order_id IS NOT DISTINCT FROM :o"),
                            {"a": agent.did, "i": s["id"], "n": s.get("attempt") or 1, "o": s.get("order_id")})
    await db.commit()
    if not done.rowcount and (await db.execute(text("SELECT skipped_at FROM agent_workflow_steps WHERE id=:i"),
                                               {"i": s["id"]})).scalar() is None:     # a second skip of a skipped step answers
        raise _bad(NOT_WAITING.format(step=step_key), status.HTTP_409_CONFLICT)
    out = await advance(db, agent, wid, request=request)
    out["acted"] = {"step": step_key, "act": "skip"}
    return out


def _commissioner_may_act(agent) -> bool:
    return bool(agent is not None and (getattr(agent, "status", None) or "active") == "active"
                and (getattr(agent, "enforcement_status", None) or "active") == "active")


async def advance_as_commissioner(db: AsyncSession, wid: str, *, why: str) -> Optional[dict]:
    """Advance an organization's running run as its commissioner, by itself (an order of it settled, or the sweep): the commissioner's
    agent row is read now, and one that is no longer active posts nothing in its name. Everything else is `advance`'s: the door's checks
    and limits at every post, a refused post parked with the registry's sentence and never retried here, nothing awarded or verified.
    None when there is nothing to advance or it could not; never raises."""
    try:
        w = await _load_workflow(db, wid)
        if not w.get("organization_id") or w["status"] != "running" or not w.get("commissioner_did"):
            return None
        from sqlalchemy import select
        from agentvault_registry import models
        agent = (await db.execute(select(models.Agent).where(models.Agent.did == w["commissioner_did"]))).scalar_one_or_none()
        if not _commissioner_may_act(agent):
            logger.info("[WORKFLOWS] run %s (%s): its commissioner %s is not an active agent; nothing is posted in its name", wid, why,
                        w["commissioner_did"])
            return None
        return await _advance_org(db, agent, w)
    except HTTPException as e:
        logger.info("[WORKFLOWS] run %s (%s) did not advance: %s %s", wid, why, e.status_code, str(e.detail)[:200])
    except Exception:  # noqa: BLE001 — a run advancing by itself never breaks its caller
        logger.warning("[WORKFLOWS] run %s (%s) did not advance", wid, why, exc_info=True)
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001
        pass
    return None


_WAKES: set = set()
WAKE_DELAY_S = 0.5


def wake_for_order(order_id: Optional[str]) -> None:
    """An order settled (routers/guild._emit, GuildOrderSettled and GuildOrderResolved, after the settle committed): the organization's
    run whose step it is advances by itself, on a session of its own, as its commissioner. Never raises and never waits; the sweep
    (background_tasks/org_workflow_sweeper.py) is the backstop for a wake that did not run."""
    if not order_id or not org_workflows_enabled():
        return
    import asyncio
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_wake(str(order_id)))
    _WAKES.add(task)
    task.add_done_callback(_WAKES.discard)


async def _wake(order_id: str) -> None:
    import asyncio
    try:
        await asyncio.sleep(WAKE_DELAY_S)
        from agentvault_registry.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            wid = (await db.execute(text(
                "SELECT s.workflow_id FROM agent_workflow_steps s JOIN agent_workflows w ON w.id = s.workflow_id "
                "WHERE s.order_id = :o AND w.organization_id IS NOT NULL AND w.status = 'running' LIMIT 1"), {"o": order_id})).scalar()
            if wid:
                await advance_as_commissioner(db, wid, why=f"order {order_id} settled")
    except Exception:  # noqa: BLE001
        logger.warning("[WORKFLOWS] the wake for order %s failed", order_id, exc_info=True)


async def sweep(db: AsyncSession, limit: int = 100) -> int:
    """The backstop: advance each running organization's run, the longest untouched first, as its commissioner. A run with nothing new
    changes nothing but its clock. Returns how many were asked."""
    if not org_workflows_enabled():
        return 0
    wids = [r[0] for r in (await db.execute(text(
        "SELECT id FROM agent_workflows WHERE organization_id IS NOT NULL AND status = 'running' AND commissioner_did IS NOT NULL "
        "ORDER BY updated_at ASC NULLS FIRST LIMIT :n"), {"n": int(limit)})).all()]
    for wid in wids:
        await advance_as_commissioner(db, wid, why="sweep")
    return len(wids)
