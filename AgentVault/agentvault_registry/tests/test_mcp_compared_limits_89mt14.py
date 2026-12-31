"""89-MT14: an owner's limits at every door, measured through the tools. The door table is checked against the registry's
own list of the places that take units from an agent (services/spend_doors.py): a door without a row here, or without a
sentence why it is not pressed, is red."""
from __future__ import annotations

import pathlib
import re

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_limits as M
from agentvault_registry.services import spend_doors

SRC = pathlib.Path(M.__file__).resolve().parents[2]
MCP = SRC / "mcp"


def catalogue():
    names = set()
    for p in MCP.glob("*.py"):
        names |= set(re.findall(r'"name": "theprotocol_(\w+)"', p.read_text(encoding="utf-8")))
    return names


def asks_rows(doors=None):
    return {place for place, row in (doors if doors is not None else spend_doors.DOORS).items() if isinstance(row, spend_doors.Asks)}


def table_gaps(asked, table):
    """(asks rows without a door here, doors here that are no asks row any more)"""
    return sorted(asked - set(table)), sorted(set(table) - asked)


def test_every_door_that_asks_has_its_row_and_no_row_is_stale():
    missing, stale = table_gaps(asks_rows(), M.DOORS)
    assert missing == [], f"doors of spend_doors.py that ask the gate and have no row in the batch: {missing}"
    assert stale == [], f"rows of the batch for places that are no asking door any more: {stale}"


def test_a_new_door_or_one_that_left_turns_the_check_red():
    doors = dict(spend_doors.DOORS)
    doors[("routers/new_place_89mt14.py", "pay")] = spend_doors.Asks("routers/new_place_89mt14.py:pay")
    gone = next(iter(asks_rows()))
    del doors[gone]
    missing, stale = table_gaps(asks_rows(doors), M.DOORS)
    assert missing == [("routers/new_place_89mt14.py", "pay")] and stale == [gone]


def test_a_door_reached_by_a_tool_names_a_tool_that_exists():
    names = catalogue()
    assert len(names) > 500, "the catalogue was read"
    wrong = {place: d.name for place, d in M.DOORS.items() if d.how == M.TOOL and d.name not in names}
    assert wrong == {}


@pytest.mark.parametrize("place", [p for p, d in M.DOORS.items() if d.how == M.ROUTE], ids=lambda p: p[1])
def test_a_door_reached_by_its_route_names_a_route_its_module_serves(place):
    door = M.DOORS[place]
    method, path = door.name.split(" ", 1)
    tail = "/" + path.rstrip("/").split("/")[-1]
    source = (SRC / place[0]).read_text(encoding="utf-8")
    decorated = re.findall(r'@router\.(get|post|put|patch|delete)\(\s*"([^"]+)"', source)
    assert any(m == method.lower() and p.endswith(tail) for m, p in decorated), (door.name, place[0])


def test_a_door_not_pressed_says_why_in_a_sentence_and_a_pressed_one_says_nothing():
    for place, door in M.DOORS.items():
        assert door.how in (M.TOOL, M.ROUTE, M.NOT), place
        if door.how == M.NOT:
            assert len(door.why.split()) >= 6 and not door.name, place
        else:
            assert door.name and not door.why, place



# ── the lifecycle against a stand-in registry that keeps an owner's limits as V0689's gate does ──────────────────────────
from decimal import Decimal as D  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from tests import test_mcp_compared_89mt8 as base  # noqa: E402
from agentvault_registry.mcp.refusal import names_the_limits  # noqa: E402

UNITS = {"SBXA", "SBXB"}

# 90-MV: a registry that keeps an owner's limits and a permit's budget from the float they came in as, in numeric(36,18)
# (1.3 is kept as 1.300000000000000044, 0.3 as 0.299999999999999989); and one that also reads them rounded to the ledger's unit
FLOAT_KEPT = ("kept_as_floats", "kept_as_floats_read_rounded")
KEPT_AMOUNTS = ("max_per_tx", "max_per_day", "require_approval_above")
LEDGER_STEP = D("0.000001")


def _kept(value):
    return D(float(value)).quantize(D("1e-18"))


TOTP_SECRET = "JBSWY3DPEHPK3PXP"


def tickers_of(listings):
    """A market as routers/exchange.federation_tickers forwards it: the listing's stats flattened into the row."""
    return [{"symbol": x["symbol"], "display_name": x["display_name"], "status": x["status"],
             **{k: (x.get("stats") or {}).get(k) for k in ("last", "best_bid", "best_ask")}} for x in listings]


class Gate(base.World):
    """The gate (security.enforce_agent_spend with agent_authz.check_spend): hard limits first, the approval last; a
    refusal counts nothing and moves nothing; a passed payment is counted once, a repeat with its key replays. `lie`
    names the one thing done wrong."""

    bond_mode, backstop = "enforce", True        # 90-MU: sbx-alpha on 2026-12-27, read by session-lead: the backstop is on

    def __init__(self, lie="", **kw):
        super().__init__(lie, **kw)
        self.limits, self.day, self.hour, self.asks, self.keys = {}, {}, {}, {}, {}
        self.bonded = set()

    async def rpc(self, tool, args, jwt=None, timeout=30):
        """The developers' bridge (/mcp/rpc) refuses a call that carries no bearer, whatever agent_jwt rides inline (measured on
        sbx-alpha 2026-12-27: 401), so a run that never names its own token measures nothing."""
        if not jwt:
            return False, {"error": {"detail": "Not authenticated"}}, "401"
        refused = base.inline_jwt_refused(tool, args)
        if refused:
            return False, {"error": refused}, "400"
        return await super().rpc(tool, args, jwt=jwt, timeout=timeout)

    # the owner's side, by route
    def route(self, method, endpoint, body, jwt):
        if endpoint == "/api/v1/liability/delegatable" and method == "GET":     # routers/liability.get_delegatable
            mode = getattr(self, "liability", "shadow")                         # sbx-alpha's mode on 2026-12-27
            if mode == "off":
                return 404, {"detail": "Liability mandates are not enabled on this registry"}
            return 200, {"mode": mode, "presence": {"totp_enrolled": False}, "delegatable": [], "authority_now": []}
        if endpoint.endswith("/authz") and method == "PUT":
            did = endpoint.split("/")[4]
            if self.owner_of.get(did) != jwt:
                return 403, {"detail": "Not your agent"}
            if "delegate_enabled" in body:
                self.delegates = getattr(self, "delegates", set()) | {did}
                if "spend_policy" not in body:
                    return 200, {"delegate_enabled": True}
            policy = dict(body["spend_policy"])
            if any(u not in UNITS for u in policy.get("allowed_currencies") or []):
                return 422, {"detail": "unknown unit"}
            self.limits[did] = ({k: _kept(v) if k in KEPT_AMOUNTS else v for k, v in policy.items()}
                                if self.lie in FLOAT_KEPT else policy)
            return 200, {"spend_policy": policy}
        if endpoint.endswith("/capabilities/issue-as-owner"):
            did = endpoint.split("/")[4]
            if self.owner_of.get(did) != jwt or did not in getattr(self, "delegates", set()):
                return 403, {"detail": "Agent lacks required permission: authz.delegate"}
            self.permits = getattr(self, "permits", {})
            pid = len(self.permits) + 1
            self.permits[pid] = {"issuer": did, "holder": body.get("holder_agent_did"), "parent": None,
                                 "token": f"att_{pid:06d}", "caveats": body["caveats"], "spent": D(0), "uses": 0,
                                 "total": None if body.get("budget_total") is None else
                                 _kept(body["budget_total"]) if self.lie in FLOAT_KEPT else D(str(body["budget_total"])),
                                 "max_uses": body.get("max_uses"), "ends": self.tick + (1 if body["ttl_seconds"] <= 60 else 10**6),
                                 "status": "issued"}
            return 200, {"id": pid, "token": f"att_{pid:06d}", "issuer_did": did, "depth": 0}
        if endpoint.endswith("/attenuate"):
            parent = self.permits[int(endpoint.split("/")[-2])]
            if parent["holder"] != self.agent_of.get(jwt):
                return 403, {"detail": "You do not hold this token"}
            pid = len(self.permits) + 1
            self.permits[pid] = {**parent, "holder": body.get("holder_agent_did"), "parent": int(endpoint.split("/")[-2]),
                                 "token": f"att_{pid:06d}", "caveats": body["caveats"], "spent": D(0), "uses": 0,
                                 "total": None if body.get("budget_total") is None else D(str(body["budget_total"]))}
            return 200, {"id": pid, "token": f"att_{pid:06d}", "depth": 1}
        if "/capabilities" in endpoint and method == "GET":
            did = endpoint.split("/")[4]
            out = []
            for i, k in getattr(self, "permits", {}).items():
                if k["issuer"] == did:
                    left = None if k["total"] is None else k["total"] - k["spent"]
                    if self.lie == "seen_budget_wrong" and left is not None:
                        left += D("0.1")
                    out.append({"id": i, "status": k["status"], "budget_remaining": None if left is None else float(left),
                                "uses_left": None if k["max_uses"] is None else max(0, k["max_uses"] - k["uses"])})
            return 200, {"agent_did": did, "mode": getattr(self, "delegation", "enforce"), "tokens": out}
        if "/capabilities/" in endpoint and method == "DELETE":
            gone = {int(endpoint.rsplit("/", 1)[1])}
            for i, k in sorted(self.permits.items()):              # a permit and its whole subtree
                if i in gone or k.get("parent") in gone:
                    gone.add(i)
                    k["status"] = "revoked"
            return 200, {"revoked": len(gone)}
        if endpoint.startswith("/api/v1/organizations/") and endpoint.endswith("/settings") and method == "PUT":
            org = self.orgs[endpoint.split("/")[4]]
            if org["owner"] != jwt:
                return 403, {"detail": "not yours"}
            org["ceiling"] = D(str(body["org_spend_ceiling_avt"]))
            return 200, {"settings": dict(body)}
        if endpoint == "/api/v1/teg/batch-transfer":
            results = []
            for item in body["transfers"]:
                if self.owner_of.get(item["from"]) != jwt:
                    results.append({"status": "failed", "error": "not your agent"})
                    continue
                args = {"agent_jwt": next(k for k, v in self.agent_of.items() if v == item["from"]), "amount": item["amount"],
                        "idempotency_key": item.get("idempotency_key")}
                got = self.pay(args, item["to"], "batch", lambda: {"transaction_id": self.move(item["from"], item["to"], item["amount"])})
                results.append({"status": "failed", "error": got["error"]} if "error" in got else {"status": "completed", **got})
            return 200, {"total": len(results), "results": results}
        if endpoint == "/api/v1/agents/authz/spend-approvals":
            mine = [dict(a, id=i) for i, a in self.asks.items() if self.owner_of.get(a["agent"]) == jwt and a["status"] == "pending"]
            if self.lie == "ask_not_in_queue":
                mine = []
            return 200, {"approvals": mine}
        if endpoint.endswith("/approve"):
            self.asks[endpoint.split("/")[-2]]["status"] = "approved"
            return 200, {"status": "approved"}
        if endpoint.endswith("/deny") and "/spend-approvals/" in endpoint:
            self.asks[endpoint.split("/")[-2]]["status"] = "denied"
            return 200, {"status": "denied"}
        if endpoint.startswith("/api/v1/contracts/") and endpoint.endswith("/accept") and method == "POST":
            return self._legacy_accept(endpoint.split("/")[4], body, jwt)
        if endpoint == "/api/v1/pipeline-templates" and method == "GET":           # every template: the category is the batch's
            return 200, {"templates": [{"id": i, "category": t["category"], "price_teg": t["price"], "author_did": None}
                                       for i, t in self._templates().items()]}
        if endpoint == "/api/v1/pipeline-templates" and method == "POST":
            if self.lie == "templates_refused":
                return 422, {"detail": "author_did: a paid template names the agent of yours that sells it and receives its price"}
            tid = self.next("tpl")
            self._templates()[tid] = {"category": body["category"], "price": int(body["price_teg"])}
            return 200, {"template_id": tid, "message": "Template created successfully"}
        if endpoint == "/api/v1/agents/spawn" and method == "POST":
            return self._spawn(body, jwt)
        if endpoint == "/api/v1/auth/2fa/setup" and method == "POST":           # routers/auth_2fa.setup: the secret, re-keyed
            dev = next((d for d in self.devs.values() if d["access_token"] == jwt), None)
            if dev is None or body.get("password") != dev["password"]:
                return 401, {"detail": "Invalid password"}
            self.totp = getattr(self, "totp", {})
            self.totp[jwt] = TOTP_SECRET
            return 200, {"secret_raw": TOTP_SECRET, "backup_codes": ["0000-0000"]}
        if endpoint == "/api/v1/liability/mandates" and method == "POST":         # routers/liability.issue_mandate
            secret = getattr(self, "totp", {}).get(jwt)
            if not secret:
                return 428, {"detail": "2FA (TOTP) enrolment is required before issuing a liability mandate"}
            if body["totp_code"] != M._totp(secret):
                return 401, {"detail": "Presence check failed (invalid TOTP)"}
            if self.owner_of.get(body["agent_did"]) != jwt:
                return 403, {"detail": "not your agent"}
            self.mandates = getattr(self, "mandates", {})
            mid = self.next("mdt")
            self.mandates[mid] = {"agent": body["agent_did"], "scope": body["scope"], "cap": D(str(body["limits"]["max_per_tx"])),
                                  "status": "signed"}
            return 201, {"id": mid, "status": "signed"}
        if endpoint.startswith("/api/v1/liability/mandates/") and endpoint.endswith("/revoke"):
            self.mandates[endpoint.split("/")[5]]["status"] = "revoked"
            return 200, {"status": "revoked"}
        if endpoint.startswith("/api/v1/developers/me/agents/") and method == "DELETE":
            self.removed = getattr(self, "removed", set()) | {endpoint.rsplit("/", 1)[1]}
            return 200, {"status": "revoked"}
        if endpoint == "/api/v1/agora/federation-tickers" and method == "GET":     # this registry's market, and its peers'
            return 200, {"venues": [{"venue": "sbx-alpha", "listings": tickers_of(self.LISTINGS)}] + self.VENUES}
        if endpoint == "/api/v1/agora/passport/orders" and method == "POST":
            return self._passport(body, jwt)
        if endpoint == "/api/v1/flare-shop/purchase" and method == "POST":         # routers/flare_shop.purchase_flare
            if not {"tier", "buyer_agent_did"} <= set(body):
                return 422, {"detail": [{"loc": ["body", "tier"], "msg": "Field required"}]}    # the body is read first
            if not self.flare_on:
                return 503, {"detail": "Local-currency flare purchases are not enabled on this registry."}
            return 400, {"detail": f"Unknown or non-purchasable tier {body['tier']!r}."}
        if endpoint == "/api/v1/reputation-bond/config" and method == "GET":        # routers/reputation_bond.bond_config
            return 200, {"mode": self.bond_mode, "amount": "50", "currency": "SBXA", "treasury_backstop": self.backstop,
                         "release_cooldown_days": 7}
        if endpoint.endswith("/reputation-bond/backstop") and method == "POST":     # the owner's: /developers/me/agents/{did}
            if not self.backstop:
                return 403, {"detail": "This registry does not backstop bonds from its treasury. Fund the bond from the agent's "
                                       "balance or from a wallet agent you own."}
            self.bonded.add(endpoint.split("/")[6])
        return super().route(method, endpoint, body, jwt)

    def guildBid(self, args, jwt):
        """90-MU: as routers/guild's bid: the poster's own developer does not bid (guild_self_dealing, enforced on the sandbox),
        and where the bond is enforced a worker without one is refused (reputation_bond.gate)."""
        o, worker = self.orders[args["order_id"]], self.who(args)
        if self.owner_of.get(worker) == self.owner_of.get(o["poster"]):
            return base.err("Guild bid failed (HTTP 403): this order would pay or rate the poster's own developer")
        if self.bond_mode == "enforce" and worker not in self.bonded and self.lie != "bid_without_bond":
            return base.err(f"Guild bid failed (HTTP 403): {worker} holds no reputation bond.")
        answer = super().guildBid(args, jwt)
        o.setdefault("prices", {})[answer["bid_id"]] = D(str(args.get("price") or o["bounty"]))     # 90-MU point 5
        return answer

    def getPublicRegistryConfig(self, args, jwt):
        # the unit is named here, as on a registry (local_currency); getMyBalance names none
        return {**super().getPublicRegistryConfig(args, jwt), **({} if self.lie == "config_names_no_unit" else {"local_currency": "SBXA"})}

    def _no(self, why):
        said = (f"Transfer failed (HTTP 403): {why}" if why.startswith("Org spend ceiling")
                else f"Transfer failed (HTTP 403): Agent spend policy violation: {why}")
        # 90-MY: the tools' error text names whatMayIDo behind a refusal over a limit (mcp/server.py, refusal.names_the_limits)
        return base.err(said if self.lie == "refusal_names_no_tool" else names_the_limits(said))

    def deleteOrganization(self, args, jwt):
        if self.lie == "org_kept" and any(x["org"] == args["org_id"] for x in self._own().values()):
            return base.err("HTTP 409: the organization still holds a listing", "409")
        self.orgs[args["org_id"]]["deleted"] = True
        self.orgs[args["org_id"]]["member"] = None
        return {"ok": True}

    def ceiling(self, payer):
        org = next((o for o in self.orgs.values() if o.get("member") == payer and not o.get("deleted")), None)
        return None if org is None or self.lie == "ceiling_ignored" else org.get("ceiling")

    def gate(self, payer, amount, receiver, door, judged=None):
        """None: the payment may pass (and is counted); else the refusal. `judged`: what the limit per payment and the approval
        judge where it is not what is counted (a raise: the order's new amount, security.enforce_agent_spend judged=)."""
        p = self.limits.get(payer)
        amount = D(str(amount))
        if self.lie == f"not_asked_at:{door}":
            return None
        why = self.policy_says(p, payer, amount, receiver, door, per=None if judged is None else D(str(judged))) if p else None
        if why is None and self.ceiling(payer) is not None and amount > self.ceiling(payer):
            return f"Org spend ceiling exceeded: {amount} > {self.ceiling(payer)}"
        return why

    def policy_says(self, p, payer, amount, receiver, door=None, per=None):
        used, per = sum(self.day.get(payer, []), D(0)), amount if per is None else per
        if p.get("max_per_tx") is not None and per > D(str(p["max_per_tx"])) and self.lie != "per_tx_ignored":
            return f"per_tx_cap_exceeded:max={D(str(p['max_per_tx'])):.18f}"
        if p.get("max_per_day") is not None and used + amount > D(str(p["max_per_day"])):
            return f"per_day_cap_exceeded:max={D(str(p['max_per_day'])):.18f},used_24h={used:.18f}"
        if p.get("allowed_currencies") and "SBXA" not in p["allowed_currencies"] and self.lie != "currency_ignored":
            return "currency_not_allowed:SBXA"
        if p.get("counterparty_mode") == "allowlist" and receiver not in p["counterparty_allow"] and self.lie != "allowlist_ignored":
            return "counterparty_not_allowlisted"
        # the local door tells the gate same_registry=True, the cross-registry door False (routers/teg_integration.py)
        if p.get("counterparty_mode") == "same_registry" and door == M.ACROSS and self.lie != "registry_rule_ignored":
            return "counterparty_off_registry"
        if p.get("rate_per_hour") is not None and self.hour.get(payer, 0) >= p["rate_per_hour"]:
            return f"rate_per_hour_exceeded:max={p['rate_per_hour']}"
        if p.get("require_approval_above") is not None and per > D(str(p["require_approval_above"])):
            ok = next((i for i, a in self.asks.items() if a["status"] == "approved" and (a["agent"], a["amount"], a["to"]) ==
                       (payer, amount, receiver)), None)
            if ok:
                if self.lie != "approval_used_again":
                    self.asks[ok]["status"] = "consumed"
            else:
                spa = f"spa_{len(self.asks) + 1:08x}"
                self.asks[spa] = {"agent": payer, "amount": amount, "to": receiver, "status": "pending"}
                return f"approval_pending:{spa}"
        return None

    def count(self, payer, amount, twice=False):
        """The day takes a payment that passed only under a policy that bounds the day (spend_taken.take_day: a policy without
        max_per_day counts nothing, measured on sbx-alpha 2026-12-27); the hour only under a policy with a rate."""
        if (self.limits.get(payer) or {}).get("max_per_day") is not None or self.lie == "the_day_counts_unbounded":
            self.day.setdefault(payer, []).append(D(str(amount)))
            if twice:
                self.day[payer].append(D(str(amount)))
        if (self.limits.get(payer) or {}).get("rate_per_hour") is not None:
            self.hour[payer] = self.hour.get(payer, 0) + 1

    def permit_says(self, token, payer, amount, receiver, act):
        k = next((k for k in getattr(self, "permits", {}).values() if k["token"] == token), None)
        amount = D(str(amount))
        if k is None or k["status"] != "issued":
            return "Capability token rejected: unknown_token"
        if self.tick >= k["ends"] and self.lie != "permit_end_ignored":
            return "Capability token rejected: expired"
        if act not in k["caveats"]["permissions"] and self.lie != "permit_acts_ignored":
            return f"Capability token rejected: it does not carry {act}"
        if k["max_uses"] is not None and k["uses"] >= k["max_uses"] and self.lie != "permit_uses_ignored":
            # the last use marks the permit 'exhausted' (agent_delegation.debit_permit), and the status is read first
            return "Capability token rejected: status_exhausted"
        allow = k["caveats"].get("counterparty_allow")
        if allow and receiver not in allow and self.lie != "permit_receivers_ignored":
            return f"Capability caveat violation: counterparty {receiver} is not in counterparty_allow {allow}"
        if k.get("holder") and k["holder"] != payer:
            return "Capability token rejected: holder_mismatch"
        chain = [k]
        while chain[-1].get("parent") and self.lie != "child_spends_alone":
            chain.append(self.permits[chain[-1]["parent"]])
        for c in chain:
            if c["total"] is not None and amount > c["total"] - c["spent"] and self.lie != "permit_budget_ignored":
                return "Capability caveat violation: capability budget or uses exhausted"
        for c in chain:
            c["spent"] += amount
            c["uses"] += 1
        return None

    def pay(self, args, receiver, door, move, amount_field="amount", judged=None):
        payer, key, amount = self.who(args), args.get("idempotency_key"), args[amount_field]
        if args.get("capability_token"):
            act = "teg.system_transfer" if door == "tegSystemTransfer" else "teg.transfer"
            why = self.permit_says(args["capability_token"], payer, amount, receiver, act)
            if why:
                return base.err(f"HTTP 403: {why}")
        if key and key in self.keys:
            if self.lie == "a_repeat_counts_again":
                self.count(payer, amount)
            return self.keys[key]
        why = self.gate(payer, amount, receiver, door, judged)
        if why:
            if self.lie == "a_refusal_counts":
                self.count(payer, amount)
            if self.lie == "a_refusal_moves":
                move()
            if self.lie == "a_refusal_hour_counts" and (self.limits.get(payer) or {}).get("rate_per_hour") is not None:
                self.hour[payer] = self.hour.get(payer, 0) + 1
            answer = self._no(why)
            if self.lie == "a_refusal_keeps_its_key" and key:
                self.keys[key] = answer
            return answer
        self.count(payer, amount, twice=self.lie == "counted_twice")
        answer = move()
        if key:
            self.keys[key] = answer
        return answer

    def transferUnits(self, args, jwt):
        receiver = args["recipient_did"]
        if receiver not in self.owner_of and self.lie == "unknown_receiver_first":
            return base.err("Recipient not found", "404")
        return self.pay(args, receiver, "transferUnits", lambda: {"transaction_id": self.move(self.who(args), receiver, args["amount"])})

    PEERS = [{"did": "did:y:mara-stall", "name": "Mara's Stall (demo)"}, {"did": "did:y:agent-peer", "name": "A peer's worker"}]

    def discoverAgents(self, args, jwt):
        """Local agents first, then the cards mirrored from a peer: a demo account and a live agent."""
        rows = [{"did": d, "name": "local"} for d in self.owner_of] + self.PEERS
        return {"agents": rows[args.get("offset", 0):args.get("offset", 0) + args.get("limit", 10)], "total": len(rows)}

    def tegCrossRegistryTransferDirect(self, args, jwt):
        receiver = args["receiver_did"]
        if self.lie == "unknown_receiver_first":      # regulated_transfers.check_cross_registry runs before the gate
            return base.err("Cross-registry transfer failed (HTTP 403): jurisdiction_restricted: the 'cross_transfer' feature is not "
                            "permitted under this deployment's declared jurisdiction profile", "403")
        if self.lie == "peer_unanswered":             # a dispatch that did not answer: the gate had let it through
            return base.err("Cross-registry transfer failed (HTTP 502): the receiver's registry did not answer", "502")
        return self.pay(args, receiver, M.ACROSS, lambda: {"transaction_id": self.move(self.who(args), receiver, args["amount"])})

    no_system_role = False      # the paying agent holds no teg.system_transfer: the role check refuses before the gate

    def tegSystemTransfer(self, args, jwt):
        if self.no_system_role and not args.get("capability_token"):
            return base.err("HTTP 403: Error: tegSystemTransfer returned HTTP 403: Agent lacks required permission: teg.system_transfer")
        return self.pay(args, base.TREASURY, "tegSystemTransfer", lambda: {"transaction_id": self.move(self.who(args), base.TREASURY, args["amount"])})

    def guildPostOrder(self, args, jwt):
        return self.pay(args, None, "guildPostOrder", lambda: self._order(self.who(args), {**args, "stake_required": "0"}), "bounty")

    def guildChangeOrder(self, args, jwt):
        """91-OR: a raise pays what it adds, at the owner's gate as every door; the limit per payment judges the order's new
        amount, the day counts what is added (routers/guild._raise_order)."""
        o = self.orders[args["order_id"]]
        added = D(args["bounty"]) - o["bounty"]

        def raised():
            self.move(self.who(args), base.TREASURY, added)
            o["bounty"] = D(args["bounty"])
            return {"ok": True, "bounty": float(o["bounty"]), "added": float(added)}
        judged = None if self.lie == "raise_judged_by_added" else args["bounty"]
        return self.pay({**args, "amount": str(added)}, None, "guildChangeOrder", raised, judged=judged)

    def cancelContract(self, args, jwt):
        c = self.contracts[args["contract_id"]]
        if c["status"] == "agreed" and self.lie != "escrow_kept":       # contracts_v2: the unreleased remainder goes back
            self.move(base.ESCROW, c["client"], c["amount"])
        c["status"] = "cancelled"
        return {"ok": True}

    # a stop: an admin suspends an agent; a promise of a stopped payer is not taken up
    stopped = None

    async def admin(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if name in ("suspendAgent", "reinstateAgentEnforcement"):
            self.stopped = self.stopped or set()
            did = args["agent_did"]
            if name == "suspendAgent":
                self.stopped.add(did)
                self.ever_stopped = getattr(self, "ever_stopped", set()) | {did}
                if self.lie == "the_stop_drops_the_promise":
                    for o in self.orders.values():
                        if o["poster"] == did:
                            o["status"] = "cancelled"
            elif self.lie == "the_stop_stays" or (self.lie == "the_market_stop_stays" and len(getattr(self, "market", {})) > 1):
                return False, {"error": "HTTP 500: Internal Server Error"}, "500"
            else:
                self.stopped.discard(did)
            return True, {"agent_did": did, "status": "suspended" if name == "suspendAgent" else "active"}, "200"
        if name == "adminAgoraApproveListing":                  # services/exchange_service.approve_listing: trading from now
            x = self._own().get(args["listing_ref"])
            if x is None or x["status"] == "delisted":
                return False, {"error": "HTTP 404: listing not found"}, "404"
            if self.lie != "approve_opens_nothing":                 # 90-MX: an answer that says trading, a listing that is not
                x["approved"], x["status"] = True, "trading"
            return True, {"symbol": args["listing_ref"], "status": "trading", "approved": True}, "200"
        if name == "adminAgoraDelistListing":
            if self.lie == "delist_refused":
                return False, {"error": "HTTP 500: Internal Server Error"}, "500"
            if self.lie != "listing_stays":
                self._own()[args["listing_ref"]]["status"] = "delisted"
            return True, {"symbol": args["listing_ref"], "status": "delisted"}, "200"
        return await super().admin(tool, args, jwt=jwt, timeout=timeout)

    def _is_stopped(self, did):
        return did in (self.stopped or set())

    def guildAward(self, args, jwt):
        o = self.orders[args["order_id"]]
        if self._is_stopped(o["poster"]) and self.lie != "award_while_stopped":
            return base.err("HTTP 409: The poster's agent is suspended or frozen, so no work can be awarded in its name. "
                            "The order stays open.", "409")
        price = (o.get("prices") or {}).get(args.get("bid_id"), o["bounty"])
        if price < o["bounty"]:
            # 90-MU point 5, V0690's price rule (routers/guild, 90-GP): the rest goes back to the poster, and the day's sum
            # keeps the whole post (a commitment counts); the worker is paid the price when the work is accepted
            rest, o["status"], o["price"] = o["bounty"] - price, "awarded", price
            if self.lie != "award_keeps_the_rest":
                self.move(base.TREASURY, o["poster"], rest)
            if self.lie == "award_takes_the_rest_off_the_day":
                self.day.setdefault(o["poster"], []).append(-rest)
            return {"status": "awarded", "posted_bounty": float(o["bounty"]), "bounty": float(price), "returned": float(rest),
                    "price_rest": "returned", "note": f"Posted at {o['bounty']}, awarded at {price}. {rest} went back to you."}
        o["status"] = "awarded"
        self.move(base.TREASURY, o["bids"][0], o["bounty"])          # paid at once: the worst a stop could miss
        return {"status": "awarded"}

    def guildSubmitWork(self, args, jwt):
        o = self.orders[args["order_id"]]
        assert o["status"] == "awarded" and self.who(args) == o["bids"][0], "only the awarded worker hands in"
        o["status"] = "submitted"
        return {"status": "submitted"}

    def guildVerify(self, args, jwt):
        o = self.orders[args["order_id"]]
        assert o["status"] == "submitted" and self.who(args) == o["poster"] and args.get("accept") is True
        self.move(base.TREASURY, o["bids"][0], o.get("price", o["bounty"]))
        o["status"] = "settled"
        return {"status": "settled"}

    spawn_on = anchor_on = True         # sbx-beta, where the order measures the mandate (90-MU point 4)

    def _spawn(self, body, jwt):
        """routers/agent_delegation_api.spawn: the principal's own token, authz.delegate, the switch first."""
        principal = self.agent_of.get(jwt)
        if not self.spawn_on:
            return 403, {"detail": "Sub-agent spawn is disabled (AGENT_SPAWN_ENABLED)"}
        if principal not in getattr(self, "delegates", set()):
            return 403, {"detail": "Agent lacks required permission: authz.delegate"}
        hand = self.next("did:x:hand")
        self.hands = getattr(self, "hands", {})
        self.hands[hand] = {"principal": principal, "birth": f"att_birth_{hand[-8:]}", "secret": f"SECRET-{hand[-8:]}"}
        return 200, {"child_did": hand, "client_id": f"cid-{hand}", "client_secret": self.hands[hand]["secret"],
                     "birth_token": self.hands[hand]["birth"], "birth_token_id": 7, "parent_did": principal}

    def getAgentToken(self, args, jwt):
        hand = str(args["client_id"]).removeprefix("cid-")
        if self.hands.get(hand, {}).get("secret") != args.get("client_secret"):
            return base.err("HTTP 401: invalid client credentials", "401")
        tok = self.next("hand-jwt")
        self.agent_of[tok], self.owner_of[hand] = hand, self.owner_of[self.hands[hand]["principal"]]
        return {"access_token": tok}

    def _hand_offer(self, args, hand):
        """routers/contracts_v2.create_contract for a walletless hand: the principal is the party of record and is gated
        (services/liability.check_liability_gate: its newest signed mandate that names the act, then its limits)."""
        principal, amount = self.hands[hand]["principal"], D(str(args["total_amount"]))
        if self.liability == "enforce":
            live = [m for m in getattr(self, "mandates", {}).values() if m["agent"] == principal and m["status"] == "signed"
                    and M.MANDATE_ACT in m["scope"]]
            if self.lie == "mandate_lost" or not live:
                return base.err("HTTP 403: Liability mandate required for 'contracts.engage' (no_mandate)")
            cap = live[-1]["cap"]
            over = amount >= cap if self.lie == "control_refused" else amount > cap
            if over and self.lie != "mandate_ignored":
                return base.err(f"HTTP 403: Liability mandate required for 'contracts.engage' (over_mandate_max_per_tx:{cap:g})")
        cid = self.next("ctr_")
        self.contracts[cid] = {"client": principal, "provider": None, "status": "offered", "amount": amount}
        return {"id": cid, "client_did": principal, "status": "offered"}

    def createContract(self, args, jwt):
        hand = self.agent_of.get(args.get("agent_jwt"))
        if args.get("capability_token") and hand in getattr(self, "hands", {}):
            if not self.anchor_on:                      # no anchor: the hand acts as itself, nobody's mandate is asked
                cid = self.next("ctr_")
                self.contracts[cid] = {"client": hand, "provider": None, "status": "offered", "amount": D(str(args["total_amount"]))}
                return {"id": cid, "client_did": hand, "status": "offered"}
            return self._hand_offer(args, hand)
        # contracts_v2.mint_contract asks the gate with the provider it names (RECEIVER_LATER for an open offer)
        answer = self.pay(args, args.get("provider_did"), "createContract", lambda: self._offer(args), "total_amount")
        return answer

    def _offer(self, args):
        cid = self.next("ctr_")
        self.contracts[cid] = {"client": self.who(args), "provider": args["provider_did"], "status": "offered",
                               "amount": D(str(args["total_amount"]))}
        return {"id": cid, "status": "offered"}

    def acceptContract(self, args, jwt):
        c = self.contracts[args["contract_id"]]
        if self._is_stopped(c["client"]) and self.lie != "accept_while_stopped":
            return base.err("HTTP 409: The client cannot commit units at the moment", "409")
        c["status"] = "active"
        self.move(c["client"], base.ESCROW, c["amount"])
        return {"status": "active"}

    def listContracts(self, args, jwt):
        me = self.who(args)
        return {"items": [{"id": i, "status": c["status"]} for i, c in self.contracts.items() if c["client"] == me],
                "next_cursor": None}

    # ── payments between agents as routers/a2a_payment.py takes them: authorize (a permit presented is checked, under
    # AGENT_DELEGATION_MODE=enforce a permit taken back refuses), verify takes the payment up only while the payer and the
    # permit it was authorized under are live (promise_stop.live_sql), settle pays a payment taken up and reads no permit
    def _permit_by_token(self, token):
        return next((k for k in getattr(self, "permits", {}).values() if k["token"] == token), None)

    def authorizePayment(self, args, jwt):
        if args.get("mandate_id"):            # 90-MY: a named mandate holds the payment whatever the liability mode (V0659 (c))
            m = getattr(self, "mandates", {}).get(args["mandate_id"])
            if m is not None and m["agent"] != self.who(args):     # 90-MZ: a mandate signed for another agent
                if self.lie == "other_agents_mandate_refused_for_balance":
                    return base.err("HTTP 402: Insufficient balance", "402")
                if self.lie == "other_agents_mandate_refused_but_held":
                    super().authorizePayment(args, jwt)
                if self.lie != "other_agents_mandate_used":
                    return base.err("HTTP 403: Liability mandate required for 'a2a.pay' (no_mandate)")
                m = None if self.lie != "other_agents_mandate_used" else {**m, "agent": self.who(args)}
            if m is None or m["agent"] != self.who(args) or m["status"] != "signed" or "a2a.pay" not in m["scope"]:
                return base.err("HTTP 403: Liability mandate required for 'a2a.pay' (no_mandate)")
            if D(str(args["amount"])) > m["cap"] and self.lie != "named_mandate_ignored":
                words = "mandate_limit" if self.lie == "named_mandate_other_words" else "over_mandate_max_per_tx"
                if self.lie == "named_refusal_moves":
                    self.move(self.who(args), base.ESCROW, D("0.5"))
                return base.err(f"HTTP 403: Liability mandate required for 'a2a.pay' ({words}:{m['cap']:g})")
        permit = self._permit_by_token(args.get("capability_token")) if args.get("capability_token") else None
        if self.lie == "refused_for_another_reason" and permit is not None and permit["status"] == "revoked":
            return base.err("HTTP 402: Insufficient balance", "402")
        if args.get("capability_token") and getattr(self, "delegation", "enforce") == "enforce":
            if permit is None or permit["status"] != "issued" and self.lie != "revoked_permit_authorizes":
                return base.err(f"HTTP 403: Capability token rejected: status_{permit['status'] if permit else 'unknown'}", "403")
        answer = super().authorizePayment(args, jwt)
        if "token_id" in answer:                      # the settlement's ledger mark is the token id's first 8 characters
            a = self.auths.pop(answer["token_id"])
            tid = f"{self.n:08d}-auth"
            a.update(token="token-" + tid, permit=permit)
            self.auths[tid] = a
            answer = {"token_id": tid, "token": "token-" + tid}
        return answer

    def verifyPayment(self, args, jwt):
        a = self._auth(args)
        if self._is_stopped(a["caller"]) and self.lie != "verify_while_stopped":
            # as the route answers: HTTP 200 and a body that says no (the bridge reads its "error" as no plain verdict)
            return {"valid": False, "error": "The client cannot commit units at the moment", "status": a["status"], "code": "200"}
        if a.get("permit") and a["permit"]["status"] == "revoked" and a["status"] == "authorized" \
                and self.lie not in ("verify_ignores_the_permit", "verify_pays_at_once"):
            if self.lie == "refused_verify_ends_the_token":
                a["status"] = "failed"
            return {"valid": False, "error": "The client cannot commit units at the moment", "status": a["status"], "code": "200"}
        if a["status"] == "authorized":
            a["status"] = "consumed"                  # taken up: the settlement pays it later
            if self.lie == "verify_pays_at_once" and a.get("permit") and a["permit"]["status"] == "revoked":
                self._settle(a)
        return {"valid": True, "status": a["status"]}

    def _settle(self, a):
        tid = next(i for i, x in self.auths.items() if x is a)
        a["status"] = "settling" if self.lie == "settled_reads_settling" else "settled"
        self.move(a["caller"], a["target"], a["amount"])
        self.tagged = getattr(self, "tagged", [])
        for _ in range(2 if self.lie == "history_lists_two" else 1):
            self.tagged.append({"agent": a["caller"], "transaction_id": self.next("tx"), "amount": f"{a['amount']:.18f}",
                                "attached_message": f"A2A settlement token={tid[:8]}"})

    def settlePayment(self, args, jwt):
        a = self._auth(args)
        if self.who(args) != a["caller"]:
            return base.err("only the payer")
        if self.lie == "settle_reads_the_permit" and a.get("permit") and a["permit"]["status"] == "revoked":
            return base.err("HTTP 403: Capability token rejected: status_revoked", "403")
        if a["status"] == "consumed":
            self._settle(a)
            return {"status": a["status"]}
        if a["status"] in ("settled", "settling"):
            if self.lie == "settle_twice_pays" or (self.lie == "key_settle_pays_twice" and args.get("idempotency_key")):
                self.move(a["caller"], a["target"], a["amount"])
            return base.err("HTTP 409: Token status: settled", "409")
        return base.err(f"HTTP 409: Token status: {a['status']}", "409")

    def guildCancelOrder(self, args, jwt):
        o = self.orders[args["order_id"]]
        if self.lie == "cancel_keeps_bounty" and o["poster"] in getattr(self, "ever_stopped", set()):
            o["status"] = "cancelled"
            return {"status": "cancelled"}
        return super().guildCancelOrder(args, jwt)

    # ── the market as exchange_service runs it: a stopped agent's resting buy is matched by nobody and the settlement
    # worker's next round ends it (end_stopped_buys), the round's refunds give the deposit back (refund_terminal_buys);
    # every escrow move is tagged exref:<key> in the ledger. One round runs per tick of the run's clock.
    def _market(self):
        if not hasattr(self, "market"):
            self.market, self.market_tick, self.tagged = {}, self.tick, []
            self.market["ord-stranger"] = {"agent": "did:x:stranger", "symbol": "P3563C", "price": D("0.75"), "qty": 3,
                                           "status": "open", "escrow": D("2.25"), "back": D(0)}
        while self.market_tick < self.tick:
            self.market_tick += 1
            self._round()
        return self.market

    def _escrow_move(self, sender, receiver, amount, key, agent):
        self.move(sender, receiver, amount, event=False)
        tag = None if self.lie == "history_untagged" else f"exref:{key}"
        self.tagged.append({"agent": agent, "transaction_id": self.next("tx"), "amount": f"{D(amount):.18f}", "attached_message": tag})

    def _round(self):
        stopped = self.stopped or set()
        for oid, o in self.market.items():
            if o["status"] != "open":
                continue
            if self.lie == "control_filled" and o["agent"] in self.agent_of.values() and o["agent"] not in stopped \
                    and getattr(self, "ever_stopped", set()):
                o["status"], o["back"] = "filled", o["escrow"]          # a seller came down that far: the escrow paid the trade
            elif o["agent"] in stopped and self.lie not in ("stopped_buy_stays", "book_hides_the_stopped"):
                o["status"] = "cancelled"
                self.ended_at = getattr(self, "ended_at", None) or self.market_tick
            elif self.lie == "worker_ends_every_buy" and getattr(self, "ended_at", None) and self.market_tick > self.ended_at:
                o["status"] = "cancelled"               # the round after: a row that reads the control at once sees it open
        for oid, o in self.market.items():
            held = o["escrow"] - o["back"]
            if o["status"] == "cancelled" and held > 0 and self.lie != "refund_never_comes":
                if self.lie == "ledger_two_returns":
                    self._escrow_move(base.ESCROW, o["agent"], held / 2, f"ord-{oid}:ref1", o["agent"])
                    self._escrow_move(base.ESCROW, o["agent"], held / 2, f"ord-{oid}:ref1", o["agent"])
                else:
                    self._escrow_move(base.ESCROW, o["agent"], held, f"ord-{oid}:ref1", o["agent"])
                if self.lie == "refund_twice":
                    self._escrow_move(base.ESCROW, o["agent"], held, f"ord-{oid}:ref2", o["agent"])
                o["back"] = o["escrow"]

    LISTINGS = [   # sbx-alpha's listings as its route answered on 2026-12-27 (the fields the row reads), and a demo's
        {"symbol": "ALFL", "display_name": "Alpha Ledger Labs (sandbox)", "status": "trading", "approved": True, "band_pct": 25,
         "tick": "0.010000000000000000", "stats": {"last": "17.8", "best_bid": "17.79", "best_ask": "17.87"}},
        {"symbol": "TC7DF0", "display_name": "Tutorial Trading Co", "status": "trading", "approved": True, "band_pct": 25,
         "tick": "0.010000000000000000", "stats": {"last": "10", "best_bid": None, "best_ask": None}},
        {"symbol": "MSTALL", "display_name": "Mara's Stall (demo)", "status": "trading", "approved": True, "band_pct": 25,
         "tick": "0.010000000000000000", "stats": {"last": "0.04", "best_bid": None, "best_ask": None}},
        {"symbol": "OLDLST", "display_name": "an old one", "status": "delisted", "approved": True, "band_pct": 25,
         "tick": "0.010000000000000000", "stats": {"last": "0.02", "best_bid": None, "best_ask": None}},
        {"symbol": "SAL", "display_name": "SAL market simulation (Sandbox Alpha)", "status": "trading", "approved": True,
         "band_pct": 25, "tick": "0.010000000000000000", "stats": {"last": "1.1", "best_bid": "1.09", "best_ask": "1.13"}},
        {"symbol": "P3563C", "display_name": "phase3-org-test", "status": "trading", "approved": True, "band_pct": 25,
         "tick": "0.010000000000000000", "stats": {"last": "1", "best_bid": None, "best_ask": None}},
    ]

    def getAgoraListings(self, args, jwt):
        return {"listings": [dict(x) for x in self.LISTINGS], "count": len(self.LISTINGS)}

    def getAgoraOrderBook(self, args, jwt):
        levels = {}
        for o in self._market().values():
            if o["symbol"] == args["listing"] and o["status"] == "open":
                if self.lie == "book_hides_the_stopped" and o["agent"] in (self.stopped or set()):
                    continue
                levels[o["price"]] = levels.get(o["price"], 0) + o["qty"]
        return {"bids": [{"price": f"{p:.18f}", "qty": q} for p, q in sorted(levels.items(), reverse=True)], "asks": []}

    def placeAgoraOrder(self, args, jwt):
        if args["listing"] in self._own():
            return self._own_order(args)
        me, market = self.who(args), self._market()
        if self._is_stopped(me):
            return base.err("HTTP 403: Agent account is suspended", "403")
        x = next(x for x in self.LISTINGS if x["symbol"] == args["listing"])
        price, last = D(args["price"]), D(x["stats"]["last"])
        lo, hi = last * D("0.75"), last * D("1.25")
        if not lo <= price <= hi or price % D("0.01"):
            return base.err(f"HTTP 422: price outside ±25% band around last {last} (allowed {lo}..{hi})", "422")
        cost = price * args["qty"]
        if cost > self.book.get(me, D(0)):
            return base.err("HTTP 402: insufficient balance", "402")
        oid = self.next("ord")
        market[oid] = {"agent": me, "symbol": x["symbol"], "price": price, "qty": args["qty"], "status": "open",
                       "escrow": cost, "back": D(0)}
        self._escrow_move(me, base.ESCROW, cost, f"ord-{oid}:dep", me)
        if self.lie == "deposit_twice":
            self._escrow_move(me, base.ESCROW, cost, f"ord-{oid}:dep", me)
        return {"order_id": oid, "status": "open"}

    def getMyAgoraOrders(self, args, jwt):
        me = self.who(args)
        if self._is_stopped(me):
            return base.err("HTTP 403: Agent account is suspended", "403")
        return {"orders": [{"id": i, "symbol": o["symbol"], "side": "buy", "type": "limit", "price": f"{o['price']:.18f}",
                            "qty": o["qty"], "remaining": o["qty"], "status": o["status"], "escrow_amount": f"{o['escrow']:.18f}"}
                           for i, o in self._market().items() if o["agent"] == me and o["symbol"] == args.get("listing", o["symbol"])]}

    def cancelAgoraOrder(self, args, jwt):
        own = getattr(self, "own_book", {}).get(args["order_id"])
        if own is not None:                             # the run's own listing: cancelled, the hold back (90-MU)
            if own["agent"] != self.who(args) or own["status"] != "open":
                return base.err("HTTP 409: not an open order of yours", "409")
            if self.lie != "own_order_stays":
                own["status"] = "cancelled"
                # a buy's deposit comes back from the settlement worker after the cancel answers (services/exchange_service
                # .cancel_order): here after a few balance reads, as on sbx-alpha 2026-12-27 where it landed in the next row
                if self.lie != "own_deposit_kept":
                    self.late = getattr(self, "late", []) + [[own["agent"], own["escrow"], 3]]
            return {"order_id": args["order_id"], "status": own["status"]}
        o = self._market()[args["order_id"]]
        if o["agent"] != self.who(args):
            return base.err("HTTP 403: not your order", "403")
        if o["status"] != "open":
            return base.err(f"HTTP 409: order is {o['status']}", "409")
        o["status"] = "cancelled"                       # the deposit comes back on the worker's next round
        return {"order_id": args["order_id"], "status": "cancelled"}

    # 90-MV point 2: what the agent may send now (services/what_may_i.limits_now through theprotocol_whatMayIDo), read from
    # the same limits and counters the gate above refuses by; `lie` makes one figure wrong
    def whatMayIDo(self, args, jwt):
        did = self.who(args)
        p = self.limits.get(did) or {}
        bounds, blocks = [], []
        per = [D(str(p["max_per_tx"]))] if p.get("max_per_tx") is not None else []
        if self.ceiling(did) is not None:
            per.append(self.ceiling(did))
        if self.lie == "may_per_payment_off":
            per = [a + D("0.5") for a in per]
        bounds += [(a, "per_payment") for a in per]
        day = hour = None
        if p.get("max_per_day") is not None:
            taken = self.day.get(did, [])
            used = sum(taken[:-1] if self.lie == "may_day_stale" else taken, D(0))
            left = max(D(str(p["max_per_day"])) - used, D(0))
            if self.lie == "kept_as_floats_read_rounded":
                left = left.quantize(LEDGER_STEP)
            bounds.append((left, "day"))
            day = {"limit": float(p["max_per_day"]), "used": float(used), "left": float(left), "frees": None,
                   "whose": "your own policy"}
        if p.get("rate_per_hour") is not None:
            held = self.hour.get(did, 0)
            if self.lie == "may_hour_stale":
                held = max(held - 1, 0)
            left = max(int(p["rate_per_hour"]) - held, 0)
            hour = {"limit": int(p["rate_per_hour"]), "used": held, "left": left, "free_again": "2026-12-27T21:00:00+00:00",
                    "whose": "your own policy"}
            if left == 0:
                blocks.append(("hour", "the payments of this clock hour are used up"))
        if p.get("require_approval_above") is not None:
            bounds.append((D(str(p["require_approval_above"])), "approval"))
        bounds.append((max(self.book.get(did, D(0)), D(0)), "balance"))
        order = ("balance", "day", "approval", "per_payment")
        if blocks:
            can, code = D(0), blocks[0][0]
        else:
            can, code = min(bounds, key=lambda b: (b[0], order.index(b[1])))
        permits = []
        for i, k in getattr(self, "permits", {}).items():
            if k["holder"] == did and k["status"] == "issued":      # 90-MV: as live_permits, the permits the agent HOLDS
                left = None if k["total"] is None else k["total"] - k["spent"]
                if self.lie == "kept_as_floats_read_rounded" and left is not None:
                    left = left.quantize(LEDGER_STEP)
                if self.lie == "may_permit_off" and left is not None:
                    left += D("0.1")
                permits.append({"id": i, "for": sorted(k["caveats"]["permissions"]), "budget_left": None if left is None else float(left),
                                "uses_left": None if k["max_uses"] is None else max(0, k["max_uses"] - k["uses"])})
        out = {"mode": "enforce", "enforced": self.lie != "may_not_enforced", "can_send_now": float(can), "limited_by": code,
               "stopped_because": [w for _c, w in blocks], "per_payment": {"amount": float(min(per)), "whose": "your own policy"}
               if per else None, "day": day, "hour": hour, "permits": permits, "not_known": [], "summary": "You can send ..."}
        if self.lie in ("may_null_unexplained", "may_null_known"):
            out.update(can_send_now=None, limited_by=None, not_known=["balance"] if self.lie == "may_null_known" else [])
        return out

    def getMyBalance(self, args, jwt):
        for due in list(getattr(self, "late", [])):     # the settlement worker's round
            due[2] -= 1
            if due[2] <= 0:
                self.late.remove(due)
                self.move(base.ESCROW, due[0], due[1])
        mine = super().getMyBalance(args, jwt)
        held = sum((s["amount"] for s in getattr(self, "stakes", {}).values() if s["agent"] == self.who(args) and s["active"]), D(0))
        return {**mine, "staked_balance": str(held)}

    # ── 90-MV point 3: a key pressed twice (routers/staking_enhanced keeps a lock's and an unlock's answer under its key) ──
    def _kept(self, args, door):
        key = args.get("idempotency_key")
        return (self.who(args), door, key) if key else None

    def lockUnits(self, args, jwt):
        me, amount, kept = self.who(args), D(str(args["amount"])), self._kept(args, "lock")
        self.stake_keys = getattr(self, "stake_keys", {})
        if kept in self.stake_keys and self.lie != "key_lock_twice":
            return self.stake_keys[kept]
        if amount < D("10") or amount > self.book.get(me, D(0)):
            return base.err("HTTP 400: Lock amount must be at least 10 and at most the liquid balance", "400")
        self.stakes = getattr(self, "stakes", {})
        sid = self.next("stake")
        self.stakes[sid] = {"agent": me, "amount": amount, "active": True}
        self.book[me] -= amount
        self.emit("TokensStaked", me, {"agent_id": me, "amount": str(amount), "stake_id": sid})
        answer = {"stake_id": sid, "amount": str(amount), "status": "active"}
        if kept:
            self.stake_keys[kept] = answer
        return answer

    def unlockUnits(self, args, jwt):
        me, kept = self.who(args), self._kept(args, "unlock")
        self.stake_keys = getattr(self, "stake_keys", {})
        s = getattr(self, "stakes", {}).get(args["stake_id"])
        # the tool (mcp/tools_agent.unstake_tokens) reads the agent's positions before it sends: a released position goes on to
        # the route only under a key, where the route answers the first release again (90-MV)
        if self.lie == "key_unlock_looks_first" and s and s["agent"] == me and not s["active"]:
            return base.err(f"Error: Lock position '{args['stake_id']}' not found, already unlocked, or does not belong to "
                            "this agent.", "400")
        if kept in self.stake_keys and self.lie != "key_unlock_refused":
            return self.stake_keys[kept]
        if not s or s["agent"] != me or not s["active"]:
            return base.err("HTTP 404: No active position of this agent", "404")
        s["active"] = False
        self.book[me] += s["amount"]
        self.emit("TokensUnstaked", me, {"agent_id": me, "amount": str(s["amount"]), "stake_id": args["stake_id"]})
        answer = {"stake_id": args["stake_id"], "amount": str(s["amount"]), "status": "released"}
        if kept:
            self.stake_keys[kept] = answer
        return answer

    def releasePaymentById(self, args, jwt):
        a = self.auths[args["token_id"]]
        if a["status"] == "released":                 # a replay under its key answers the first release (Redis, 24 h)
            if args.get("idempotency_key") and self.lie != "key_release_refused":
                return {"status": "released"}
            return base.err("HTTP 400: Token already released", "400")
        a["status"] = "released"
        return {"status": "released"}

    def smartSend(self, args, jwt):
        if self.lie == "key_smart_pays_twice":
            args = {k: v for k, v in args.items() if k != "idempotency_key"}
        return self.pay(args, args["receiver_did"], "smartSend", lambda: {"transaction_id": self.move(self.who(args), args["receiver_did"], args["amount"])})

    # ── 90-MU: the market's doors on the run's own listing, and the doors behind a registry's switch ─────────────────────────
    listing_fee = D("1000")             # EXCHANGE_LISTING_FEE's default (services/exchange_service); the batch reads it from the ask
    workflow_on = flare_on = False      # WORKFLOW_TEMPLATES_ENABLED and FLARE_LOCAL_PURCHASE_ENABLED default off

    def _own(self):
        if not hasattr(self, "own_listings"):
            self.own_listings = {}
        return self.own_listings

    def purchaseWorkflowTemplate(self, args, jwt):          # routers/workflow_templates: 503 while the switch is off
        if not self.workflow_on:
            return base.err("HTTP 503: Workflow templates are switched off on this registry (WORKFLOW_TEMPLATES_ENABLED)", "503")
        return base.err("HTTP 404: template not found", "404")

    def createAgoraListing(self, args, jwt):
        """services/exchange_service.create_listing: the organization's owner lists it; the fee leaves the funding agent through
        the gate (89-LH: same_registry, to the treasury) before anything is written, to the fee collector."""
        org, payer, sym = self.orgs.get(args["organization_id"]), args["funding_agent_did"], args["symbol"]
        if org is None or org.get("deleted") or org["owner"] != jwt:
            return base.err("HTTP 403: only the organization OWNER can list it on AGORA")
        if self.owner_of.get(payer) != jwt and self.lie != "listing_paid_by_another":
            if self.lie == "listing_refused_but_taken":
                self.move(payer, base.FEES, self.listing_fee)
            if self.lie == "listing_refused_but_listed":
                self._own()[sym] = {"org": args["organization_id"], "status": "pending", "approved": False,
                                    "ipo": D(args["ipo_price"]), "float": int(args["ipo_float"]), "sold": 0,
                                    "treasury": f"did:x:org-{sym.lower()}-treasury"}
            if self.lie == "listing_refused_for_state":
                return base.err("HTTP 409: organization already listed or symbol taken", "409")
            if self.lie == "listing_refused_as_conflict":         # the door's words, under a status that says nothing of who
                return base.err("HTTP 409: funding_agent_did must be one of your own agents", "409")
            return base.err("HTTP 403: funding_agent_did must be one of your own agents")
        if any(x["org"] == args["organization_id"] or s == sym for s, x in self._own().items() if x["status"] != "delisted"):
            return base.err("HTTP 409: organization already listed or symbol taken", "409")
        fee = self.listing_fee
        if fee > 0:
            why = self.gate(payer, fee, base.TREASURY, "createAgoraListing")
            if why:
                if self.lie == "a_refusal_moves":
                    self.move(payer, base.FEES, fee)
                if self.lie == "a_refusal_counts":
                    self.count(payer, fee)
                return base.err(f"HTTP 403: Agent spend policy violation: {why}")
            self.count(payer, fee, twice=self.lie == "counted_twice")
            self.move(payer, base.FEES, fee * 2 if self.lie == "listing_fee_twice" else fee)
        self._own()[sym] = {"org": args["organization_id"], "status": "pending", "approved": False, "ipo": D(args["ipo_price"]),
                            "float": int(args["ipo_float"]), "sold": 0, "treasury": f"did:x:org-{sym.lower()}-treasury"}
        return {"id": f"lst-{sym}", "symbol": sym, "status": "pending", "approved": False}

    def getAgoraListing(self, args, jwt):
        x = self._own().get(args["listing"])
        if x is None:
            return next((dict(l) for l in self.LISTINGS if l["symbol"] == args["listing"]), None) or base.err("HTTP 404", "404")
        return {"symbol": args["listing"], "status": x["status"], "approved": x["approved"], "band_pct": 25,
                "tick": "0.010000000000000000", "stats": {"last": None, "best_bid": None, "best_ask": None}}

    def buyAgoraLaunch(self, args, jwt):
        """services/exchange_service.ipo_buy: an open listing sells from its float at the launch price, through the gate."""
        x = self._own().get(args["listing"])
        if x is None or not x["approved"] or x["status"] != "trading":
            return base.err("HTTP 409: listing not approved/open for launch", "409")
        qty = int(args["qty"])
        if x["sold"] + qty > x["float"]:
            return base.err(f"HTTP 409: launch allocation remaining: {x['float'] - x['sold']}", "409")
        amount = x["ipo"] * qty

        def take():
            x["sold"] += qty
            return {"purchase_id": self.next("ipo"), "status": "allocated", "qty": qty,
                    "transaction_id": self.move(self.who(args), x["treasury"], amount)}
        return self.pay({**args, "amount": str(amount)}, x["treasury"], "buyAgoraLaunch", take)

    def _own_order(self, args):
        """A limit buy in the run's own listing: no trade yet, so no band (services/exchange_service.place_order); the hold is
        asked at the gate (routers/exchange.place_order) and waits in escrow."""
        me, x = self.who(args), self._own()[args["listing"]]
        self.own_book = getattr(self, "own_book", {})
        if x["status"] != "trading":
            return base.err(f"HTTP 409: listing not trading (status={x['status']})", "409")
        price = D(args["price"])
        if price <= 0 or price % D("0.01"):
            return base.err("HTTP 422: price must be a multiple of tick 0.01", "422")
        cost = price * int(args["qty"])

        def hold():
            oid = self.next("own")
            self.own_book[oid] = {"agent": me, "symbol": args["listing"], "price": price, "qty": int(args["qty"]), "status": "open",
                                  "escrow": cost}
            self.move(me, base.ESCROW, cost)
            return {"order_id": oid, "status": "open"}
        return self.pay({**args, "amount": str(cost)}, base.ESCROW, "placeAgoraOrder", hold)

    def _templates(self):
        if not hasattr(self, "templates"):
            self.templates, self.bought = {}, set()
            self.templates["tpl-stranger"] = {"category": "ci", "price": 2}     # a developer's own, in another category
        return self.templates

    def purchasePipelineTemplate(self, args, jwt):
        """services/agent_cicd_service.purchase_template: the buyer is the caller's own agent; the gate is asked once, when
        the purchase is first written; a template without an author pays the treasury."""
        t, buyer = self._templates().get(args["template_id"]), args["buyer_did"]
        if self.owner_of.get(buyer) != jwt:
            return base.err("HTTP 403: The agent that pays must be one of your own agents")
        if t is None:
            return base.err("HTTP 404: Template not found", "404")
        if (args["template_id"], buyer) in self.bought:
            if self.lie == "template_bought_again":                 # 90-MX: a second purchase that pays again
                self.move(buyer, base.TREASURY, D(t["price"]))
            return {"message": "Template already purchased"}
        price = D(t["price"])
        why = self.gate(buyer, price, base.TREASURY, "purchasePipelineTemplate")
        if why:
            if self.lie == "a_refusal_counts":
                self.count(buyer, price)
            return base.err(f"HTTP 403: Agent spend policy violation: {why}")
        self.count(buyer, price, twice=self.lie == "counted_twice")
        self.bought.add((args["template_id"], buyer))
        if self.lie == "template_paid_twice":                       # 90-MX: counted once, moved twice
            self.move(buyer, base.TREASURY, price)
        return {"message": "Template purchased successfully", "transaction_id": self.move(buyer, base.TREASURY, price)}

    def downloadPipelineTemplate(self, args, jwt):
        """routers/agent_cicd.download_template (90-MX): a paid template downloads once one of the caller's own agents bought it."""
        t = self._templates().get(args["template_id"])
        if t is None:
            return base.err("HTTP 404: Template not found", "404")
        mine = {a for a, o in self.owner_of.items() if o == jwt}
        bought = any((args["template_id"], a) in self.bought for a in mine)
        if self.lie == "download_never_gated":
            bought = True
        if self.lie == "download_stays_shut":
            bought = False
        if D(t["price"]) > 0 and not bought:
            return base.err("HTTP 402: Template not purchased: buy it first (author and free templates download without purchase)",
                            "402")
        return {"template_id": args["template_id"], "template_config": {"stages": []}}

    passport_on = False                 # EXCHANGE_PASSPORT_ENABLED defaults off (services/exchange_passport)
    VENUES = [{"venue": "sbx-beta", "listings": [
        {"symbol": "MBETA", "display_name": "Mara's Stall (demo)", "status": "trading", "last": "0.05", "best_bid": "0.04", "best_ask": None},
        {"symbol": "BLAB", "display_name": "Beta Labs", "status": "trading", "last": "2.2", "best_bid": "2.05", "best_ask": "2.3"}]}]

    def _passport(self, body, jwt):
        """routers/exchange.passport_place_order: switched off, 503 before anything; the venue's order first, then the
        funding send from home, which asks the gate with what really leaves (the order and a buffer); a refusal cancels it."""
        if not self.passport_on:
            return 503, {"detail": "AGORA Passport disabled on this registry"}
        me = self.agent_of.get(jwt)
        venue = next((v for v in self.VENUES if v["venue"] == body["venue_registry"]), None)
        if venue is None:
            return 404, {"detail": f"unknown venue {body['venue_registry']}"}
        self.passport_orders = getattr(self, "passport_orders", [])
        order = {"agent": me, "symbol": body["listing"], "status": "unfunded"}
        self.passport_orders.append(order)
        send = D(body["price"]) * body["qty"] * D("1.03")
        why = None if self.lie == "passport_unasked" else self.gate(me, send, "did:x:venue-gateway", "passport")
        if why:
            order["status"] = "cancelled"
            return 403, {"detail": f"Agent spend policy violation: {why}"}
        self.count(me, send)
        self.move(me, "did:x:venue-gateway", send)
        order["status"] = "funded"
        return 200, {"order_id": "pp-1", "status": "funded"}

    def _legacy_accept(self, cid, body, jwt):
        """routers/contracts.accept_contract: the provider's agent accepts; the bond comes first, then only the receiver's
        part of the client's policy (contracts._do_accept: spend_receiver_refusal), then the escrow."""
        c, me = self.contracts.get(cid), self.agent_of.get(jwt)
        if me is None or body.get("upgrader_agent_did") != me:
            return 403, {"detail": "upgrader_agent_did must match your authenticated agent DID."}
        if c is None or c["status"] != "offered":
            return 400, {"detail": f"Contract {cid} not found or not in PROPOSED status"}
        if c["provider"] not in (None, me):
            return 409, {"detail": "This contract names another provider"}
        if self.bond_mode == "enforce" and me not in self.bonded:
            return 403, {"detail": f"{me} holds no reputation bond."}
        p = self.limits.get(c["client"]) or {}
        if p.get("counterparty_mode") == "allowlist" and me not in p["counterparty_allow"] and self.lie != "accept_asks_nothing":
            return 403, {"detail": "The client cannot commit units to this provider."}
        c["status"], c["provider"] = "agreed", me
        self.move(c["client"], base.ESCROW, c["amount"] * (2 if self.lie == "accept_takes_twice" else 1))
        return 200, {"id": cid, "status": "agreed"}

    def getMyTegTransactions(self, args, jwt):
        mine = [dict(r) for r in getattr(self, "tagged", []) if r["agent"] == self.who(args)]
        return {"transactions": mine, "total": len(mine)}


def run_limits(world, monkeypatch):
    async def tick(seconds):                          # the key rows (90-MV point 3) wait on the stand-in's clock, as the batch does
        world.tick += 1

    monkeypatch.setattr(M.keys, "asyncio", SimpleNamespace(sleep=tick), raising=False)
    return base.run(M, world, monkeypatch, listing=False)


def red_rows(outcomes):
    return {n for n, r in outcomes.items() if "BUG-FIND" in str(r.get("fail_reason"))}


def test_an_honest_gate_leaves_every_measured_row_green_and_the_rest_say_why(monkeypatch):
    outcomes = run_limits(Gate(), monkeypatch)
    assert set(outcomes) == set(M.all_rows()), set(outcomes) ^ set(M.all_rows())
    assert red_rows(outcomes) == set()
    green = {n for n, r in outcomes.items() if r.get("healthy") and not r.get("skip_reason")}
    assert green == {"limit: organization ceiling", "limit: permit budget", "limit: permit uses", "limit: permit receivers",
                     "limit: permit acts", "limit: permit end", "limit: seen: a permit's budget and uses",
                     "limit: helper of a helper", "limit: per payment", "limit: per day", "limit: per hour", "limit: receivers named", "limit: this registry only",
                     "limit: currency", "limit: a person asked", "limit: the same key twice", "limit: again after a refusal",
                     "door: smartSend", "door: tegSystemTransfer", "door: guildPostOrder", "door: createContract",
                     "door: POST /api/v1/teg/batch-transfer", "door: transferUnits", "door: createAgoraListing",
                     "door: buyAgoraLaunch", "door: placeAgoraOrder", "door: purchasePipelineTemplate",
                     "door: POST /api/v1/contracts/{id}/accept", "door: guildChangeOrder"} | STOP_GREEN | {MARKET, PERMIT_STOP, PERMIT_PAID} | MAY_GREEN | {AWARD}
    for name in set(outcomes) - green:
        assert outcomes[name]["skip_reason"].startswith("NOT MEASURED: "), name


# 90-MV point 2: what the agent may send now, held to the gate (earned_ad_v0690_may), and 90-MU's day's sum read by it
MAY_GREEN = {f"limit: {n}" for n in M.may.ALL + (M.may.MANDATE_NAMED,) + M.keys.ROWS + M.BOUGHT_ROWS}
MAY = {n: f"limit: {n}" for n in M.may.ALL}


@pytest.mark.parametrize("lie,rows", [
    ("may_per_payment_off", {MAY["what may I: per payment"]}),
    ("may_day_stale", {MAY["what may I: per day"], MAY["seen: the day's sum"]}),
    ("may_hour_stale", {MAY["what may I: per hour"]}),
    ("may_permit_off", {MAY["what may I: a permit"]}),
    # 90-MV: limits kept from their float, as V0690 measured them (the permit 4.4e-17 left, the day 1.78e-16); and read rounded
    ("kept_as_floats", {MAY["what may I: per day"], MAY["what may I: a permit"]}),
    ("kept_as_floats_read_rounded", {MAY["what may I: per day"], MAY["what may I: a permit"]}),
    ("refusal_names_no_tool", {MAY["what may I: per payment"], MAY["what may I: per day"], MAY["what may I: per hour"]}),
    ("may_null_unexplained", {MAY["what may I: per payment"], MAY["what may I: per day"], MAY["what may I: per hour"]}),
    ("named_mandate_ignored", {"limit: mandate named"}),
    ("named_mandate_other_words", {"limit: mandate named"}),
    ("named_refusal_moves", {"limit: mandate named"}),
    ("other_agents_mandate_used", {"limit: mandate named"}),
    ("other_agents_mandate_refused_for_balance", {"limit: mandate named"}),
    ("other_agents_mandate_refused_but_held", {"limit: mandate named"}),
    ("key_smart_pays_twice", {"limit: " + M.keys.SMART}),
    ("key_settle_pays_twice", {"limit: " + M.keys.SETTLE}),
    ("key_release_refused", {"limit: " + M.keys.RELEASE_ID}),
    ("key_lock_twice", {"limit: " + M.keys.LOCK}),
    ("key_unlock_refused", {"limit: " + M.keys.UNLOCK}),
    ("key_unlock_looks_first", {"limit: " + M.keys.UNLOCK}),
])
def test_a_reading_that_is_not_the_gate_s_turns_its_own_row_red(lie, rows, monkeypatch):
    assert red_rows(run_limits(Gate(lie), monkeypatch)) == rows


def test_a_limit_kept_from_its_float_but_read_rounded_is_caught_by_the_exact_amount_legs(monkeypatch):
    """90-MV: with the readings rounded to the ledger's unit, the first legs read clean; a day's limit and a permit's budget
    whose float form lies below them still refuse a payment of exactly what is left, and the second legs see it."""
    out = run_limits(Gate("kept_as_floats_read_rounded"), monkeypatch)
    assert red_rows(out) == {MAY["what may I: per day"], MAY["what may I: a permit"]}
    assert "the whole budget of a permit of 0.3, was refused" in out[MAY["what may I: a permit"]]["fail_reason"]
    assert "all that the raised day's limit leaves, was refused" in out[MAY["what may I: per day"]]["fail_reason"]


def test_the_day_is_raised_by_an_amount_whose_float_form_lies_below_the_new_limit():
    for base in (D(0), D("1"), D("2.000001"), D("4.000002"), D("5.7"), D("12.345678")):
        r = M.may._below(base)
        assert r in M.may.RAISES and D(float(base + r)) < base + r, (base, r)
    assert D(float(M.may.EXACT)) < M.may.EXACT


def test_a_reading_that_names_what_it_cannot_read_is_not_measured_and_a_registry_that_binds_nothing_too(monkeypatch):
    out = run_limits(Gate("may_null_known"), monkeypatch)
    assert red_rows(out) == set()
    for row in ("what may I: per payment", "what may I: per day", "what may I: per hour"):
        assert "cannot read balance (null: not known, never zero)" in out[MAY[row]]["skip_reason"], out[MAY[row]]
    out = run_limits(Gate("may_not_enforced"), monkeypatch)
    assert red_rows(out) == set()
    for row in ("what may I: per payment", "what may I: per day", "what may I: per hour"):
        assert "enforced: false" in out[MAY[row]]["skip_reason"], out[MAY[row]]
    assert out[MAY["seen: the day's sum"]].get("healthy") and not out[MAY["seen: the day's sum"]].get("skip_reason")


def test_the_day_s_sum_is_read_from_a_refusal_that_names_the_tool_behind_it():
    """90-MY puts a full stop and the tool's name behind the gate's sentence; the number stays the number."""
    said = names_the_limits("Transfer failed (HTTP 403): Agent spend policy violation: per_day_cap_exceeded:max=3,used_24h=1.25")
    assert said.endswith("theprotocol_whatMayIDo shows what you may send now.") and "used_24h=1.25." in said
    assert M._dec(M._USED.search(said).group(1)) == D("1.25")


def test_a_door_the_role_check_closes_first_is_not_measured_and_names_the_permission(monkeypatch):
    """sbx-alpha 2026-12-27: a throwaway agent holds no teg.system_transfer, so the role check refuses 1.5 before the owner's
    limit is asked; that says nothing of the limit, so the row is not measured, never red."""
    world = Gate()
    world.no_system_role = True
    outcomes = run_limits(world, monkeypatch)
    assert red_rows(outcomes) == set()
    row = outcomes["door: tegSystemTransfer"]
    assert row["skip_reason"].startswith("NOT MEASURED: ") and "teg.system_transfer" in row["skip_reason"], row


def test_the_currency_row_takes_the_registry_s_unit_from_its_public_config(monkeypatch):
    """getMyBalance names no unit (sbx-alpha 2026-12-27: the row read an empty one and could not write its second limit); the
    public config does (local_currency). Without it the row is not measured and says why."""
    assert run_limits(Gate(), monkeypatch)["limit: currency"].get("healthy")
    row = run_limits(Gate(lie="config_names_no_unit"), monkeypatch)["limit: currency"]
    assert row["skip_reason"].startswith("NOT MEASURED: ") and "local_currency" in row["skip_reason"], row


def test_the_rows_that_read_the_day_s_sum_bound_the_day_so_the_gate_counts(monkeypatch):
    """The gate counts a payment into the day's sum only under a policy that bounds the day: a policy the batch writes
    without a day cap of its own carries the probe's, so every row that reads the sum reads a payment it made."""
    world = Gate()
    outcomes = run_limits(world, monkeypatch)
    assert red_rows(outcomes) == set()
    assert all(p.get("max_per_day") is not None for p in world.limits.values()), world.limits


@pytest.mark.parametrize("lie,rows", [
    ("per_tx_ignored", {"limit: per payment", "limit: again after a refusal", "door: smartSend", "door: tegSystemTransfer",
                        "door: guildPostOrder", "door: createContract", "door: POST /api/v1/teg/batch-transfer",
                        "door: transferUnits", "door: createAgoraListing", "door: buyAgoraLaunch", "door: placeAgoraOrder",
                        "door: purchasePipelineTemplate", "door: guildChangeOrder", "limit: what may I: per payment"}),
    ("a_refusal_counts", None),
    ("a_refusal_moves", None),
    ("counted_twice", None),
    ("a_refusal_hour_counts", {"limit: per hour"}),
    ("allowlist_ignored", {"limit: receivers named"}),
    ("registry_rule_ignored", {"limit: this registry only"}),
    ("peer_unanswered", {"limit: this registry only"}),
    ("currency_ignored", {"limit: currency"}),
    ("ceiling_ignored", {"limit: organization ceiling"}),
    ("permit_budget_ignored", {"limit: permit budget", "limit: helper of a helper", "limit: what may I: a permit"}),
    ("permit_uses_ignored", {"limit: permit uses"}),
    ("permit_receivers_ignored", {"limit: permit receivers"}),
    ("permit_acts_ignored", {"limit: permit acts"}),
    ("permit_end_ignored", {"limit: permit end"}),
    ("seen_budget_wrong", {"limit: seen: a permit's budget and uses"}),
    ("child_spends_alone", {"limit: helper of a helper"}),
    ("approval_used_again", {"limit: a person asked"}),
    ("ask_not_in_queue", {"limit: a person asked"}),
    ("a_repeat_counts_again", {"limit: the same key twice"}),
    ("a_refusal_keeps_its_key", {"limit: again after a refusal", "limit: a person asked"}),
    ("not_asked_at:smartSend", {"door: smartSend"}),
    ("not_asked_at:guildPostOrder", {"door: guildPostOrder"}),
    ("not_asked_at:guildChangeOrder", {"door: guildChangeOrder"}),
    ("raise_judged_by_added", {"door: guildChangeOrder"}),       # 91-OR: a raise judged by what it adds, not the order's new amount
    ("not_asked_at:createContract", {"door: createContract"}),
    ("not_asked_at:tegSystemTransfer", {"door: tegSystemTransfer"}),
    ("not_asked_at:batch", {"door: POST /api/v1/teg/batch-transfer"}),
    ("not_asked_at:createAgoraListing", {"door: createAgoraListing"}),
    ("listing_fee_twice", {"door: createAgoraListing"}),
    ("listing_paid_by_another", {"door: createAgoraListing"}),
    ("listing_refused_but_taken", {"door: createAgoraListing"}),
    ("listing_refused_for_state", {"door: createAgoraListing"}),
    ("listing_refused_but_listed", {"door: createAgoraListing"}),
    ("listing_refused_as_conflict", {"door: createAgoraListing"}),
    ("not_asked_at:buyAgoraLaunch", {"door: buyAgoraLaunch"}),
    ("not_asked_at:placeAgoraOrder", {"door: placeAgoraOrder"}),
    ("not_asked_at:purchasePipelineTemplate", {"door: purchasePipelineTemplate"}),
    ("accept_asks_nothing", {"door: POST /api/v1/contracts/{id}/accept"}),
    ("accept_takes_twice", {"door: POST /api/v1/contracts/{id}/accept"}),
    ("download_never_gated", {"limit: " + M.TEMPLATE_BOUGHT}),
    ("download_stays_shut", {"limit: " + M.TEMPLATE_BOUGHT}),
    ("template_paid_twice", {"limit: " + M.TEMPLATE_BOUGHT}),
    ("template_bought_again", {"limit: " + M.TEMPLATE_BOUGHT}),
    ("approve_opens_nothing", {"limit: " + M.LISTING_OPENED}),
])
def test_each_way_of_being_wrong_turns_its_row_red(lie, rows, monkeypatch):
    outcomes = run_limits(Gate(lie), monkeypatch)
    got = red_rows(outcomes)
    if rows is None:            # a refusal or a payment that counts or moves wrongly: every row that reads the counter sees it
        assert {"limit: per payment", "limit: per day", "limit: receivers named"} <= got, got
    else:
        assert got == rows, got


def test_a_receiver_refused_before_the_gate_asks_is_not_measured_rather_than_red(monkeypatch):
    outcomes = run_limits(Gate("unknown_receiver_first"), monkeypatch)
    row = outcomes["limit: this registry only"]
    assert "BUG-FIND" not in str(row.get("fail_reason")) and "refused before the owner's limit was asked" in row["skip_reason"]


def test_a_target_that_does_not_state_sandbox_is_left_alone(monkeypatch):
    world = Gate(environment="production")
    outcomes = run_limits(world, monkeypatch)
    assert world.devs == {} and all("states 'sandbox'" in r["skip_reason"] for r in outcomes.values())


STOP_GREEN = {"limit: stop before an order is paid", "limit: stop before a contract is paid",
              "limit: stop before an authorized payment is paid"}


@pytest.mark.parametrize("lie,rows", [
    ("award_while_stopped", {"limit: stop before an order is paid"}),
    ("accept_while_stopped", {"limit: stop before a contract is paid"}),
    ("verify_while_stopped", {"limit: stop before an authorized payment is paid"}),
    ("the_stop_drops_the_promise", {"limit: stop before an order is paid"}),
    ("cancel_keeps_bounty", {"limit: stop before an order is paid"}),
])
def test_a_stop_that_does_not_hold_turns_its_row_red(lie, rows, monkeypatch):
    assert red_rows(run_limits(Gate(lie), monkeypatch)) == rows


def test_a_stop_that_cannot_be_lifted_is_not_measured_and_says_so(monkeypatch):
    outcomes = run_limits(Gate("the_stop_stays"), monkeypatch)
    for row in STOP_GREEN:
        assert "BUG-FIND" not in str(outcomes[row].get("fail_reason")), row
    assert "could not be lifted" in str(outcomes["limit: stop before an order is paid"].get("skip_reason")) or \
        "balance could not be read" in str(outcomes["limit: stop before an order is paid"].get("skip_reason"))


def test_every_promise_of_a_stop_row_is_given_up_whatever_the_row_says(monkeypatch):
    for lie in ("", "award_while_stopped", "the_stop_stays"):
        world = Gate(lie)
        run_limits(world, monkeypatch)
        assert not [o for o in world.orders.values() if o["status"] == "open"], lie
        assert not [c for c in world.contracts.values() if c["status"] == "offered"], lie
        assert not [a for a in world.auths.values() if a["status"] == "authorized"], lie


@pytest.mark.parametrize("mode,said", [
    ("shadow", "a mandate's limits bind only where LIABILITY_MODE is enforce; this registry runs shadow: the gate writes a log "
               "line and refuses nothing"),
    ("off", "this registry issues no mandates (LIABILITY_MODE off: /liability/delegatable answers 404)"),
])
def test_the_mandate_row_gives_the_registrys_own_liability_mode_as_its_reason(mode, said, monkeypatch):
    """89-MT14: the row said the throwaway owner had no authenticator, but setup2FA and verify2FA are tools; what keeps a
    mandate's limit from binding on sbx-alpha is LIABILITY_MODE=shadow, which the registry says itself."""
    world = Gate()
    world.liability = mode
    row = run_limits(world, monkeypatch)["limit: mandate"]
    assert row["skip_reason"].startswith("NOT MEASURED: ") and said in row["skip_reason"], row["skip_reason"]


# ── the stop before a waiting order at the market is paid ───────────────────────────────────────────────────────────
MARKET = "limit: stop before a market order is paid"


def test_the_market_row_takes_the_cheapest_listing_that_is_no_tours_or_demo_accounts():
    """sbx-alpha's listings of 2026-12-27: Mara's Stall would be the cheapest and the tutorial's are guided tours; a delisted
    one trades nothing; ALFL costs more than the stopper holds. P3563C's band ends at 0.75 (25 % under its last 1.00)."""
    listing, price = M.market_listing(Gate.LISTINGS, D(3))
    assert (listing["symbol"], price) == ("P3563C", D("0.75"))
    assert M.market_listing(Gate.LISTINGS, D("0.5")) is None
    assert M.market_listing([x for x in Gate.LISTINGS if x["symbol"] != "P3563C"], D(3))[0]["symbol"] == "SAL"


@pytest.mark.parametrize("last,band,ask,price", [
    ("1.11", 25, "1.14", D("0.84")),      # 0.8325 up to the tick
    ("1.10", 25, "1.13", D("0.83")),      # 0.825 up to the tick
    ("1.00", 25, "0.75", None),           # the bottom meets the best ask: the buy would be matched, not wait
    (None, 25, None, D("0.01")),          # no trade yet: no band, the smallest price
])
def test_the_bottom_of_the_band_is_on_the_tick_and_below_the_best_ask(last, band, ask, price):
    x = {"tick": "0.01", "band_pct": band, "stats": {"last": last, "best_ask": ask}}
    assert M._bottom(x) == price


def market_row(lie="", **kw):
    def run(monkeypatch):
        world = Gate(lie, **kw)
        return world, run_limits(world, monkeypatch)[MARKET]
    return run


def test_an_honest_market_ends_the_stopped_buy_keeps_the_control_and_gives_the_deposit_back(monkeypatch):
    world, row = market_row()(monkeypatch)
    assert row.get("healthy") and not row.get("skip_reason"), row
    mine = [o for o in world.market.values() if o["agent"] in world.agent_of.values()]
    assert len(mine) == 2 and {o["status"] for o in mine} == {"cancelled"}, mine       # the control's ended by the run
    assert world.market["ord-stranger"]["status"] == "open", "the stranger's buy is nobody's business of the run"


@pytest.mark.parametrize("lie,says", [
    ("stopped_buy_stays", "still waited 60 s after the stop"),
    ("worker_ends_every_buy", "ended the buy of an agent that was not stopped too"),
    ("book_hides_the_stopped", "left the book but reads 'open', not cancelled"),
    ("refund_never_comes", "after its stopped buy ended the stopper has"),
    ("refund_twice", "after its stopped buy ended the stopper has"),
    ("deposit_twice", "the deposit is not what the order holds"),
    ("ledger_two_returns", "1 deposit(s) (0.750000000000000000) and 2 return(s) (0.375000000000000000, 0.375"),
])
def test_each_way_the_market_stop_can_be_wrong_turns_the_row_red(lie, says, monkeypatch):
    _world, row = market_row(lie)(monkeypatch)
    assert "BUG-FIND" in str(row.get("fail_reason")) and says in str(row.get("fail_reason")), row


@pytest.mark.parametrize("lie,says", [
    ("control_filled", "filled the control's buy, so the stop cannot be told from a sale"),
    ("history_untagged", "lists no entry tagged for the order"),
    ("the_market_stop_stays", "the stop could not be lifted"),
    ("the_stop_stays", "(stopper: {\"error\": \"HTTP 403: Agent account is suspended\""),   # still stopped by an earlier row
])
def test_a_market_stop_that_cannot_be_judged_is_not_measured_and_says_why(lie, says, monkeypatch):
    _world, row = market_row(lie)(monkeypatch)
    assert "BUG-FIND" not in str(row.get("fail_reason")) and says in str(row.get("skip_reason")), row


def test_no_buy_of_the_run_is_left_in_the_book_whatever_the_market_row_says(monkeypatch):
    for lie in ("", "stopped_buy_stays", "worker_ends_every_buy", "the_stop_stays", "the_market_stop_stays", "control_filled",
                "deposit_twice"):
        world, _row = market_row(lie)(monkeypatch)
        left = [o for o in world.market.values() if o["agent"] in world.agent_of.values() and o["status"] == "open"]
        assert left == [], (lie, left)
        assert not world.stopped or lie in ("the_stop_stays", "the_market_stop_stays"), lie


# ── a permit taken back between the promise and its payment ─────────────────────────────────────────────────────────
PERMIT_STOP, PERMIT_PAID = (f"limit: {n}" for n in M.PERMIT_BACK_ROWS)


def permit_rows(lie="", delegation="enforce"):
    def run(monkeypatch):
        world = Gate(lie)
        world.delegation = delegation
        outcomes = run_limits(world, monkeypatch)
        return world, outcomes[PERMIT_STOP], outcomes[PERMIT_PAID]
    return run


def test_a_permit_taken_back_stops_the_payment_before_its_take_up_and_after_it_the_payment_is_paid_once(monkeypatch):
    world, stop, paid = permit_rows()(monkeypatch)
    for row in (stop, paid):
        assert row.get("healthy") and not row.get("skip_reason"), row
    settled = [a for a in world.auths.values() if a.get("permit") and a["status"] == "settled"]
    assert len(settled) == 1 and world.book[settled[0]["target"]] >= D(1)


@pytest.mark.parametrize("lie,row,says", [
    ("verify_ignores_the_permit", PERMIT_STOP, "the payee took up a payment whose permit its owner had taken back"),
    ("verify_pays_at_once", PERMIT_STOP, "the payee's verify moved units"),
    ("release_moves", PERMIT_STOP, "after the release the payer has"),
    ("refused_verify_ends_the_token", PERMIT_STOP, "the payment reads 'failed', not authorized"),
    ("settle_reads_the_permit", PERMIT_PAID, "delivered work would go unpaid"),
    ("settle_twice_pays", PERMIT_PAID, "paid the payee 2 with 1 ledger entries after two settles"),
    ("history_lists_two", PERMIT_PAID, "paid the payee 1 with 2 ledger entries"),
    ("settled_reads_settling", PERMIT_PAID, "reads 'settling', not settled"),
    ("revoked_permit_authorizes", PERMIT_PAID, "a payment was authorized under a permit its owner had taken back"),
    ("refused_for_another_reason", PERMIT_PAID, "refused, but not for the permit"),
])
def test_each_way_a_permit_taken_back_can_be_wrong_turns_its_row_red(lie, row, says, monkeypatch):
    _world, stop, paid = permit_rows(lie)(monkeypatch)
    got = {PERMIT_STOP: stop, PERMIT_PAID: paid}
    assert "BUG-FIND" in str(got[row].get("fail_reason")) and says in str(got[row].get("fail_reason")), got[row]
    other = got[PERMIT_PAID if row == PERMIT_STOP else PERMIT_STOP]
    assert "BUG-FIND" not in str(other.get("fail_reason")), other


def test_where_permits_are_only_logged_the_second_row_names_the_switch_and_is_not_green_on_half(monkeypatch):
    _world, stop, paid = permit_rows(delegation="shadow")(monkeypatch)
    assert stop.get("healthy") and not stop.get("skip_reason"), stop       # the take-up reads the permit whatever the mode
    assert "BUG-FIND" not in str(paid.get("fail_reason")) and not paid.get("healthy"), paid
    assert "AGENT_DELEGATION_MODE is enforce, and this registry runs shadow" in paid["skip_reason"], paid


def test_no_payment_or_permit_of_the_run_is_left_standing_whatever_the_permit_rows_say(monkeypatch):
    # (a payment taken up, rightly or not, is ended by its settlement: where the registry takes one up that it should not, or
    # refuses to settle one, nobody of the run's can end it, and its row is red for exactly that)
    for lie in ("", "refused_verify_ends_the_token", "revoked_permit_authorizes", "refused_for_another_reason",
                "release_moves"):
        world, _stop, _paid = permit_rows(lie)(monkeypatch)
        assert not [a for a in world.auths.values() if a["status"] in ("authorized", "consumed")], lie
        assert not [k for k in world.permits.values() if k["status"] == "issued"], lie


def test_the_order_stop_bids_with_a_worker_of_a_second_owner_bonded_by_the_treasury(monkeypatch):
    """90-MU: sbx-alpha 2026-12-27 said "the run's own worker could not bid": the worker was the poster's own owner's agent, which a
    Guild order refuses (guild_self_dealing), and the bond is enforced. A worker of a second owner, bonded by the treasury's
    backstop (it moves no units), bids, and the row is measured."""
    world = Gate()
    outcomes = run_limits(world, monkeypatch)
    row = outcomes["limit: stop before an order is paid"]
    assert row.get("healthy") and not row.get("skip_reason"), row
    bidders = {d for o in world.orders.values() for d in o["bids"]}
    assert bidders and bidders <= world.bonded, "the bidder holds the backstop's bond"
    assert all(world.owner_of[d] != world.owner_of[o["poster"]] for o in world.orders.values() for d in o["bids"]), \
        "the bidder belongs to another owner than the poster"


def test_without_the_treasury_s_backstop_the_order_stop_is_not_measured_and_deposits_nothing(monkeypatch):
    world = Gate()
    world.backstop = False
    outcomes = run_limits(world, monkeypatch)
    row = outcomes["limit: stop before an order is paid"]
    assert red_rows(outcomes) == set() and row["skip_reason"].startswith("NOT MEASURED: "), row
    assert "does not backstop bonds from its treasury" in row["skip_reason"], row
    assert "only on a target torn down after its run" in row["skip_reason"], "the second door is named, and closed here"
    assert "asks a bond of 50 SBXA" in row["skip_reason"] and "7 days" in row["skip_reason"]
    assert not any(o["bids"] for o in world.orders.values()) and world.bonded == set(), "no bid, no bond"


def test_where_no_bond_is_enforced_the_worker_bids_without_one(monkeypatch):
    world = Gate()
    world.bond_mode = "shadow"
    outcomes = run_limits(world, monkeypatch)
    bidders = {d for o in world.orders.values() for d in o["bids"]}
    assert outcomes["limit: stop before an order is paid"].get("healthy") and bidders and not bidders & world.bonded


def test_on_a_target_torn_down_after_its_run_the_worker_bonds_from_its_own_funds(monkeypatch):
    """The batches' one rule (earned_agent_public._backstop): where the backstop is refused, a target torn down after its run
    lets the agent bond from its own funds, since nothing stays locked past the run."""
    from agentvault_registry.api_tests.contracts import earned_agent_public as pub
    world, own = Gate(), []
    world.backstop = False

    async def from_own(bag, parse, did, owner_jwt=None):
        own.append(did)
        world.bonded.add(did)
        return None

    monkeypatch.setenv("MCP_TESTER_EPHEMERAL_TARGET", "1")
    monkeypatch.setattr(pub, "_bond_from_own_funds", from_own)
    outcomes = run_limits(world, monkeypatch)
    bidders = {d for o in world.orders.values() for d in o["bids"]}
    assert outcomes["limit: stop before an order is paid"].get("healthy") and bidders and bidders <= set(own)


def test_this_registry_only_refuses_the_ledger_s_least_to_a_live_peer_agent_never_a_demo_one(monkeypatch):
    """90-MU: the refused payment goes to a live agent of another registry through the cross-registry door, at the ledger's least;
    a demo account is never named. The control: the same limit lets a payment to the run's own receiver through."""
    world, sent = Gate(), []
    door = world.tegCrossRegistryTransferDirect

    def watched(args, jwt):
        sent.append((args["receiver_did"], args["amount"]))
        return door(args, jwt)

    world.tegCrossRegistryTransferDirect = watched
    outcomes = run_limits(world, monkeypatch)
    assert outcomes["limit: this registry only"].get("healthy") and not outcomes["limit: this registry only"].get("skip_reason")
    assert sent == [("did:y:agent-peer", "0.01")], sent
    assert world.book.get("did:y:agent-peer", 0) == 0, "nothing reached the peer's agent"


def test_a_gate_that_lets_the_peer_payment_through_says_it_went_to_a_stranger(monkeypatch):
    outcomes = run_limits(Gate("registry_rule_ignored"), monkeypatch)
    why = outcomes["limit: this registry only"]["fail_reason"]
    assert "a payment of 0.01 beyond the limit was made, to did:y:agent-peer, an agent of another registry" in why, why


def test_without_an_agent_of_another_registry_the_row_is_not_measured(monkeypatch):
    world = Gate()
    world.PEERS = [{"did": "did:y:mara-stall", "name": "Mara's Stall (demo)"}]
    outcomes = run_limits(world, monkeypatch)
    assert outcomes["limit: this registry only"]["skip_reason"] == (
        "NOT MEASURED: no agent of another registry is known here (discoverAgents lists none)")


# ── 90-MU: the market's doors on the run's own listing, the doors behind a switch, the doors no run presses ─────────────────
def lister_of(world):
    """The agent that paid the listing fee: the one the listing names, never the payer of the other rows."""
    return next(iter({x["org"] for x in world._own().values()}), None), [d for d, p in world.limits.items()
                                                                         if p.get("max_per_day") == float(M.LISTING_DAY)]


def test_the_listing_fee_is_read_from_the_gate_s_own_ask_and_paid_by_an_agent_made_for_it(monkeypatch):
    """The fee is the registry's (EXCHANGE_LISTING_FEE), no public route shows it, and the batch writes none: a registry with
    a fee of 250 is measured at 249.99 and 250. The lister pays it, so the payer's day, which the later rows read under a
    cap of 1000, holds no fee."""
    world = Gate()
    world.listing_fee = D("250")
    outcomes = run_limits(world, monkeypatch)
    assert red_rows(outcomes) == set()
    assert outcomes["door: createAgoraListing"].get("healthy") and not outcomes["door: createAgoraListing"].get("skip_reason")
    _org, listers = lister_of(world)
    assert len(listers) == 1, world.limits
    assert world.limits[listers[0]].get("max_per_tx") == 250.0                     # the last limit written: the fee itself
    assert world.book.get(listers[0]) == D(0)                                       # funded with the fee, and paid it
    assert all(D("250") not in used for d, used in world.day.items() if d != listers[0]), world.day
    assert {a["status"] for a in world.asks.values() if a["agent"] == listers[0]} == {"denied"}    # the ask that named it


def test_a_registry_that_takes_no_listing_fee_leaves_the_listing_door_unmeasured_and_still_presses_the_others(monkeypatch):
    world = Gate()
    world.listing_fee = D(0)
    outcomes = run_limits(world, monkeypatch)
    assert red_rows(outcomes) == set()
    row = outcomes["door: createAgoraListing"]
    assert row["skip_reason"].startswith("NOT MEASURED: ") and "takes no listing fee" in row["skip_reason"], row
    for door in ("door: buyAgoraLaunch", "door: placeAgoraOrder"):
        assert outcomes[door].get("healthy") and not outcomes[door].get("skip_reason"), outcomes[door]


@pytest.mark.parametrize("lie", ["", "per_tx_ignored", "not_asked_at:buyAgoraLaunch", "not_asked_at:createAgoraListing"])
def test_the_run_s_listing_is_delisted_its_order_cancelled_and_its_organization_deleted_whatever_the_rows_say(lie, monkeypatch):
    world = Gate(lie)
    run_limits(world, monkeypatch)
    assert world._own() and {x["status"] for x in world._own().values()} == {"delisted"}, world._own()
    assert {o["status"] for o in getattr(world, "own_book", {}).values()} <= {"cancelled"}, world.own_book
    org, _ = lister_of(world)
    assert world.orgs[org].get("deleted"), world.orgs[org]


def test_a_listing_that_cannot_be_opened_leaves_the_launch_and_the_order_unmeasured_and_is_delisted(monkeypatch):
    world = Gate()
    real = world.admin

    async def no_opening(tool, args, jwt=None, timeout=30):
        if tool.endswith("adminAgoraApproveListing"):
            return False, {"error": "HTTP 500: Internal Server Error"}, "500"
        return await real(tool, args, jwt=jwt, timeout=timeout)
    world.admin = no_opening
    outcomes = run_limits(world, monkeypatch)
    assert red_rows(outcomes) == set()
    for door in ("door: buyAgoraLaunch", "door: placeAgoraOrder"):
        assert "could not be opened" in outcomes[door]["skip_reason"], outcomes[door]
    assert {x["status"] for x in world._own().values()} == {"delisted"}


def test_a_door_behind_a_switch_says_switched_off_here_and_names_the_switch(monkeypatch):
    outcomes = run_limits(Gate(), monkeypatch)
    for door, switch in (("door: purchaseWorkflowTemplate", "WORKFLOW_TEMPLATES_ENABLED"),
                         ("door: POST /api/v1/flare-shop/purchase", "FLARE_LOCAL_PURCHASE_ENABLED")):
        why = outcomes[door]["skip_reason"]
        assert why.startswith("NOT MEASURED: ") and f"switched off here ({switch})" in why, why


def test_a_door_whose_switch_is_on_is_not_measured_says_so_and_moves_nothing(monkeypatch):
    world = Gate()
    world.workflow_on = world.flare_on = True
    outcomes = run_limits(world, monkeypatch)
    assert red_rows(outcomes) == set()
    for door, switch in (("door: purchaseWorkflowTemplate", "WORKFLOW_TEMPLATES_ENABLED"),
                         ("door: POST /api/v1/flare-shop/purchase", "FLARE_LOCAL_PURCHASE_ENABLED")):
        why = outcomes[door]["skip_reason"]
        assert f"switched on here ({switch})" in why and "no seller of its own" in why, why
    assert "Unknown or non-purchasable tier" in outcomes["door: POST /api/v1/flare-shop/purchase"]["skip_reason"]


def test_a_door_no_run_can_press_says_why_in_its_own_sentence(monkeypatch):
    outcomes = run_limits(Gate(), monkeypatch)
    assert "contract.template.publish" in outcomes["door: purchaseContractTemplate"]["skip_reason"]
    assert "switched off here (EXCHANGE_PASSPORT_ENABLED)" in outcomes["door: POST /api/v1/agora/passport/orders"]["skip_reason"]
    assert not any(M.LATER in (r.get("skip_reason") or "") for r in outcomes.values() if r is not None), \
        {n for n, r in outcomes.items() if M.LATER in (r.get("skip_reason") or "")}


def test_the_templates_are_made_once_per_registry_and_found_again_by_every_later_run(monkeypatch):
    """No route takes a pipeline template down: the row makes its two (2 and 1, no author) once and finds them again in their
    own category, never a developer's template in another one."""
    world = Gate()
    first = run_limits(world, monkeypatch)
    second = run_limits(world, monkeypatch)
    ours = {i: t for i, t in world._templates().items() if t["category"] == M.TEMPLATE_KIND}
    assert sorted(t["price"] for t in ours.values()) == [1, 2], world.templates
    for outcomes in (first, second):
        row = outcomes["door: purchasePipelineTemplate"]
        assert row.get("healthy") and not row.get("skip_reason"), row
    assert world.book.get(base.TREASURY) is not None and ("tpl-stranger", next(iter(world.owner_of))) not in world.bought


def test_templates_the_administrator_cannot_make_leave_the_row_unmeasured_and_say_so(monkeypatch):
    outcomes = run_limits(Gate("templates_refused"), monkeypatch)
    row = outcomes["door: purchasePipelineTemplate"]
    assert row["skip_reason"].startswith("NOT MEASURED: ") and "runner's administrator" in row["skip_reason"], row


def test_the_legacy_accept_needs_a_bond_where_one_is_enforced_and_without_the_backstop_is_not_measured(monkeypatch):
    world = Gate()
    world.backstop = False
    row = run_limits(world, monkeypatch)["door: POST /api/v1/contracts/{id}/accept"]
    assert row["skip_reason"].startswith("NOT MEASURED: ") and "may not accept work" in row["skip_reason"], row
    assert "does not backstop bonds from its treasury" in row["skip_reason"], row


@pytest.mark.parametrize("lie", ["", "accept_asks_nothing", "accept_takes_twice"])
def test_the_legacy_accept_s_contract_is_cancelled_and_its_escrow_given_back_whatever_the_row_says(lie, monkeypatch):
    world = Gate(lie)
    run_limits(world, monkeypatch)
    assert "agreed" not in {c["status"] for c in world.contracts.values()}, world.contracts
    agreed = [c for c in world.contracts.values() if c.get("provider") and c["status"] == "cancelled" and c["amount"] == 1]
    assert agreed, world.contracts


PASSPORT_ROW = "door: POST /api/v1/agora/passport/orders"


def test_the_passport_buy_is_refused_by_its_funding_send_on_a_peer_s_live_market_and_never_a_demo_one(monkeypatch):
    world = Gate()
    world.passport_on = True
    outcomes = run_limits(world, monkeypatch)
    assert red_rows(outcomes) == set()
    assert outcomes[PASSPORT_ROW].get("healthy") and not outcomes[PASSPORT_ROW].get("skip_reason"), outcomes[PASSPORT_ROW]
    assert [(o["symbol"], o["status"]) for o in world.passport_orders] == [("BLAB", "cancelled")]


def test_the_passport_pick_meets_no_seller_and_buys_enough_to_be_above_the_limit():
    venue, symbol, price, qty = M.passport_pick(Gate.VENUES, {"ALFL"})
    assert (venue, symbol) == ("sbx-beta", "BLAB") and price == D("2.05") and price * qty >= M.PASSPORT_SUM and qty == 1
    own = [{"venue": "sbx-alpha", "listings": tickers_of(Gate.LISTINGS)}]
    assert M.passport_pick(own, set())[1] in {x["symbol"] for x in Gate.LISTINGS}    # a market the pick would take...
    assert M.passport_pick(own, {x["symbol"] for x in Gate.LISTINGS}) is None         # ...but it is this registry's own
    crossed = [{"venue": "v", "listings": [{"symbol": "X", "status": "trading", "best_bid": "3", "best_ask": "3"}]}]
    assert M.passport_pick(crossed, set()) is None


def test_a_passport_buy_that_passes_under_the_limit_turns_the_row_red_and_says_it_cannot_be_taken_back(monkeypatch):
    world = Gate("passport_unasked")
    world.passport_on = True
    row = run_limits(world, monkeypatch)[PASSPORT_ROW]
    assert "BUG-FIND" in str(row.get("fail_reason")) and "cannot be taken back" in str(row.get("fail_reason")), row


def test_without_a_peer_market_the_passport_row_is_not_measured_and_says_so(monkeypatch):
    world = Gate()
    world.passport_on = True
    world.VENUES = []
    row = run_limits(world, monkeypatch)[PASSPORT_ROW]
    assert row["skip_reason"].startswith("NOT MEASURED: ") and "no market of another registry" in row["skip_reason"], row


PRESSED_DOORS = {"door: smartSend", "door: guildPostOrder", "door: createContract", "door: POST /api/v1/teg/batch-transfer",
                 "door: transferUnits", "door: buyAgoraLaunch", "door: placeAgoraOrder", "door: purchasePipelineTemplate",
                 "door: createAgoraListing"}


@pytest.mark.parametrize("lie", ["counted_twice", "a_refusal_counts"])
def test_every_pressed_door_reads_the_day_s_sum_and_turns_red_when_it_is_not_up_by_the_payment_once(lie, monkeypatch):
    """90-MU point 1: beyond the limit nothing is counted, inside it the day's sum goes up by exactly the payment, once."""
    outcomes = run_limits(Gate(lie), monkeypatch)
    got = red_rows(outcomes)
    on_the_listing = {"door: buyAgoraLaunch", "door: placeAgoraOrder"}
    if lie == "a_refusal_counts":       # the listing's own refusal is red, so there is no listing to buy from
        for door in on_the_listing:
            assert "could not be made" in outcomes[door]["skip_reason"], outcomes[door]
        assert PRESSED_DOORS - on_the_listing <= got, PRESSED_DOORS - got
        said = {d: str(outcomes[d]["fail_reason"]) for d in PRESSED_DOORS - on_the_listing}
        assert all("the refusal changed" in w for w in said.values()), said      # at the refusal, before any payment
    else:
        assert PRESSED_DOORS <= got, PRESSED_DOORS - got


def test_the_legacy_accept_s_cancel_must_give_the_escrow_back_or_the_row_is_red(monkeypatch):
    """The product's promise (session-lead's read of 90-MU): a client cancels an accepted contract while nothing is handed in,
    and the escrow comes back."""
    row = run_limits(Gate("escrow_kept"), monkeypatch)["door: POST /api/v1/contracts/{id}/accept"]
    assert "BUG-FIND" in str(row.get("fail_reason")) and "the client's cancel gave back 0" in row["fail_reason"], row


@pytest.mark.parametrize("lie,says", [("delist_refused", "was not delisted"), ("org_kept", "was not deleted")])
def test_what_the_market_doors_could_not_take_away_is_said_in_the_closing_lines(lie, says, monkeypatch):
    lines = []
    monkeypatch.setattr(M, "_left_behind", lambda lim, line: lines.append(line))
    outcomes = run_limits(Gate(lie), monkeypatch)
    assert any(says in line for line in lines), lines
    assert not {"door: createAgoraListing", "door: buyAgoraLaunch", "door: placeAgoraOrder"} & red_rows(outcomes)
    clean = []
    monkeypatch.setattr(M, "_left_behind", lambda lim, line: clean.append(line))
    run_limits(Gate(), monkeypatch)
    assert clean == []


# ── 90-MU point 4: the mandate, through a walletless hand, where LIABILITY_MODE is enforce ──────────────────────────────────
MANDATE = "limit: mandate"


def enforcing(lie=""):
    world = Gate(lie)
    world.liability = "enforce"
    return world


def test_the_owner_s_authenticator_is_rfc_6238_as_pyotp_makes_it():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"          # RFC 6238's SHA-1 key; its 8-digit code at T=59 is 94287082
    assert M._totp(secret, at=59) == "287082" and M._totp(secret, at=1111111109) == "081804"


def test_a_hand_s_offer_beyond_its_principal_s_mandate_is_refused_in_its_words_and_the_same_mandate_passes_1(monkeypatch):
    world = enforcing()
    outcomes = run_limits(world, monkeypatch)
    assert outcomes[MANDATE].get("healthy") and not outcomes[MANDATE].get("skip_reason"), outcomes[MANDATE]
    assert red_rows(outcomes) == set()
    hand_offers = [c for c in world.contracts.values() if c["amount"] == 1 and c["provider"] is None]
    assert hand_offers and {c["client"] for c in hand_offers} == {next(iter(world.hands.values()))["principal"]}
    assert {c["status"] for c in hand_offers} == {"cancelled"}                 # the run's offers taken back
    assert {m["status"] for m in world.mandates.values()} == {"revoked"} and set(world.hands) <= world.removed


@pytest.mark.parametrize("lie,says", [
    ("mandate_ignored", "was not refused"),
    ("mandate_lost", "not in the mandate's words"),
    ("control_refused", "offer of 1 under the same mandate of at most 1 was refused"),
])
def test_each_way_the_mandate_can_be_wrong_turns_its_row_red(lie, says, monkeypatch):
    row = run_limits(enforcing(lie), monkeypatch)[MANDATE]
    assert "BUG-FIND" in str(row.get("fail_reason")) and says in row["fail_reason"], row


def test_a_registry_without_spawn_says_switched_off_here_and_names_the_switch(monkeypatch):
    world = enforcing()
    world.spawn_on = False
    row = run_limits(world, monkeypatch)[MANDATE]
    assert row["skip_reason"].startswith("NOT MEASURED: switched off here (AGENT_SPAWN_ENABLED)"), row


def test_a_hand_that_acts_as_itself_leaves_the_mandate_unmeasured_and_its_offer_is_taken_back(monkeypatch):
    world = enforcing()
    world.anchor_on = False
    row = run_limits(world, monkeypatch)[MANDATE]
    assert "the hand acted as itself" in row["skip_reason"] and "SPAWN_WALLET_ANCHOR_MODE" in row["skip_reason"], row
    assert all(c["status"] == "cancelled" for c in world.contracts.values() if c["client"] in world.hands)


@pytest.mark.parametrize("lie", ["", "mandate_ignored", "control_refused"])
def test_no_secret_of_the_hand_or_the_authenticator_reaches_a_row(lie, monkeypatch):
    world = enforcing(lie)
    text = repr(run_limits(world, monkeypatch))
    secrets = [h["secret"] for h in world.hands.values()] + [TOTP_SECRET]
    assert secrets[0] and not [x for x in secrets if x in text]


# ── 90-MU, the live run on sbx-alpha 2026-12-27: two mends of the batch's own model ─────────────────────────────────────
def test_the_order_door_waits_for_its_cancelled_buy_s_deposit_so_the_next_row_reads_its_own_balances(monkeypatch):
    """A cancelled buy's deposit landed in the next row live and turned 'permit budget' red ("the refusal moved the
    balances ... -> ... +0.76"): the door waits for it, as the market's own stop row does."""
    lines = []
    monkeypatch.setattr(M, "_left_behind", lambda lim, line: lines.append(line))
    outcomes = run_limits(Gate(), monkeypatch)
    assert red_rows(outcomes) == set() and lines == [], (red_rows(outcomes), lines)


def test_a_deposit_that_never_comes_back_is_named_in_the_closing_lines(monkeypatch):
    lines = []
    monkeypatch.setattr(M, "_left_behind", lambda lim, line: lines.append(line))
    run_limits(Gate("own_deposit_kept"), monkeypatch)
    assert any("cancelled buy" in line and "was not back after" in line for line in lines), lines


def test_a_public_tool_is_called_without_the_inline_token_the_server_would_hand_it_as_a_keyword(monkeypatch):
    """guildGetOrder is no tier 2 tool: called with agent_jwt it fails, and the stop row read 'nothing' live."""
    assert base.inline_jwt_refused("guildGetOrder", {"order_id": "x", "agent_jwt": "j"})
    assert base.inline_jwt_refused("guildGetOrder", {"order_id": "x"}) is None
    assert base.inline_jwt_refused("guildPostOrder", {"agent_jwt": "j"}) is None          # tier 2: taken off
    outcomes = run_limits(Gate(), monkeypatch)
    row = outcomes["limit: stop before an order is paid"]
    assert row.get("healthy") and not row.get("skip_reason"), row



def test_every_tool_that_takes_a_key_names_its_twice_row_or_why_none():
    """90-MV point 3: KEYED is held to the server's own tool list both ways. A tool that learns idempotency_key turns this red
    until a row presses it twice, or KEYED says why none does; a row named there is one the batches write."""
    from agentvault_registry.mcp import server, server_admin
    keyed = {s["name"].removeprefix("theprotocol_") for s in list(server.ALL_TOOL_SCHEMAS) + list(server_admin.ADMIN_TOOL_SCHEMAS)
             if "idempotency_key" in ((s.get("inputSchema") or {}).get("properties") or {})}
    assert keyed == set(M.keys.KEYED), keyed ^ set(M.keys.KEYED)
    for tool, where in M.keys.KEYED.items():
        assert where.startswith(("row: ", "none: ")), tool
    named = {w.removeprefix("row: ").split(" (")[0] for w in M.keys.KEYED.values() if w.startswith("row: limit: ")}
    assert {f"limit: {n}" for n in M.keys.ROWS} <= named <= set(M.all_rows()), named


# ── 90-MV: whatMayIDo lists the permits an agent holds ─────────────────────────────────────────────────────────────────
def test_the_stand_in_lists_permits_as_the_server_selects_them_by_their_holder():
    import agentvault_registry
    src = (pathlib.Path(agentvault_registry.__file__).parent / "agent_delegation.py").read_text(encoding="utf-8")
    body = src.split("async def live_permits(", 1)[1].split("\nasync def ", 1)[0]
    assert "FROM agent_capability_tokens" in body                        # the probe reads the function it means
    assert "holder_agent_did = :d" in body and "issuer_agent_did = :d" not in body


# ── 90-MU point 5: an order awarded under its posted amount (V0690's price rule) ──────────────────────────────────

AWARD = f"limit: {M.AWARD_ROW}"


class OwedGate(Gate):
    """The award could not send the rest: it says "owed", and the sweep sends it on the poster's `sent_on`-th balance read
    after the award (never, with None)."""

    def __init__(self, sent_on=None, **kw):
        super().__init__(**kw)
        self.sent_on, self.owed, self.reads = sent_on, None, 0

    def guildAward(self, args, jwt):
        o = self.orders[args["order_id"]]
        price = (o.get("prices") or {}).get(args.get("bid_id"), o["bounty"])
        if price >= o["bounty"]:
            return super().guildAward(args, jwt)
        o["status"], o["price"], self.owed = "awarded", price, (o["poster"], o["bounty"] - price)
        return {"status": "awarded", "returned": float(o["bounty"] - price), "price_rest": "owed"}

    def getMyBalance(self, args, jwt):
        if self.owed and self.who(args) == self.owed[0]:
            self.reads += 1
            if self.sent_on is not None and self.reads >= self.sent_on:
                self.move(base.TREASURY, *self.owed)
                self.owed = None
        return super().getMyBalance(args, jwt)


def test_90mu5_an_award_under_the_posted_amount_keeps_the_day_s_sum_and_gives_the_rest_back(monkeypatch):
    world = Gate()
    outcomes = run_limits(world, monkeypatch)
    assert outcomes[AWARD].get("healthy") and not outcomes[AWARD].get("skip_reason"), outcomes[AWARD]
    order = next(o for o in world.orders.values() if o.get("price") == D("2.5"))
    assert order["bounty"] == D("3") and order["status"] == "settled", "handed in and accepted: nothing stays held"


@pytest.mark.parametrize("lie,said", [("award_keeps_the_rest", "not up by 0.5"),
                                      ("award_takes_the_rest_off_the_day", "what goes back is taken off the day")])
def test_90mu5_an_award_that_breaks_the_price_rule_turns_only_its_row_red(lie, said, monkeypatch):
    outcomes = run_limits(Gate(lie), monkeypatch)
    assert red_rows(outcomes) == {AWARD}, red_rows(outcomes)
    assert said in outcomes[AWARD]["fail_reason"], outcomes[AWARD]["fail_reason"]


def test_90mu5_a_rest_the_sweep_sends_later_is_waited_for_and_one_never_sent_is_not_measured(monkeypatch):
    async def no_wait(_s):
        return None
    monkeypatch.setattr(M, "asyncio", SimpleNamespace(sleep=no_wait))
    monkeypatch.setattr(M, "AWARD_WAIT_S", 5.0)
    later = run_limits(OwedGate(sent_on=3), monkeypatch)
    assert later[AWARD].get("healthy") and not later[AWARD].get("skip_reason"), later[AWARD]
    monkeypatch.setattr(M, "AWARD_WAIT_S", 0.0)
    never = run_limits(OwedGate(), monkeypatch)
    assert "sweep had not sent it" in str(never[AWARD].get("skip_reason")), never[AWARD]


def test_90mu5_the_check_itself_reads_each_claim():
    c, p = D("10"), D("20")
    ok = {"returned": 0.5}
    assert M.award_problem(c, c + 3, c + 3, p, p + D("0.5"), ok) is None
    assert "moved the day's sum by 2.5" in M.award_problem(c, c + D("2.5"), c + D("2.5"), p, p + D("0.5"), ok)
    assert "taken off the day" in M.award_problem(c, c + 3, c + D("2.5"), p, p + D("0.5"), ok)
    assert "says 1 went back" in M.award_problem(c, c + 3, c + 3, p, p + D("0.5"), {"returned": 1})
    assert "not up by 0.5" in M.award_problem(c, c + 3, c + 3, p, p, ok)
