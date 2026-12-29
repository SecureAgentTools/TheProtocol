"""90-MW: the writing tools without a row that read their effect back (api_tests/contracts/earned_ad_v0690_mw.py).

Each row runs against a target that does what it says, and against one where that one tool answers exactly as well and
does not do it (or lets through what it must refuse): the row must pass on the first and turn red on the second, while
the other rows stay green.
"""
import asyncio
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_money as money
from agentvault_registry.api_tests.contracts import earned_ad_v0690_mw as mw
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as own

ROW = lambda tool: "admin_effect: " + tool.removeprefix("theprotocol_")
ENDED = "Agent token refused: this token ended: the agent's credentials were reset or rotated, its own key was released, " \
        "or it was signed out everywhere after the token was issued; sign in again"

LIES = {
    "sign_out_moves_nothing": mw.SIGN_OUT, "stranger_signs_out": mw.SIGN_OUT, "old_token_lives": mw.SIGN_OUT,
    "sign_out_refused_other_words": mw.SIGN_OUT, "refusal_refused_other_words": mw.REFUSE,
    "reject_refused_other_words": mw.REJECT,
    "no_new_sign_in": mw.SIGN_OUT, "admin_sign_out_moves_nothing": mw.ADMIN_SIGN_OUT,
    "offer_not_stored": mw.CREATE, "offer_holds_units": mw.CREATE,
    "refusal_changes_nothing": mw.REFUSE, "client_refuses": mw.REFUSE, "refusal_moves_units": mw.REFUSE,
    "refusal_drops_reason": mw.REFUSE, "refused_twice": mw.REFUSE,
    "cancel_changes_nothing": mw.CANCEL, "provider_withdraws": mw.CANCEL, "provider_refused_but_withdrawn": mw.CANCEL,
    "withdrawal_refused_as_unknown": mw.CANCEL,
    "reject_changes_nothing": mw.REJECT, "provider_rejects": mw.REJECT, "reject_releases_escrow": mw.REJECT,
    "reject_names_another_dispute": mw.REJECT, "ruling_returns_nothing": mw.REJECT, "ruling_without_event": mw.REJECT,
    "ruling_leaves_held": mw.REJECT, "ruling_pays_the_provider": mw.REJECT, "provider_reject_event_only": mw.REFUSE,
}


class Target:
    """A sandbox registry: agents with a credential counter, contracts, balances; `lie` names the one thing it gets wrong."""

    def __init__(self, lie=""):
        self.lie = lie
        self.epoch = {"did:c": 0, "did:p": 0}
        self.liquid = {"did:c": 0.0, "did:p": 0.0}
        self.contracts, self.n, self.ruled, self.events = {}, 0, [], []

    # who is calling
    def agent(self, jwt):
        did, _, ep = (jwt or "").removeprefix("jwt-").partition("-")
        did = "did:" + did
        if did not in self.epoch:
            return None
        return did if int(ep or -1) == self.epoch[did] or (self.lie == "old_token_lives" and did == "did:c") else None

    @staticmethod
    def refused(code, detail):
        return True, {"error": f"returned HTTP {code}: {detail}"}, str(code)

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        got = getattr(self, name)(args, jwt)
        return got if isinstance(got, tuple) else (True, got, "200")

    def move(self, source, target, amount, event=True):
        """Units move between agents (or from outside, None): the registry and the ledger read the same; an event says it."""
        for did, sign in ((source, -1), (target, 1)):
            if did in self.liquid:
                self.liquid[did] += sign * float(amount)
        if event:
            self.events.append({"id": f"e{len(self.events)}", "event_type": "TokensTransferred",
                                "data": {"from": source or "did:theprotocol:escrow", "to": target or "did:theprotocol:escrow",
                                         "amount": str(amount)}})

    def event_store(self, path):
        if path.startswith("/api/v1/projections/balance/"):
            return {"ok": True, "response": {"liquid_balance": str(self.liquid[path.rsplit("/", 1)[1]])}}
        return {"ok": True, "response": list(self.events)}

    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool == "theprotocol_adminQueryEventStore":
            return True, self.event_store(args["path"]), "200"
        if tool != "theprotocol_adminRequest":
            return await self.rpc(tool, args, jwt, timeout)
        st, resp = self.rest(args["method"], args["endpoint"], args.get("body"), args.get("developer_jwt"))
        return True, {"status_code": st, "response": resp}, "200"

    def rest(self, method, endpoint, body, jwt):
        if endpoint.endswith("/fund-agent"):
            self.move(None, body["target_agent_did"], body["amount"])
            return 200, {}
        if endpoint.endswith("/reputation-bond/backstop"):
            return 200, {"status": "locked"}
        if endpoint == "/api/v1/agents/me":
            who = self.agent(jwt)
            return (200, {"did": who}) if who else (401, {"detail": ENDED})
        raise AssertionError(endpoint)

    async def db(self, sql, params, write=False):
        assert sql == mw._EPOCH_SQL
        return self.epoch[params["d"]], None

    # tools
    def getPublicRegistryConfig(self, args, jwt):
        return {"environment": "sandbox"}

    def getAgentToken(self, args, jwt):
        did = "did:" + args["client_id"].removeprefix("cid-")
        if self.lie == "no_new_sign_in" and did == "did:c":             # the agent the owner signs out
            return self.refused(401, "Invalid client credentials")
        return {"access_token": f"jwt-{did[4:]}-{self.epoch[did]}"}

    def getMyBalance(self, args, jwt):
        who = self.agent(args["agent_jwt"])
        return {"liquid_balance": str(self.liquid[who]), "staked_balance": "0"}

    def getBatchAgentBalances(self, args, jwt):
        return {"balances": {d: {"balance": str(self.liquid[d])} for d in args["agent_dids"]}}

    def _sign_out(self, did, jwt, admin=False):
        if not admin and jwt != "dev-owner" and self.lie != "stranger_signs_out":
            if self.lie == "sign_out_refused_other_words":      # 90-MZ: a hiding status, but another door's words
                return self.refused(404, "Contract not found")
            return self.refused(404, "No such agent")
        if self.lie not in ("sign_out_moves_nothing", "admin_sign_out_moves_nothing") or \
                (self.lie == "sign_out_moves_nothing") is admin:
            self.epoch[did] += 1
        return {"agent_did": did, "took_effect": True}

    def signOutAgentEverywhere(self, args, jwt):
        return self._sign_out(args["agent_did"], jwt)

    def adminSignOutAgentEverywhere(self, args, jwt):
        return self._sign_out(args["agent_did"], jwt, admin=True)

    def createContract(self, args, jwt):
        self.n += 1
        cid = f"ctr_{self.n}"
        client = self.agent(args["agent_jwt"])
        if self.lie != "offer_not_stored" or self.n > 1:               # the measured offer is the first
            self.contracts[cid] = {"id": cid, "status": "offered", "client_did": client, "provider_did": args["provider_did"],
                                   "total_amount": args["total_amount"], "events": [], "cancelled_at": None,
                                   "milestones": [{"seq": 1, "status": "pending"}], "dispute_id": None}
        if self.lie == "offer_holds_units" and self.n == 1:
            self.move(client, None, args["total_amount"])
        return {"id": cid}

    def getContractV2(self, args, jwt):
        c = self.contracts.get(args["contract_id"])
        return dict(c) if c else self.refused(404, "Contract not found")

    def refuseContract(self, args, jwt):
        c = self.contracts.get(args["contract_id"])
        who = self.agent(args["agent_jwt"])
        if c is None:
            return {"status": "cancelled"}                     # offer_not_stored: the refusal answers as well
        if who != c["provider_did"] and self.lie == "refusal_refused_other_words":
            return self.refused(403, "Guild is disabled for this agent")
        if who != c["provider_did"] and self.lie != "client_refuses":
            return self.refused(403, "Only the provider this offer was made to can refuse it; the client withdraws it with cancel.")
        if c["status"] != "offered" and self.lie != "refused_twice":
            return self.refused(409, f"Contract is {c['status']}: only a waiting offer can be refused.")
        if self.lie != "refusal_changes_nothing":
            c["status"], c["cancelled_at"] = "cancelled", "now"
            if c["events"] == [] or self.lie != "refused_twice":
                reason = "" if self.lie == "refusal_drops_reason" else args["reason"]
                c["events"].append({"event_type": "refused", "payload": {"reason": reason}})
        if self.lie == "refusal_moves_units":
            self.move(c["client_did"], None, 1)
        if self.lie == "provider_reject_event_only":         # an event that moves units, written by a refusal
            self.events.append({"id": f"e{len(self.events)}", "event_type": "TokensTransferred",
                                "data": {"from": c["client_did"], "to": c["provider_did"], "amount": "0.5"}})
        return {"status": "cancelled"}

    def cancelContract(self, args, jwt):
        c = self.contracts[args["contract_id"]]
        if c["status"] == "offered" and self.agent(args["agent_jwt"]) != c["client_did"]:
            if self.lie == "withdrawal_refused_as_unknown":
                return self.refused(404, "Contract not found")
            if self.lie == "provider_refused_but_withdrawn":
                c["status"], c["cancelled_at"] = "cancelled", "now"
            if self.lie != "provider_withdraws":
                return self.refused(403, "Only the client can withdraw an offer")
        if self.lie != "cancel_changes_nothing":
            c["status"], c["cancelled_at"] = "cancelled", "now"
        return {"status": "cancelled"}

    def acceptContract(self, args, jwt):
        c = self.contracts[args["contract_id"]]
        c["status"], c["held"] = "active", c["total_amount"]
        self.move(c["client_did"], None, c["total_amount"], event=False)    # the escrow: the contract's record says it
        return {"status": "active"}

    def submitContractMilestone(self, args, jwt):
        self.contracts[args["contract_id"]]["milestones"][0]["status"] = "submitted"
        return {"status": "submitted"}

    def rejectContractMilestone(self, args, jwt):
        c = self.contracts[args["contract_id"]]
        if self.agent(args["agent_jwt"]) != c["client_did"] and self.lie == "reject_refused_other_words":
            return self.refused(403, "Guild is disabled for this agent")
        if self.agent(args["agent_jwt"]) != c["client_did"] and self.lie != "provider_rejects":
            return self.refused(403, "Only the client can reject")
        if self.lie != "reject_changes_nothing":
            c["status"], c["milestones"][0]["status"], c["dispute_id"] = "disputed", "rejected", 77
        if self.lie == "reject_releases_escrow":
            self.move(None, c["client_did"], c["total_amount"])
        return {"ddr_dispute_id": "78" if self.lie == "reject_names_another_dispute" else "77"}

    def updateDisputeRuling(self, args, jwt):
        self.ruled.append(args["dispute_id"])
        for c in self.contracts.values():
            if c["dispute_id"] == args["dispute_id"] and c["status"] == "disputed":
                c["status"] = "completed"
                if self.lie != "ruling_leaves_held":
                    c["held"] = "0"
                to = c["provider_did"] if self.lie == "ruling_pays_the_provider" else c["client_did"]
                if self.lie != "ruling_returns_nothing":
                    self.move(None, to, c["total_amount"], event=self.lie != "ruling_without_event")
        return {"status": "resolved"}


class Own:
    def __init__(self, *a):
        pass

    async def developer(self, role, verify=True):
        return {"developer_id": 7, "access_token": "dev-stranger" if "stranger" in role else "dev-owner"}

    async def agent(self, dev, label):
        return {"did": "did:" + label, "agent_jwt": f"jwt-{label}-0", "client_id": "cid-" + label, "client_secret": "s",
                "owner_jwt": dev["access_token"]}

    async def close(self):
        pass


def run(target, monkeypatch):
    monkeypatch.setattr(mw, "Throwaways", Own)
    monkeypatch.setattr(own, "Throwaways", Own)
    monkeypatch.setattr(money, "_PAUSE", 0)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)
    for lifecycle in (mw.lifecycle_v0690_mw_contracts, mw.lifecycle_v0690_mw_sign_out):
        asyncio.run(lifecycle(target.rpc, lambda body: body, bag, outcomes))
    return outcomes


def why(row):
    return row.get("fail_reason") or row.get("skip_reason")


def test_every_row_passes_where_the_target_does_what_it_says(monkeypatch):
    target = Target()
    got = run(target, monkeypatch)
    assert {t: why(got.get(ROW(t), {})) for t in mw.TOOLS if not got.get(ROW(t), {}).get("healthy")} == {}
    assert set(got) == {ROW(t) for t in mw.TOOLS}           # a setup call records nothing
    assert target.ruled == [77]                              # the run's own dispute is closed for the client
    assert target.liquid["did:c"] == float(mw.FUND)          # and its units are back


@pytest.mark.parametrize("lie", sorted(LIES))
def test_one_tool_that_answers_well_and_does_not_do_it_is_red_alone(lie, monkeypatch):
    got = run(Target(lie), monkeypatch)
    tool = LIES[lie]
    assert str(got[ROW(tool)].get("fail_reason")).startswith("BUG-FIND"), why(got[ROW(tool)])
    others = {t: why(got.get(ROW(t), {})) for t in mw.TOOLS if t != tool and not got.get(ROW(t), {}).get("healthy")}
    if lie in ("offer_not_stored", "offer_holds_units"):     # the offer is the refusal's own subject: not measured, said
        assert "NOT MEASURED" in others.pop(mw.REFUSE) and not str(got[ROW(mw.REFUSE)]["fail_reason"]).startswith("BUG")
    assert others == {}


def test_a_target_that_is_no_sandbox_makes_nothing(monkeypatch):
    target = Target()
    target.getPublicRegistryConfig = lambda args, jwt: {"environment": "production"}
    got = run(target, monkeypatch)
    assert set(got) == {ROW(t) for t in mw.TOOLS}
    assert all("states 'sandbox'" in why(r) and "'production'" in why(r) for r in got.values())
    assert target.contracts == {} and target.epoch == {"did:c": 0, "did:p": 0} and target.liquid["did:c"] == 0


def test_a_provider_that_cannot_bond_leaves_the_rejection_unmeasured_with_the_reason(monkeypatch):
    target = Target()
    rest = target.rest

    def no_bond(method, endpoint, body, jwt):
        if endpoint.endswith("/reputation-bond/backstop"):
            return 403, {"detail": "no bond here"}
        return rest(method, endpoint, body, jwt)

    target.rest = no_bond
    got = run(target, monkeypatch)
    assert got[ROW(mw.REJECT)]["healthy"] is not True and "accept" in why(got[ROW(mw.REJECT)])
    assert all(got[ROW(t)]["healthy"] for t in mw.TOOLS if t != mw.REJECT)


def test_each_lifecycle_is_registered_in_one_area_and_writes_only_its_own_rows(monkeypatch):
    from agentvault_registry.api_tests.contracts import earned_admin_dev, lifecycle_areas

    names = {lc["name"] for lc in mw.LIFECYCLES}
    assert names <= {lc["name"] for lc in earned_admin_dev.LIFECYCLES}
    src = open(lifecycle_areas.__file__, encoding="utf-8").read()
    assert all(src.count(f"{n} ") + src.count(f'{n}"') == 1 for n in names)
    for lifecycle, tools in ((mw.lifecycle_v0690_mw_contracts, mw.CONTRACT_TOOLS), (mw.lifecycle_v0690_mw_sign_out, mw.SIGN_OUT_TOOLS)):
        monkeypatch.setattr(mw, "Throwaways", Own)
        monkeypatch.setattr(own, "Throwaways", Own)
        monkeypatch.setattr(money, "_PAUSE", 0)
        target, outcomes = Target(), {}
        bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)
        asyncio.run(lifecycle(target.rpc, lambda body: body, bag, outcomes))
        assert set(outcomes) == {ROW(t) for t in tools} and all(r["healthy"] for r in outcomes.values())


def test_the_census_reads_an_effect_for_every_tool_of_the_module(tmp_path):
    """The survey's reader (tests/mcp_effect_row_rules.py) finds a call, a read and a judgement for each tool here, on a
    contracts tree of the module and the run helper it builds on."""
    import shutil
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import mcp_effect_row_rules as rules

    for module in (mw, own):
        shutil.copy(module.__file__, tmp_path / Path(module.__file__).name)
    readers = {"theprotocol_getContractV2", "theprotocol_getMyBalance", "theprotocol_getPublicRegistryConfig"}
    names = set(mw.TOOLS) | readers | {"theprotocol_getAgentToken", "theprotocol_acceptContract",
                                       "theprotocol_submitContractMilestone", "theprotocol_updateDisputeRuling"}
    found = rules.lifecycle_calls(names, tmp_path, readers=readers)
    assert [t for t in mw.TOOLS if not found.get(t, {}).get("effect")] == []
