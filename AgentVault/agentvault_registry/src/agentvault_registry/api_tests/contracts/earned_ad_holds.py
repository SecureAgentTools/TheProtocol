"""The four funds-hold tools, on an agent of the run's own, by an administrator of the run's own with a passkey it holds.

earn_funds_hold   Only where the registry says it is torn down after the run (ephemeral_target): the run makes an
                  administrator of its own (a database write), turns two-factor on for it and enrols a passkey it keeps
                  in memory, so that no person's account and no person's phone take part. It funds an agent of its own,
                  places a hold on it (placeFundsHold), renews it (renewFundsHold), records an offense until a slash
                  waits for a person, lets that slash take from the held account (escalateFundsHold) and releases the
                  hold (releaseFundsHold). Each act is read back on the agent's holds.

A hold that was placed is NOT freed by switching the mode off: a hold placed in enforce keeps payouts, slashes and an
account's deletion waiting until it is released. Nothing here may be copied to a standing registry: the run's pair is
torn down, and that is what makes this safe.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ephemeral_target
from agentvault_registry.api_tests.contracts.earned_agent_public import _d, _db_write, _rest
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, effect, effect_name, effect_unmeasured, lc, said,
)

PLACE = "theprotocol_placeFundsHold"
RENEW = "theprotocol_renewFundsHold"
ESCALATE = "theprotocol_escalateFundsHold"
RELEASE = "theprotocol_releaseFundsHold"
HOLDS = "theprotocol_getFundsHolds"
OFFENSE = "theprotocol_recordAgentOffense"
REJECT = "theprotocol_rejectPendingEnforcement"
FOUR = (PLACE, RENEW, ESCALATE, RELEASE)

ADMIN_SQL = "UPDATE developers SET is_admin = true WHERE id = :d AND name LIKE 'mcp-throwaway-%'"
UNADMIN_SQL = "UPDATE developers SET is_admin = false WHERE id = :d AND name LIKE 'mcp-throwaway-%'"
FUNDS = "5"                                                       # the held agent's units, on a pair that is torn down
REASON = "MCP tester: a hold on the run's own agent, released by this run"
OFFENSES = 4                                                      # the default policy reviews at the third level
_CHALLENGE = re.compile(r"challenge_id=([A-Za-z0-9_.:-]+)")


# ── a passkey held in memory ──────────────────────────────────────────────────────────────────────────────────────


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Passkey:
    """What a platform authenticator sends: an ES256 key, attestation "none", user present and verified."""

    def __init__(self, rp_id: str, origin: Optional[str] = None):
        from cryptography.hazmat.primitives.asymmetric import ec
        self.rp_id = rp_id
        self.origin = origin or ("http://localhost" if rp_id in ("localhost", "127.0.0.1") else f"https://{rp_id}")
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential = secrets.token_bytes(32)

    def _client_data(self, kind: str, challenge: str) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}).encode()

    def _auth_data(self, flags: int, count: int) -> bytes:
        return hashlib.sha256(self.rp_id.encode()).digest() + bytes([flags]) + count.to_bytes(4, "big")

    def registration(self, challenge: str) -> Dict[str, str]:
        pub = self.key.public_key().public_numbers()
        cose = (bytes([0xA5, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01, 0x21, 0x58, 0x20]) + pub.x.to_bytes(32, "big")
                + bytes([0x22, 0x58, 0x20]) + pub.y.to_bytes(32, "big"))
        auth = self._auth_data(0x45, 0) + bytes(16) + len(self.credential).to_bytes(2, "big") + self.credential + cose
        att = (b"\xa3" + b"\x63fmt" + b"\x64none" + b"\x67attStmt" + b"\xa0" + b"\x68authData" + b"\x59"
               + len(auth).to_bytes(2, "big") + auth)
        return {"attestation_object": _b64u(att), "client_data_json": _b64u(self._client_data("webauthn.create", challenge))}

    def assertion(self, challenge_hash: str) -> Dict[str, str]:
        """An answer to a step-up challenge: its hash (hex) is what the authenticator signs over."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        cdj = self._client_data("webauthn.get", _b64u(bytes.fromhex(challenge_hash)))
        auth = self._auth_data(0x05, 0)
        signature = self.key.sign(auth + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        return {"credential_id": _b64u(self.credential), "client_data_json": _b64u(cdj),
                "authenticator_data": _b64u(auth), "signature": _b64u(signature)}


# ── what each answer must say (pure: tests/test_mcp_funds_hold_lifecycle.py feeds them wrong answers) ────────────────


def placed_problem(answer: Any, did: str) -> Optional[str]:
    h = _d(_d(answer).get("hold"))
    if not h.get("hold_id"):
        return "the answer names no hold"
    if h.get("agent_did") != did or h.get("active") is not True or h.get("source") != "admin":
        return (f"the hold reads agent {h.get('agent_did')!r}, active {h.get('active')!r}, source {h.get('source')!r}: "
                f"not the hold just placed on the run's agent")
    return None


def held_problem(holds: Any, hold_id: str) -> Optional[str]:
    """The agent's holds read after the act: held, by that hold."""
    a = _d(holds)
    mine = [h for h in a.get("holds") or [] if _d(h).get("hold_id") == hold_id]
    if a.get("held") is not True or len(mine) != 1 or mine[0].get("active") is not True:
        return f"read back, held is {a.get('held')!r} and the hold is listed {len(mine)} time(s)"
    return None


def renewed_problem(answer: Any, holds: Any, hold_id: str, before: str) -> Optional[str]:
    h = _d(_d(answer).get("hold"))
    if h.get("hold_id") != hold_id or not h.get("renewed_at"):
        return f"the answer reads hold {h.get('hold_id')!r} renewed_at {h.get('renewed_at')!r}: not renewed"
    mine = [x for x in _d(holds).get("holds") or [] if _d(x).get("hold_id") == hold_id]
    if len(mine) != 1 or not mine[0].get("renewed_at") or str(mine[0].get("expires_at") or "") < before:
        return f"read back, the hold ends {(mine[0].get('expires_at') if mine else None)!r} (it ended {before!r} before)"
    return None


def escalated_problem(answer: Any, holds: Any, hold_id: str) -> Optional[str]:
    if not _d(answer).get("escalation"):
        return "the answer names no escalation"
    mine = [x for x in _d(holds).get("holds") or [] if _d(x).get("hold_id") == hold_id]
    acts = [_d(a).get("act") for a in (mine[0].get("acts") or [])] if mine else []
    if not any(str(a or "").startswith("escalat") for a in acts):
        return f"read back, the hold's acts are {acts}: no escalation"
    return None


def released_problem(answer: Any, holds: Any, hold_id: str) -> Optional[str]:
    h = _d(_d(answer).get("hold"))
    if h.get("hold_id") != hold_id or h.get("active") is not False:
        return f"the answer reads hold {h.get('hold_id')!r} active {h.get('active')!r}: not released"
    a = _d(holds)
    if a.get("held") is not False:
        return f"read back, the agent is still held ({a.get('held')!r})"
    return None


def waiting_slash(answer: Any) -> Optional[Tuple[str, str]]:
    """(action id, amount) where recordAgentOffense left a slash waiting for a person."""
    a = _d(answer)
    if a.get("status") == "pending_approval" and str(a.get("action_type") or "").startswith("slash_") and a.get("action_id"):
        try:
            amount = float(a.get("amount") or 0)
        except (TypeError, ValueError):
            return None
        return (str(a["action_id"]), str(a["amount"])) if amount > 0 else None
    return None


# ── the lifecycle ────────────────────────────────────────────────────────────────────────────────────────────────


def _nm(outcomes: Dict[str, dict], why: str, tools: Tuple[str, ...] = FOUR) -> None:
    for tool in tools:
        if effect_name(tool) not in outcomes:
            effect_unmeasured(outcomes, tool, why)


def _bug(outcomes: Dict[str, dict], tool: str, why: str) -> None:
    lc()._bugfind(outcomes, effect_name(tool), "admin_effect", f"{tool.replace('theprotocol_', '')}: {why}")


class _Admin:
    """The run's own administrator: what it needs to take an act on a hold as a person does."""

    def __init__(self, rpc: Any, parse: Any, bag: Any):
        self.rpc, self.parse, self.bag = rpc, parse, bag
        self.jwt, self.id, self.key = "", 0, None

    async def make(self, t: Throwaways) -> str:
        """Why the run has no administrator of its own, or ""."""
        dev = await t.developer("holds-admin")
        if dev.get("why"):
            return f"no developer of the run's own ({dev['why']})"
        self.jwt, self.id = dev["access_token"], int(dev["developer_id"])
        n, why = await _db_write(self.bag, ADMIN_SQL, {"d": self.id})
        if why or n != 1:
            return f"the run's developer could not be made an administrator ({why or n})"
        st, got = await _rest(self.bag, self.parse, "POST", "/api/v1/auth/2fa/setup", {"password": dev["password"]},
                              as_jwt=self.jwt)
        secret = str(_d(got).get("secret_raw") or "")
        if st != 200 or not secret:
            return f"two-factor could not be set up for it (HTTP {st})"
        import pyotp
        totp = pyotp.TOTP(secret)
        first = totp.now()
        st, got = await _rest(self.bag, self.parse, "POST", "/api/v1/auth/2fa/verify", {"code": first}, as_jwt=self.jwt)
        if st != 200:
            return f"two-factor could not be turned on for it (HTTP {st}: {said(got)})"
        st, options = await _rest(self.bag, self.parse, "GET", "/api/v1/liability/webauthn/options", as_jwt=self.jwt)
        rp_id, challenge = str(_d(_d(options).get("rp")).get("id") or ""), str(_d(options).get("challenge") or "")
        if st != 200 or not rp_id or not challenge:
            return f"no passkey can be enrolled (options HTTP {st})"
        self.key = Passkey(rp_id)
        for _ in range(40):                                      # a code counts once: the enrolment takes the next one
            if totp.now() != first:
                break
            await asyncio.sleep(1)
        st, got = await _rest(self.bag, self.parse, "POST", "/api/v1/liability/webauthn/register",
                              {**self.key.registration(challenge), "totp_code": totp.now()}, as_jwt=self.jwt)
        if st != 200:
            return f"the run's passkey was not enrolled (HTTP {st}: {said(got)})"
        return ""

    async def approve(self, challenge_id: str) -> str:
        """Answer one step-up challenge with the passkey, as the phone does; why it could not, or ""."""
        st, got = await _rest(self.bag, self.parse, "GET", "/api/v1/liability/challenges/pending", as_jwt=self.jwt)
        rows = [c for c in _d(got).get("challenges") or [] if _d(c).get("id") == challenge_id]
        if st != 200 or len(rows) != 1:
            return f"the challenge is not among the waiting ones (HTTP {st})"
        st, got = await _rest(self.bag, self.parse, "POST", f"/api/v1/liability/challenges/{challenge_id}/approve",
                              self.key.assertion(str(rows[0].get("challenge_hash") or "")), as_jwt=self.jwt)
        return "" if st == 200 else f"the approval answered HTTP {st}: {said(got)}"

    async def act(self, tool: str, args: Dict[str, Any], outcomes: Dict[str, dict], check, presence: str
                  ) -> Tuple[bool, dict]:
        """One act on a hold: where the registry asks a person, the first call gets the challenge, the passkey answers it
        and the same call with challenge_id is the act (the tool's effect row). An act taken without asking, or refused
        with no challenge, fails the row."""
        if presence != "off":
            ok, body, code = await self.bag.rpc_admin(tool, args, jwt=self.jwt, timeout=60)
            inner = _d(self.parse(body)) if isinstance(body, dict) else {}
            found = _CHALLENGE.search(json.dumps(inner, default=str))
            if not found:
                _bug(outcomes, tool, f"the registry took the act without asking a person, with FUNDS_HOLD_PRESENCE "
                                     f"reading {presence!r}" if ok else
                                     f"refused with no challenge to approve (HTTP {code}: {said(inner)})")
                return False, inner                    # a hold it placed all the same is still released at the end
            why = await self.approve(found.group(1))
            if why:
                _nm(outcomes, why, (tool,))
                return False, {}
            args = {**args, "challenge_id": found.group(1)}
        return await effect(self.bag, self.parse, tool, args, outcomes, check=check, jwt=self.jwt)

    async def holds(self, did: str) -> Dict[str, Any]:
        ok, body, _code = await self.bag.rpc_admin(HOLDS, {"agent_did": did}, jwt=self.jwt, timeout=30)
        return _d(self.parse(body)) if ok else {}


async def lifecycle_earn_funds_hold(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The module docstring's earn_funds_hold."""
    if not ephemeral_target():
        return _nm(outcomes, "only where the registry says it is torn down after the run: the run makes an "
                             "administrator of its own, and a hold that was placed is not freed by switching the mode off")
    if getattr(bag, "rpc_admin", None) is None:
        return _nm(outcomes, "this flow carries no admin bridge (bag.rpc_admin)")
    st, listed = await _rest(bag, parse, "GET", "/api/v1/admin/enforcement/funds-holds")
    mode, presence = _d(listed).get("mode"), _d(listed).get("presence")
    if st != 200 or mode not in ("shadow", "enforce"):
        return _nm(outcomes, f"the funds hold is not on here (HTTP {st}, FUNDS_HOLD_MODE {mode!r})")

    t = Throwaways(rpc, parse, bag, "holds")
    admin = _Admin(rpc, parse, bag)
    did, hold_id, released, pending = "", "", False, []
    try:
        why = await admin.make(t)
        if why:
            return _nm(outcomes, why)
        owner = await t.developer("holds-owner")
        agent = {"why": owner.get("why")} if owner.get("why") else await t.agent(owner, "held")
        if agent.get("why"):
            return _nm(outcomes, f"no agent of the run's own to hold ({agent['why']})")
        did = agent["did"]
        funded, got = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": did, "amount": FUNDS, "reason": "admin_grant",
            "reference_id": f"mcp-fixture-holds-{secrets.token_hex(6)}"})
        if funded != 200:
            return _nm(outcomes, f"the run's agent could not be funded (HTTP {funded}: {said(got)})")

        ok, placed = await admin.act(PLACE, {"agent_did": did, "reason": REASON}, outcomes,
                                     lambda a: placed_problem(a, did), presence)
        hold = _d(placed.get("hold"))
        hold_id, ends = str(hold.get("hold_id") or ""), str(hold.get("expires_at") or "")
        if ok:
            problem = held_problem(await admin.holds(did), hold_id)
            if problem:
                _bug(outcomes, PLACE, problem)
        if not hold_id:
            return _nm(outcomes, "no hold was placed (see placeFundsHold's row)", (RENEW, ESCALATE, RELEASE))
        from agentvault_registry.api_tests.contracts import probe_seeds
        await probe_seeds.measure_own_filter(HOLDS, bag, outcomes, "earn_funds_hold, with its hold standing")

        ok, renewed = await admin.act(RENEW, {"agent_did": did, "hold_id": hold_id}, outcomes,
                                      lambda a: None if _d(a.get("hold")).get("renewed_at") else "the hold reads no renewal",
                                      presence)
        if ok:
            problem = renewed_problem(renewed, await admin.holds(did), hold_id, ends)
            if problem:
                _bug(outcomes, RENEW, problem)

        slash: Optional[Tuple[str, str]] = None
        for n in range(1, OFFENSES + 1):
            ok_o, body, _code = await bag.rpc_admin(OFFENSE, {
                "agent_did": did, "reference": f"mcp-fixture-holds-{secrets.token_hex(4)}-{n}", "disputed_amount": int(FUNDS)},
                jwt=bag.developer_jwt, timeout=60)
            answer = _d(parse(body)) if ok_o else {}
            if answer.get("status") == "pending_approval" and answer.get("action_id"):
                pending.append(str(answer["action_id"]))
            slash = waiting_slash(answer)
            if slash:
                break
        if not slash:
            _nm(outcomes, f"no slash of the run's agent waited for a person after {OFFENSES} recorded offenses (this "
                          f"registry's policy)", (ESCALATE,))
        else:
            ok, escalated = await admin.act(ESCALATE, {
                "agent_did": did, "hold_id": hold_id, "max_amount": slash[1], "slash_ref": f"slash-{slash[0]}"},
                outcomes, lambda a: None if a.get("escalation") else "the answer names no escalation", presence)
            if ok:
                problem = escalated_problem(escalated, await admin.holds(did), hold_id)
                if problem:
                    _bug(outcomes, ESCALATE, problem)

        ok, gone = await admin.act(RELEASE, {"agent_did": did, "hold_id": hold_id}, outcomes,
                                   lambda a: None if _d(a.get("hold")).get("active") is False else "the hold reads active",
                                   presence)
        if ok:
            problem = released_problem(gone, await admin.holds(did), hold_id)
            if problem:
                _bug(outcomes, RELEASE, problem)
            else:
                released = True
    finally:
        if hold_id and not released and admin.key is not None:   # the run broke off with its hold standing
            scratch: Dict[str, dict] = {}
            await admin.act(RELEASE, {"agent_did": did, "hold_id": hold_id}, scratch, None, presence)
        for action_id in pending:                                # nothing of the run's waits for a person afterwards
            await bag.rpc_admin(REJECT, {"action_id": action_id, "reason": "MCP tester: its own agent, the run is over"},
                                jwt=bag.developer_jwt, timeout=30)
        if admin.id:
            await _db_write(bag, UNADMIN_SQL, {"d": admin.id})
        await t.close()


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_funds_hold", "makes": True, "runner": lifecycle_earn_funds_hold, "needs": ("target_db",)},
]
