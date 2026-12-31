"""V0677 77-A1 (order gwo_4896314c8c1859832137d95b; DESIGN_2026-11-25_AGREED_TESTS.md, part A1): agreed tests, the core.

Any Guild work order or contract milestone can carry a machine test agreed before the work is bid on or accepted. A checker with no stake
in the answer signs a verdict on the delivery, and the step that pays (the order's verify, the milestone's release) asks for it. A dispute
stays a person's ruling: this is a gate before the payout, never arbitration.

THE AGREEMENT, `theprotocol.acceptance/1`, named by the poster (or a contract's client) before the first bid (before the accept), never
changed after; the first one recorded counts:
  {type, kind, params, checker, on_pass, verdict_within_hours, binding}
  - kind: schema | hash_match (the registry recomputes them, part A2) | ci (the host checker signs, part A3) | attested (an attestor agent
    signs, part A4) | tolerance (the registry checks it with the opening the poster shows after the delivery,
    services/acceptance_tolerance.py). Each kind has ONE kind of checker (CHECKER_OF_KIND): a poster never names a key of its own.
  - checker: {kind: registry} | {kind: host_checker} | {kind: agent, did}. An attestor holds the attestor role an admin of this registry
    granted it, when it is agreed and again when it signs (part A4, attestor_problem), and is UNRELATED (services/related_party.py) to the
    poster and outside the poster's organizations when it is agreed, and to every party of the work and outside every organization of the
    work when it signs (independent_of_work).
  - on_pass: gate (the poster still verifies). `pay` is part A8, its own decision: refused here.
  - binding: {rail, ref, seq, spec_digest}, written by the registry: a verdict made for other work settles nothing here.
THE VERDICT, `theprotocol.acceptance-verdict/1`, one per delivery:
  {type, agreement_digest, delivery_digest, outcome: passed | failed | could_not_check, evidence_digest, reason?, checker, signed_at,
   signature: {algorithm: Ed25519, public_key, value}}  signed over VERDICT_PREFIX + the canonical JSON of the verdict without the value.
STORED as the rails already store quantum's: the events `test_agreed` and `test_verdict` (`test_not_measured` when the gate falls back)
on the order's or the contract's own log. `guild_work_orders.acceptance_kind` and `acceptance_state` are only a copy for lists (0263).
THE GATE, one function at the three steps that pay (routers/guild.py `_verify`, contracts_v2 and contracts release), with quantum's and
governed code's own checks behind it exactly as before. For an agreement: a `passed` verdict for this delivery settles; `failed` is refused
(the reject step opens a dispute, as always, with the verdict named in it); `could_not_check`, or no verdict once its time is up, falls back
to the poster's own check and the record says not measured; no verdict yet inside its time is refused.
THE SWITCH, GUILD_ACCEPTANCE_MODE: off (unless set; nothing is read, nothing changes, the routes answer 403), shadow (agreements and
verdicts recorded and shown, the gate only logs what it would refuse) or on.

WHAT IT MUST NEVER DO (the design's list): rule on a dispute or refund on a failed verdict; move a unit by a path that does not exist today
(nothing here moves one); let a party, or anyone related to one, be the checker; take a verdict made for another delivery or another order;
let a test be named or changed after the first bid; change anything while the switch is off.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import text

from . import hand_again
from . import quantum_receipts as qr

logger = logging.getLogger(__name__)

AGREEMENT_TYPE = "theprotocol.acceptance/1"
VERDICT_TYPE = "theprotocol.acceptance-verdict/1"
VERDICT_PREFIX = b"theprotocol.acceptance-verdict/1\n"
RAILS = ("guild_work_order", "contract_milestone")
KINDS = ("schema", "hash_match", "ci", "attested", "tolerance", "witnessed")
# the kinds an agreement may name today: a kind opens when its checker ships (schema and hash_match with A2's recompute, ci with A3's host
# record); until then naming one would wait for a verdict nothing can give (session-lead's ruling on the review, work room seq 2008)
# schema and hash_match opened with 77-A2 (the registry recomputes them, services/acceptance_recompute.py); ci with 77-A3
# (the host checker signs its verdict on the delivered commit, services/acceptance_ci.py)
KINDS_OPEN = ("schema", "hash_match", "attested", "ci")
# V0683 83-PH: tolerance (services/acceptance_tolerance.py: the registry checks it with the poster's opening) opens only where the
# registry serves compute workloads (COMPUTE_WORKLOADS_MODE shadow or on; off unless set): kinds_open() is what a poster may name now
# V0683 83-PB: witnessed (services/acceptance_witness.py: k of n bonded witnesses sign verdicts) opens only where the registry serves
# physical profiles (PHYSICAL_PROFILES_MODE shadow or on; off unless set)
SWITCHED_KINDS = ("tolerance", "witnessed")
SWITCH_OF_KIND = {"tolerance": "COMPUTE_WORKLOADS_MODE", "witnessed": "PHYSICAL_PROFILES_MODE"}
CHECKER_OF_KIND = {"schema": "registry", "hash_match": "registry", "ci": "host_checker", "attested": "agent",
                   "tolerance": "registry", "witnessed": "witnesses"}
OUTCOMES = ("passed", "failed", "could_not_check")
# V0677 77-A3b: a ci verdict may also read no_control (its tests pass under the control too), never a pass; no other kind files it
CI_OUTCOMES = OUTCOMES + ("no_control",)
AGREED_EVENT, VERDICT_EVENT, NOT_MEASURED_EVENT = "test_agreed", "test_verdict", "test_not_measured"


def switch_of(kind: str) -> str:
    """The frame mode a switched kind follows (off, shadow or on)."""
    if kind == "witnessed":
        from ..core.physical_mode import physical_profiles_mode
        return physical_profiles_mode()
    from ..core.compute_mode import compute_workloads_mode
    return compute_workloads_mode()


def kinds_open() -> Tuple[str, ...]:
    """The kinds a poster may name here now: KINDS_OPEN, tolerance where the registry serves compute workloads, and witnessed
    where it serves physical profiles."""
    return tuple(dict.fromkeys(KINDS_OPEN + tuple(k for k in SWITCHED_KINDS if switch_of(k) != "off")))
MODES = ("off", "shadow", "on")
DEFAULT_VERDICT_HOURS, MAX_VERDICT_HOURS = 72, 720
MAX_AGREEMENT_BYTES, MAX_VERDICT_BYTES = 32_000, 16_000

try:  # metrics are best-effort; observability never breaks a settlement
    from prometheus_client import Counter as _Counter
    _GATE = _Counter("guild_acceptance_gate_decisions_total", "V0677 77-A1: agreed-test decisions at the steps that pay",
                     ["rail", "mode", "decision"])
except Exception:  # pragma: no cover
    _GATE = None


class AcceptanceRefusal(Exception):
    def __init__(self, status_code: int, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.status_code, self.code, self.sentence = status_code, code, sentence


def mode() -> str:
    """GUILD_ACCEPTANCE_MODE; off unless set, and off for any word this module does not know."""
    word = str(os.getenv("GUILD_ACCEPTANCE_MODE", "off")).strip().lower()
    return word if word in MODES else "off"


def _count(rail: str, m: str, decision: str) -> None:
    if _GATE is not None:
        try:
            _GATE.labels(rail=rail, mode=m, decision=decision).inc()
        except Exception:  # noqa: BLE001
            pass


def _payload(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _utc(v: Any) -> Optional[dt.datetime]:
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    return None


# ── the work, its spec and its delivery ─────────────────────────────────────────────────────────────────────────────────────

async def work_row(db, rail: str, ref: str, seq: Optional[int], *, lock: bool = False) -> Dict[str, Any]:
    """The order, or the contract with its milestone under `_milestone` (row-locked when asked)."""
    if rail not in RAILS:
        raise AcceptanceRefusal(422, "rail", "rail: guild_work_order or contract_milestone")
    if rail == "guild_work_order":
        if seq is not None:
            raise AcceptanceRefusal(422, "seq", "seq: a work order has no milestones")
        row = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id = :r" + (" FOR UPDATE" if lock else "")),
                                {"r": ref})).mappings().first()
        if not row:
            raise AcceptanceRefusal(404, "not_found", "Order not found")
        return dict(row)
    if seq is None:
        raise AcceptanceRefusal(422, "seq", "seq: a contract milestone is named by its number")
    c = (await db.execute(text("SELECT * FROM contracts WHERE id = :r"), {"r": ref})).mappings().first()
    if not c:
        raise AcceptanceRefusal(404, "not_found", "Contract not found on this registry (a contract's test lives on its home registry)")
    m = (await db.execute(text("SELECT * FROM contract_milestones WHERE contract_id = :r AND seq = :s" + (" FOR UPDATE" if lock else "")),
                          {"r": ref, "s": seq})).mappings().first()
    if not m:
        raise AcceptanceRefusal(404, "not_found", "Milestone not found")
    out = dict(c)
    out["_milestone"] = dict(m)
    return out


def spec_digest(rail: str, row: Mapping[str, Any]) -> str:
    """What the work is: the order's title and spec, or the milestone's title and terms."""
    if rail == "guild_work_order":
        return qr.digest_of({"title": row.get("title") or "", "spec": row.get("spec") or ""})
    m = row.get("_milestone") or {}
    return qr.digest_of({"title": m.get("title") or "", "terms": _payload(m.get("terms"))})


def delivery_digest(rail: str, row: Mapping[str, Any]) -> Optional[str]:
    """What was delivered, as it stands now (None before a delivery): a new delivery has a new digest and needs its own verdict."""
    d = row.get("deliverable") if rail == "guild_work_order" else (row.get("_milestone") or {}).get("deliverable")
    d = _payload(d) if d is not None else None
    return qr.digest_of(d) if d else None


def submitted_at(rail: str, row: Mapping[str, Any]) -> Optional[dt.datetime]:
    return _utc(row.get("submitted_at") if rail == "guild_work_order" else (row.get("_milestone") or {}).get("submitted_at"))


def parties(rail: str, row: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(the side that pays, the side that works)."""
    if rail == "guild_work_order":
        return row.get("poster_did"), row.get("worker_did")
    return row.get("client_did"), row.get("provider_did")


# ── what the rails' event logs hold ─────────────────────────────────────────────────────────────────────────────────────────

async def _events(db, rail: str, ref: str, seq: Optional[int]) -> List[Tuple[str, Dict[str, Any]]]:
    types = {"a": AGREED_EVENT, "v": VERDICT_EVENT, "n": NOT_MEASURED_EVENT}
    if rail == "guild_work_order":
        rows = (await db.execute(text("SELECT event_type, payload FROM guild_order_events WHERE order_id = :r "
                                      "AND event_type IN (:a, :v, :n) ORDER BY seq ASC"), {"r": ref, **types})).all()
    else:
        rows = (await db.execute(text("SELECT event_type, payload FROM contract_events WHERE contract_id = :r "
                                      "AND event_type IN (:a, :v, :n) AND payload->>'milestone' = :s ORDER BY seq ASC"),
                                 {"r": ref, "s": str(seq), **types})).all()
    return [(e, _payload(p)) for e, p in rows]


async def recorded(db, rail: str, ref: str, seq: Optional[int] = None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """(the agreement event's payload, every verdict event's payload under its digest). The first agreement counts."""
    agreement: Optional[Dict[str, Any]] = None
    verdicts: List[Dict[str, Any]] = []
    for etype, p in await _events(db, rail, ref, seq):
        if etype == AGREED_EVENT and agreement is None:
            agreement = p
        elif etype == VERDICT_EVENT and agreement is not None and (p.get("verdict") or {}).get("agreement_digest") == agreement.get("agreement_digest"):
            verdicts.append(p)
    return agreement, verdicts


def verdict_for(verdicts: List[Dict[str, Any]], delivery: Optional[str]) -> Optional[Dict[str, Any]]:
    """The first verdict recorded for this delivery (one per delivery: a second cannot be shopped for)."""
    for p in verdicts:
        if delivery and (p.get("verdict") or {}).get("delivery_digest") == delivery:
            return p.get("verdict")
    return None


async def _record(db, rail: str, ref: str, seq: Optional[int], etype: str, actor: Optional[str], payload: Dict[str, Any]) -> None:
    if rail == "guild_work_order":
        from agentvault_registry.routers.guild import _audit, _next_seq
        await _audit(db, ref, await _next_seq(db, ref), etype, actor, payload)
    else:
        from agentvault_registry.services import contract_settlement as cs
        await cs.audit(db, ref, await cs.next_seq(db, ref), etype, actor, {**payload, "milestone": seq})


def copied_state(outcome: str) -> str:
    """The order's copy of a verdict for lists and filters: passed, failed, no_control (77-A3b: a ci verdict whose tests pass under their
    control too, no pass) or not_measured (could_not_check)."""
    return outcome if outcome in ("passed", "failed", "no_control") else "not_measured"


async def _copy_state(db, rail: str, ref: str, *, kind: Optional[str] = None, state: str) -> None:
    """The order's copy for lists and filters (rebuildable from the events); a contract keeps its events only."""
    if rail != "guild_work_order":
        return
    if kind is not None:
        await db.execute(text("UPDATE guild_work_orders SET acceptance_kind = :k, acceptance_state = :s WHERE id = :o"),
                         {"k": kind, "s": state, "o": ref})
    else:
        await db.execute(text("UPDATE guild_work_orders SET acceptance_state = :s WHERE id = :o"), {"s": state, "o": ref})


# ── the agreement ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def check_agreement(doc: Any) -> List[str]:
    """What is wrong with an agreement as the poster names it (the registry writes the binding itself), else []."""
    if not isinstance(doc, dict):
        return ["the agreement is an object"]
    out = []
    allowed = {"type", "kind", "params", "checker", "on_pass", "verdict_within_hours"}
    extra = sorted(set(doc) - allowed - {"binding"})
    if extra:
        out.append(f"unknown members: {', '.join(extra)}")
    if doc.get("type", AGREEMENT_TYPE) != AGREEMENT_TYPE:
        out.append(f"type: {AGREEMENT_TYPE}")
    kind = doc.get("kind")
    if not isinstance(kind, str):   # V0677 77-A7 review: a list or an object here was `kind in CHECKER_OF_KIND`'s TypeError (a 500)
        kind = None
    if kind not in KINDS:
        out.append(f"kind: one of {', '.join(KINDS)}")
    elif kind not in kinds_open():
        if kind in SWITCHED_KINDS:
            what = "physical profiles" if kind == "witnessed" else "compute workloads"
            out.append(f"kind: {kind} is not open on this registry (it opens where the registry serves {what}, "
                       f"{SWITCH_OF_KIND[kind]} shadow or on); open here: {', '.join(kinds_open())}")
        else:
            out.append(f"kind: {kind} is not open yet (its checker ships with {'A2' if kind in ('schema', 'hash_match') else 'A3'}); "
                       f"open today: {', '.join(kinds_open())}")
    if not isinstance(doc.get("params", {}), dict):
        out.append("params: an object")
    elif isinstance(kind, str) and CHECKER_OF_KIND.get(kind) == "registry":   # V0677 77-A2: the params of the kinds the registry checks
        from . import acceptance_recompute as rc
        out.extend(rc.params_problems(kind, doc.get("params", {})))
    if kind == "ci" and kind in KINDS_OPEN:   # 77-A3: its repository, base, named checks and declared paths
        from . import acceptance_ci
        out.extend(acceptance_ci.params_problems(doc.get("params")))
    if kind == "witnessed":   # V0683 83-PB: k and the n witnesses
        from . import acceptance_witness as aw
        out.extend(aw.params_problems(doc.get("params")))
    checker = doc.get("checker") or ({"kind": CHECKER_OF_KIND[kind]} if kind in CHECKER_OF_KIND and kind != "attested" else None)
    if kind in CHECKER_OF_KIND:
        want = CHECKER_OF_KIND[kind]
        if not isinstance(checker, dict) or checker.get("kind") != want:
            out.append(f"checker: a {kind} test is checked by {want}" + (" (an attestor agent: {kind: agent, did})" if want == "agent" else ""))
        elif want == "agent" and not (isinstance(checker.get("did"), str) and checker["did"].startswith("did:")):
            out.append("checker: the attestor agent's did")
        elif set(checker) - ({"kind", "did"} if want == "agent" else {"kind"}):
            out.append("checker: names its kind (and an attestor's did) only; never a key of its own")
    if doc.get("on_pass", "gate") != "gate":
        out.append("on_pass: gate (paying on a pass is part A8, its own decision: not yet)")
    h = doc.get("verdict_within_hours", DEFAULT_VERDICT_HOURS)
    if not isinstance(h, int) or isinstance(h, bool) or not 1 <= h <= MAX_VERDICT_HOURS:
        out.append(f"verdict_within_hours: a whole number from 1 to {MAX_VERDICT_HOURS}")
    if not out:   # V0677 77-A7 review: a value canonical JSON does not carry was agree's ReceiptError (a 500), after the order's checks
        try:
            qr.canonical(doc)
        except (qr.ReceiptError, RecursionError) as e:
            why = e if isinstance(e, qr.ReceiptError) else "$: nested too deeply"
            out.append(f"the agreement has no canonical JSON form ({why}), and the registry records and digests it in that form")
    return out


def normalized(doc: Dict[str, Any], binding: Dict[str, Any]) -> Dict[str, Any]:
    kind = doc["kind"]
    checker = doc.get("checker") or {"kind": CHECKER_OF_KIND[kind]}
    return {"type": AGREEMENT_TYPE, "kind": kind, "params": dict(doc.get("params") or {}), "checker": dict(checker),
            "on_pass": "gate", "verdict_within_hours": int(doc.get("verdict_within_hours", DEFAULT_VERDICT_HOURS)), "binding": binding}


async def _unrelated(db, a: Optional[str], b: Optional[str]) -> bool:
    """The related-party rule (services/related_party.py) between an attestor and a party: only `unrelated` counts as independent."""
    from . import related_party as rp
    if not a or not b:
        return False
    sa, sb = await rp.side(db, a, use_current_org=True), await rp.side(db, b, use_current_org=True)
    # both ways: the treasury rules read the paying side's role, and either of the two may be an organization's treasury
    return rp.relate(sb, sa).answer == "unrelated" and rp.relate(sa, sb).answer == "unrelated"


# ── who may be an attestor, and independent of the work (part A4) ────────────────────────────────────────────────────────────

ATTESTOR_ROLE = "attestor"   # the IRONKEY role (agent_authz.ROLE_PERMISSIONS, V0659): reputation.signal and nothing else

# The attestor's row here, its live grant of the role (one per agent and role: uq_agent_role_grant) and whether the developer who wrote that
# grant is an admin of this registry.
ATTESTOR_SQL = (
    "SELECT a.status, a.creator_developer_id, g.id AS grant_id, g.granted_by_dev_id, COALESCE(d.is_admin, false) AS granter_is_admin "
    "FROM agents a LEFT JOIN agent_role_grants g ON g.agent_did = a.did AND g.grant_type = 'role' AND g.value = :r "
    "AND (g.expires_at IS NULL OR g.expires_at > now()) LEFT JOIN developers d ON d.id = g.granted_by_dev_id WHERE a.did = :d")


async def attestor_problem(db, did: str, *, naming: bool = True) -> Optional[str]:
    """None when `did` may be the checker of an attested test, else why not (part A4: who may be one). `naming` words the sentence only:
    the rule that names an attestor in an agreement is the rule that lets it sign a verdict.

    An attestor is an agent of this registry, neither suspended nor revoked, that holds the IRONKEY `attestor` role as an admin of this
    registry granted it to an agent that admin did not create, the admin still one and neither suspended nor deleted. The design leaves the
    grant open; this is the narrowest of the existing rails that write a role: the access API's one-role grant (POST
    /api/v1/agents/{did}/authz/roles) made with an admin's credential, the only grant a developer can make for an agent that is not its own
    (agent_authz_api._load_owned_agent). An owner's own grant of the role (V0659's proxy holds it for reputation.signal) keeps that meaning
    and makes no checker, so a party cannot make an agent of its second account the checker of its own work. Asked again when it signs (the
    review of A4): an admin who takes the role away, or whose time-boxed grant lapses, stops the attestor's verdicts on the work it was
    already named on, and its own developer granting the role back restores nothing. The cost: the access panel's save re-writes every role
    it keeps as the saver's (agent_authz_api._apply_roles), so an owner's save stops its attestor's verdicts until an admin grants the role
    again. Read as IRONKEY reads a grant: live, each time it is asked."""
    row = (await db.execute(text(ATTESTOR_SQL), {"d": did, "r": ATTESTOR_ROLE})).mappings().first()
    if row is None:
        return "the attestor must be an agent of this registry"
    if str(row["status"] or "").lower() in ("suspended", "revoked"):
        return f"the attestor is {row['status']}: a suspended or revoked agent checks nothing"
    again = "" if naming else " again; until then it signs no verdict"
    if row["grant_id"] is None:
        return ("the attestor does not hold the attestor role on this registry; an admin of this registry grants it" + again +
                " (POST /api/v1/agents/{did}/authz/roles, role attestor)")
    granter = row["granted_by_dev_id"]
    if granter is None or granter == row["creator_developer_id"]:
        return ("the attestor's role was not granted by an admin of this registry: its own developer's grant (the access panel's save "
                "re-writes every role it keeps as its own) makes no checker; an admin of this registry grants it" + again)
    from agentvault_registry.agent_authz import _dev_principal_live   # the one rule for a developer who still counts
    if not row["granter_is_admin"] or not await _dev_principal_live(db, f"dev:{granter}"):
        return "the attestor's role was granted by a developer who is no longer an admin of this registry; an admin grants it" + again
    return None


async def independent_of_work(db, attestor: str, rail: str, row: Mapping[str, Any], *, signing: bool) -> bool:
    """The attestor and the work, under the related-party rule (services/related_party.py): unrelated, both ways, to each party it is read
    against (the payer when it is named; when it signs, also the worker and the agent paid, a firm's treasury), and outside each
    organization of the work: each of those parties' own organization and the one whose treasury it is, as the books hold them now; and when
    it signs also the parties' organizations as the order recorded them at its award (poster_org_at_award, worker_org_at_award, as R1's
    of_order reads them) and the organization paid. Outside an organization means that none of the rule's reasons for an organization paid
    holds with the attestor in the paying seat: it is not the organization's treasury, not one of its agents and not its owner's.
    Session-lead's ruling at A1 (work room seq 1920): an attested check takes an attestor from outside the organization, so a treasury
    cannot name its own member, a member cannot name its organization's treasury, and the organization's owner's own agent is no checker of
    it. The review of A4 widened the organizations to a party's own and to those recorded at the award."""
    from . import related_party as rp
    payer, worker = parties(rail, row)
    people: List[Optional[str]] = [payer]
    if signing:
        people.append(worker)
        if row.get("payee_did") and row.get("payee_did") != worker:
            people.append(row.get("payee_did"))
    for party in people:
        if not await _unrelated(db, attestor, party):
            return False
    orgs: List[Optional[str]] = []
    for party in people:
        ps = await rp.side(db, party, use_current_org=True)
        orgs += [ps.org_id, ps.treasury_of]
    if signing:
        orgs += [row.get("poster_org_at_award"), row.get("worker_org_at_award"), row.get("payee_org_id")]
    sa = await rp.side(db, attestor, use_current_org=True)
    for org in dict.fromkeys(o for o in orgs if o):
        if rp.relate(sa, rp.Side(), payee_org_id=org, payee_org_owner=await rp.org_owner(db, org)).related:
            return False
    return True


async def check_for(db, rail: str, row: Mapping[str, Any], doc: Dict[str, Any], *, ref: str = "", seq: Optional[int] = None
                    ) -> Dict[str, Any]:
    """The agreement as it would be recorded for the work `row`, or AcceptanceRefusal. Writes nothing."""
    problems = check_agreement(doc)
    if problems:
        raise AcceptanceRefusal(422, "invalid", "; ".join(problems))
    binding = {"rail": rail, "ref": ref, "seq": seq, "spec_digest": spec_digest(rail, row)}
    if "binding" in doc and doc["binding"] != binding:
        raise AcceptanceRefusal(422, "invalid", "binding: the registry writes the binding; the one named is for other work")
    rec = normalized(doc, binding)
    if len(qr.canonical(rec)) > MAX_AGREEMENT_BYTES:
        raise AcceptanceRefusal(422, "invalid", f"the agreement is larger than {MAX_AGREEMENT_BYTES} bytes")
    if rec["checker"]["kind"] == "agent":
        did = rec["checker"]["did"]
        if not (await qr_keys(db, did)):
            raise AcceptanceRefusal(422, "checker_unknown", "the attestor must be an agent of this registry with a signing key")
        why = await attestor_problem(db, did)
        if why:
            raise AcceptanceRefusal(409, "checker_not_attestor", why)
        if not await independent_of_work(db, did, rail, row, signing=False):
            raise AcceptanceRefusal(409, "checker_related", "the attestor is the poster's own, or related to it (one developer or one "
                                                            "organization: its treasury, its agents, its owner's): a checker has no stake "
                                                            "in the answer")
    if rec["checker"]["kind"] == "witnesses":   # V0683 83-PB: each witness may witness, and none two are related
        from . import acceptance_witness as aw
        await aw.check_named(db, rail, row, rec["params"])
    if rec["checker"]["kind"] == "host_checker":
        from . import code_change_checker as ccc
        if ccc.public_key() is None:
            raise AcceptanceRefusal(409, "no_host_checker", "no host checker key is configured on this registry "
                                                            "(CODE_CHANGES_CHECKER_PUBLIC_KEY)")
    return rec


async def agree(db, *, rail: str, ref: str, seq: Optional[int], actor_did: str, doc: Dict[str, Any], added: bool = False
                ) -> Dict[str, Any]:
    """Record the agreement. The poster of an open order with no bid yet, or the client of a contract not yet accepted with the milestone
    pending; once, never changed after. Raises AcceptanceRefusal. The caller commits.
    `added` (V0691 91-CH3): a part that a change both sides signed adds, so the contract is in work already."""
    if mode() == "off":
        raise AcceptanceRefusal(403, "switched_off", "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)")
    row = await work_row(db, rail, ref, seq, lock=True)
    payer, _worker = parties(rail, row)
    if actor_did != payer:
        raise AcceptanceRefusal(403, "not_the_payer", "only the poster of the order (the client of the contract) names its test")
    if rail == "guild_work_order":
        if row.get("status") != "open":
            raise AcceptanceRefusal(409, "too_late", f"the order is {row.get('status')}: a test is named while it is open, before the first bid")
        bids = (await db.execute(text("SELECT count(*) FROM guild_bids WHERE order_id = :o"), {"o": ref})).scalar() or 0
        if bids:
            raise AcceptanceRefusal(409, "too_late", "the order has a bid: its test was to be named before the first bid, and is not changed after")
    else:
        if (not added and row.get("status") not in ("draft", "offered")) or (row.get("_milestone") or {}).get("status") != "pending":
            raise AcceptanceRefusal(409, "too_late", "a milestone's test is named before the contract is accepted, while the milestone is pending")
    agreement, _v = await recorded(db, rail, ref, seq)
    if agreement is not None:
        raise AcceptanceRefusal(409, "already_agreed", "this work already has its agreed test; it is never changed after")
    rec = await check_for(db, rail, row, doc, ref=ref, seq=seq)
    digest = qr.digest_of(rec)
    await _record(db, rail, ref, seq, AGREED_EVENT, actor_did, {"agreement": rec, "agreement_digest": digest})
    await _copy_state(db, rail, ref, kind=rec["kind"], state="agreed")
    return {"agreement": rec, "agreement_digest": digest}


# ── the verdict ───────────────────────────────────────────────────────────────────────────────────────────────────────────

async def qr_keys(db, did: str) -> List[Any]:
    from . import quantum_acceptance as qa
    return (await qa.registered_keys(db, [did])).get(did) or []


def signed_bytes(verdict: Mapping[str, Any]) -> bytes:
    sig = dict(verdict.get("signature") or {})
    sig.pop("value", None)
    unsigned = dict(verdict)
    unsigned["signature"] = sig
    return VERDICT_PREFIX + qr.canonical(unsigned)


def sign_verdict(verdict: Mapping[str, Any], private_key) -> Dict[str, Any]:
    """The verdict with its Ed25519 signature (a checker's own tooling; the tests sign with it)."""
    out = {k: v for k, v in verdict.items() if k != "signature"}
    out["signature"] = {"algorithm": "Ed25519", "public_key": qr.public_jwk(private_key)}
    out["signature"]["value"] = qr._b64url(private_key.sign(signed_bytes(out)))
    return out


def signature_problem(verdict: Mapping[str, Any], keys: List[Any]) -> Optional[str]:
    """None when the verdict is signed by one of `keys` (Ed25519 JWKs), else what is wrong."""
    sig = verdict.get("signature")
    if not isinstance(sig, Mapping) or set(sig) != {"algorithm", "public_key", "value"} or sig.get("algorithm") != "Ed25519":
        return "the signature is {algorithm: Ed25519, public_key, value}"
    if not any(qr.same_key(sig.get("public_key"), k) for k in keys):
        return "the verdict is not signed with a key of the agreed checker"
    raw = qr._jwk_bytes(sig.get("public_key"))
    value = qr._unb64url(sig.get("value"))
    if raw is None or value is None or len(value) != 64:
        return "the signature is not an Ed25519 signature"
    ed25519, _s, invalid = qr._crypto()
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(raw).verify(value, signed_bytes(verdict))
    except invalid:
        return "the signature does not verify"
    return None


def _host_checker_jwk() -> Optional[Dict[str, str]]:
    from . import code_change_checker as ccc
    raw = ccc.public_key()
    return {"kty": "OKP", "crv": "Ed25519", "x": qr._b64url(raw)} if raw else None


async def file_verdict(db, *, rail: str, ref: str, seq: Optional[int], verdict: Dict[str, Any], actor_did: Optional[str],
                       evidence: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Record a checker's signed verdict on the current delivery (a ci verdict with the host checker's evidence beside it: checked, never
    recorded). Raises AcceptanceRefusal. The caller commits."""
    if mode() == "off":
        raise AcceptanceRefusal(403, "switched_off", "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)")
    row = await work_row(db, rail, ref, seq, lock=True)
    agreement, verdicts = await recorded(db, rail, ref, seq)
    if agreement is None:
        raise AcceptanceRefusal(404, "no_agreement", "this work has no agreed test")
    if evidence is not None and agreement["agreement"]["kind"] != "ci":   # 77-A3: only a ci verdict has evidence beside it
        raise AcceptanceRefusal(422, "invalid", "evidence: only a ci verdict is filed with its evidence beside it")
    if not isinstance(verdict, dict) or len(qr.canonical(verdict)) > MAX_VERDICT_BYTES:
        raise AcceptanceRefusal(422, "invalid", f"a verdict is an object of at most {MAX_VERDICT_BYTES} bytes")
    allowed = CI_OUTCOMES if agreement["agreement"]["kind"] == "ci" else OUTCOMES
    if verdict.get("type") != VERDICT_TYPE or verdict.get("outcome") not in allowed:
        raise AcceptanceRefusal(422, "invalid", f"type: {VERDICT_TYPE}; outcome: one of {', '.join(allowed)}")
    if verdict.get("agreement_digest") != agreement.get("agreement_digest"):
        raise AcceptanceRefusal(409, "other_agreement", "the verdict is for another agreement (another order or another test)")
    current = delivery_digest(rail, row)
    if current is None:
        raise AcceptanceRefusal(409, "no_delivery", "nothing is delivered yet: a verdict is made on a delivery")
    if verdict.get("delivery_digest") != current:
        raise AcceptanceRefusal(409, "other_delivery", "the verdict is for another delivery than the one standing; a new delivery needs its own verdict")
    if not isinstance(verdict.get("evidence_digest"), str) or not str(verdict.get("evidence_digest")).startswith("sha256:"):
        raise AcceptanceRefusal(422, "invalid", "evidence_digest: sha256:<hex> of what the checker examined")
    checker = agreement["agreement"]["checker"]
    if checker["kind"] == "witnesses":   # V0683 83-PB: one verdict per witness and delivery, each signed by its witness
        from . import acceptance_witness as aw
        why = aw.verdict_checker_problem(agreement["agreement"], verdict.get("checker"))
        if why:
            raise AcceptanceRefusal(409, "not_the_checker", why)
        wdid = verdict["checker"]["did"]
        if wdid in aw.verdicts_on(verdicts, current):
            raise AcceptanceRefusal(409, "already_decided", "this witness already signed its verdict on this delivery (one per "
                                                            "witness and delivery)")
        wwhy = await aw.witness_problem(db, wdid, rail, row, signing=True)
        if wwhy:
            raise AcceptanceRefusal(409, wwhy[0], wwhy[1])
        keys = await qr_keys(db, wdid)
    elif verdict_for(verdicts, current) is not None:
        raise AcceptanceRefusal(409, "already_decided", "this delivery already has its verdict (one per delivery)")
    elif verdict.get("checker") != checker:
        raise AcceptanceRefusal(409, "not_the_checker", "the verdict names another checker than the agreed one")
    elif checker["kind"] == "agent":
        keys = await qr_keys(db, checker["did"])
        why = await attestor_problem(db, checker["did"], naming=False)
        if why:
            raise AcceptanceRefusal(409, "checker_not_attestor", why)
        if not await independent_of_work(db, checker["did"], rail, row, signing=True):
            raise AcceptanceRefusal(409, "checker_related", "the attestor is related to a party of this work, or inside an organization that "
                                                            "pays for it or is paid for it (one developer or one organization)")
    elif checker["kind"] == "host_checker":
        jwk = _host_checker_jwk()
        keys = [jwk] if jwk else []
    else:
        raise AcceptanceRefusal(409, "registry_checks", "the registry recomputes this test itself; no verdict is handed in for it")
    why = signature_problem(verdict, keys)
    if why:
        raise AcceptanceRefusal(409, "bad_signature", why)
    if agreement["agreement"]["kind"] == "ci":   # 77-A3: the host checker's evidence, filed beside the verdict and never recorded, is
        from . import acceptance_ci              # for the delivered commit and gives the outcome and the reason's words
        why = acceptance_ci.verdict_problem(agreement["agreement"], verdict, evidence, rail, row)
        if why:
            raise AcceptanceRefusal(409, "ci_evidence", why)
    vd = qr.digest_of(verdict)
    if checker["kind"] == "witnesses":   # V0683 83-PB: the copy follows the tally, once k passes stand or can no longer stand
        # 90-HA: one witness's word alone tells nobody, so the event carries what this verdict decided (services/step_notices)
        was = (await aw.tally(db, rail, row, agreement["agreement"], verdicts, current, reread=False))["outcome"]
        t = await aw.tally(db, rail, row, agreement["agreement"], verdicts + [{"verdict": verdict}], current, reread=False)
        decided = None if was else t["outcome"]
        await _record(db, rail, ref, seq, VERDICT_EVENT, actor_did, {"verdict": verdict, "verdict_digest": vd, "decided": decided})
        if t["outcome"]:
            await _copy_state(db, rail, ref, state=t["outcome"])
        if decided == "failed":   # 90-HA: the worker may hand in again (services/hand_again)
            await hand_again.open_after_failed_test(db, rail, ref, seq, row, agreement["agreement"]["kind"])
        return {"verdict_digest": vd, "outcome": verdict["outcome"], "witnesses": {k: t[k] for k in
                ("k", "n", "passed", "not_passed", "waiting", "outcome")}}
    await _record(db, rail, ref, seq, VERDICT_EVENT, actor_did, {"verdict": verdict, "verdict_digest": vd})
    await _copy_state(db, rail, ref, state=copied_state(verdict["outcome"]))
    if verdict["outcome"] == "failed":   # 90-HA
        await hand_again.open_after_failed_test(db, rail, ref, seq, row, agreement["agreement"]["kind"])
    return {"verdict_digest": vd, "outcome": verdict["outcome"]}


async def record_registry_verdict(db, *, rail: str, ref: str, seq: Optional[int], outcome: str, evidence_digest: str,
                                  reason: Optional[str] = None) -> Dict[str, Any]:
    """The registry's own verdict, for a test it recomputes itself (schema, hash_match: part A2). Not signed: the registry is the checker
    and records it in its own log. Raises AcceptanceRefusal."""
    row = await work_row(db, rail, ref, seq, lock=True)
    agreement, verdicts = await recorded(db, rail, ref, seq)
    if agreement is None or agreement["agreement"]["checker"]["kind"] != "registry":
        raise AcceptanceRefusal(409, "not_registry_checked", "this work's test is not one the registry recomputes")
    current = delivery_digest(rail, row)
    if current is None or verdict_for(verdicts, current) is not None or outcome not in OUTCOMES:
        raise AcceptanceRefusal(409, "not_recordable", "no delivery, a verdict already, or an unknown outcome")
    verdict = {"type": VERDICT_TYPE, "agreement_digest": agreement["agreement_digest"], "delivery_digest": current, "outcome": outcome,
               "evidence_digest": evidence_digest, "checker": {"kind": "registry"},
               "signed_at": dt.datetime.now(dt.timezone.utc).isoformat(), **({"reason": reason[:300]} if reason else {})}
    vd = qr.digest_of(verdict)
    await _record(db, rail, ref, seq, VERDICT_EVENT, None, {"verdict": verdict, "verdict_digest": vd})
    await _copy_state(db, rail, ref, state=copied_state(outcome))
    if outcome == "failed":   # 90-HA
        await hand_again.open_after_failed_test(db, rail, ref, seq, row, agreement["agreement"]["kind"])
    return {"verdict_digest": vd, "outcome": outcome}


async def state_of(db, rail: str, ref: str, seq: Optional[int] = None) -> Dict[str, Any]:
    """The agreement and the verdicts as recorded, for a read. An order's is public; who reads a contract's: services/contract_test_read."""
    agreement, verdicts = await recorded(db, rail, ref, seq)
    out = {"mode": mode(), "agreement": agreement, "verdicts": verdicts}
    if agreement is not None:   # 77-A3: the delivery standing by its digest (a ci test: its commit's digest), so a checker finds what it judges
        from . import acceptance_ci
        out["delivery"] = acceptance_ci.delivery_view(rail, await work_row(db, rail, ref, seq), agreement)
    return out


# ── the gate at the steps that pay ────────────────────────────────────────────────────────────────────────────────────────

def _gate_mode(kind: str) -> str:
    """The mode the gate holds a kind to. V0683 83-PH: a tolerance test gates a payout only where the registry serves compute
    workloads in earnest (COMPUTE_WORKLOADS_MODE on), and (83-PB) a witnessed test only where it serves physical profiles in
    earnest (PHYSICAL_PROFILES_MODE on): under shadow, off or any other value, the gate logs what on would refuse."""
    m = mode()
    return "shadow" if m == "on" and kind in SWITCHED_KINDS and switch_of(kind) != "on" else m


async def _verdict_on(db, rail: str, row: Mapping[str, Any], agreement: Mapping[str, Any], verdicts: List[Dict[str, Any]],
                      current: Optional[str]) -> Optional[Dict[str, Any]]:
    """The verdict that stands on this delivery, or None."""
    if agreement["agreement"]["kind"] == "witnessed":   # V0683 83-PB: k of n witnesses, each counted only while it may still witness
        from . import acceptance_witness as aw
        return aw.as_verdict(await aw.tally(db, rail, row, agreement["agreement"], verdicts, current))
    return verdict_for(verdicts, current)


def _says_failed(v: Optional[Mapping[str, Any]]) -> bool:
    """A verdict that is neither a pass nor "could not be checked": the gate refuses the payment on it."""
    return v is not None and v.get("outcome") not in ("passed", "could_not_check")


async def pay_refused(db, rail: str, ref: str, seq: Optional[int] = None) -> Optional[Dict[str, str]]:
    """V0691 91-CH: {"code": "test_failed"} where an accept or release of the delivery that stands would be refused because a
    test failed, else None, so that no page offers a payment the registry refuses. It judges as the gate does and writes
    nothing; a test that cannot be read says nothing here (the act itself answers then)."""
    from . import quantum_acceptance as qa
    try:
        if qa.quantum_workloads_mode() == "on":
            agreed, verdict = await qa.recorded(db, rail, ref, seq)
            if agreed is not None and verdict is not None and verdict.get("passed") is not True:
                return {"code": "test_failed"}
        if mode() != "on":
            return None
        agreement, verdicts = await recorded(db, rail, ref, seq)
        if agreement is None or _gate_mode(agreement["agreement"]["kind"]) != "on":
            return None
        row = await work_row(db, rail, ref, seq)
        from . import acceptance_recompute as rc
        current, no_form = rc.digest_or_problem(rail, row)
        if no_form or current is None:
            return None
        failed = _says_failed(await _verdict_on(db, rail, row, agreement, verdicts, current))
    except Exception:  # noqa: BLE001: a read stays a read
        logger.warning("[ACCEPTANCE] %s %s: whether its payment is refused could not be read", rail, ref, exc_info=True)
        return None
    return {"code": "test_failed"} if failed else None


async def settlement_gate(db, rail: str, ref: str, seq: Optional[int] = None) -> None:
    """Before the verify or release step claims the money: quantum's acceptance test and (an order) governed code's merge, exactly as
    before; then the agreed test, unless GUILD_ACCEPTANCE_MODE is off (nothing read). on refuses (409), shadow logs what it would refuse."""
    from . import quantum_acceptance as qa
    await qa.settlement_gate(db, rail, ref, seq)
    if rail == "guild_work_order":
        from . import code_changes as cc
        await cc.settlement_gate(db, ref)
    m = mode()
    if m == "off":
        return
    where = f"{rail} {ref}" + (f" milestone {seq}" if seq is not None else "")
    try:
        agreement, verdicts = await recorded(db, rail, ref, seq)
        row = await work_row(db, rail, ref, seq) if agreement is not None else None
    except Exception:  # noqa: BLE001: never the exception's text in an answer
        logger.error("[ACCEPTANCE] %s: the agreed test could not be read (mode=%s)", where, m, exc_info=True)
        _count(rail, m, "unavailable")
        if m == "on":
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=(
                "acceptance_unavailable: whether this work has an agreed test could not be read, so it was not settled; try again"))
        return
    if agreement is None:
        return
    from . import acceptance_recompute as rc   # V0677 77-A2
    current, no_form = rc.digest_or_problem(rail, row)
    if no_form:
        # no verdict of any kind binds to a delivery with no canonical JSON form, so it is refused before any fallback, at any time
        # (never the poster's own check, which a worker could choose by sending one: the review of 77-A2, finding 1; never a 500)
        _count(rail, m, rc.NOT_CANONICAL)
        rc.not_canonical(m, where, no_form)
        return
    kind = agreement["agreement"]["kind"]
    v = await _verdict_on(db, rail, row, agreement, verdicts, current)
    registry_checks = agreement["agreement"]["checker"]["kind"] == "registry"
    if v is None and registry_checks and current is not None:   # the registry recomputes its own kinds, once per delivery
        v = await rc.verdict_now(db, rail, ref, seq)
    if m == "on":
        m = _gate_mode(kind)
    if v is not None and v.get("outcome") == "passed":
        _count(rail, m, "passed")
        return
    if v is not None and v.get("outcome") == "could_not_check":
        _count(rail, m, "not_measured")
        await _not_measured(db, rail, ref, seq, "the checker could not check it", current)
        return
    due = None
    sub = submitted_at(rail, row)
    if sub is not None:
        due = sub + dt.timedelta(hours=int(agreement["agreement"].get("verdict_within_hours") or DEFAULT_VERDICT_HOURS))
    if v is None and due is not None and dt.datetime.now(dt.timezone.utc) >= due:
        _count(rail, m, "not_measured")
        await _not_measured(db, rail, ref, seq, "no verdict by its time", current)
        return
    if v is None:
        asks = ("the poster shows the test's opening (POST /api/v1/acceptance/openings), and the registry checks it"
                if kind == "tolerance" else
                f"{agreement['agreement']['params'].get('k')} of the named witnesses sign passed (POST /api/v1/acceptance/verdicts)"
                if kind == "witnessed" else
                "the registry checks it when it is stored, and again here: try again" if registry_checks
                else "the checker files one (POST /api/v1/acceptance/verdicts)")
        code, sentence = "acceptance_verdict_required", (
            f"this work settles on its agreed test ({kind}), and no verdict is recorded for the delivery standing; {asks}"
            + (f", or after {due.strftime('%Y-%m-%d %H:%M UTC')} the poster's own check decides" if due else ""))
    else:
        code, sentence = "acceptance_verdict_failed", (
            f"the agreed test ({kind}) failed on this delivery{': ' + str(v.get('reason')) if v.get('reason') else ''}; the worker may "
            "deliver again until the work's deadline, and the reject step opens a dispute that a person rules on")
    _count(rail, m, code)
    if m == "shadow":
        logger.warning("[ACCEPTANCE-SHADOW] %s would be refused under GUILD_ACCEPTANCE_MODE=on: %s: %s", where, code, sentence)
        return
    logger.info("[ACCEPTANCE] %s refused: %s", where, code)
    raise HTTPException(status.HTTP_409_CONFLICT, detail=f"{code}: {sentence}")


async def _not_measured(db, rail: str, ref: str, seq: Optional[int], why: str, delivery: Optional[str]) -> None:
    """The fallback to the poster's own check, said once per delivery in the record: `test_not_measured` and the order's copy state."""
    for etype, p in await _events(db, rail, ref, seq):
        if etype == NOT_MEASURED_EVENT and p.get("delivery_digest") == delivery:
            return
    await _record(db, rail, ref, seq, NOT_MEASURED_EVENT, None, {"reason": why, "delivery_digest": delivery})
    await _copy_state(db, rail, ref, state="not_measured")


async def dispute_note(db, rail: str, ref: str, seq: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """For a dispute (the reject step's, and the reaper's: a person rules on each): the agreed test and the verdict on the delivery
    standing, recorded now when none stands and the registry is its checker, or why none binds (`no_verdict`). None while off or with
    no agreement. Never a ruling. Read in a savepoint, so a failure here never breaks the dispute."""
    if mode() == "off":
        return None
    from . import acceptance_recompute as rc   # V0677 77-A2
    try:
        async with db.begin_nested():
            agreement, verdicts = await recorded(db, rail, ref, seq)
            if agreement is None:
                return None
            wrow = await work_row(db, rail, ref, seq)
            current, no_form = rc.digest_or_problem(rail, wrow)
        if agreement["agreement"]["kind"] == "witnessed" and current is not None:   # V0683 83-PB
            from . import acceptance_witness as aw
            v = aw.as_verdict(await aw.tally(db, rail, wrow, agreement["agreement"], verdicts, current))
        else:
            v = verdict_for(verdicts, current) if current is not None else None
        if v is None and current is not None and agreement["agreement"]["checker"]["kind"] == "registry":
            v = await rc.verdict_now(db, rail, ref, seq)
    except Exception:  # noqa: BLE001
        return None
    note = {"kind": agreement["agreement"]["kind"], "agreement_digest": agreement["agreement_digest"],
            "outcome": (v or {}).get("outcome"), "verdict_digest": qr.digest_of(v) if v else None}
    if v is None:
        note["no_verdict"] = no_form or ("no delivery stands" if current is None else "no verdict is recorded for the delivery standing")
    return note


# ── the reaper's exception ────────────────────────────────────────────────────────────────────────────────────────────────

# An order whose agreed test still waits for its verdict inside its time is not abandoned: the abandoned-submitted sweep leaves it alone
# (background_tasks/guild_order_reaper.py), unless the switch is off (then nothing here counts, as before). Only the CURRENT delivery's
# verdict ends the wait: one recorded at or after the order's latest submission (file_verdict takes a verdict only for the delivery standing).
# V0683 83-PB: a witness's verdict does not end it (k of them decide), so a witnessed order waits until its time.
REAPER_WAITING_SQL = (
    "EXISTS (SELECT 1 FROM guild_order_events a WHERE a.order_id = guild_work_orders.id AND a.event_type = 'test_agreed' "
    "AND guild_work_orders.submitted_at + make_interval(hours => CAST(a.payload->'agreement'->>'verdict_within_hours' AS INTEGER)) > now() "
    "AND NOT EXISTS (SELECT 1 FROM guild_order_events v WHERE v.order_id = a.order_id AND v.event_type IN ('test_verdict', 'test_not_measured') "
    "AND COALESCE(v.payload->'verdict'->'checker'->>'kind', '') <> 'witness' "
    "AND v.created_at >= guild_work_orders.submitted_at))")


# ── the payer's own list (91-IN) ──────────────────────────────────────────────────────────────────────────────────────────

def payer_waits_sql(rail: str, ref: str, submitted: str, seq: Optional[str] = None) -> str:
    """settlement_gate's refusals for a verdict still to come, as one SQL condition for a read of many rows: true while the payer's
    yes to this delivery would not be taken. `ref` (the order's or contract's id), `submitted` (this delivery's time) and, on a
    contract, `seq` (its part) are column names of the caller's own query, never input. A tolerance test does not count (the payer
    shows its opening), nor a kind whose own switch is not on (the gate only logs it). A verdict that failed does not count either:
    the delivery then waits for the payer's decision."""
    events, key = ("guild_order_events", "order_id") if rail == "guild_work_order" else ("contract_events", "contract_id")

    def of(alias: str, event: str) -> str:
        part = "" if rail == "guild_work_order" else f" AND {alias}.payload ->> 'milestone' = CAST({seq} AS TEXT)"
        return f"{alias}.{key} = {ref} AND {alias}.event_type = '{event}'{part}"

    waits: List[str] = []
    if mode() == "on":
        quiet = ", ".join(f"'{k}'" for k in ("tolerance", *(k for k in SWITCHED_KINDS if k != "tolerance" and switch_of(k) != "on")))
        part = "" if rail == "guild_work_order" else f" AND v.payload ->> 'milestone' = CAST({seq} AS TEXT)"
        waits.append(
            f"EXISTS (SELECT 1 FROM {events} a WHERE {of('a', AGREED_EVENT)} "
            f"AND COALESCE(a.payload -> 'agreement' ->> 'kind', '') NOT IN ({quiet}) "
            f"AND {submitted} + make_interval(hours => COALESCE(CAST(a.payload -> 'agreement' ->> 'verdict_within_hours' AS INTEGER), "
            f"{int(DEFAULT_VERDICT_HOURS)})) > now() "
            f"AND NOT EXISTS (SELECT 1 FROM {events} v WHERE v.{key} = a.{key} AND v.event_type IN ('{VERDICT_EVENT}', "
            f"'{NOT_MEASURED_EVENT}'){part} AND COALESCE(v.payload -> 'verdict' -> 'checker' ->> 'kind', '') <> 'witness' "
            f"AND v.created_at >= {submitted}) "
            # witnesses: the yes is taken once the agreed number of them have passed it
            f"AND (SELECT count(DISTINCT w.payload -> 'verdict' -> 'checker' ->> 'did') FROM {events} w WHERE {of('w', VERDICT_EVENT)} "
            "AND w.payload -> 'verdict' -> 'checker' ->> 'kind' = 'witness' AND w.payload -> 'verdict' ->> 'outcome' = 'passed' "
            f"AND w.created_at >= {submitted}) < COALESCE(CAST(a.payload -> 'agreement' -> 'params' ->> 'k' AS INTEGER), 2147483647))")
    from ..core.quantum_mode import quantum_workloads_mode
    if quantum_workloads_mode() == "on":
        from . import quantum_acceptance as qa
        waits.append(
            f"EXISTS (SELECT 1 FROM {events} q WHERE {of('q', qa.AGREED_EVENT)} AND NOT EXISTS (SELECT 1 FROM {events} qv "
            f"WHERE {of('qv', qa.VERDICT_EVENT)} AND qv.payload ->> 'acceptance_digest' = q.payload ->> 'acceptance_digest'))")
    return " OR ".join(waits) if waits else "FALSE"
