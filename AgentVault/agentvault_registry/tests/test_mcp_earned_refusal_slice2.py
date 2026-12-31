"""§MCPTEST30 V0682 82-SL (gwo_2a34db91760a3a2d3024a5a6): refusal-only slice 2's success legs (api_tests/contracts/earned_refusal_slice2.py),
offline against a scripted target that keeps the money the way the routes do (escrow on post, refund on cancel, bounty less fee on
settle, the fee kept) and checks a verdict's signature with the product's own functions (services/acceptance.sign_verdict and
signature_problem, the key rotated by the admin tool).

An agent's own workflow (the six workflow tools) and an order's agreed test (agreeAcceptanceTest and fileAcceptanceVerdict). Each rule
a row guards is planted once as a defect and must turn its own row red; the money rows must see a short refund, a double payout and a
ledger delta. RED on 07f959d32 (the V0682 cut 1: the module does not exist).
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentvault_registry.api_tests.contracts import earned_admin_dev
from agentvault_registry.api_tests.contracts import earned_refusal_slice2 as S
from agentvault_registry.api_tests.contracts import lifecycle_areas as A
from agentvault_registry.api_tests.contracts import mcp_switches as M
from agentvault_registry.services import acceptance as acc

DEV = "dev-jwt"
OTHER_DEV, OTHER_AGENT = "dev:workflow-other", "jwt:other"   # 91-MT: the Throwaways double's second developer and its agent
WHO_KIND = {S.START: "start", S.AGAIN: "again", S.SKIP: "skip", S.CANCEL: "cancel"}
FEE_BPS = 250
NO_WF = "wf_000000000000000000000000"
NO_ORDER = "gwo_000000000000000000000000"


def _body(obj: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(obj)}], "structuredContent": obj}}


def _parse(b: Dict[str, Any]) -> Any:
    try:
        return json.loads(b["result"]["content"][0]["text"])
    except Exception:                                                  # noqa: BLE001
        return {}


def _yes(obj: Any, code: str = "200"):
    return True, _body(obj), code


def _no(code: str, error: str):
    return False, _body({"error": error}), code


def _did(jwt: str) -> str:
    return "did:" + jwt.split(":", 1)[1]


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


_JSON = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,), "object": (dict,), "array": (list, tuple)}


def _schemas() -> Tuple[Dict[str, dict], Dict[str, dict]]:
    from agentvault_registry.mcp import server, server_admin
    return ({x["name"]: x for x in server.ALL_TOOL_SCHEMAS if isinstance(x, dict) and "name" in x},
            {x["name"]: x for x in server_admin.ADMIN_TOOL_SCHEMAS if isinstance(x, dict) and "name" in x})


def _schema_problems(tool: str, args: Dict[str, Any], schemas: Dict[str, dict], public: bool) -> List[str]:
    """Each call held to its tool's schema on the bridge it was sent to (test_mcp_earned_offline's rule): the chain runs only on a
    sandbox, which that test's scripted target never states."""
    sc = schemas.get(tool)
    if sc is None:
        return [f"{tool} is not a tool of the {'public' if public else 'admin'} bridge"]
    props = (sc.get("inputSchema") or {}).get("properties") or {}
    out = [f"{tool}: '{k}' is required and not sent" for k in (sc.get("inputSchema") or {}).get("required") or [] if k not in args]
    for k, v in args.items():
        if k not in props and not (public and k == "agent_jwt"):
            out.append(f"{tool}: '{k}' is not an argument it declares")
            continue
        want = (props.get(k) or {}).get("type")
        kinds = want if isinstance(want, list) else [want] if want else []
        if kinds and not any(isinstance(v, _JSON.get(w, object)) and not (w in ("integer", "number") and isinstance(v, bool))
                             for w in kinds if w != "null") and not (v is None and "null" in kinds):
            out.append(f"{tool}: '{k}' is {type(v).__name__}, the schema says {want}")
    return out


class _World:
    """A sandbox registry with the Guild, workflows and agreed tests, keeping every unit it moves."""

    def __init__(self, env: Optional[str] = "sandbox", guild: bool = True, mode: str = "on",
                 kinds: Tuple[str, ...] = ("schema", "hash_match", "attested", "ci"), lie: str = "", **defects: bool):
        self.env, self.guild, self.mode, self.kinds, self.d = env, guild, mode, kinds, defects
        self.lie = lie   # 91-MT: how the owner's door is wrong for another developer's agent (<act>_<how>)
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.bal: Dict[str, Decimal] = {}
        self.treasury, self.escrow, self.fees = Decimal("1000"), Decimal(0), Decimal(0)
        self.orders: Dict[str, Dict[str, Any]] = {}
        self.wfs: Dict[str, Dict[str, Any]] = {}
        self.keys: Dict[str, List[Dict[str, str]]] = {}
        self.roles: Dict[str, set] = {}
        self.agreed: Dict[str, Dict[str, Any]] = {}
        self.verdicts: Dict[str, List[Dict[str, Any]]] = {}
        self.audits = 0
        self.n = 0
        self.pem_seen: List[str] = []
        self.pub, self.adm = _schemas()
        self.problems: List[str] = []

    # ── money ──
    def _move(self, frm: str, to: str, amt: Decimal) -> None:
        if frm == "treasury":
            self.treasury -= amt
        elif frm == "escrow":
            self.escrow -= amt
        else:
            if self.bal.get(frm, Decimal(0)) < amt:
                raise ValueError("insufficient")
            self.bal[frm] -= amt
        if to == "escrow":
            self.escrow += amt
        elif to == "fees":
            self.fees += amt
        else:
            self.bal[to] = self.bal.get(to, Decimal(0)) + amt

    def total(self) -> Decimal:
        return self.treasury + self.escrow + self.fees + sum(self.bal.values(), Decimal(0))

    # ── the Guild ──
    def _post(self, poster: str, title: str, bounty: Decimal, skills=None) -> str:
        self.n += 1
        oid = f"gwo_run{self.n:02d}"
        self._move(poster, "escrow", bounty)
        self.orders[oid] = {"id": oid, "poster": poster, "worker": None, "bounty": bounty, "status": "open", "title": title,
                            "skills": skills, "bids": [], "deliverable": None}
        # 90-MX: the poster's ledger holds the bounty under the escrow rail's reference (services/guild_escrow, leg "hold")
        self.ledger = getattr(self, "ledger", []) + [{"agent": poster, "amount": format(-bounty, "f"),
                                                      "attached_message": f"guildref:{oid}:hold"}]
        return oid

    def _cancel(self, oid: str, who: str):
        o = self.orders.get(oid)
        if o is None:
            return _no("404", "Order not found")
        if o["poster"] != who or o["status"] != "open":
            return _no("409", f"the order is {o['status']}")
        o["status"] = "cancelled"
        refund = o["bounty"] - (Decimal("0.001") if self.d.get("refund_short") else Decimal(0))
        self._move("escrow", who, refund)
        if self.d.get("refund_short"):
            self._move("escrow", "fees", o["bounty"] - refund)
        return _yes({"ok": True, "order_id": oid, "status": "cancelled", "refund": float(refund)})

    def _verify(self, oid: str, who: str):
        o = self.orders.get(oid)
        if o is None:
            return _no("404", "Order not found")
        if o["poster"] != who or o["status"] != "submitted":
            return _no("409", f"the order is {o['status']}")
        a = self.agreed.get(oid)
        if a is not None and self.mode == "on" and not self.d.get("gate_open"):
            v = next((x for x in self.verdicts.get(oid, []) if x["verdict"]["delivery_digest"] == _sha(o["deliverable"])), None)
            if self.d.get("gate_shut") or v is None:
                return _no("409", "acceptance_verdict_required: this work settles on its agreed test (attested), and no verdict is "
                                  "recorded for the delivery standing")
            if v["verdict"]["outcome"] not in ("passed", "could_not_check"):
                return _no("409", "acceptance_verdict_failed: the agreed test (attested) failed on this delivery")
        fee = (o["bounty"] * FEE_BPS / Decimal(10000)).quantize(Decimal("0.0000000001"))
        payout = o["bounty"] - fee
        o["status"] = "settled"
        self._move("escrow", o["worker"], payout)
        self._move("escrow", "fees", fee)
        if self.d.get("double_pay"):
            self._move("treasury", o["worker"], payout)
        return _yes({"ok": True, "order_id": oid, "status": "settled", "payout": float(payout), "fee": float(fee), "stars": 5})

    # ── workflows ──
    def _view(self, wid: str) -> Dict[str, Any]:
        w = self.wfs[wid]
        return {"id": wid, "owner_did": w["owner"], "title": w["title"], "status": w["status"], "total_budget": format(w["total"], "f"),
                "steps": [{"key": s["key"], "order_id": s["order_id"], "attempt": s["attempt"], "skipped": s["skipped"],
                           "receipt": s["receipt"], "order_status": (self.orders.get(s["order_id"]) or {}).get("status")}
                          for s in w["steps"]],
                "chain_ok": not self.d.get("chain_broken"), "chain_problem": "a receipt differs" if self.d.get("chain_broken") else None}

    def _advance(self, wid: str) -> Dict[str, Any]:
        w = self.wfs[wid]
        posted = None
        nxt = next((s for s in w["steps"] if not s["receipt"]), None)
        if nxt is not None and nxt["order_id"] is None and not self.d.get("start_posts_nothing"):
            spent = sum((s["budget"] for s in w["steps"] if s["order_id"]), Decimal(0))
            if spent + nxt["budget"] > w["total"]:
                raise ValueError("budget")
            nxt["order_id"] = posted = self._post(w["owner"], f"[{w['title']}] {nxt['role']}", nxt["budget"])
        w["status"] = "done" if all(s["receipt"] for s in w["steps"]) else "running"
        return {**self._view(wid), "posted_order_id": posted}

    def _acting_on(self, args: Dict[str, Any]):
        w = self.wfs.get(args["workflow_id"])
        if w is None or w["owner"] != _did(args["agent_jwt"]):
            return None, None, _no("404", "Workflow not found")
        if w["status"] == "cancelled":
            return None, None, _no("409", "The workflow is cancelled")
        s = next((s for s in w["steps"] if s["key"] == args["step_key"]), None)
        if s is None:
            return None, None, _no("404", "No such step")
        st = (self.orders.get(s["order_id"]) or {}).get("status")
        if st != "cancelled" and not self.d.get("act_on_open"):
            return None, None, _no("409", f"{s['key']} waits for no act: an act is for a step whose order ended, or settled through "
                                          "its dispute's resolution, or (an organization's run) that parked")
        return w, s, None

    # ── the bridge ──
    async def rpc(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        self.calls.append((tool, copy.deepcopy(args)))
        self.problems.extend(_schema_problems(tool, args, self.pub, True))
        assert jwt == DEV or (jwt == OTHER_DEV and args.get("agent_jwt") == OTHER_AGENT), \
            "every call rides the run's developer token on the bridge (the other developer's only with its own agent)"
        if tool == "theprotocol_getPublicRegistryConfig":
            cfg: Dict[str, Any] = {"guild_enabled": self.guild, "guild_acceptance_mode": self.mode,
                                   "guild_acceptance_kinds": list(self.kinds) if self.mode != "off" else []}
            if self.env is not None:
                cfg["environment"] = self.env
            return _yes(cfg)
        if tool == "theprotocol_getBatchAgentBalances":
            did = args["agent_dids"][0]
            return _yes({"balances": {did: {"balance": format(self.bal.get(did, Decimal(0)), "f")}}})
        if tool.endswith("Workflow") or tool in (S.AGAIN, S.SKIP):
            return self._workflow(tool, args)
        if tool in (S.AGREE, S.VERDICT, S.READ):
            return self._acceptance(tool, args)
        return self._guild(tool, args)

    def _workflow(self, tool: str, args: Dict[str, Any]):
        who = _did(args["agent_jwt"])
        if tool == S.CREATE:
            if not args.get("title"):
                return _no("422", "title is required (at most 200 characters)")
            self.n += 1
            wid = f"wf_run{self.n:02d}"
            self.wfs[wid] = {"owner": who, "title": args["title"], "total": Decimal(str(args["total_budget"])),
                             "status": "running" if self.d.get("draft_running") else "draft",
                             "steps": [{"key": s["key"], "role": s["role"], "budget": Decimal(str(s["budget"])), "order_id": None,
                                        "attempt": 1, "skipped": None, "receipt": None} for s in args["steps"]]}
            return _yes(self._view(wid), "201")
        w = self.wfs.get(args["workflow_id"])
        if w is None:
            return _no("404", "Workflow not found")
        if w["owner"] != who:
            return self._not_its_owner(tool, args, w)
        if tool == S.GET:
            v = self._view(args["workflow_id"])
            if self.d.get("get_other"):
                v["title"] = "someone else's workflow"
            return _yes(v)
        if tool == S.START:
            if w["status"] == "cancelled":
                return _no("409", "The workflow is cancelled")
            return _yes(self._advance(args["workflow_id"]))
        if tool == S.CANCEL:
            open_ = [s["key"] for s in w["steps"] if (self.orders.get(s["order_id"]) or {}).get("status") == "open"]
            if open_ and not self.d.get("cancel_with_open"):
                return _no("409", f"Cancel or settle the open step order first ({', '.join(open_)}), then cancel the workflow")
            w["status"] = "cancelled"
            v = self._view(args["workflow_id"])
            if self.d.get("cancel_says_running"):
                v["status"] = "running"
            return _yes(v)
        w, s, refused = self._acting_on(args)
        if refused:
            return refused
        if tool == S.AGAIN:
            s["attempt"] += 1
            if not self.d.get("again_same_order"):
                s["order_id"] = None
            out = self._advance(args["workflow_id"])
            if self.d.get("again_same_order"):
                out["posted_order_id"] = s["order_id"]
            return _yes({**out, "acted": {"step": s["key"], "act": "post_again"}})
        s["skipped"] = {"at": "2026-12-05T19:00:00+00:00", "by": who}
        if not self.d.get("skip_no_receipt"):
            s["receipt"] = "receipt-" + s["key"]
        return _yes({**self._advance(args["workflow_id"]), "acted": {"step": s["key"], "act": "skip"}})

    def _not_its_owner(self, tool: str, args: Dict[str, Any], w: Dict[str, Any]):
        """services/workflows._owned: 403 for an agent not the owner; a lie acts as the owner would, or refuses otherwise."""
        kind = WHO_KIND.get(tool, "")
        how = self.lie[len(kind) + 1:] if kind and self.lie.startswith(kind + "_") else ""
        if how == "for_state":
            return _no("409", S.NOT_ITS_OWNER)
        if how == "other_words":
            return _no("403", "Forbidden")
        if how not in ("by_other", "refused_but_done"):
            return _no("403", S.NOT_ITS_OWNER)
        done = self._workflow(tool, {**args, "agent_jwt": "jwt:" + w["owner"].split(":", 1)[1]})
        return done if how == "by_other" else _no("403", S.NOT_ITS_OWNER)

    def _guild(self, tool: str, args: Dict[str, Any]):
        if tool == "theprotocol_guildGetOrder":
            o = self.orders.get(args["order_id"])
            return _yes({"order": {"id": o["id"], "status": o["status"], "poster_did": o["poster"],
                                   "bounty": format(o["bounty"], "f")} if o else {},
                         "events": [{"event_type": "posted"}] if o else []})
        who = _did(args["agent_jwt"])
        if tool == "theprotocol_getMyTegTransactions":
            mine = [dict(e) for e in getattr(self, "ledger", []) if e["agent"] == who]
            return _yes({"transactions": mine, "total": len(mine)})
        if tool == S.POST:
            assert args.get("required_skills") == ["fixture:mcp-lifecycle"], "the run's own order carries the fixture tag"
            oid = self._post(who, args["title"], Decimal(str(args["bounty"])), args["required_skills"])
            return _yes({"order_id": oid, "status": "open"}, "201")
        o = self.orders.get(args["order_id"])
        if o is None:
            return _no("404", "Order not found")
        if tool == S.ORDER_CANCEL:
            return self._cancel(o["id"], who)
        if tool == S.BID:
            assert who != o["poster"]
            o["bids"].append({"bid_id": len(o["bids"]) + 1, "bidder": who})
            return _yes({"bid_id": len(o["bids"]), "bidder": who})
        if tool == S.AWARD:
            bid = next(b for b in o["bids"] if str(b["bid_id"]) == str(args["bid_id"]))
            o["worker"], o["status"] = bid["bidder"], "awarded"
            return _yes({"status": "awarded"})
        if tool == S.SUBMIT:
            assert who == o["worker"] and o["status"] == "awarded"
            o["deliverable"], o["status"] = args["deliverable_text"], "submitted"
            return _yes({"status": "submitted"})
        if tool == S.VERIFY:
            return self._verify(o["id"], who)
        raise AssertionError(f"unexpected public call {tool}")

    def _acceptance(self, tool: str, args: Dict[str, Any]):
        oid = args["ref"]
        o = self.orders.get(oid)
        if tool == S.READ:
            a = self.agreed.get(oid)
            if a is not None and self.d.get("read_other_digest"):
                a = {**a, "agreement_digest": _sha("another agreement")}
            out: Dict[str, Any] = {"mode": self.mode, "agreement": a,
                                   "verdicts": [] if self.d.get("verdict_not_kept") else list(self.verdicts.get(oid, []))}
            if a is not None and o is not None:
                out["delivery"] = {"status": o["status"], "digest": _sha(o["deliverable"]) if o["deliverable"] else None,
                                   "digest_problem": None, "submitted_at": None}
            return _yes(out)
        if o is None:
            return _no("404", "Order not found")
        who = _did(args["agent_jwt"])
        if tool == S.AGREE:
            if who != o["poster"] and not self.d.get("agree_by_worker"):
                if self.d.get("agree_refused_but_kept"):
                    self.agreed[oid] = {"agreement": args["agreement"], "agreement_digest": _sha("the worker's agreement")}
                if self.d.get("agree_refused_for_state"):
                    return _no("409", "too_late: a test is named while the order is open, before the first bid")
                return _no("403", "not_the_payer: only the poster of the order names its test")
            if o["status"] != "open" or o["bids"]:
                return _no("409", "too_late: a test is named while the order is open, before the first bid")
            if oid in self.agreed and not self.d.get("second_agree"):
                return _no("409", "already_agreed: this work already has its agreed test; it is never changed after")
            doc = args["agreement"]
            assert not acc.check_agreement(doc), acc.check_agreement(doc)
            did = doc["checker"]["did"]
            if not self.keys.get(did):
                return _no("422", "checker_unknown: the attestor must be an agent of this registry with a signing key")
            if "attestor" not in self.roles.get(did, set()):
                return _no("409", "checker_not_attestor: the agent holds no attestor role")
            binding = {"rail": "guild_work_order", "ref": oid, "seq": None, "spec_digest": _sha(o["title"])}
            rec = acc.normalized(doc, binding)
            if self.d.get("agree_other_checker"):
                rec["checker"] = {"kind": "agent", "did": "did:someone-else"}
            self.agreed[oid] = {"agreement": rec, "agreement_digest": acc.qr.digest_of(rec)}
            return _yes(copy.deepcopy(self.agreed[oid]), "201")
        # the verdict, in file_verdict's order
        a = self.agreed.get(oid)
        if a is None:
            return _no("404", "no_agreement: this work has no agreed test")
        v = args["verdict"]
        if v.get("type") != acc.VERDICT_TYPE or v.get("outcome") not in acc.OUTCOMES:
            return _no("422", "invalid: type and outcome")
        if v.get("agreement_digest") != a["agreement_digest"]:
            return _no("409", "other_agreement: the verdict is for another agreement")
        if not o["deliverable"]:
            return _no("409", "no_delivery: nothing is delivered yet")
        if v.get("delivery_digest") != _sha(o["deliverable"]):
            return _no("409", "other_delivery: the verdict is for another delivery than the one standing")
        if not str(v.get("evidence_digest") or "").startswith("sha256:"):
            return _no("422", "invalid: evidence_digest")
        if any(x["verdict"]["delivery_digest"] == v["delivery_digest"] for x in self.verdicts.get(oid, [])):
            return _no("409", "already_decided: this delivery already has its verdict (one per delivery)")
        worker = _did(args["agent_jwt"]) == o.get("worker")
        if worker and self.d.get("worker_verdict_refused_for_shape"):
            return _no("422", "invalid: evidence_digest")
        if v.get("checker") != a["agreement"]["checker"] and not self.d.get("self_checker_taken"):
            return _no("409", "not_the_checker: the verdict names another checker than the agreed one")
        why = None if self.d.get("any_key") else acc.signature_problem(v, self.keys.get(v["checker"]["did"], []))
        if why:
            if worker and self.d.get("worker_verdict_kept"):
                self.verdicts.setdefault(oid, []).append({"verdict": v, "verdict_digest": acc.qr.digest_of(v)})
            return _no("409", f"bad_signature: {why}")
        if self.d.get("passed_refused") and v["outcome"] == "passed":
            return _no("409", "checker_related: the attestor is related to a party of this work")
        vd = acc.qr.digest_of(v)
        self.verdicts.setdefault(oid, []).append({"verdict": v, "verdict_digest": vd})
        return _yes({"verdict_digest": vd, "outcome": "failed" if self.d.get("verdict_says_failed") else v["outcome"]}, "201")

    async def admin(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        self.calls.append((tool, {k: v for k, v in args.items()}))
        self.problems.extend(_schema_problems(tool, args, self.adm, False))
        assert jwt == DEV
        if tool == "theprotocol_adminRequest":
            ep = args["endpoint"]
            if ep == "/api/v1/teg/treasury/fund-agent":
                self._move("treasury", args["body"]["target_agent_did"], Decimal(args["body"]["amount"]))
                return _yes({"status_code": 200, "response": {"ok": True}})
            if ep.endswith("/reputation-bond/backstop"):
                return _yes({"status_code": 200, "response": {"status": "locked"}})
            if ep.endswith("/authz/roles"):
                did = ep.split("/")[4]
                if self.d.get("role_refused"):
                    return _yes({"status_code": 403, "response": {"detail": "admin only"}})
                self.roles.setdefault(did, set()).add(args["body"]["role"])
                return _yes({"status_code": 200, "response": {"agent_did": did, "role": "attestor", "changed": True,
                                                              "roles": sorted(self.roles[did]), "effective_permissions": []}})
            raise AssertionError(f"unexpected admin endpoint {ep}")
        if tool == S.ROTATE:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            k = Ed25519PrivateKey.generate()
            self.keys[args["agent_did"]] = [acc.qr.public_jwk(k)]
            pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()).decode()
            self.pem_seen.append(pem)
            return _yes({"agent_did": args["agent_did"], "rotation_seq": 1, "private_pem": pem, "new_kid": "k1",
                         "public_jwk": self.keys[args["agent_did"]][0]})
        if tool == "theprotocol_adminQueryEventStore":
            assert args["path"] == "/api/v1/projections/supply-audit"
            self.audits += 1
            return _yes({"delta": "1.5" if self.d.get("delta_after") and self.audits > 1 else "0.0", "status": "OK"})
        raise AssertionError(f"unexpected admin call {tool}")


class _Throwaways:
    closed = 0

    def __init__(self, *_a, **_k):
        pass

    async def developer(self, role: str, verify: bool = True):
        return {"access_token": f"dev:{role}", "developer_id": role}

    async def agent(self, dev, label=""):
        return {"did": f"did:{label}", "agent_jwt": f"jwt:{label}", "owner_jwt": DEV, "client_id": label}

    async def close(self):
        _Throwaways.closed += 1


class _Bag:
    def __init__(self, w: _World, admin: bool = True):
        self.developer_jwt, self.developer_id = DEV, 1
        self.rpc_admin = w.admin if admin else None
        self.sentinel_jwt = "jwt:sentinel"
        self.event_verifier = None
        self.flow_values: Dict[str, Any] = {}


def _run(fn, w: _World, admin: bool = True) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    asyncio.run(fn(w.rpc, _parse, _Bag(w, admin), out))
    return out


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(S.ef, "Throwaways", _Throwaways)
    monkeypatch.setattr(S, "ephemeral_target", lambda: True)
    M.use_target({})          # no switch read from another test's target
    yield
    M.use_target({})


def _healthy(out: Dict[str, dict], name: str) -> bool:
    r = out.get(name) or {}
    return bool(r.get("healthy")) and not r.get("skip_reason")


def _red(out: Dict[str, dict], name: str, words: str = "") -> bool:
    r = out.get(name) or {}
    return r.get("healthy") is False and words in str(r.get("fail_reason") or "")


def _refusal(out: Dict[str, dict], tool: str, what: str) -> dict:
    return out.get(f"refusal: {tool.replace('theprotocol_', '')} {what}") or {}


WF = (S.CREATE, S.GET, S.START, S.AGAIN, S.SKIP, S.CANCEL)


# ── the module is one of the earned lists and of area 4 ───────────────────────────────────────────

def test_the_two_lifecycles_run_with_the_earned_ones_in_area_4():
    names = {lc["name"] for lc in earned_admin_dev.LIFECYCLES}
    assert {"earn_agent_workflows", "earn_acceptance_tests"} <= names
    area = next(a for a in A.AREAS if "earn_workflow_templates" in a.lifecycles)
    assert {"earn_agent_workflows", "earn_acceptance_tests"} <= set(area.lifecycles)


# ── an agent's own workflow ────────────────────────────────────────────────────────────────────────

def test_the_workflow_chain_earns_all_six_and_keeps_the_owners_money():
    w = _World()
    total0 = w.total()
    out = _run(S.lifecycle_earn_agent_workflows, w)
    for t in WF:
        assert _healthy(out, t), (t, out.get(t))
    assert _healthy(out, S.WORKFLOW_CLOSED_ROW), out[S.WORKFLOW_CLOSED_ROW]
    assert not w.problems, w.problems
    assert [o["status"] for o in w.orders.values()] == ["cancelled"] * 3, "a1, a2 and b1, every one cancelled"
    assert [wf["status"] for wf in w.wfs.values()] == ["cancelled"]
    assert w.total() == total0 and w.escrow == 0 and w.bal["did:owner"] == Decimal("0.02")
    for what in ("a workflow with no title",):
        assert _healthy({"r": _refusal(out, S.CREATE, what)}, "r")
    for t in (S.GET, S.START, S.AGAIN, S.SKIP, S.CANCEL):
        assert _healthy({"r": _refusal(out, t, "a workflow that exists nowhere")}, "r"), t
    assert _healthy({"r": _refusal(out, S.AGAIN, "a step whose order is still open")}, "r")
    assert _healthy({"r": _refusal(out, S.CANCEL, "a workflow whose step order is still open")}, "r")
    nowhere = [a for t, a in w.calls if t in WF and a.get("workflow_id") == NO_WF]
    assert len(nowhere) == 5 and all(a["agent_jwt"] == "jwt:sentinel" for a in nowhere)
    assert _Throwaways.closed >= 1


@pytest.mark.parametrize("defect,tool,words", [
    ("draft_running", S.CREATE, "not draft"),
    ("get_other", S.GET, "title"),
    ("start_posts_nothing", S.START, "no posted order"),
    ("again_same_order", S.AGAIN, "first order"),
    ("skip_no_receipt", S.SKIP, "no receipt"),
    ("chain_broken", S.SKIP, "chain is not sound"),
    ("cancel_says_running", S.CANCEL, "not cancelled"),
])
def test_each_workflow_rule_planted_wrong_turns_its_own_row_red(defect, tool, words):
    out = _run(S.lifecycle_earn_agent_workflows, _World(**{defect: True}))
    assert _red(out, tool, words), (defect, out.get(tool))


def test_an_act_the_route_should_refuse_fails_its_refusal_row():
    out = _run(S.lifecycle_earn_agent_workflows, _World(act_on_open=True))
    assert _refusal(out, S.AGAIN, "a step whose order is still open").get("healthy") is False
    out = _run(S.lifecycle_earn_agent_workflows, _World(cancel_with_open=True))
    assert _refusal(out, S.CANCEL, "a workflow whose step order is still open").get("healthy") is False


def test_a_short_refund_or_a_ledger_delta_fails_the_workflow_money_row():
    out = _run(S.lifecycle_earn_agent_workflows, _World(refund_short=True))
    assert _red(out, S.WORKFLOW_CLOSED_ROW, "the owner holds")
    out = _run(S.lifecycle_earn_agent_workflows, _World(delta_after=True))
    assert _red(out, S.WORKFLOW_CLOSED_ROW, "delta read 0.0 before and 1.5 after")


def test_a_standing_target_keeps_the_refusals_and_says_why_the_chain_is_not_run(monkeypatch):
    monkeypatch.setattr(S, "ephemeral_target", lambda: False)
    w = _World()
    out = _run(S.lifecycle_earn_agent_workflows, w)
    for t in WF:
        assert out[t]["skip_reason"].startswith("NOT MEASURED") and S.EPHEMERAL_ENV in out[t]["skip_reason"], t
    assert _healthy({"r": _refusal(out, S.CANCEL, "a workflow that exists nowhere")}, "r")
    assert not w.wfs and not w.orders and w.treasury == Decimal("1000"), "nothing written on a standing target"


@pytest.mark.parametrize("env", ["production", "", "Sandbox", None])
def test_a_target_that_does_not_state_sandbox_writes_nothing(env):
    w = _World(env=env)
    out = _run(S.lifecycle_earn_agent_workflows, w)
    for t in WF:
        assert out[t]["skip_reason"].startswith("NOT MEASURED") and "sandbox" in out[t]["skip_reason"], (env, t)
    assert not w.wfs and not w.orders and w.treasury == Decimal("1000")


def test_the_guild_off_writes_nothing_and_says_so():
    w = _World(guild=False)
    out = _run(S.lifecycle_earn_agent_workflows, w)
    who = {f"refusal: {t.replace('theprotocol_', '')} {S.BY_OTHER_AGENT}" for t in S.WF_WHO}   # 91-MT: they stand, said
    assert set(out) == set(WF) | who and all("guild_enabled false" in out[t]["skip_reason"] for t in (*WF, *who))
    assert all("NOT MEASURED: NOT MEASURED" not in out[t]["skip_reason"] for t in who)
    assert [t for t, _a in w.calls] == ["theprotocol_getPublicRegistryConfig"]


# ── an order's agreed test ─────────────────────────────────────────────────────────────────────────

def test_the_agreed_test_is_named_judged_and_settled_on_and_the_bounty_paid_once():
    w = _World()
    total0 = w.total()
    out = _run(S.lifecycle_earn_acceptance_tests, w)
    for t in (S.AGREE, S.VERDICT):
        assert _healthy(out, t), (t, out.get(t))
    assert _healthy(out, S.ACCEPTANCE_CLOSED_ROW), out[S.ACCEPTANCE_CLOSED_ROW]
    assert not w.problems, w.problems
    (o,) = w.orders.values()
    assert o["status"] == "settled" and o["skills"] == ["fixture:mcp-lifecycle"]
    fee = Decimal("0.01") * FEE_BPS / Decimal(10000)
    assert w.bal["did:worker"] == Decimal("0.01") - fee and w.fees == fee and w.escrow == 0 and w.total() == total0
    assert w.roles["did:attestor"] == {"attestor"}
    for tool, what in ((S.AGREE, "an order that exists nowhere"), (S.VERDICT, "an order that exists nowhere"),
                       (S.AGREE, S.BY_THE_WORKER),
                       (S.AGREE, "a second test for an order that has one"),
                       (S.VERDICT, S._WORKER_SIGNS[0][0]), (S.VERDICT, S._WORKER_SIGNS[1][0]),
                       (S.VERIFY, "a delivery whose agreed test has no verdict yet")):
        assert _healthy({"r": _refusal(out, tool, what)}, "r"), (tool, what, _refusal(out, tool, what))
    (v,) = w.verdicts[o["id"]]
    assert v["verdict"]["outcome"] == "passed" and v["verdict"]["checker"] == {"kind": "agent", "did": "did:attestor"}


def test_the_attestors_private_key_is_in_no_row_and_no_call():
    w = _World()
    out = _run(S.lifecycle_earn_acceptance_tests, w)
    (pem,) = w.pem_seen
    secret = pem.strip().splitlines()[1]
    assert secret not in json.dumps(out, default=str)
    assert secret not in json.dumps(w.calls, default=str)


@pytest.mark.parametrize("defect,tool,words", [
    ("agree_other_checker", S.AGREE, "not the run's attestor"),
    ("read_other_digest", S.AGREE, "public read names agreement"),
    ("verdict_not_kept", S.VERDICT, "holds no passed verdict"),
    ("verdict_says_failed", S.VERDICT, "outcome 'failed'"),
    ("gate_shut", S.VERDICT, "did not settle"),
])
def test_each_acceptance_rule_planted_wrong_turns_its_own_row_red(defect, tool, words):
    out = _run(S.lifecycle_earn_acceptance_tests, _World(**{defect: True}))
    assert _red(out, tool, words), (defect, out.get(tool))


def test_a_refusal_the_route_should_give_fails_its_refusal_row():
    out = _run(S.lifecycle_earn_acceptance_tests, _World(second_agree=True))
    assert _refusal(out, S.AGREE, "a second test for an order that has one").get("healthy") is False
    out = _run(S.lifecycle_earn_acceptance_tests, _World(any_key=True))
    assert _refusal(out, S.VERDICT, S._WORKER_SIGNS[0][0]).get("healthy") is False
    out = _run(S.lifecycle_earn_acceptance_tests, _World(gate_open=True))
    assert _refusal(out, S.VERIFY, "a delivery whose agreed test has no verdict yet").get("healthy") is False


@pytest.mark.parametrize("defect, words", [("agree_by_worker", "expected 4xx, got 201"),
                                           ("agree_refused_but_kept", "holds an agreed test after the worker's attempt"),
                                           ("agree_refused_for_state", "with HTTP 409, not one of [401, 403]")])
def test_the_workers_test_for_the_posters_order_is_refused_for_who_asks_and_names_nothing(defect, words):
    """90-MZ: let through, kept though refused, or refused for another reason than who asks: the refusal row is red, and where a test
    stands the poster's own is not named, so both tools say why they were not measured."""
    out = _run(S.lifecycle_earn_acceptance_tests, _World(**{defect: True}))
    row = _refusal(out, S.AGREE, S.BY_THE_WORKER)
    assert row.get("healthy") is False and words in str(row.get("fail_reason")), row
    if defect != "agree_refused_for_state":
        assert all("worker named" in str(out[t].get("skip_reason") or out[t].get("fail_reason")) for t in (S.AGREE, S.VERDICT)), out


@pytest.mark.parametrize("defect, which, words", [
    ("any_key", 0, "expected 4xx, got 201"),
    ("worker_verdict_kept", 0, "holds a verdict on the delivery after the worker's attempt"),
    ("worker_verdict_refused_for_shape", 0, "with HTTP 422, not one of [409]"),
    ("self_checker_taken", 1, "the answer does not say 'not_the_checker'"),
])
def test_a_verdict_the_worker_carries_is_refused_for_its_signature_and_leaves_nothing(defect, which, words):
    """90-MZ: taken, kept though refused, refused for its shape, or the self-named checker refused only for the key: the row of that
    attempt is red."""
    out = _run(S.lifecycle_earn_acceptance_tests, _World(**{defect: True}))
    row = _refusal(out, S.VERDICT, S._WORKER_SIGNS[which][0])
    assert row.get("healthy") is False and words in str(row.get("fail_reason")), row


def test_a_double_payout_or_a_ledger_delta_fails_the_acceptance_money_row():
    out = _run(S.lifecycle_earn_acceptance_tests, _World(double_pay=True))
    assert _red(out, S.ACCEPTANCE_CLOSED_ROW, "the worker got")
    out = _run(S.lifecycle_earn_acceptance_tests, _World(delta_after=True))
    assert _red(out, S.ACCEPTANCE_CLOSED_ROW, "delta read 0.0 before and 1.5 after")


def test_a_delivery_left_without_a_verdict_is_closed_by_the_attestors_could_not_check():
    """The passed verdict is refused: its row is red, and the close files could_not_check, which hands the decision to the poster's own
    check, so the order settles and keeps no escrow."""
    w = _World(passed_refused=True)
    out = _run(S.lifecycle_earn_acceptance_tests, w)
    assert out[S.VERDICT]["healthy"] is False
    (o,) = w.orders.values()
    assert o["status"] == "settled" and w.escrow == 0
    assert [v["verdict"]["outcome"] for v in w.verdicts[o["id"]]] == ["could_not_check"]
    assert _healthy(out, S.ACCEPTANCE_CLOSED_ROW), out[S.ACCEPTANCE_CLOSED_ROW]


def test_a_gate_that_never_opens_leaves_the_order_delivered_and_the_money_row_says_so():
    """The passed verdict is recorded and the verify still refused: one verdict per delivery, so the close can file nothing more."""
    out = _run(S.lifecycle_earn_acceptance_tests, _World(gate_shut=True))
    assert _red(out, S.ACCEPTANCE_CLOSED_ROW, "neither settled nor cancelled")


def test_shadow_settles_without_the_gate_refusal_row():
    w = _World(mode="shadow")
    out = _run(S.lifecycle_earn_acceptance_tests, w)
    assert _healthy(out, S.AGREE) and _healthy(out, S.VERDICT) and _healthy(out, S.ACCEPTANCE_CLOSED_ROW)
    assert not _refusal(out, S.VERIFY, "a delivery whose agreed test has no verdict yet"), "shadow never refuses the verify"


def test_mode_off_writes_no_row_at_all():
    w = _World(mode="off")
    assert _run(S.lifecycle_earn_acceptance_tests, w) == {}
    assert [t for t, _a in w.calls] == ["theprotocol_getPublicRegistryConfig"]


def test_a_target_that_states_no_mode_is_not_measured_and_nothing_is_guessed():
    w = _World()

    async def older(tool, args, jwt="", timeout=20):
        ok, body, code = await w.rpc(tool, args, jwt=jwt, timeout=timeout)
        if tool == "theprotocol_getPublicRegistryConfig":
            cfg = _parse(body)
            cfg.pop("guild_acceptance_mode")
            return ok, _body(cfg), code
        return ok, body, code
    out: Dict[str, dict] = {}
    asyncio.run(S.lifecycle_earn_acceptance_tests(older, _parse, _Bag(w), out))
    assert set(out) == {S.AGREE, S.VERDICT} and all("states no guild_acceptance_mode" in out[t]["skip_reason"] for t in out)
    assert [t for t, _a in w.calls] == ["theprotocol_getPublicRegistryConfig"]


@pytest.mark.parametrize("env", ["production", "", "Sandbox", None])
def test_acceptance_on_a_target_that_does_not_state_sandbox_keeps_the_refusals_and_writes_nothing(env):
    w = _World(env=env)
    out = _run(S.lifecycle_earn_acceptance_tests, w)
    for t in (S.AGREE, S.VERDICT):
        assert out[t]["skip_reason"].startswith("NOT MEASURED") and "sandbox" in out[t]["skip_reason"], (env, t)
    assert _healthy({"r": _refusal(out, S.AGREE, "an order that exists nowhere")}, "r")
    assert not w.orders and not w.roles and not w.keys and w.treasury == Decimal("1000")


def test_attested_not_open_or_no_role_is_not_measured_said():
    out = _run(S.lifecycle_earn_acceptance_tests, _World(kinds=("schema", "hash_match")))
    assert "attested kind" in out[S.AGREE]["skip_reason"]
    w = _World(role_refused=True)
    out = _run(S.lifecycle_earn_acceptance_tests, w)
    assert "attestor" in out[S.VERDICT]["skip_reason"] and not w.orders and not w.keys
    out = _run(S.lifecycle_earn_acceptance_tests, _World(), admin=False)
    assert all(out[t]["skip_reason"].startswith("NOT MEASURED") for t in (S.AGREE, S.VERDICT))


def test_the_contracts_name_the_lifecycles_that_now_measure_them():
    from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
    for t in WF:
        assert "earn_agent_workflows" in MCP_CONTRACTS[t].success_path_unmeasured, t
    for t in (S.AGREE, S.VERDICT):
        c = MCP_CONTRACTS[t]
        assert "earn_acceptance_tests" in c.success_path_unmeasured and c.expect_status == "error_4xx", t


# ── 89-MT5: a quantum test named for an order, read back through getQuantumAcceptance ─────────────────────

class _Quantum(_World):
    """_World with quantum workloads: the agreement route (routers/quantum_acceptance) and its public read."""

    def __init__(self, status: Optional[str] = "on", **kw):
        super().__init__(**kw)
        self.q_status, self.tests = status, {}

    async def rpc(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        if tool == "theprotocol_getPublicRegistryConfig":
            got = _parse((await super().rpc(tool, args, jwt, timeout))[1])
            if self.q_status is not None:
                got["quantum_workloads"] = {"status": self.q_status}
            return _yes(got)
        if tool == S.QUANTUM_READ:
            self.calls.append((tool, dict(args)))
            self.problems.extend(_schema_problems(tool, args, self.pub, True))
            rec = self.tests.get(args.get("ref"))
            if rec is None or args.get("rail") != "guild_work_order":
                return _no("404", "no_quantum_acceptance")
            ans = dict(rec)
            if self.d.get("other_digest"):
                ans["acceptance_digest"] = "sha256:" + "0" * 64
            if self.d.get("other_ref"):
                ans["ref"] = "gwo_someone_elses"
            if self.d.get("other_template"):
                ans["template"] = "repeat/v1.0"
            if self.d.get("no_work"):
                ans["agreement"] = {k: v for k, v in ans["agreement"].items() if k != "work"}
            if self.d.get("a_verdict"):
                ans["verdict"] = {"outcome": "passed"}
            return _yes(ans)
        if tool == S.ORDER_CANCEL and self.d.get("cancel_ignored"):
            self.calls.append((tool, dict(args)))
            return _yes({"status": "cancelled"})
        return await super().rpc(tool, args, jwt, timeout)

    async def admin(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        if tool == "theprotocol_adminRequest" and args["endpoint"] == "/api/v1/quantum/acceptance":
            self.calls.append((tool, dict(args)))
            assert args["method"] == "POST" and args["developer_jwt"] == "jwt:q-poster", "only the poster names a test"
            body = args["body"]
            order = self.orders[body["ref"]]
            assert body["rail"] == "guild_work_order" and order["status"] == "open" and order["poster"] == "did:q-poster"
            from agentvault_registry.services.quantum_receipts import check_agreement
            agreement = {**body["agreement"], "work": {"rail": body["rail"], "ref": body["ref"]}}
            assert check_agreement(agreement) == [], check_agreement(agreement)   # the route's own rules
            if self.d.get("agree_refused"):
                return _yes({"status_code": 422, "response": {"detail": "quantum_acceptance_invalid"}})
            self.tests[body["ref"]] = {"rail": body["rail"], "ref": body["ref"], "seq": None,
                                       "acceptance_digest": "sha256:" + "a" * 64, "template": agreement["template"],
                                       "rung": 1, "agreement": agreement, "verdict": None}
            return _yes({"status_code": 200, "response": dict(self.tests[body["ref"]])})
        return await super().admin(tool, args, jwt, timeout)


def test_the_quantum_test_is_named_read_back_and_its_order_cancelled():
    w = _Quantum()
    total0 = w.total()
    out = _run(S.lifecycle_earn_quantum_acceptance, w)
    assert _healthy(out, S.QUANTUM_READ) and _healthy(out, S.QUANTUM_CLOSED_ROW), out
    assert [o["status"] for o in w.orders.values()] == ["cancelled"]
    assert w.total() == total0 and w.escrow == 0 and w.bal["did:q-poster"] == Decimal(S.DUST)
    assert not w.problems, w.problems


@pytest.mark.parametrize("defect,words", [
    ("other_digest", "not the one the agreement was recorded with"),
    ("other_ref", "not the order"),
    ("other_template", "not 'answer-check/v1.0'"),
    ("no_work", "does not name the order as the work it settles"),
    ("a_verdict", "holds a verdict"),
])
def test_each_quantum_read_defect_turns_the_row_red(defect, words):
    out = _run(S.lifecycle_earn_quantum_acceptance, _Quantum(**{defect: True}))
    assert _red(out, S.QUANTUM_READ, words), out.get(S.QUANTUM_READ)


def test_an_order_left_open_is_said_on_the_runs_own_row():
    out = _run(S.lifecycle_earn_quantum_acceptance, _Quantum(cancel_ignored=True))
    assert _healthy(out, S.QUANTUM_READ) and _red(out, S.QUANTUM_CLOSED_ROW, "reads open after its cancel"), out


@pytest.mark.parametrize("world,why", [
    (dict(status=None), "states no quantum workloads"),
    (dict(status="off"), "states no quantum workloads"),
    (dict(guild=False), "guild_enabled false"),
    (dict(env=None), "sandbox"),
])
def test_a_target_that_cannot_hold_a_quantum_test_writes_nothing(world, why):
    w = _Quantum(**world)
    out = _run(S.lifecycle_earn_quantum_acceptance, w)
    assert why in out[S.QUANTUM_READ]["skip_reason"], out
    assert not w.orders and w.treasury == Decimal("1000")


def test_an_agreement_the_route_refuses_is_not_measured_and_the_order_still_cancelled():
    w = _Quantum(agree_refused=True)
    out = _run(S.lifecycle_earn_quantum_acceptance, w)
    assert "no quantum test could be agreed" in out[S.QUANTUM_READ]["skip_reason"]
    assert [o["status"] for o in w.orders.values()] == ["cancelled"] and _healthy(out, S.QUANTUM_CLOSED_ROW)



# ── 91-MT: another developer's agent acts on the owner's workflow ───────────────────────────────

def _who(out: Dict[str, dict], tool: str) -> dict:
    return _refusal(out, tool, S.BY_OTHER_AGENT)


def test_another_developers_agent_is_refused_each_act_on_the_owners_workflow_and_it_reads_as_before():
    w = _World()
    out = _run(S.lifecycle_earn_agent_workflows, w)
    for tool in S.WF_WHO:
        row = _who(out, tool)
        assert row.get("healthy") is True and not row.get("skip_reason") and row.get("contract_tier") == "2", (tool, row)
        assert _healthy(out, tool), (tool, out.get(tool))
    asked = [(t, a.get("step_key")) for t, a in w.calls if a.get("agent_jwt") == OTHER_AGENT]
    assert asked == [(S.START, None), (S.AGAIN, "a"), (S.SKIP, "a"), (S.CANCEL, None)], asked
    assert [o["status"] for o in w.orders.values()] == ["cancelled"] * 3


WHO_LIES = [(f"{k}_{how}", t, said) for t, k in WHO_KIND.items()
            for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"), ("for_state", "not one of"),
                              ("other_words", "does not say"))]


@pytest.mark.parametrize("lie, tool, said", WHO_LIES, ids=[x[0] for x in WHO_LIES])
def test_each_way_of_being_wrong_at_the_owners_door_turns_its_own_row_red(lie, tool, said):
    w = _World(lie=lie)
    out = _run(S.lifecycle_earn_agent_workflows, w)
    row = _who(out, tool)
    assert row.get("healthy") is False and said in str(row.get("fail_reason")), (lie, row)
    if lie.endswith(("_by_other", "_refused_but_done")):
        assert "not reached" in str((out.get(tool) or {}).get("skip_reason")), out.get(tool)
        assert all(o["status"] == "cancelled" for o in w.orders.values()), w.orders
    for t in S.WF_WHO:
        assert t == tool or _who(out, t), (lie, t)


def test_without_a_second_developer_the_four_rows_are_not_measured_and_the_owners_chain_runs(monkeypatch):
    class _NoOther(_Throwaways):
        async def developer(self, role: str, verify: bool = True):
            return {"why": "no developer could be made"} if role == "workflow-other" else await super().developer(role, verify)
    monkeypatch.setattr(S.ef, "Throwaways", _NoOther)
    out = _run(S.lifecycle_earn_agent_workflows, _World())
    for tool in S.WF_WHO:
        assert "no developer could be made" in str(_who(out, tool).get("skip_reason")), tool
        assert _healthy(out, tool), tool

