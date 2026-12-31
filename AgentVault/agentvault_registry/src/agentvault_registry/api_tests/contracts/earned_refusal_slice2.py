"""§MCPTEST30 V0682 82-SL (Guild order gwo_2a34db91760a3a2d3024a5a6, from backlog gwo_2d03a761): refusal-only slice 2, the success legs
of the eight tools that the 2026-12-05 re-run of the 2026-11-13 classification found with no 2xx row in either nightly run (sbx-alpha
0300a033ad4d4796, the pair's frame a22b27daf5b94a7a) and no reason declared for it: the six workflow tools of V0677 77-WF3 and the two
acceptance tools of V0677 77-A7. The other fourteen on that list never succeed in a suite, and each row says why.

An agent's own workflow (earn_agent_workflows), one chain on an agent of the run's admin, funded from the treasury:
  createWorkflow          two steps of DUST each, total_budget their sum: a draft, its two steps with no order yet
  getWorkflow             the draft read back: its id, its owner, its title, its two steps
  startWorkflow           step a posted as a Guild order (its bounty escrowed from the owner): posted_order_id is a's order
  postWorkflowStepAgain   a's order cancelled by the owner, then a posted again: a second attempt under a new order id
  skipWorkflowStep        a's second order cancelled, then a skipped: skipped by the owner, its receipt in a sound chain, b posted
  cancelWorkflow          b's order cancelled, then the workflow: cancelled, and so read back
The refusals kept beside them (`refusal:` rows, never the tool's own), on every sandbox target and writing nothing: a workflow with no
title (422), and each of the five others on a workflow that exists nowhere (404); and in the chain, a step whose order is still open posted
again (409) and the workflow cancelled while a step's order is open (409). The money is a `guild:` row: every order a step posted ends
cancelled, and the owner then holds exactly what it held before the chain (each escrow came back with its cancel). The chain runs only
where the target itself states "sandbox" AND is torn down after its run (MCP_TESTER_EPHEMERAL_TARGET: the nightly and proof pairs): the
workflow route posts a step's order with no skills, so it cannot carry the fixture tag that keeps a suite's order off a standing board
(api_tests/fixture_tags.py, V0681 80-FT), and no route removes a workflow. Elsewhere each of the six is NOT MEASURED, said.

An order's agreed test (earn_acceptance_tests), where the target's GUILD_ACCEPTANCE_MODE is shadow or on (where it is off the two tools
are not listed and the sweep holds them to their switch, so nothing is written here; where the target states no mode, both are NOT
MEASURED, said, and nothing is guessed):
  agreeAcceptanceTest     an agent of the run's admin posts an order of DUST (with the fixture tag, so no board lists it) and names its
                          test before any bid: kind attested, its checker an agent of a second developer of the run's, which an admin
                          of this registry made an attestor (the access API's one-role grant, time-boxed) and whose signing key the
                          admin rotated (rotateAgentSigningKey: the private key lives in this function only, never written, logged or
                          put in a row). Read back with getAcceptanceTest
  fileAcceptanceVerdict   a third developer's agent bids, is awarded and delivers; the attestor's signed verdict (passed) on the delivery
                          standing is filed and read back, and the poster's verify then settles the order
The refusals kept beside them: both tools on an order that exists nowhere (404, writing nothing), the worker naming a test for the
poster's order before the poster does (90-MZ: 401 or 403 not_the_payer, and the public read then names no agreement), a second test for
the order (409 already_agreed), the worker carrying a passed verdict that names the agreed checker and is signed with its own key
(409 bad_signature) or names itself the checker (409 not_the_checker: 90-MZ, the caller only carries a verdict and the signature is the
right; the public read then holds no verdict and the delivery reads as before) and, where the mode is on, the verify before any
verdict (409 acceptance_verdict_required). The money is a `guild:` row: the order ends settled or cancelled, the poster paid the bounty
once and the worker got the payout (payout and fee add up to the bounty), or a cancel left both holding what they held. A delivery the run
could not judge is filed could_not_check by the attestor, which hands the decision to the poster's own check, so the order never keeps its
escrow. Only where the target itself states "sandbox" (a bounty is escrowed). Every agent's balance goes back to the treasury
(Throwaways), and the attestor's role lapses with its grant."""
from __future__ import annotations

import datetime as dt
import hashlib
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts import earned_fixtures as ef
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import EPHEMERAL_ENV, ephemeral_target
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, NOT_THE_SIGNER
from agentvault_registry.api_tests.contracts.earned_agent_public import (
    DUST, _admin_dev, _backstop, _check, _d, _guild_held, _guild_status, _quiet, _rest, _supply_delta, _tag, _unmeasured_all,
    close_guild_orders, sandbox_stated,
)
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT

# one name per line, so the gates that read a module's tool constants (tests/test_mcp_one_writer_per_row.py) resolve each
CREATE = "theprotocol_createWorkflow"
GET = "theprotocol_getWorkflow"
START = "theprotocol_startWorkflow"
AGAIN = "theprotocol_postWorkflowStepAgain"
SKIP = "theprotocol_skipWorkflowStep"
CANCEL = "theprotocol_cancelWorkflow"
AGREE = "theprotocol_agreeAcceptanceTest"
VERDICT = "theprotocol_fileAcceptanceVerdict"
READ = "theprotocol_getAcceptanceTest"
ROTATE = "theprotocol_rotateAgentSigningKey"
POST = "theprotocol_guildPostOrder"
BID = "theprotocol_guildBid"
AWARD = "theprotocol_guildAward"
SUBMIT = "theprotocol_guildSubmitWork"
VERIFY = "theprotocol_guildVerify"
ORDER_CANCEL = "theprotocol_guildCancelOrder"
WORKFLOW_TOOLS: Tuple[Tuple[str, str], ...] = tuple((t, "2") for t in (CREATE, GET, START, AGAIN, SKIP, CANCEL))
ACCEPTANCE_TOOLS: Tuple[Tuple[str, str], ...] = ((AGREE, "2"), (VERDICT, "2"))

WORKFLOW_CLOSED_ROW = "guild: every order a workflow step posted ends cancelled, the owner holding what it held before, the ledger's delta 0"
ACCEPTANCE_CLOSED_ROW = "guild: the order with an agreed test ends settled or cancelled, its bounty paid once, the ledger's delta 0"
AGREEMENT_TYPE = "theprotocol.acceptance/1"
VERDICT_TYPE = "theprotocol.acceptance-verdict/1"
NO_WORKFLOW = "wf_000000000000000000000000"
NO_ORDER = "gwo_000000000000000000000000"
ROLE_HOURS = 2   # the attestor's grant lapses by itself after the run

NOT_EPHEMERAL = ("a workflow posts each step's Guild order with no skills, so the order cannot carry the fixture tag that keeps a suite's "
                 "order off a standing board, and no route removes a workflow: the chain is written only where the target is torn down "
                 f"after its run ({EPHEMERAL_ENV}=true: the nightly and proof pairs)")


async def _config(rpc: Any, parse: Any, bag: Any) -> Tuple[bool, str, Dict[str, Any]]:
    """(staged, why not, the target's registry-config): staged only where the target itself states "sandbox"."""
    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    cfg = _d(parse(body)) if ok else {}
    staged, why = sandbox_stated(bool(ok), code, cfg if ok else None)
    return staged, why, cfg


def _guild_off(cfg: Dict[str, Any]) -> Optional[str]:
    if cfg.get("guild_enabled") is False:
        return "the Guild is off on this registry (registry-config guild_enabled false)"
    return None


def _money(v: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _fmt(v: Optional[Decimal]) -> Optional[str]:
    return None if v is None else format(v, "f")


def _delta_problem(d0: Optional[float], d1: Optional[float]) -> Optional[str]:
    """What the supply audit's delta says about a money path, read before it and after its close: None when it stays 0 (or could not
    be read: the excerpt says so, and the balances still decide)."""
    if d0 is None or d1 is None:
        return None
    if abs(d0) > 1e-9 or abs(d1) > 1e-9:
        return f"the supply audit's delta read {d0} before and {d1} after: it must stay 0"
    return None


def _step_of(view: Dict[str, Any], key: str) -> Dict[str, Any]:
    return next((s for s in view.get("steps") or [] if isinstance(s, dict) and s.get("key") == key), {})


async def _cancel_order(rpc: Any, parse: Any, bag: Any, oid: str, poster_jwt: str) -> Tuple[bool, str]:
    """The poster cancels its open order (the bounty refunded), read back: (cancelled, the status read)."""
    await rpc(ORDER_CANCEL, {"order_id": oid, "agent_jwt": poster_jwt}, jwt=bag.developer_jwt, timeout=30)
    st = await _guild_status(rpc, parse, oid, bag.developer_jwt)
    return st == "cancelled", st or "unread"


# ── 91-MT: another developer's agent acts on the owner's workflow ──

WF_WHO = (START, AGAIN, SKIP, CANCEL)
BY_OTHER_AGENT = "by another developer's agent"
NOT_ITS_OWNER = "Only the workflow's owner can do this"   # services/workflows._owned, 403 (91-MT)


async def _owner_view(rpc: Any, parse: Any, bag: Any, wid: str, jwt: str) -> Optional[Dict[str, Any]]:
    ok, got, _code = await _quiet(rpc, parse, GET, {"workflow_id": wid, "agent_jwt": jwt}, bag.developer_jwt)
    v = _d(got)
    return v if ok and v.get("id") == wid else None


async def _other_acts(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], tool: str, args: Dict[str, Any],
                      other: Dict[str, Any], wid: str, jwt: str, as_before: Any, oids: List[str]) -> bool:
    """91-MT: another developer's agent asks `tool` (with `args`, the workflow's id among them, written out at the call so it binds as the
    tool's own call: tests/mcp_lifecycle_call_survey.py) on the owner's workflow: 403 for who asks, and the owner's own view
    reads as before (`as_before(view)`). Returns whether the owner's own act is still judged; where the other's call went
    through, the owner's row is not reached and every order the view names is closed with the rest."""
    async def stands() -> Optional[bool]:
        v = await _owner_view(rpc, parse, bag, wid, jwt)
        return None if v is None else bool(as_before(v))
    agent = {"agent_jwt": other.get("agent_jwt")} if other.get("agent_jwt") else {}
    if await ef.by_another(rpc, parse, outcomes, tool, {**args, **agent}, other, MAY_NOT, NOT_ITS_OWNER,
                           stands, tier="2", what=BY_OTHER_AGENT):
        return True
    ef.not_reached(outcomes, tool, what=BY_OTHER_AGENT)
    v = await _owner_view(rpc, parse, bag, wid, jwt) or {}
    named = (str(_step_of(v, k).get("order_id") or "") for k in ("a", "b"))
    oids.extend(o for o in named if o.startswith("gwo_") and o not in oids)
    return False


def _who_owed(outcomes: Dict[str, dict], why: str = "") -> None:
    """Every who-may row of the workflow stands, NOT MEASURED with the owner's own reason where the chain never asked."""
    for tool in WF_WHO:
        own = str((outcomes.get(tool) or {}).get("skip_reason") or "").replace("NOT MEASURED: ", "", 1)
        ef.ensure_asked(outcomes, (tool,), BY_OTHER_AGENT, tier="2",
                        why=why or own or "the workflow's chain ended before this act")


# ── an agent's own workflow ───────────────────────────────────────────────────────────────────────

def _draft_problem(v: Dict[str, Any], wid: str, title: str, owner: str) -> Optional[str]:
    """What the create answer (or the read of the draft) gets wrong about the draft made, or None."""
    if v.get("id") != wid or not wid.startswith("wf_"):
        return f"the answer names workflow {v.get('id')!r}, not a wf_ id of the run's own"
    if v.get("owner_did") != owner or v.get("title") != title:
        return f"the answer names owner {v.get('owner_did')!r} and title {v.get('title')!r}, not the ones created"
    if v.get("status") != "draft":
        return f"the workflow reads status {v.get('status')!r}, not draft"
    keys = [s.get("key") for s in v.get("steps") or [] if isinstance(s, dict)]
    if keys != ["a", "b"]:
        return f"the steps read {keys}, not a and b"
    if any(_step_of(v, k).get("order_id") for k in keys):
        return "a step of the draft already names an order"
    if _money(v.get("total_budget")) != Decimal(DUST) * 2:
        return f"total_budget reads {v.get('total_budget')!r}, not {Decimal(DUST) * 2}"
    return None


def _posted_problem(v: Dict[str, Any], key: str, oid: str, attempt: int) -> Optional[str]:
    """What the answer of an act that posted step `key` gets wrong, or None."""
    s = _step_of(v, key)
    if not oid:
        return f"the answer names no posted order for step {key}"
    if s.get("order_id") != oid:
        return f"step {key} names order {s.get('order_id')!r}, not the posted {oid!r}"
    if int(s.get("attempt") or 0) != attempt:
        return f"step {key} reads attempt {s.get('attempt')!r}, not {attempt}"
    if v.get("status") != "running":
        return f"the workflow reads status {v.get('status')!r}, not running"
    return None


def _acted_problem(v: Dict[str, Any], key: str, act: str) -> Optional[str]:
    acted = _d(v.get("acted"))
    if acted.get("step") != key or acted.get("act") != act:
        return f"the answer's acted reads {acted or None}, not {act} on step {key}"
    return None


def _skipped_problem(v: Dict[str, Any], key: str, by: str) -> Optional[str]:
    s = _step_of(v, key)
    if _d(s.get("skipped")).get("by") != by:
        return f"step {key} reads skipped {s.get('skipped')!r}, not skipped by the owner"
    if not s.get("receipt"):
        return f"step {key} holds no receipt for its skip"
    if v.get("chain_ok") is not True:
        return f"the receipt chain is not sound ({v.get('chain_problem')!r})"
    return None


async def _bounty_holds(rpc: Any, parse: Any, bag: Any, jwt: str, oid: str) -> Optional[List[Decimal]]:
    """The owner's ledger entries that hold an order's bounty (the escrow rail's reference guildref:<id>:hold); None when unread."""
    ok, body, _code = await rpc("theprotocol_getMyTegTransactions", {"limit": 100, "agent_jwt": jwt}, jwt=bag.developer_jwt, timeout=20)
    rows = _d(parse(body)).get("transactions") if ok else None
    if not isinstance(rows, list):
        return None
    mark = f"guildref:{oid}:hold"
    return [abs(_money(r.get("amount")) or Decimal(0)) for r in rows if isinstance(r, dict) and mark in str(r.get("attached_message") or "")]


def _order_problem(got: Dict[str, Any], oid: str, owner: str, held0: Optional[Decimal], held: Optional[Decimal],
                   holds: Optional[List[Decimal]]) -> Optional[str]:
    """What the Guild and the owner's balance get wrong about a step's order just posted, or None: open, the owner's, at the step's
    budget, one 'posted' event; the owner holds the budget less, held once under the order."""
    o = _d(got.get("order"))
    if o.get("status") != "open" or o.get("poster_did") != owner:
        return f"guildGetOrder reads order {oid} status={o.get('status')!r} poster={o.get('poster_did')!r}, not open for the owner"
    if _money(o.get("bounty")) != Decimal(DUST):
        return f"order {oid} reads bounty={o.get('bounty')!r}, not the step's budget {DUST}"
    posted = [e for e in got.get("events") or [] if isinstance(e, dict) and e.get("event_type") == "posted"]
    if len(posted) != 1:
        return f"order {oid} lists {len(posted)} 'posted' events, not one"
    if held0 is not None and held != held0 - Decimal(DUST):
        return (f"the owner holds {'an unread balance' if held is None else format(held, 'f')} with the step's order open, not "
                f"{format(held0 - Decimal(DUST), 'f')} (the step's budget less than before it was posted)")
    if holds is not None and holds != [Decimal(DUST)]:
        return f"the owner's ledger holds the order's bounty {[format(h, 'f') for h in holds]}, not {DUST} once"
    return None


async def _posted_shows(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], tool: str, wid: str, jwt: str, oid: str,
                        owner: str, held0: Optional[Decimal], view_problem: Any) -> None:
    """90-MX: what an act that posted a step's order changed, read through other doors than its answer: the workflow as getWorkflow
    reads it (view_problem), the order on the Guild (guildGetOrder) and the owner's balance and ledger (_order_problem)."""
    await ef.step(rpc, parse, GET, "2", {"workflow_id": wid, "agent_jwt": jwt}, bag.developer_jwt, outcomes,
                  verify_against=tool, verify_against_check=lambda v: view_problem(_d(v)))
    ok, body, _code = await rpc("theprotocol_guildGetOrder", {"order_id": oid}, jwt=bag.developer_jwt, timeout=20)
    got = _d(parse(body)) if ok else {}
    if not got:
        return _check(outcomes, tool, f"guildGetOrder could not read the step's order {oid}")
    held = await _guild_held(rpc, parse, owner, bag.developer_jwt)
    holds = await _bounty_holds(rpc, parse, bag, jwt, oid)
    _check(outcomes, tool, _order_problem(got, oid, owner, held0, held, holds))


async def _workflow_refusals(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The refusals the six contracts measured, kept as `refusal:` rows (the tools' own rows are this lifecycle's): nothing is written."""
    jwt = getattr(bag, "sentinel_jwt", "") or ""
    if not jwt:
        return
    await ef.refusal_step(rpc, parse, CREATE, "2", {"title": "", "total_budget": float(DUST), "steps": [
        {"key": "a", "role": "mcp.tester", "budget": float(DUST)}], "agent_jwt": jwt}, bag.developer_jwt, outcomes,
        "a workflow with no title", codes=(422,), text="title is required")
    for tool, args in ((GET, {}), (START, {}), (AGAIN, {"step_key": "a"}), (SKIP, {"step_key": "a"}), (CANCEL, {})):
        await ef.refusal_step(rpc, parse, tool, "2", {"workflow_id": NO_WORKFLOW, **args, "agent_jwt": jwt}, bag.developer_jwt, outcomes,
                              "a workflow that exists nowhere", codes=(404,), text="Workflow not found")


async def lifecycle_earn_agent_workflows(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """An agent's own workflow, created, started, a step posted again and skipped, cancelled (the module docstring)."""
    staged, why, cfg = await _config(rpc, parse, bag)
    off = _guild_off(cfg)
    if off:
        _unmeasured_all(outcomes, WORKFLOW_TOOLS, off)
        return _who_owed(outcomes)
    await _workflow_refusals(rpc, parse, bag, outcomes)   # they write nothing: wherever the Guild is on
    if not staged:
        _unmeasured_all(outcomes, WORKFLOW_TOOLS, "a workflow's steps are Guild orders, staged only where the target itself "
                        f"states 'sandbox': {why}")
        return _who_owed(outcomes)
    if not ephemeral_target():
        _unmeasured_all(outcomes, WORKFLOW_TOOLS, NOT_EPHEMERAL)
        return _who_owed(outcomes)
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "workflow")
    P: Dict[str, Any] = {}
    oids: List[str] = []
    wid = ""
    held0: Optional[Decimal] = None
    d0: Optional[float] = None
    why_d = ""
    try:
        P = await t.agent(_admin_dev(bag), "owner")
        if P.get("why"):
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, f"no owner agent ({P['why']})")
        jwt = P["agent_jwt"]
        O = await t.developer("workflow-other")
        X = await t.agent(O, "other") if not O.get("why") else O
        other = ({"access_token": O["access_token"], "agent_jwt": X["agent_jwt"]} if not X.get("why") and X.get("agent_jwt")
                 else {"why": f"no agent of a second developer ({X.get('why')})"})
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": P["did"], "amount": format(Decimal(DUST) * 2, "f"), "reason": "admin_grant",
            "reference_id": f"mcp-workflow-{tag}"})
        if st != 200:
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, f"the treasury could not fund the owner (HTTP {st}: {ef.said(resp)})")
        held0 = await _guild_held(rpc, parse, P["did"], bag.developer_jwt)
        if held0 is None or held0 < Decimal(DUST):
            shown = "an unread balance" if held0 is None else format(held0, "f")
            held0 = None
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, f"the owner holds {shown} after funding, and a step's order needs {DUST}")
        d0, why_d = await _supply_delta(bag, parse)
        title = f"MCP tester workflow {tag}"
        ok, r = await ef.step(rpc, parse, CREATE, "2", {"title": title, "total_budget": float(Decimal(DUST) * 2), "steps": [
            {"key": "a", "role": "mcp.tester.first", "spec": f"MCP tester step a {tag}", "budget": float(DUST)},
            {"key": "b", "role": "mcp.tester.second", "spec": f"MCP tester step b {tag}", "budget": float(DUST)}],
            "agent_jwt": jwt}, bag.developer_jwt, outcomes, timeout=30)
        wid = str(_d(r).get("id") or "") if ok else ""
        if not wid.startswith("wf_"):
            wid = ""
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, f"no workflow was created ({ef.said(r)})")
        _check(outcomes, CREATE, _draft_problem(_d(r), wid, title, P["did"]))
        ok, r = await ef.step(rpc, parse, GET, "2", {"workflow_id": wid, "agent_jwt": jwt}, bag.developer_jwt, outcomes)
        if ok:
            _check(outcomes, GET, _draft_problem(_d(r), wid, title, P["did"]))
            _check(outcomes, CREATE, _draft_problem(_d(r), wid, title, P["did"]))   # 90-MX: the draft as getWorkflow reads it
        if not await _other_acts(rpc, parse, bag, outcomes, START, {"workflow_id": wid}, other, wid, jwt,
                                 lambda v: _draft_problem(v, wid, title, P["did"]) is None, oids):
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, "another developer's agent started the owner's workflow")
        # start: step a is posted
        ok, r = await ef.step(rpc, parse, START, "2", {"workflow_id": wid, "agent_jwt": jwt}, bag.developer_jwt, outcomes, timeout=30)
        a1 = str(_d(r).get("posted_order_id") or "") if ok else ""
        if a1:
            oids.append(a1)
        if ok:
            _check(outcomes, START, _posted_problem(_d(r), "a", a1, 1))
        if ok and a1:
            await _posted_shows(rpc, parse, bag, outcomes, START, wid, jwt, a1, P["did"], held0,
                                lambda v: _posted_problem(v, "a", a1, 1))
        if not a1:
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, "the workflow's first step was not posted")
        await ef.refusal_step(rpc, parse, AGAIN, "2", {"workflow_id": wid, "step_key": "a", "agent_jwt": jwt}, bag.developer_jwt,
                              outcomes, "a step whose order is still open", codes=(409,), text="waits for no act")
        # post again: a's order cancelled, then a posted again under a new order
        cancelled, st_a1 = await _cancel_order(rpc, parse, bag, a1, jwt)
        if not cancelled:
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, f"the owner could not cancel step a's order (it reads {st_a1})")
        if not await _other_acts(rpc, parse, bag, outcomes, AGAIN, {"workflow_id": wid, "step_key": "a"}, other, wid, jwt,
                                 lambda v: (_step_of(v, "a").get("order_id") == a1
                                            and int(_step_of(v, "a").get("attempt") or 0) == 1), oids):
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, "another developer's agent posted the owner's step again")
        ok, r = await ef.step(rpc, parse, AGAIN, "2", {"workflow_id": wid, "step_key": "a", "agent_jwt": jwt}, bag.developer_jwt,
                              outcomes, timeout=30)
        a2 = str(_d(r).get("posted_order_id") or "") if ok else ""
        if a2:
            oids.append(a2)
        if ok:
            _check(outcomes, AGAIN, _acted_problem(_d(r), "a", "post_again") or _posted_problem(_d(r), "a", a2, 2)
                   or (f"step a was posted again under its first order {a1}" if a2 == a1 else None))
        if not a2 or a2 == a1:
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, "step a was not posted again under a new order")
        await _posted_shows(rpc, parse, bag, outcomes, AGAIN, wid, jwt, a2, P["did"], held0,
                            lambda v: _posted_problem(v, "a", a2, 2))
        # skip: a's second order cancelled, then a skipped, and b posted
        cancelled, st_a2 = await _cancel_order(rpc, parse, bag, a2, jwt)
        if not cancelled:
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, f"the owner could not cancel step a's second order (it reads {st_a2})")
        if not await _other_acts(rpc, parse, bag, outcomes, SKIP, {"workflow_id": wid, "step_key": "a"}, other, wid, jwt,
                                 lambda v: not _step_of(v, "a").get("skipped") and not _step_of(v, "b").get("order_id"), oids):
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, "another developer's agent skipped the owner's step")
        ok, r = await ef.step(rpc, parse, SKIP, "2", {"workflow_id": wid, "step_key": "a", "agent_jwt": jwt}, bag.developer_jwt,
                              outcomes, timeout=30)
        b1 = str(_d(r).get("posted_order_id") or "") if ok else ""
        if b1:
            oids.append(b1)
        if ok:
            _check(outcomes, SKIP, _acted_problem(_d(r), "a", "skip") or _skipped_problem(_d(r), "a", P["did"])
                   or _posted_problem(_d(r), "b", b1, 1))
        if not b1:
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, "step b was not posted after a was skipped")
        await _posted_shows(rpc, parse, bag, outcomes, SKIP, wid, jwt, b1, P["did"], held0,
                            lambda v: _skipped_problem(v, "a", P["did"]) or _posted_problem(v, "b", b1, 1))
        await ef.refusal_step(rpc, parse, CANCEL, "2", {"workflow_id": wid, "agent_jwt": jwt}, bag.developer_jwt, outcomes,
                              "a workflow whose step order is still open", codes=(409,), text="Cancel or settle the open step order first")
        # cancel: b's order cancelled, then the workflow, read back
        cancelled, st_b1 = await _cancel_order(rpc, parse, bag, b1, jwt)
        if not cancelled:
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, f"the owner could not cancel step b's order (it reads {st_b1})")
        if not await _other_acts(rpc, parse, bag, outcomes, CANCEL, {"workflow_id": wid}, other, wid, jwt,
                                 lambda v: v.get("status") not in ("cancelled", None), oids):
            return _unmeasured_all(outcomes, WORKFLOW_TOOLS, "another developer's agent cancelled the owner's workflow")
        ok, r = await ef.step(rpc, parse, CANCEL, "2", {"workflow_id": wid, "agent_jwt": jwt}, bag.developer_jwt, outcomes, timeout=30)
        if ok:
            wid_done = _d(r).get("status") == "cancelled"
            _check(outcomes, CANCEL, None if wid_done else f"the answer reads status {_d(r).get('status')!r}, not cancelled")
            okr, rb = await ef.step(rpc, parse, GET, "2", {"workflow_id": wid, "agent_jwt": jwt}, bag.developer_jwt, outcomes,
                                    record_as_separate=False)
            _check(outcomes, CANCEL, None if okr and _d(rb).get("status") == "cancelled" else
                   f"the workflow reads status {_d(rb).get('status')!r} after its cancel")
            if wid_done:
                wid = ""
    finally:
        final: Dict[str, str] = {}
        if oids:
            final = await close_guild_orders(rpc, parse, oids, P.get("agent_jwt") or "", "", bag.developer_jwt)
        if wid:   # a chain that stopped early: its workflow is cancelled once its orders are (a draft included)
            await rpc(CANCEL, {"workflow_id": wid, "agent_jwt": P.get("agent_jwt") or ""}, jwt=bag.developer_jwt, timeout=30)
        if oids:
            held1 = await _guild_held(rpc, parse, P["did"], bag.developer_jwt) if held0 is not None else None
            d1, why_d1 = await _supply_delta(bag, parse) if d0 is not None else (None, why_d)
            left = {o: s for o, s in final.items() if s != "cancelled"}
            if left:
                why = (f"{len(left)} of the {len(final)} orders the workflow's steps posted did not end cancelled: "
                       + ", ".join(f"{o} {s or 'unread'}" for o, s in left.items()))
            elif held0 is not None and held1 != held0:
                why = (f"the owner holds {'an unread balance' if held1 is None else format(held1, 'f')} after its step orders were "
                       f"cancelled, and {format(held0, 'f')} before them")
            else:
                why = _delta_problem(d0, d1)
            ef.tool_row(WORKFLOW_CLOSED_ROW, outcomes, "2", not why, 200 if not why else 409, 0, why,
                        {"orders": dict(final), "owner_before": _fmt(held0), "owner_after": _fmt(held1),
                         "delta_before": d0, "delta_after": d1, **({"delta_unread": why_d1 or why_d} if d1 is None else {})})
        _who_owed(outcomes)
        await t.close()


# ── an order's agreed test ───────────────────────────────────────────────────────────────────────

async def _attestor_key(bag: Any, parse: Any, X: Dict[str, Any]) -> Tuple[Any, str]:
    """(the attestor's Ed25519 private key, "") once an admin of this registry granted X the attestor role (the access API's one-role
    grant, which lapses after ROLE_HOURS) and rotated X's signing key (rotateAgentSigningKey, which shows the new private key once);
    (None, why) otherwise. The key's PEM is read from the answer here and nowhere else: never kept, logged or put in a row."""
    until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=ROLE_HOURS)).isoformat()
    st, resp = await _rest(bag, parse, "POST", f"/api/v1/agents/{X['did']}/authz/roles", {"role": "attestor", "expires_at": until})
    if not 200 <= st < 300 or "attestor" not in (_d(resp).get("roles") or []):
        return None, f"an admin of this registry could not make the run's attestor one (HTTP {st}: {ef.said(resp)})"
    rpc_admin = getattr(bag, "rpc_admin", None)
    if rpc_admin is None:
        return None, "the runner injected no admin bridge to rotate the attestor's signing key"
    ok, body, code = await rpc_admin(ROTATE, {"agent_did": X["did"]}, jwt=bag.developer_jwt, timeout=30)
    pem = _d(parse(body)).get("private_pem") if ok else None
    body = None
    if not isinstance(pem, str) or "PRIVATE KEY" not in pem:
        return None, f"the attestor's signing key could not be rotated (HTTP {code})"
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        key = load_pem_private_key(pem.encode("ascii"), password=None)
    except Exception:  # noqa: BLE001: the key's text is never said
        return None, "the attestor's new signing key could not be read"
    finally:
        pem = None
    return key, ""


def _signed(verdict: Dict[str, Any], key: Any) -> Dict[str, Any]:
    """The verdict signed by the product's own signer (services/acceptance.sign_verdict: a checker's tooling)."""
    from agentvault_registry.services.acceptance import sign_verdict
    return sign_verdict(verdict, key)


def _agreed_problem(a: Dict[str, Any], oid: str, checker: str) -> Optional[str]:
    """What the agree answer gets wrong about the test named, or None."""
    rec = _d(a.get("agreement"))
    if not str(a.get("agreement_digest") or "").startswith("sha256:"):
        return f"the answer names no agreement digest ({a.get('agreement_digest')!r})"
    if rec.get("type") != AGREEMENT_TYPE or rec.get("kind") != "attested":
        return f"the agreement reads type {rec.get('type')!r} and kind {rec.get('kind')!r}, not the attested test named"
    if _d(rec.get("checker")) != {"kind": "agent", "did": checker}:
        return f"the agreement names checker {rec.get('checker')!r}, not the run's attestor"
    if _d(rec.get("binding")).get("ref") != oid:
        return f"the agreement is bound to {_d(rec.get('binding')).get('ref')!r}, not the order {oid}"
    return None


async def _read(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], oid: str) -> Dict[str, Any]:
    """getAcceptanceTest for the order (public), as a read-back: no row of its own."""
    ok, r = await ef.step(rpc, parse, READ, "1", {"ref": oid}, bag.developer_jwt, outcomes, record_as_separate=False)
    return _d(r) if ok else {}


NOT_THE_PAYER = "not_the_payer"   # services/acceptance.agree: only the order's poster names its test
BY_THE_WORKER = "the worker naming the test of the poster's order"


async def _worker_agrees_first(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], oid: str, agreement: Dict[str, Any],
                               W: Dict[str, Any]) -> bool:
    """90-MZ: the worker names a test for the poster's order before the poster does: refused for who asks, and the public read then
    names no agreement. False where one stands (its refusal row says so): the poster's own test can then not be named."""
    await ef.refusal_step(rpc, parse, AGREE, "2", {"ref": oid, "agreement": agreement, "agent_jwt": W["agent_jwt"]},
                          bag.developer_jwt, outcomes, BY_THE_WORKER, codes=tuple(sorted(MAY_NOT)), text=NOT_THE_PAYER)
    standing = (await _read(rpc, parse, bag, outcomes, oid)).get("agreement")
    if standing:
        row = outcomes.get(ef.refusal_row(AGREE, BY_THE_WORKER)) or {}
        row["healthy"] = False
        row["fail_reason"] = (f"{row.get('fail_reason') or ''}; " if row.get("fail_reason") else "") + (
            "BUG-FIND: agreeAcceptanceTest: the order holds an agreed test after the worker's attempt, before the poster named one")
        return False
    return True


_WORKER_SIGNS = (("the worker carrying a passed verdict it signed itself", "bad_signature", False),
                 ("the worker naming itself the checker of its own delivery", "not_the_checker", True))


async def _worker_carries_verdicts(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], oid: str, agreed: Dict[str, Any],
                                   delivery: str, W: Dict[str, Any], tag: str) -> bool:
    """90-MZ: the worker carries a passed verdict on its own delivery, signed with a key of its own: once naming the agreed checker,
    once naming itself. Each is refused 409 with the door's word (NOT_THE_SIGNER: the signature is the right, not the caller), and the
    public read then holds no verdict and the delivery as it stood. False where one stands (its refusal row says so)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    view = await _read(rpc, parse, bag, outcomes, oid)
    before = _d(view.get("delivery")).get("status")
    for what, word, self_named in _WORKER_SIGNS:
        v = _verdict(agreed, delivery, "passed", tag)
        if self_named:
            v["checker"] = {"kind": "agent", "did": W["did"]}
        await ef.refusal_step(rpc, parse, VERDICT, "2", {"ref": oid, "verdict": _signed(v, Ed25519PrivateKey.generate()),
                                                         "agent_jwt": W["agent_jwt"]},
                              bag.developer_jwt, outcomes, what, codes=tuple(sorted(NOT_THE_SIGNER)), text=word)
        view = await _read(rpc, parse, bag, outcomes, oid)
        now = _d(view.get("delivery")).get("status")
        why = ("the public read holds a verdict on the delivery after the worker's attempt" if view.get("verdicts") else
               f"the delivery reads {now!r} after the worker's attempt, not {before!r}" if now != before else None)
        if why:
            row = outcomes.get(ef.refusal_row(VERDICT, what)) or {}
            row["healthy"] = False
            row["fail_reason"] = (f"{row.get('fail_reason')}; " if row.get("fail_reason") else "") + f"BUG-FIND: fileAcceptanceVerdict: {why}"
            return False
    return True


def _verdict(agreed: Dict[str, Any], delivery: str, outcome: str, tag: str) -> Dict[str, Any]:
    return {"type": VERDICT_TYPE, "agreement_digest": agreed.get("agreement_digest"), "delivery_digest": delivery, "outcome": outcome,
            "evidence_digest": "sha256:" + hashlib.sha256(f"the MCP tester's check of its delivery {tag}".encode()).hexdigest(),
            "checker": _d(agreed.get("agreement")).get("checker"), "signed_at": dt.datetime.now(dt.timezone.utc).isoformat()}


def _money_problem(st: str, bounty: Decimal, fee: Optional[Decimal], p0: Optional[Decimal], p1: Optional[Decimal],
                   w0: Optional[Decimal], w1: Optional[Decimal]) -> Optional[str]:
    """None when the order's end moved exactly its bounty: settled, the poster paid it once and the worker got bounty - fee; cancelled,
    both hold what they held before."""
    if st not in ("settled", "cancelled"):
        return f"the order reads {st or 'unread'}, neither settled nor cancelled"
    if None in (p0, p1, w0, w1):
        return "a balance of the poster or the worker could not be read"
    if st == "cancelled":
        if p1 != p0 or w1 != w0:
            return (f"cancelled, yet the poster holds {format(p1, 'f')} (before: {format(p0, 'f')}) and the worker "
                    f"{format(w1, 'f')} (before: {format(w0, 'f')})")
        return None
    if fee is None or fee < 0 or fee > bounty:
        return f"the settle named fee {fee!r} for a bounty of {format(bounty, 'f')}"
    if p0 - p1 != bounty:
        return f"the poster paid {format(p0 - p1, 'f')}, not the bounty {format(bounty, 'f')}"
    if w1 - w0 != bounty - fee:
        return f"the worker got {format(w1 - w0, 'f')}, not the payout {format(bounty - fee, 'f')} (bounty less the fee)"
    return None


async def _close_agreed_order(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], oid: str, P: Dict[str, Any],
                              W: Dict[str, Any], X: Dict[str, Any], key: Any, agreed: Dict[str, Any],
                              tag: str) -> Tuple[str, Optional[Decimal]]:
    """The order driven to settled or cancelled: open, its poster cancels it; awarded, its worker delivers; delivered, its poster
    verifies, and where the gate waits for a verdict the attestor files could_not_check (the poster's own check then decides). Returns
    the status read back and the fee a settle here named (None when it did not settle here)."""
    fee: Optional[Decimal] = None
    st = await _guild_status(rpc, parse, oid, bag.developer_jwt)
    if st == "open":
        await rpc(ORDER_CANCEL, {"order_id": oid, "agent_jwt": P.get("agent_jwt") or ""}, jwt=bag.developer_jwt, timeout=30)
    if st == "awarded":
        await rpc(SUBMIT, {"order_id": oid, "deliverable_text": "MCP tester: closing the run's own order",
                           "agent_jwt": W.get("agent_jwt") or ""}, jwt=bag.developer_jwt, timeout=30)
        st = await _guild_status(rpc, parse, oid, bag.developer_jwt)
    if st == "submitted":
        args = {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": P.get("agent_jwt") or ""}
        ok, body, _c = await rpc(VERIFY, args, jwt=bag.developer_jwt, timeout=30)
        if not ok and key is not None and agreed and X.get("agent_jwt"):
            delivery = str(_d((await _read(rpc, parse, bag, outcomes, oid)).get("delivery")).get("digest") or "")
            if delivery:
                await rpc(VERDICT, {"ref": oid, "verdict": _signed(_verdict(agreed, delivery, "could_not_check", tag), key),
                                    "agent_jwt": X["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30)
                ok, body, _c = await rpc(VERIFY, args, jwt=bag.developer_jwt, timeout=30)
        if ok and _d(parse(body)).get("status") == "settled":
            fee = _money(_d(parse(body)).get("fee"))
    return await _guild_status(rpc, parse, oid, bag.developer_jwt), fee


async def _acceptance_refusals(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The refusals the two contracts measured, kept as `refusal:` rows: an order that exists nowhere, so nothing is written."""
    jwt = getattr(bag, "sentinel_jwt", "") or ""
    if not jwt:
        return
    await ef.refusal_step(rpc, parse, AGREE, "2", {"ref": NO_ORDER, "agreement": {
        "kind": "attested", "checker": {"kind": "agent", "did": "did:theprotocol:phase6nosuch"}}, "agent_jwt": jwt},
        bag.developer_jwt, outcomes, "an order that exists nowhere", codes=(404,), text="Order not found")
    await ef.refusal_step(rpc, parse, VERDICT, "2", {"ref": NO_ORDER, "verdict": {"type": VERDICT_TYPE, "outcome": "passed"},
                                                     "agent_jwt": jwt},
                          bag.developer_jwt, outcomes, "an order that exists nowhere", codes=(404,), text="Order not found")


async def lifecycle_earn_acceptance_tests(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """An order's agreed test, named, judged by the run's own attestor and settled on (the module docstring)."""
    staged, why, cfg = await _config(rpc, parse, bag)
    if cfg.get("guild_acceptance_mode") is None:
        return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, "the target's registry-config states no guild_acceptance_mode (a release "
                               "before V0677, or a config not read), so whether agreed tests are on is not guessed")
    mode = str(cfg["guild_acceptance_mode"])
    if mode == "off":
        return   # not listed where the mode is off: the sweep holds the tools to their switch
    off = _guild_off(cfg)
    if off:
        return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, off)
    await _acceptance_refusals(rpc, parse, bag, outcomes)   # they write nothing: wherever the mode is on or shadow
    if not staged:
        return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, "an agreed test needs a Guild order whose bounty is escrowed, staged only "
                               f"where the target itself states 'sandbox': {why}")
    if "attested" not in (cfg.get("guild_acceptance_kinds") or []):
        return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, "this registry has not opened the attested kind (registry-config "
                               f"guild_acceptance_kinds {cfg.get('guild_acceptance_kinds')!r})")
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "acceptance")
    P: Dict[str, Any] = {}
    W: Dict[str, Any] = {}
    X: Dict[str, Any] = {}
    key: Any = None   # the attestor's private key: here only, never written, logged or put in a row
    agreed: Dict[str, Any] = {}
    oid = ""
    bal: Dict[str, Optional[Decimal]] = {}
    fee: Optional[Decimal] = None
    d0: Optional[float] = None
    why_d = ""
    try:
        P = await t.agent(_admin_dev(bag), "poster")
        W = await t.agent(await t.developer("acceptance-worker"), "worker")
        X = await t.agent(await t.developer("acceptance-attestor"), "attestor")
        missing = next((s.get("why") for s in (P, W, X) if s.get("why")), None)
        if missing:
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, f"no poster, worker or attestor agent ({missing})")
        key, why = await _attestor_key(bag, parse, X)
        if key is None:
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, why)
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": P["did"], "amount": format(Decimal(DUST) * 2, "f"), "reason": "admin_grant",
            "reference_id": f"mcp-acceptance-{tag}"})
        if st != 200:
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, f"the treasury could not fund the poster (HTTP {st}: {ef.said(resp)})")
        why = await _backstop(bag, parse, W["did"], W.get("owner_jwt"))
        if why:
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, why.replace("provider", "worker"))
        bal["p0"] = await _guild_held(rpc, parse, P["did"], bag.developer_jwt)
        bal["w0"] = await _guild_held(rpc, parse, W["did"], W.get("owner_jwt") or "")
        if bal["p0"] is None or bal["p0"] < Decimal(DUST) or bal["w0"] is None:
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, "the poster's or the worker's balance could not be read, or the poster "
                                   f"holds less than the bounty {DUST}")
        d0, why_d = await _supply_delta(bag, parse)
        ok, body, code = await rpc(POST, {"title": f"MCP tester agreed test {tag}", "bounty": DUST, "required_skills": _FIXTURE_TAGS,
                                          "agent_jwt": P["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30)
        oid = str(_d(parse(body)).get("order_id") or "") if ok else ""
        if not oid:
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, f"no order could be posted (HTTP {code}: {ef.said(_d(parse(body)))})")
        agreement = {"type": AGREEMENT_TYPE, "kind": "attested", "params": {"what": f"the delivery names the run's tag {tag}"},
                     "checker": {"kind": "agent", "did": X["did"]}, "on_pass": "gate", "verdict_within_hours": 1}
        if not await _worker_agrees_first(rpc, parse, bag, outcomes, oid, agreement, W):
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, "the order holds a test the worker named, so the poster's own cannot be "
                                   "named or judged")
        ok, r = await ef.step(rpc, parse, AGREE, "2", {"ref": oid, "agreement": agreement, "agent_jwt": P["agent_jwt"]},
                              bag.developer_jwt, outcomes, timeout=30)
        if ok:
            problem = _agreed_problem(_d(r), oid, X["did"])
            _check(outcomes, AGREE, problem)
            read = _d((await _read(rpc, parse, bag, outcomes, oid)).get("agreement"))
            _check(outcomes, AGREE, None if read.get("agreement_digest") == _d(r).get("agreement_digest") else
                   f"the public read names agreement {read.get('agreement_digest')!r}, not the one agreed")
            if not problem:
                agreed = _d(r)
        if not agreed:
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, "no test was agreed for the order, so no verdict can be filed")
        await ef.refusal_step(rpc, parse, AGREE, "2", {"ref": oid, "agreement": agreement, "agent_jwt": P["agent_jwt"]},
                              bag.developer_jwt, outcomes, "a second test for an order that has one", codes=(409,), text="already_agreed")
        # the work: the worker bids, the poster awards, the worker delivers (staging, no rows)
        okb, body_b, _c = await rpc(BID, {"order_id": oid, "price": DUST, "agent_jwt": W["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30)
        bid_id = _d(parse(body_b)).get("bid_id") if okb else None
        oka = bid_id is not None and (await rpc(AWARD, {"order_id": oid, "bid_id": bid_id, "agent_jwt": P["agent_jwt"]},
                                                jwt=bag.developer_jwt, timeout=30))[0]   # the bid's id as its answer gives it (an integer)
        oks = oka and (await rpc(SUBMIT, {"order_id": oid, "deliverable_text": f"MCP tester deliverable {tag}",
                                          "agent_jwt": W["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30))[0]
        delivery = str(_d((await _read(rpc, parse, bag, outcomes, oid)).get("delivery")).get("digest") or "") if oks else ""
        if not delivery.startswith("sha256:"):
            return _unmeasured_all(outcomes, ACCEPTANCE_TOOLS, "the order could not be bid on, awarded and delivered, so there is no "
                                   "delivery to judge")
        if mode == "on":
            await ef.refusal_step(rpc, parse, VERIFY, "2", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": P["agent_jwt"]},
                                  bag.developer_jwt, outcomes, "a delivery whose agreed test has no verdict yet", codes=(409,),
                                  text="acceptance_verdict_required")
        if not await _worker_carries_verdicts(rpc, parse, bag, outcomes, oid, agreed, delivery, W, tag):
            return _unmeasured_all(outcomes, ((VERDICT, "2"),), "a verdict the worker carried stands on its delivery, so the "
                                   "checker's own cannot be filed")
        ok, r = await ef.step(rpc, parse, VERDICT, "2", {"ref": oid, "verdict": _signed(_verdict(agreed, delivery, "passed", tag), key),
                                                         "agent_jwt": X["agent_jwt"]}, bag.developer_jwt, outcomes, timeout=30)
        if ok:
            got = _d(r)
            _check(outcomes, VERDICT, None if got.get("outcome") == "passed" and str(got.get("verdict_digest") or "").startswith("sha256:")
                   else f"the answer reads outcome {got.get('outcome')!r} and digest {got.get('verdict_digest')!r}")
            held = [_d(_d(v).get("verdict")) for v in (await _read(rpc, parse, bag, outcomes, oid)).get("verdicts") or []]
            _check(outcomes, VERDICT, None if any(v.get("delivery_digest") == delivery and v.get("outcome") == "passed" for v in held)
                   else "the public read holds no passed verdict for the delivery standing")
            okv, body_v, code_v = await rpc(VERIFY, {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": P["agent_jwt"]},
                                            jwt=bag.developer_jwt, timeout=30)
            settled = _d(parse(body_v))
            if okv and settled.get("status") == "settled":
                fee = _money(settled.get("fee"))
            _check(outcomes, VERDICT, None if okv and settled.get("status") == "settled" else
                   f"the poster's verify after the passed verdict did not settle (HTTP {code_v}: {ef.said(settled)})")
    finally:
        if oid:
            st, fee_here = await _close_agreed_order(rpc, parse, bag, outcomes, oid, P, W, X, key, agreed, tag)
            fee = fee if fee is not None else fee_here
            bal["p1"] = await _guild_held(rpc, parse, P["did"], bag.developer_jwt)
            bal["w1"] = await _guild_held(rpc, parse, W["did"], W.get("owner_jwt") or "")
            d1, why_d1 = await _supply_delta(bag, parse) if d0 is not None else (None, why_d)
            why = (_money_problem(st, Decimal(DUST), fee, bal.get("p0"), bal.get("p1"), bal.get("w0"), bal.get("w1"))
                   or _delta_problem(d0, d1))
            ef.tool_row(ACCEPTANCE_CLOSED_ROW, outcomes, "2", not why, 200 if not why else 409, 0, why,
                        {"order": oid, "status": st, "fee": _fmt(fee), **{k: _fmt(v) for k, v in bal.items()},
                         "delta_before": d0, "delta_after": d1, **({"delta_unread": why_d1 or why_d} if d1 is None else {})})
        key = None
        await t.close()


# ── a quantum test named for an order ──────────────────────────────────────────────────────────────────────
QUANTUM_READ = "theprotocol_getQuantumAcceptance"
QUANTUM_TOOLS = ((QUANTUM_READ, "1"),)
QUANTUM_TEST = {"template": "answer-check/v1.0", "problem": "factorisation", "params": {"n": "15"}}   # rung 1: no rates
QUANTUM_CLOSED_ROW = "guild: the order with a quantum test is cancelled and its bounty is back with its poster"


def _quantum_problem(got: Dict[str, Any], oid: str, digest: str) -> Optional[str]:
    """What getQuantumAcceptance's answer gets wrong about the test named, or None."""
    if got.get("rail") != "guild_work_order" or got.get("ref") != oid:
        return f"the answer names rail {got.get('rail')!r} and ref {got.get('ref')!r}, not the order {oid}"
    if got.get("acceptance_digest") != digest:
        return f"the answer's digest is {got.get('acceptance_digest')!r}, not the one the agreement was recorded with"
    if got.get("template") != QUANTUM_TEST["template"]:
        return f"the answer reads template {got.get('template')!r}, not {QUANTUM_TEST['template']!r}"
    if _d(_d(got.get("agreement")).get("work")).get("ref") != oid:
        return "the recorded agreement does not name the order as the work it settles"
    if got.get("verdict") is not None:
        return "the answer holds a verdict, though nothing was handed in"
    return None


async def lifecycle_earn_quantum_acceptance(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """89-MT5: the poster of an open order of dust names a quantum test for it (POST /api/v1/quantum/acceptance; no tool
    does), getQuantumAcceptance reads it back, and the order is cancelled. Nothing moves but the bounty, into escrow and
    back."""
    staged, why, cfg = await _config(rpc, parse, bag)
    if _d(cfg.get("quantum_workloads")).get("status") not in ("shadow", "on"):
        return _unmeasured_all(outcomes, QUANTUM_TOOLS, "the target's registry-config states no quantum workloads "
                               "(QUANTUM_WORKLOADS_MODE off), so no quantum test can be agreed there")
    off = _guild_off(cfg)
    if off:
        return _unmeasured_all(outcomes, QUANTUM_TOOLS, off)
    if not staged:
        return _unmeasured_all(outcomes, QUANTUM_TOOLS, "a quantum test needs a Guild order whose bounty is escrowed, "
                               f"staged only where the target itself states 'sandbox': {why}")
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "quantum-acceptance")
    P: Dict[str, Any] = {}
    oid = ""
    try:
        P = await t.agent(_admin_dev(bag), "q-poster")
        if P.get("why"):
            return _unmeasured_all(outcomes, QUANTUM_TOOLS, f"no poster agent ({P['why']})")
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": P["did"], "amount": DUST, "reason": "admin_grant",
            "reference_id": f"mcp-quantum-{tag}"})
        if st != 200:
            return _unmeasured_all(outcomes, QUANTUM_TOOLS, f"the treasury could not fund the poster (HTTP {st}: "
                                   f"{ef.said(resp)})")
        ok, body, code = await rpc(POST, {"title": f"MCP tester quantum test {tag}", "bounty": DUST,
                                          "required_skills": _FIXTURE_TAGS, "agent_jwt": P["agent_jwt"]},
                                   jwt=bag.developer_jwt, timeout=30)
        oid = str(_d(parse(body)).get("order_id") or "") if ok else ""
        if not oid:
            return _unmeasured_all(outcomes, QUANTUM_TOOLS, f"no order could be posted (HTTP {code}: "
                                   f"{ef.said(_d(parse(body)))})")
        st, agreed = await _rest(bag, parse, "POST", "/api/v1/quantum/acceptance",
                                 {"rail": "guild_work_order", "ref": oid, "agreement": QUANTUM_TEST},
                                 as_jwt=P["agent_jwt"])
        digest = str(_d(agreed).get("acceptance_digest") or "")
        if st not in (200, 201) or not digest.startswith("sha256:"):
            return _unmeasured_all(outcomes, QUANTUM_TOOLS, f"no quantum test could be agreed for the run's own order "
                                   f"(HTTP {st}: {ef.said(_d(agreed))})")
        ok, got = await ef.step(rpc, parse, QUANTUM_READ, "1", {"rail": "guild_work_order", "ref": oid},
                                bag.developer_jwt, outcomes, timeout=30)
        if ok:
            _check(outcomes, QUANTUM_READ, _quantum_problem(_d(got), oid, digest))
    finally:
        if oid:
            gone, status = await _cancel_order(rpc, parse, bag, oid, P.get("agent_jwt") or "")
            ef.tool_row(QUANTUM_CLOSED_ROW, outcomes, "1", gone, 200 if gone else 409, 0,
                        None if gone else f"the run's own order reads {status} after its cancel",
                        {"order": oid, "status": status})
        await t.close()


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_agent_workflows", "makes": True, "runner": lifecycle_earn_agent_workflows},
    {"name": "earn_acceptance_tests", "makes": True, "runner": lifecycle_earn_acceptance_tests},
    {"name": "earn_quantum_acceptance", "makes": True, "runner": lifecycle_earn_quantum_acceptance},
]
