"""§MCPTEST30 (V0636): the federation tools on peers and an invitation the run made (agentvault2-aa; step 2 of
sessionlogs2026/BACKLOG_2026-10-19_MCP_REFUSAL_ONLY_PASSES.md).

On V0635 each of these passed on one refusal: 404 for peer 999999. Here a throwaway developer registers two fixture
peers on the reserved `.theprotocol.test` host (no registry ever dials it), and the run drives them through every
state its tools change, each step read back:

  peer A   createFederationPeer (PENDING_APPROVAL), updateFederationPeer (the description), approvePeerRegistry
           (ACTIVE; getFederationPeerByID, the public read, now answers), getFederationRegistryHealthProfile,
           pollPeerComplianceNow, updatePeerSlashConfig (read back by getPeerSlashConfig, then off again and read back),
           deactivatePeerRegistry (INACTIVE), reactivatePeerRegistry (ACTIVE: its TEG partner registered, and removed
           again by the deactivation that follows, since agentvault2-5b's 2026-10-18 fix), deleteFederationPeerSelf by
           its owner last (INACTIVE again, for good: a deactivated peer is never deleted, the card fan-out would add
           its name back)
  peer B   rejectPeerRegistry (REJECTED)
  invite   createFrameInvitation naming a trust domain that does not exist and the frame's own bundle endpoint (the
           intake probes the endpoint, so it must answer); rejectFrameInvitation (rejected; a second reject is 409)
  mode     setFederationComplianceEnforcementMode writes the mode it reads back unchanged
  probe    probeTopologyPeer on a real active peer of the frame (it GETs the peer's health and writes nothing; the
           fixture's reserved host is unreachable by design)

Not here, each for its own reason: quarantineRegistry and liftQuarantine (a quarantine sends a critical push to the
frame's operators, and the frame's roll drivers refuse while a registry is quarantined), blacklistRegistry
(irreversible from the API), revokeFrame (it ends a federated frame's trust), approveFrameInvitation,
finalizeRetryFrameInvitation and finalizeFrameInvitation (an approval federates the frame's SPIRE server with the
inviter's trust domain), completeAdmission (an admission exists only through federationRequestAdmission, which the
tester never invokes) and resyncFrameEventStore (a federated frame's ledger only). (90-TL, V0691: the tools of the
peer-to-peer routes, federationSlashRequest, federationSlashConfirmation, federationCliAudit and
getFederationSyncStatusDev, left the list.)
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, by_another, effect, effect_name, effect_unmeasured, ensure_asked, lc, not_reached, refusal_step, said, step,
)

logger = logging.getLogger(__name__)

ADMIN = "admin"
# V0679 79-TH2: the admin peer list's route and its own page ceiling (limit le=1000); the read pages until it holds the list's total
PEER_LIST = "/api/v1/admin/federation/peers/all"
PEER_PAGE = 1000
PEER_MAX_PAGES = 50
DEV_TOOLS = ("theprotocol_createFederationPeer", "theprotocol_updateFederationPeer", "theprotocol_getFederationPeerByID",
             "theprotocol_getFederationRegistryHealthProfile", "theprotocol_updatePeerSlashConfig",
             "theprotocol_deleteFederationPeerSelf", "theprotocol_createFrameInvitation")
ADMIN_TOOLS = ("theprotocol_approvePeerRegistry", "theprotocol_probeTopologyPeer", "theprotocol_pollPeerComplianceNow",
               "theprotocol_deactivatePeerRegistry", "theprotocol_reactivatePeerRegistry",
               "theprotocol_rejectPeerRegistry", "theprotocol_rejectFrameInvitation",
               "theprotocol_setFederationComplianceEnforcementMode")


async def _admin_read(bag: Any, parse: Any, tool: str, args: Dict[str, Any]) -> Tuple[bool, Any, str]:
    rpc_admin = getattr(bag, "rpc_admin", None)
    if rpc_admin is None:
        return False, {}, ""
    ok, body, code = await rpc_admin(tool, args, jwt=bag.developer_jwt, timeout=30)
    inner = parse(body) if isinstance(body, dict) else {}
    return bool(ok), inner, str(code)


def _bug(outcomes: Dict[str, dict], name: str, why: str, tier: str = "admin_effect") -> None:
    lc()._bugfind(outcomes, name, tier, why)


def _passed(outcomes: Dict[str, dict], name: str) -> bool:
    row = outcomes.get(name)
    return bool(row and row.get("healthy"))


def _status_is(*want: str):
    def check(a: Dict[str, Any]) -> Optional[str]:
        return None if str(a.get("status") or "").upper() in want else f"the answer reads status={a.get('status')!r}"
    return check


def _peer_rows(v: Any) -> List[Dict[str, Any]]:
    if isinstance(v, list):
        return [r for r in v if isinstance(r, dict)]
    if isinstance(v, dict):
        for k in ("items", "peers", "registries", "results"):
            if isinstance(v.get(k), list):
                return [r for r in v[k] if isinstance(r, dict)]
    return []


async def _all_peers(bag: Any, parse: Any) -> Tuple[List[Dict[str, Any]], str]:
    """Every peer the admin list holds, and a sentence when the read is short of the list's own total ("" when it is whole).

    V0679 79-TH2: getAllFederationPeersAdmin sends no skip or limit, so it answers the route's first page of 100; with 108 peers on
    sbx-alpha the newest fixture read as None and a correct reject read red. The read goes to the route itself through
    adminRequest, page by page, until it holds the total the route counts. The route pages with no ORDER BY, so a read across pages
    is checked against that total and says so when it fell short, never reading a peer it missed as a missing peer."""
    by_id: Dict[str, Dict[str, Any]] = {}
    total: Optional[int] = None
    skip = 0
    for _ in range(PEER_MAX_PAGES):
        ok, ans, code = await _admin_read(bag, parse, "theprotocol_adminRequest",
                                          {"method": "GET", "endpoint": PEER_LIST, "params": {"skip": skip, "limit": PEER_PAGE}})
        resp = ans.get("response") if isinstance(ans, dict) else None
        st = ans.get("status_code") if isinstance(ans, dict) else None
        if not ok or not isinstance(resp, dict) or str(st) != "200":
            if skip == 0:
                return await _first_page(bag, parse, f"adminRequest read the list with HTTP {st or code}")
            return list(by_id.values()), f"the admin peer list could not be read past offset {skip} (HTTP {st or code})"
        page = _peer_rows(resp)
        t = (resp.get("pagination") or {}).get("total_items")
        if isinstance(t, int):
            total = t
        for r in page:
            by_id[str(r.get("id"))] = r
        skip += len(page)
        if not page or (total is not None and skip >= total):
            break
    rows = list(by_id.values())
    if total is not None and len(rows) < total:
        return rows, f"the admin peer list read {len(rows)} of the {total} peers it holds (the route pages with no order)"
    return rows, ""


async def _first_page(bag: Any, parse: Any, why: str) -> Tuple[List[Dict[str, Any]], str]:
    """getAllFederationPeersAdmin's one page, when the route itself could not be read: whole only if it holds every peer."""
    ok, ans, code = await _admin_read(bag, parse, "theprotocol_getAllFederationPeersAdmin", {})
    rows = _peer_rows(ans)
    total = ((ans.get("pagination") or {}).get("total_items") if isinstance(ans, dict) else None)
    if not ok:
        return [], f"{why}, and getAllFederationPeersAdmin with HTTP {code}"
    if isinstance(total, int) and len(rows) < total:
        return rows, f"{why}; getAllFederationPeersAdmin read its first page, {len(rows)} of the {total} peers"
    return rows, ""


async def _peer_status(bag: Any, parse: Any, pid: int) -> Tuple[Optional[str], str]:
    """(the status the admin peer list reads for peer `pid`, "") or (None, why it was not read): the list holds every state."""
    rows, why = await _all_peers(bag, parse)
    for r in rows:
        if str(r.get("id")) == str(pid):
            return str(r.get("status") or ""), ""
    return None, why or f"peer {pid} is not among the {len(rows)} peers the admin list holds"


async def _admin_status(bag: Any, parse: Any, pid: int) -> Optional[str]:
    """The status the admin peer list reads for peer `pid` (it lists every state; the public read only ACTIVE)."""
    return (await _peer_status(bag, parse, pid))[0]


async def _shows(bag: Any, parse: Any, outcomes: Dict[str, dict], tool: str, pid: int, want: str) -> None:
    if not _passed(outcomes, effect_name(tool)):
        return
    st, why = await _peer_status(bag, parse, pid)
    if st != want:
        _bug(outcomes, effect_name(tool), f"{tool.replace('theprotocol_', '')}: the admin peer list reads peer {pid} as "
                                          f"{st!r} afterwards, not {want!r}" + (f" ({why})" if why else ""))


def _registered(answer: Any, pid: int, want: Dict[str, str]) -> Optional[str]:
    """What the owner's own list of registrations (GET /federation/peers/my/registrations, every state) reads for peer `pid`
    against what was sent, or None when it reads that."""
    items = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return f"getMyFederationRegistrations names no items ({sorted(answer)[:5] if isinstance(answer, dict) else answer!r})"
    row = next((p for p in items if isinstance(p, dict) and p.get("id") == pid), None)
    if row is None:
        return f"its owner's registrations do not list peer {pid} ({len(items)} listed)"
    for key, value in want.items():
        got = row.get(key)
        same = (str(got or "").upper() == value.upper()) if key == "status" else (str(got or "").rstrip("/") == value.rstrip("/"))
        if not same:
            return f"its owner's registrations read peer {pid} with {key}={got!r}, not {value!r}"
    return None


async def _registrations_show(rpc: Any, parse: Any, outcomes: Dict[str, dict], jwt: str, pid: int, sent: Dict[str, Any],
                              new_desc: str) -> None:
    """90-MX: the registration and its update, read back through the owner's own list before the approval changes the status:
    the new peer pending with the name and address sent (createFederationPeer's row), then the new description
    (updateFederationPeer's row)."""
    await step(rpc, parse, "theprotocol_getMyFederationRegistrations", "3", {}, jwt, outcomes,
               verify_against="theprotocol_createFederationPeer",
               verify_against_check=lambda a: _registered(a, pid, {"status": "PENDING_APPROVAL", "name": sent["name"],
                                                                   "base_url": sent["base_url"]}))
    await step(rpc, parse, "theprotocol_getMyFederationRegistrations", "3", {}, jwt, outcomes,
               verify_against="theprotocol_updateFederationPeer",
               verify_against_check=lambda a: _registered(a, pid, {"description": new_desc}))


# 91-MT group 4: a second developer of the run's own on the owner's pending peer (routers/federation_peers, 403 each)
NOT_YOURS_UPDATE = "You can only update peer registries you own"
NOT_YOURS_RETIRE = "You can only deactivate peer registries you own"
ON_ANOTHERS_PEER = "on another developer's peer"
PEER_WHO = ("theprotocol_updateFederationPeer", "theprotocol_deleteFederationPeerSelf")


async def _peer_by_another(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], jwt: str, pid: int,
                           desc: str) -> bool:
    """91-MT group 4: a second developer of the run's own changes the description of the owner's pending peer, then retires
    it: 403 each, with the route's words, and the owner's own registrations read the peer pending with its description right
    after. Returns whether the owner's own retirement is still judged (False where the other one's went through)."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)
    t = Throwaways(rpc, parse, bag, "federation-other")
    try:
        other = await t.developer("peer-other")

        def reads(want: Dict[str, str]):
            async def stands() -> Optional[bool]:
                ok, body, _code = await rpc("theprotocol_getMyFederationRegistrations", {}, jwt=jwt, timeout=30)
                answer = parse(body) if ok else None
                if not isinstance(answer, dict) or not isinstance(answer.get("items"), list):
                    return None
                return _registered(answer, pid, want) is None
            return stands
        # each row reads what its own call would change: the description, then the status
        await by_another(rpc, parse, outcomes, "theprotocol_updateFederationPeer",
                         {"peer_id": str(pid), "updates": {"description": "The MCP tester: not this developer's to change."}},
                         other, MAY_NOT, NOT_YOURS_UPDATE, reads({"description": desc}), what=ON_ANOTHERS_PEER)
        return await by_another(rpc, parse, outcomes, "theprotocol_deleteFederationPeerSelf", {"peer_id": str(pid)},
                                other, MAY_NOT, NOT_YOURS_RETIRE, reads({"status": "PENDING_APPROVAL"}),
                                what=ON_ANOTHERS_PEER)
    finally:
        await t.close()


def _fixture(tag: str) -> Dict[str, Any]:
    return {"name": f"MCP fixture partner {tag}", "base_url": f"https://mcp-fixture-{tag}.theprotocol.test",
            "description": "The MCP tester's fixture peer: a reserved host no registry dials, retired after its run.",
            "admin_contact_email": "mcp-fixture-partner@throwaway-pl.example.com",
            "discovery_auth_info": {"type": "api_key", "api_key_header_name": "X-API-Key"}}


async def lifecycle_earn_federation(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The federation tools on two fixture peers and one invitation of the run's own (the module docstring)."""
    if getattr(bag, "rpc_admin", None) is None:
        for tool in ADMIN_TOOLS:
            effect_unmeasured(outcomes, tool, "this flow carries no admin bridge (bag.rpc_admin)")
        ensure_asked(outcomes, PEER_WHO, ON_ANOTHERS_PEER, why="this flow carries no admin bridge, so it registers no peer")
        return
    t = Throwaways(rpc, parse, bag, "federation")
    try:
        owner = await t.developer("peer-owner")
        for part, tools in ((_peer_a, DEV_TOOLS[:6] + ADMIN_TOOLS[:5]), (_peer_b, ADMIN_TOOLS[5:6]),
                            (_invitation, DEV_TOOLS[6:7] + ADMIN_TOOLS[6:7]), (_mode, ADMIN_TOOLS[7:8])):
            try:
                await part(rpc, parse, bag, outcomes, owner)
            except Exception as e:                                     # noqa: BLE001
                why = f"the lifecycle raised {type(e).__name__}: {str(e)[:160]} before it reached this tool"
                for tool in tools:
                    if tool in ADMIN_TOOLS and effect_name(tool) not in outcomes:
                        effect_unmeasured(outcomes, tool, why)
                    elif tool in DEV_TOOLS and tool not in outcomes:
                        outcomes[tool] = lc()._not_measured(tool, "3", f"NOT MEASURED: {why}")
    finally:
        ensure_asked(outcomes, PEER_WHO, ON_ANOTHERS_PEER)
        await t.close()


async def _peer_a(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], owner: Dict[str, Any]) -> None:
    jwt = owner.get("access_token")
    if not jwt:
        for tool in DEV_TOOLS[:6]:
            outcomes[tool] = lc()._not_measured(tool, "3", f"NOT MEASURED: no developer of the run's own to register a "
                                                           f"fixture peer: {owner.get('why')}")
        for tool in ADMIN_TOOLS[:5]:
            effect_unmeasured(outcomes, tool, "no fixture peer of the run's own")
        return
    tag = f"{int(time.time())}-{secrets.token_hex(2)}"
    sent = _fixture(tag)
    ok, made = await step(rpc, parse, "theprotocol_createFederationPeer", "3", {"peer_data": sent}, jwt, outcomes)
    pid = made.get("id") if ok and isinstance(made, dict) else None
    if not isinstance(pid, int):
        if ok:
            _bug(outcomes, "theprotocol_createFederationPeer", "createFederationPeer answered 2xx without an id", "3")
        for tool in ADMIN_TOOLS[:5]:
            effect_unmeasured(outcomes, tool, "no fixture peer of the run's own could be registered")
        return
    if str(made.get("status") or "").upper() != "PENDING_APPROVAL":
        _bug(outcomes, "theprotocol_createFederationPeer",
             f"a new peer reads status={made.get('status')!r}, not PENDING_APPROVAL", "3")
    new_desc = f"The MCP tester's fixture peer {tag}, updated by its owner."
    ok, ans = await step(rpc, parse, "theprotocol_updateFederationPeer", "3",
                         {"peer_id": str(pid), "updates": {"description": new_desc}}, jwt, outcomes)
    if ok and ans.get("description") != new_desc:
        _bug(outcomes, "theprotocol_updateFederationPeer", "the answer does not carry the new description", "3")
    await _registrations_show(rpc, parse, outcomes, jwt, pid, sent, new_desc)
    retire_judged = await _peer_by_another(rpc, parse, bag, outcomes, jwt, pid, new_desc)
    tool = "theprotocol_approvePeerRegistry"
    ok, _ = await effect(bag, parse, tool, {"peer_id": str(pid)}, outcomes, check=_status_is("ACTIVE"))
    if ok:
        await step(rpc, parse, "theprotocol_getFederationPeerByID", "3", {"peer_id": str(pid)}, jwt, outcomes,
                   verify_against=effect_name(tool),
                   verify_against_check=lambda a: None if str(a.get("status") or "").upper() == "ACTIVE"
                   else f"getFederationPeerByID reads status={a.get('status')!r} after the approval")
        await step(rpc, parse, "theprotocol_getFederationRegistryHealthProfile", "3",
                   {"peer_id_or_name": str(pid)}, jwt, outcomes)
        await _probe_real_peer(bag, parse, outcomes)
        ok_p, ans_p = await effect(bag, parse, "theprotocol_pollPeerComplianceNow", {"peer_id": str(pid)}, outcomes)
        if not ok_p and "compliance record" in said(ans_p).lower():
            effect_unmeasured(outcomes, "theprotocol_pollPeerComplianceNow",
                              "an approved peer of the run's own has no compliance record to poll (one is made only "
                              "by an admission)")
        await _slash_config(rpc, parse, bag, outcomes, pid)
        tool = "theprotocol_deactivatePeerRegistry"
        await effect(bag, parse, tool, {"peer_id": str(pid)}, outcomes, check=_status_is("INACTIVE"))
        await _shows(bag, parse, outcomes, tool, pid, "INACTIVE")
        tool = "theprotocol_reactivatePeerRegistry"
        ok_r, _ = await effect(bag, parse, tool, {"peer_id": str(pid)}, outcomes, check=_status_is("ACTIVE"))
        await _shows(bag, parse, outcomes, tool, pid, "ACTIVE")
    else:
        for t2 in ("theprotocol_probeTopologyPeer", "theprotocol_pollPeerComplianceNow",
                   "theprotocol_deactivatePeerRegistry", "theprotocol_reactivatePeerRegistry"):
            effect_unmeasured(outcomes, t2, "the fixture peer of the run's own was not approved")
    # its owner retires it, for good, whatever state the steps above left
    ok, _ = await step(rpc, parse, "theprotocol_deleteFederationPeerSelf", "3", {"peer_id": str(pid)}, jwt, outcomes)
    if not retire_judged:                   # 91-MT group 4: the other developer's retirement went through first
        not_reached(outcomes, "theprotocol_deleteFederationPeerSelf", ON_ANOTHERS_PEER)
    elif ok:
        st = await _admin_status(bag, parse, pid)
        if st not in ("INACTIVE", None):
            _bug(outcomes, "theprotocol_deleteFederationPeerSelf",
                 f"the admin peer list reads peer {pid} as {st!r} after its owner retired it", "3")
    else:
        # never leave a fixture ACTIVE: an administrator retires it
        await _admin_read(bag, parse, "theprotocol_deactivatePeerRegistry", {"peer_id": str(pid)})


#: 90-MV: what the slash row writes, and what it puts back while the fixture is still ACTIVE
SLASH_ON = {"auto_slash_enabled": True, "auto_slash_max_avt": 1}
SLASH_OFF = {"auto_slash_enabled": False, "auto_slash_max_avt": 0}


async def _slash_row(rpc: Any, parse: Any, bag: Any, pid: int) -> Tuple[Optional[Dict[str, Any]], str]:
    """The fixture's row in getPeerSlashConfig (it lists ACTIVE peers only), or None and why it could not be read."""
    ok, body, code = await rpc("theprotocol_getPeerSlashConfig", {}, jwt=bag.developer_jwt, timeout=20)
    if not ok:
        return None, f"getPeerSlashConfig could not be read afterwards (HTTP {code})"
    rows = _peer_rows(parse(body) if isinstance(body, dict) else {})
    return next((r for r in rows if str(r.get("peer_id") or r.get("id")) == str(pid)), None), ""


def _slash_reads(mine: Optional[Dict[str, Any]], want: Dict[str, Any]) -> Optional[str]:
    """None when the row reads the config `want`, else what it reads."""
    if mine is not None and mine.get("auto_slash_enabled") is want["auto_slash_enabled"] \
            and _num(mine.get("auto_slash_max_avt")) == float(want["auto_slash_max_avt"]):
        return None
    return f"enabled={(mine or {}).get('auto_slash_enabled')!r} max={(mine or {}).get('auto_slash_max_avt')!r}"


async def _slash_off_quietly(rpc: Any, bag: Any, pid: int) -> None:
    """The fixture's automatic setting off, on any early end of the slash row: said when it fails, never raised."""
    try:
        ok, _body, code = await rpc("theprotocol_updatePeerSlashConfig", {"peer_id": str(pid), "config": dict(SLASH_OFF)},
                                    jwt=bag.developer_jwt, timeout=20)
    except Exception as e:                                             # noqa: BLE001 - said, never raised
        ok, code = False, type(e).__name__
    if not ok:
        logger.warning("[MCP-fixture] fixture peer %s keeps its automatic setting on (HTTP %s)", pid, code)


async def _slash_config(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], pid: int) -> None:
    """The slash row on the fixture while it is ACTIVE: switched on and read back, then off again and read back by the same
    read (90-MV). The switches page lists every peer that is ACTIVE or has the setting on (services/switch_tree.py,
    auto_slash_rows), and the fixture stays INACTIVE for good afterwards, so a setting left on was one row more on that page
    after every run. The finally switches it off on any early end too, a lost answer to the first write included."""
    tool = "theprotocol_updatePeerSlashConfig"
    off = False
    try:
        ok, _ = await step(rpc, parse, tool, "3", {"peer_id": str(pid), "config": dict(SLASH_ON)}, bag.developer_jwt, outcomes)
        if not ok:
            return
        mine, why = await _slash_row(rpc, parse, bag, pid)
        reads = why or _slash_reads(mine, SLASH_ON)
        if reads:
            _bug(outcomes, tool, why or f"getPeerSlashConfig reads the fixture's config as {reads}", "3")
        ok_off, _body, code = await rpc(tool, {"peer_id": str(pid), "config": dict(SLASH_OFF)}, jwt=bag.developer_jwt, timeout=20)
        if not ok_off:
            _bug(outcomes, tool, f"switching the fixture's automatic setting off again answered HTTP {code}", "3")
            return
        off = True
        mine, why = await _slash_row(rpc, parse, bag, pid)
        after = why or _slash_reads(mine, SLASH_OFF)
        if after:
            _bug(outcomes, tool, why or f"switched off again, getPeerSlashConfig reads the fixture's config as {after}", "3")
    finally:
        if not off:
            await _slash_off_quietly(rpc, bag, pid)


def _num(v: Any) -> Optional[float]:
    """A Numeric column answers as a decimal string ("1.00000000"); None when it is no number."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


async def _probe_real_peer(bag: Any, parse: Any, outcomes: Dict[str, dict]) -> None:
    """probeTopologyPeer GETs a peer's health endpoints and writes nothing, so it probes a real active peer of the
    frame: a fixture on the reserved host answers {"ok": false} (unreachable), which measures nothing."""
    tool = "theprotocol_probeTopologyPeer"
    rows, why = await _all_peers(bag, parse)
    real = [r for r in rows if str(r.get("status") or "").upper() == "ACTIVE" and isinstance(r.get("id"), int)
            and not str(r.get("base_url") or "").rstrip("/").endswith(".theprotocol.test")]
    if not real:
        effect_unmeasured(outcomes, tool, "this frame has no active peer of its own to probe" + (f" ({why})" if why else ""))
        return
    frames = [r for r in real if r.get("peer_type") == "frame"] or real
    await effect(bag, parse, tool, {"peer_id": str(frames[0]["id"])}, outcomes,
                 check=lambda a: None if a.get("ok") is True else f"the probe reads ok={a.get('ok')!r}")


async def _peer_b(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], owner: Dict[str, Any]) -> None:
    tool = "theprotocol_rejectPeerRegistry"
    jwt = owner.get("access_token")
    if not jwt:
        effect_unmeasured(outcomes, tool, "no developer of the run's own to register a fixture peer")
        return
    tag = f"{int(time.time())}-{secrets.token_hex(2)}b"
    ok, body, code = await rpc("theprotocol_createFederationPeer", {"peer_data": _fixture(tag)}, jwt=jwt, timeout=30)
    made = parse(body) if isinstance(body, dict) else {}
    pid = made.get("id") if ok and isinstance(made, dict) else None
    if not isinstance(pid, int):
        effect_unmeasured(outcomes, tool, f"no second fixture peer could be registered (HTTP {code})")
        return
    try:
        await effect(bag, parse, tool, {"peer_id": str(pid)}, outcomes, check=_status_is("REJECTED"))
        await _shows(bag, parse, outcomes, tool, pid, "REJECTED")
        await refusal_step(bag.rpc_admin, parse, tool, ADMIN, {"peer_id": str(pid)}, bag.developer_jwt, outcomes,
                           "a peer already rejected", codes=(400,), text="Cannot reject")
    finally:
        await _retire(rpc, pid, jwt)


async def _retire(rpc: Any, pid: int, jwt: str) -> None:
    """V0679 79-TH2: the fixture's owner retires it, whatever state the steps left (REJECTED is no state an administrator can
    deactivate from): the owner's own rail sets INACTIVE and deletes nothing. Before, every sweep left its rejected fixture
    REJECTED for good (sbx-alpha held 108 peers on 2026-11-28, two more each sweep)."""
    try:
        ok, _body, code = await rpc("theprotocol_deleteFederationPeerSelf", {"peer_id": str(pid)}, jwt=jwt, timeout=30)
    except Exception as e:                                             # noqa: BLE001 - a retire that fails is said, never raised
        ok, code = False, type(e).__name__
    if not ok:
        logger.warning("[MCP-fixture] fixture peer %s was not retired by its owner (HTTP %s): it stays in its last state", pid, code)


def _find(obj: Any, key: str) -> Optional[Any]:
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            hit = _find(v, key)
            if hit is not None:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _find(v, key)
            if hit is not None:
                return hit
    return None


CARD_PATH = "/.well-known/registry-card.json"
PUBLIC_PORT = 443


def _public_card_url(base_url: str) -> str:
    """89-IA: a peer's card at the PUBLIC address of its host. A peer row's base_url can be the federation door (:8443),
    whose certificate no public authority signed: a plain client refuses it, and the card is public on the same host."""
    host = urlsplit(base_url).hostname or ""
    host = f"[{host}]" if ":" in host else host
    return f"https://{host}{'' if PUBLIC_PORT == 443 else f':{PUBLIC_PORT}'}{CARD_PATH}"


async def _card_of(base_url: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """V0688 87-FU: a peer's public card and what the read answered, naming the address; (None, why) when it cannot be
    read (the caller says so). Certificates are checked as any client checks them."""
    import httpx
    url = _public_card_url(base_url)
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as c:
            r = await c.get(url)
        card = r.json() if r.status_code == 200 else None
    except Exception as e:                                             # noqa: BLE001 - an unreadable card is said, never raised
        return None, f"{url}: {type(e).__name__}: {str(e)[:120]}"
    if not isinstance(card, dict):
        return None, f"{url}: HTTP {r.status_code}, no card"
    return card, f"{url}: HTTP 200"


async def _bundle_address(bag: Any, parse: Any, own: str, card_of: Any = None) -> Tuple[str, str]:
    """V0688 87-FU: the bundle address the invitation names, and a sentence saying which one it is.

    An invitation carries the SENDER's bundle address and the receiving network dials it. The tester sends a network its own address, and a
    registry whose way out runs over the same bridge as its own published port cannot dial that (the partner, the pairs, EU, ASIA, sbx-beta:
    the host drops the packet), so the one row failed there. A registry with an active peer asks that peer's address, read from the peer's
    own card, which it can dial; its own only when it has no active peer, or none whose card can be read (the row says so)."""
    card_of = card_of or _card_of
    rows, why = await _all_peers(bag, parse)
    tried: List[str] = []
    real = [r for r in rows if str(r.get("status") or "").upper() == "ACTIVE" and isinstance(r.get("id"), int)
            and str(r.get("base_url") or "").startswith("https://")
            and not str(r.get("base_url") or "").rstrip("/").endswith(".theprotocol.test")]
    if not real:
        return own, "this frame's own: it has no active peer" + (f" ({why})" if why else "")
    for r in [x for x in real if x.get("peer_type") == "frame"] + [x for x in real if x.get("peer_type") != "frame"]:
        card, answered = await card_of(str(r["base_url"]))
        theirs = _find(card, "spire_bundle_endpoint") if card else None
        if isinstance(theirs, str) and theirs.startswith("https://"):
            return theirs, f"the active peer {r.get('name') or r.get('id')}'s, read from its card"
        tried.append(f"{answered}, its card names no https bundle address" if card else answered)
    return own, (f"this frame's own: the card of none of its {len(real)} active peers could be read "
                 f"({'; '.join(tried[:6])})")


# 90-MT (point 5): the probe's own words when it could not reach the address at all (services/frame_trust_manager.py
# probe_bundle_endpoint, through routers/frame_invitations.py as a federation admin sees them)
_PROBE_UNREACHED = ("Timed out connecting to", "Connection failed:")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _container_address(url: str) -> Optional[str]:
    """90-MT: a network on this same host reached by its SPIRE server's container name, as the standup's federate step
    names it (scripts/hetzner_demo/standup_federate.py invitation_bundle_url): https://<the host's first label>-spire-server:8443/.
    A container does not reach a published port on its own host (the hairpin), so a fresh pair's public bundle address
    times out from inside (V0689's pair, 2026-12-27: nt261227x1b...:9115). None for an IP or a name without a domain."""
    host = (urlsplit(url).hostname or "").lower()
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    label = host.split(".")[0]
    if "." not in host or not _LABEL.fullmatch(label):
        return None
    return f"https://{label}-spire-server:8443/"


def _words(row: Any, answer: Any) -> str:
    """What a refused step said: its row's reason and the tool's answer, as one text."""
    parts = [str((row or {}).get(k) or "") for k in ("fail_reason", "response_excerpt", "error")] if isinstance(row, dict) else []
    try:
        parts.append(json.dumps(answer, default=str) if answer else "")
    except (TypeError, ValueError):
        parts.append(str(answer))
    return " ".join(p for p in parts if p)


async def _invitation(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], owner: Dict[str, Any]) -> None:
    create, reject = "theprotocol_createFrameInvitation", "theprotocol_rejectFrameInvitation"
    ok, body, code = await rpc("theprotocol_getRegistryCard", {}, jwt=bag.developer_jwt, timeout=20)
    own = _find(parse(body) if isinstance(body, dict) else {}, "spire_bundle_endpoint") if ok else None
    if not (isinstance(own, str) and own.startswith("https://")):
        why = "this frame's card names no https SPIRE bundle endpoint, which an invitation's intake probes"
        outcomes[create] = lc()._not_measured(create, "3", f"NOT MEASURED: {why}")
        effect_unmeasured(outcomes, reject, why)
        return
    endpoint, which = await _bundle_address(bag, parse, own)
    tag = f"{int(time.time())}{secrets.token_hex(2)}"
    args = {
        "trust_domain": f"mcp-fixture-{tag}.invalid", "bundle_endpoint_url": endpoint,
        "federation_endpoint_url": f"https://mcp-fixture-{tag}.theprotocol.test",
        "name": f"MCP fixture frame {tag}", "contact_email": "mcp-fixture-frame@throwaway-pl.example.com",
        "initiator_nonce": secrets.token_hex(16),
        "description": "The MCP tester's invitation: a trust domain that does not exist, rejected at once."}
    ok, inv = await step(rpc, parse, create, "3", args, bag.developer_jwt, outcomes)
    row = outcomes.get(create)
    said = _words(row, inv) if not ok else ""
    alt = _container_address(endpoint) if "Bundle endpoint probe failed" in said and any(
        m in said for m in _PROBE_UNREACHED) else None
    if alt and alt != endpoint:
        # 90-MT (point 5): the address did not answer from inside this host; the same network's SPIRE server by its container
        # name is asked once more. Refused again, the first refusal stays the row's, and the second try is written beside it.
        first = dict(row) if isinstance(row, dict) else None
        ok, inv = await step(rpc, parse, create, "3", {**args, "bundle_endpoint_url": alt,
                                                       "initiator_nonce": secrets.token_hex(16)}, bag.developer_jwt, outcomes)
        if ok:
            which = (f"{which}; it did not answer from inside this host ({said[:160]}), so its SPIRE server by its container "
                     f"name, {alt}, as the standup's federate step names it")
        else:
            again = _words(outcomes.get(create), inv)
            if first is not None:
                outcomes[create] = first
            if isinstance(outcomes.get(create), dict):
                outcomes[create]["args_used"] = {**(outcomes[create].get("args_used") or {}),
                                                 "bundle_address_retry": f"{alt}, refused too: {again[:200]}"}
        row = outcomes.get(create)
    if isinstance(row, dict):
        # the row says which address was asked: a refusal of a wrong or dead address stays a refusal, and a reader of the run sees whose it was
        row["args_used"] = {**(row.get("args_used") or {}), "bundle_address_asked": which}
    iid = (inv.get("id") or inv.get("invitation_id")) if ok and isinstance(inv, dict) else None
    if not iid:
        effect_unmeasured(outcomes, reject, "no invitation of the run's own could be made")
        return
    ok, _ = await effect(bag, parse, reject, {"invitation_id": str(iid), "reason": "MCP tester: its own invitation"},
                         outcomes, check=lambda a: None if str(a.get("status") or "rejected").lower() == "rejected"
                         else f"the answer reads status={a.get('status')!r}")
    if ok:
        ok2, now, code2 = await _admin_read(bag, parse, "theprotocol_getAdminFrameInvitation",
                                            {"invitation_id": str(iid)})
        if not ok2 or str(now.get("status") or "").lower() != "rejected":
            _bug(outcomes, effect_name(reject), f"rejectFrameInvitation: the invitation reads "
                                                f"{now.get('status') if ok2 else 'unreadable (HTTP ' + code2 + ')'} "
                                                f"afterwards")
        await refusal_step(bag.rpc_admin, parse, reject, ADMIN,
                           {"invitation_id": str(iid), "reason": "MCP tester: a second reject"},
                           bag.developer_jwt, outcomes, "an invitation already rejected", codes=(409,),
                           text="Cannot reject")


async def _mode(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], owner: Dict[str, Any]) -> None:
    tool = "theprotocol_setFederationComplianceEnforcementMode"
    ok, ans, code = await _admin_read(bag, parse, "theprotocol_getFederationComplianceEnforcementMode", {})
    mode = ans.get("mode") if ok and isinstance(ans, dict) else None
    if mode not in ("off", "dry_run", "enforcing"):
        effect_unmeasured(outcomes, tool, f"the frame's compliance enforcement mode could not be read (HTTP {code}), "
                                          f"so it is not written back")
        return
    await effect(bag, parse, tool, {"mode": mode, "reason": "MCP tester: the mode written back unchanged"}, outcomes)
    if _passed(outcomes, effect_name(tool)):
        ok2, now, _c = await _admin_read(bag, parse, "theprotocol_getFederationComplianceEnforcementMode", {})
        if not ok2 or now.get("mode") != mode:
            _bug(outcomes, effect_name(tool), f"setFederationComplianceEnforcementMode: the mode reads "
                                              f"{now.get('mode') if ok2 else '?'} after it was written back as {mode}")


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_federation", "makes": True, "runner": lifecycle_earn_federation},
]
