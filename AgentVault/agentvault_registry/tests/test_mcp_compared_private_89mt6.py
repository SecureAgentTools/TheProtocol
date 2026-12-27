"""89-MT6: the five reads of private data. Honest, every row is green; each way of answering wrong turns its row red."""
import asyncio
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_private as mine
from agentvault_registry.api_tests.contracts import earned_ad_ephemeral as eph
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as own
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name

TREASURY = "did:x:teg-system-treasury"
OWNER = {"a": 1, "b": 1, "s": 2}
D = Decimal


def did(label):
    return f"did:x:agent-{label * 8}"


class Target:
    """The ledger, the event store and the tools over them. `lie` names the one thing answered wrong."""

    def __init__(self, lie=""):
        self.lie, self.rows, self.balance = lie, [], {did(x): D(0) for x in OWNER}

    def move(self, sender, receiver, amount):
        tx = f"tx-{len(self.rows) + 1}-000000"
        self.rows.append({"transaction_id": tx, "sender_agent_id": sender, "receiver_agent_id": receiver,
                          "amount": f"{D(amount):.18f}", "fee_amount": "0", "status": "completed",
                          "transaction_type": "transfer", "timestamp": "t"})
        if sender in self.balance:
            self.balance[sender] -= D(amount)
        self.balance[receiver] += D(amount)
        return tx

    def events(self, of=None):
        return [{"id": "e" + r["transaction_id"], "event_type": "TokensTransferred", "aggregate_id": r["sender_agent_id"],
                 "data": {"from": r["sender_agent_id"], "to": r["receiver_agent_id"], "amount": r["amount"],
                          "transaction_id": r["transaction_id"]}}
                for r in self.rows if of is None or of in (r["sender_agent_id"], r["receiver_agent_id"])]

    # ── the admin bridge ────────────────────────────────────────────────────────────────────────────────────────
    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool.endswith("adminQueryEventStore"):
            path = unquote(args["path"])
            if "/projections/balance/" in path:
                return True, {"ok": True, "response": {"liquid_balance": str(self.balance[path.rsplit('/', 1)[1]])}}, "200"
            of = path.rsplit("/", 1)[1] if "/aggregate/" in path else None
            return True, {"ok": True, "response": self.events(of)}, "200"
        endpoint = args["endpoint"]
        if endpoint.endswith("/fund-agent"):
            target = args["body"]["target_agent_did"]
            self.move(TREASURY, target, "1000")               # a first agent's starting grant, paid before the run's
            tx = self.move(TREASURY, target, args["body"]["amount"])
            return True, {"status_code": 200, "response": {"transaction_id": tx, "legs": [{"transaction_id": tx}]}}, "200"
        if "/transactions/history/" in endpoint:
            code = 200 if self.lie == "stranger_history_route" else 500 if self.lie == "history_route_500" else 403
            return True, {"status_code": code, "response": {}}, str(code)
        raise AssertionError(endpoint)

    # ── the tools ───────────────────────────────────────────────────────────────────────────────────────────────
    async def rpc(self, tool, args, jwt=None, timeout=30):
        answer = getattr(self, tool.removeprefix("theprotocol_"))(args, jwt)
        return "error" not in answer, answer, "200" if "error" not in answer else "403"

    async def db(self, sql, params, write=False):
        import json
        x = params["did"][-1]
        return json.dumps({"did": params["did"], "status": "active", "developer": OWNER[x],
                           "liquid": str(self.balance[params["did"]]), "key": {"kty": "RSA", "n": x}}), None

    def transferUnits(self, args, jwt):
        return {"transaction_id": self.move(did(args["agent_jwt"][-1]), args["recipient_did"], args["amount"])}

    def getMyBalance(self, args, jwt):
        return {"liquid_balance": str(self.balance[did(args["agent_jwt"][-1])]), "staked_balance": "0"}

    def getMyTegTransactions(self, args, jwt):
        me = did(args["agent_jwt"][-1])
        if self.lie == "stranger_list_500" and me == did("s"):
            return {"error": "x returned HTTP 500: Internal Server Error"}
        rows = [r for r in self.rows if me in (r["sender_agent_id"], r["receiver_agent_id"])]
        if self.lie == "list_omits" and me == did("a"):
            rows = rows[:-1]
        if self.lie == "list_amount" and me == did("a"):
            rows = rows[:-1] + [{**rows[-1], "amount": "2.000000000100000000"}]
        if self.lie == "list_foreign_row" and me == did("a"):        # pending, so only the parties give it away
            rows = rows + [{"transaction_id": "tx-else-000000", "sender_agent_id": "did:x:somebody-else",
                            "receiver_agent_id": TREASURY, "amount": "3", "fee_amount": "0", "status": "pending"}]
        if self.lie == "list_of_stranger" and me == did("s"):
            rows = self.rows
        return {"transactions": rows, "total": len(rows)}

    def getAgentTransactionHistory(self, args, jwt):
        if jwt != "dev1" and self.lie != "stranger_history_tool":
            return {"error": "not yours"}
        items = [{"id": e["id"], "type": e["event_type"], "amount": e["data"]["amount"], "details": e["data"]}
                 for e in self.events(args["agent_id"])]
        if self.lie == "history_omits":
            items = items[1:]
        if self.lie == "history_invents":
            items = items + [{"id": "x", "details": {"amount": "7", "transaction_id": "tx-9-999999"}}]
        return {"agent_id": args["agent_id"], "transactions": items}

    def getBatchAgentBalances(self, args, jwt):
        book = {d: {"balance": str(self.balance[d]), "currency": "X"} for d in args["agent_dids"]
                if f"dev{OWNER[d[-1]]}" == jwt or self.lie == "stranger_balances"}
        if self.lie == "balance_off" and jwt == "dev1" and len(args["agent_dids"]) == 2:
            book[did("b")] = {"balance": str(self.balance[did("b")] + D("0.000000000000000001")), "currency": "X"}
        return {"balances": book}

    def _export(self, d):
        x = d[-1]
        out = {"agent": {"did": d, "name": "n", "status": "active", "public_key_jwk": {"kty": "RSA", "n": x}},
               "metadata": {"original_did": d, "original_developer_id": OWNER[x], "audit": {
                   "economic_state_snapshot_at_export": {"liquid_balance": float(self.balance[d])}}}}
        if self.lie == "export_status":
            out["agent"]["status"] = "suspended"
        if self.lie == "export_secret":
            out["metadata"]["note"] = "secret-of-" + x
        return out

    def exportAgentDev(self, args, jwt):
        if jwt != "dev1" and self.lie != "stranger_export":
            return {"error": "not found"}
        return self._export(args["agent_did"])

    def agentBulkExport(self, args, jwt):
        dids = args["agent_dids"] if jwt == "dev1" or self.lie == "stranger_bulk" else []
        got = [self._export(d) for d in dids]
        if self.lie == "bulk_omits" and jwt == "dev1":
            got = got[:1]
        return {"agents": got, "errors": [], "total_agents": len(args["agent_dids"]), "successful_exports": len(got)}


class Own:
    def __init__(self, rpc, parse, bag, tag):
        self.dev = 2 if tag == "stranger" else 1

    async def developer(self, role):
        return {"developer_id": self.dev, "access_token": f"dev{self.dev}"}

    async def agent(self, dev, label):
        return {"did": did(label), "agent_jwt": "jwt-" + label, "client_id": "c", "client_secret": "secret-of-" + label}

    async def close(self):
        pass


def run(target, monkeypatch):
    for module in (own, mine):
        monkeypatch.setattr(module, "Throwaways", Own)
    monkeypatch.setattr(mine, "_PAUSE", 0)
    monkeypatch.setattr(eph.asyncio, "sleep", lambda s: asyncio.sleep(0) if False else _none())
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)
    asyncio.run(mine.lifecycle_compared_private(target.rpc, lambda body: body, bag, outcomes))
    return outcomes


async def _none():
    return None


def red(outcomes):
    return {t for t in mine.PRIVATE_TOOLS if not outcomes[effect_name(t)].get("healthy")}


def test_an_honest_target_is_green_on_all_five(monkeypatch):
    outcomes = run(Target(), monkeypatch)
    assert red(outcomes) == set(), {t: outcomes[effect_name(t)].get("fail_reason") for t in red(outcomes)}
    assert not any(outcomes[effect_name(t)].get("skip_reason") for t in mine.PRIVATE_TOOLS)


@pytest.mark.parametrize("lie, tool", [
    ("list_omits", mine.MINE), ("list_amount", mine.MINE), ("list_of_stranger", mine.MINE), ("list_foreign_row", mine.MINE),
    ("history_invents", mine.HISTORY), ("history_omits", mine.HISTORY), ("stranger_history_route", mine.HISTORY),
    ("stranger_history_tool", mine.HISTORY),
    ("balance_off", mine.BALANCES), ("stranger_balances", mine.BALANCES),
    ("export_status", mine.EXPORT), ("export_secret", mine.EXPORT), ("stranger_export", mine.EXPORT),
    ("bulk_omits", mine.BULK), ("stranger_bulk", mine.BULK),
])
def test_each_wrong_answer_turns_its_own_row_red(lie, tool, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    got = red(outcomes)
    assert tool in got, lie
    # an export that is wrong for one agent is wrong alone and in the bulk; nothing else is dragged along
    allowed = {tool} | ({mine.BULK} if tool == mine.EXPORT else set()) | ({mine.HISTORY} if lie.startswith("list") else set())
    assert got <= allowed, {t: outcomes[effect_name(t)].get("fail_reason") for t in got - allowed}


def test_no_credential_of_an_agent_stands_in_the_record(monkeypatch):
    outcomes = run(Target("export_secret"), monkeypatch)
    for row in outcomes.values():
        assert "secret-of-" not in str(row)


# -- V0689: a crash, a timeout or a lost answer is not a refusal --------------------------------------------------------
CRASHES = {
    "server_error": (False, {"error": "x returned HTTP 500: Internal Server Error"}, "500"),
    "timeout": (False, {"error": "Request timed out after 30.0s"}, "504"),
    "lost_answer": (False, {}, ""),
    "arguments": (False, {"error": "x is required"}, "400"),
    "no_route": (False, {"error": "x returned HTTP 404: Not Found"}, "404"),
}


def crashed(monkeypatch, at, crash):
    """Makes the `at`-th call whose refusal is a claim come back as `crash`; returns the names of those calls."""
    seen, honest = [], own._Run.asked

    async def asked(self, tool, args):
        seen.append(tool)
        if len(seen) - 1 != at:
            return await honest(self, tool, args)

        async def answer(*a, **k):
            return crash
        real, self.rpc = self.rpc, answer
        try:
            return await honest(self, tool, args)
        finally:
            self.rpc = real
    monkeypatch.setattr(own._Run, "asked", asked)
    return seen


def unmeasured_only(outcomes, tool):
    row = outcomes[effect_name(tool)]
    return bool(row.get("skip_reason")) and "BUG-FIND" not in str(row.get("fail_reason"))


@pytest.mark.parametrize("how", sorted(CRASHES))
def test_a_crash_where_a_refusal_is_claimed_leaves_that_row_not_measured(how, monkeypatch):
    honest = own._Run.asked
    claims = 4                  # the stranger asks the history, the balances, one export and the bulk export
    for at in range(claims):
        monkeypatch.setattr(own._Run, "asked", honest)
        seen = crashed(monkeypatch, at, CRASHES[how])
        outcomes = run(Target(), monkeypatch)
        bad = sorted(red(outcomes))
        assert len(bad) == 1 and unmeasured_only(outcomes, bad[0]), (at, seen, {t: outcomes[effect_name(t)] for t in bad})
    assert len(seen) == claims, seen


@pytest.mark.parametrize("lie, tool", [("history_route_500", mine.HISTORY), ("stranger_list_500", mine.MINE)])
def test_a_stranger_who_gets_a_server_error_has_not_been_refused(lie, tool, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    assert red(outcomes) == {tool} and unmeasured_only(outcomes, tool), outcomes[effect_name(tool)]
