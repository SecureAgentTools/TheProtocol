"""89-MT6: the six rights. Honest, every row is green; a right that is not given or not taken away turns its row red, and no
key, token or secret stands in the record, also when the row fails."""
import asyncio
import re
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_private as private
from agentvault_registry.api_tests.contracts import earned_ad_compared_rights as mine
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as own
from agentvault_registry.api_tests.contracts.earned_fixtures import call_verdict, effect_name, rest_verdict

SECRETS = ("key-material", "token-material", "secret-of-", "thread-words")
GRANT = "4f1c2b7e-9a3d-4e5f-8b6a-0c1d2e3f4a5b"         # 90-MV: 36 characters, and the envelope's endpoint holds it


def _envelope(grant_id, detail):
    """90-MV: the administrator's read refused, as adminRequest wraps it: the route's words stand past character 160."""
    return {"status_code": 403, "endpoint": f"/api/v1/admin/support/review/{grant_id}/messages", "method": "GET",
            "response": {"detail": detail}, "ok": False}


class Target:
    def __init__(self, lie=""):
        self.lie, self.keys, self.tokens, self.org, self.mtls, self.grants = lie, {}, {}, {}, {}, {}
        self.thread, self.waited, self.asked_revoked = "", 0, {}

    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool.endswith("adminReviewMessages"):
            live = self.grants.get(args["grant_id"])
            if self.lie == "admin_never_reads":
                return False, {"error": "no"}, "403"
            if not live and self.lie == "review_500":
                return False, {"error": "x returned HTTP 500: Internal Server Error"}, "500"
            if not live and self.lie == "review_refused_other_words":
                return False, _envelope(args["grant_id"], "Admin access required"), "403"
            if not live and self.lie != "review_stays":
                return False, _envelope(args["grant_id"], "this review grant was revoked (by the granter)"), "403"
            words = "" if self.lie == "review_empty" else self.thread
            return True, {"messages": [{"body": words + " thread-words"}]}, "200"
        if tool.endswith("supportCloseTicket"):
            return True, {}, "200"
        assert args["endpoint"] == "/api/v1/developers/me", args
        key = args.get("developer_jwt")
        row = next((r for r in self.keys.values() if r["key"] == key), None)
        if row is not None and not row["active"]:
            self.asked_revoked[key] = self.asked_revoked.get(key, 0) + 1
            if self.lie == "key_answer_500":
                return True, {"status_code": 500, "response": {}}, "500"
            if self.lie == "key_stays_briefly" and self.asked_revoked[key] <= 2:
                return True, {"status_code": 200, "response": {"id": row["dev"]}}, "200"
        if row is None or (not row["active"] and self.lie != "key_stays"):
            return True, {"status_code": 401, "response": {}}, "401"
        who = 9 if self.lie == "key_of_another" else row["dev"]
        return True, {"status_code": 200, "response": {"id": who}}, "200"

    async def rpc(self, tool, args, jwt=None, timeout=30):
        answer = getattr(self, tool.removeprefix("theprotocol_"))(args, jwt)
        if "error" not in answer:
            return True, answer, "200"
        status = re.search(r"\bHTTP (\d{3})\b", str(answer["error"]))     # 90-MZ: as the rig reads a wrapped status
        return False, answer, status.group(1) if status else "403"

    async def db(self, sql, params, write=False):
        if "developer_api_keys" in sql:
            row = self.keys.get(params["id"])
            if self.lie == "key_not_stored":
                return None, None
            return (None if row is None else row["active"]), None
        if "organization_id" in sql:
            return self.org.get(params["did"], ""), None
        on = self.mtls.get(params["did"], False)
        if self.lie == "mtls_row_stays" and self.mtls.get("was"):
            on = True
        return ("true|spiffe://x/agent" if on else "false|"), None

    # keys
    def _new_key(self, jwt):
        n = len(self.keys) + 1
        self.keys[n] = {"key": f"key-material-{n}", "dev": int(jwt[-1]), "active": True}
        return {"plain_api_key": f"key-material-{n}", "api_key_info": {"id": n}}

    def createApiKey(self, args, jwt):
        return self._new_key(jwt)

    def createDeveloperApikeyMe(self, args, jwt):
        return self._new_key(jwt)

    def revokeApiKey(self, args, jwt):
        self.keys[int(args["key_id"])]["active"] = False
        return {"message": "revoked"}

    deleteMyApiKey = revokeApiKey

    # tokens
    def getAgentToken(self, args, jwt):
        good = args["client_secret"].startswith("secret-of-") or self.lie == "any_secret"
        if not good:
            return {"error": "bad credentials"}
        token = f"token-material-{len(self.tokens) + 1}"
        self.tokens[token] = self.lie != "token_dead"
        return {"access_token": token}

    def getMyBalance(self, args, jwt):
        return {"liquid_balance": "0"} if self.tokens.get(args["agent_jwt"]) else {"error": "401"}

    def signOutAgentEverywhere(self, args, jwt):                 # 90-MZ: the counter moves, and every token of it ends
        if self.lie != "token_stays":
            self.tokens = {t: False for t in self.tokens}
        return {"ok": True, "agent_did": args["agent_did"]}

    # organizations
    def createOrganization(self, args, jwt):
        return {"id": "7"}

    def deleteOrganization(self, args, jwt):
        return {"deleted": True}

    def listOrganizationAgents(self, args, jwt):
        if jwt != "dev1" and self.lie != "org_open_to_all":
            if self.lie == "members_refused_for_state":
                return {"error": "HTTP 409: the organization is being moved"}
            return {"error": "no member"}
        return {"agents": [{"did": d} for d, o in self.org.items() if o == args["org_id"]]}

    def assignAgentToOrg(self, args, jwt):
        if jwt != "dev1" and self.lie != "stranger_assigns":
            return {"error": "no member"}
        if self.lie != "assign_does_nothing":
            self.org[args["agent_did"]] = args["org_id"]
        return {"assigned": True}

    def unassignAgentFromOrg(self, args, jwt):
        if self.lie != "unassign_does_nothing":
            self.org.pop(args["agent_did"], None)
        return {"unassigned": True}

    # support
    def sendChatMessage(self, args, jwt):
        self.thread = args["client_ref"]
        return {"conversation_id": "c1"}

    def submitSupportTicket(self, args, jwt):
        return {"id": 5}

    def grantSupportReview(self, args, jwt):
        self.grants[GRANT] = True
        return {"grant_id": GRANT}

    def revokeSupportReview(self, args, jwt):
        if self.lie != "review_stays":
            self.grants[GRANT] = False
        return {"revoked": True}

    # mutual TLS
    def enableMtls(self, args, jwt):
        if self.lie == "no_identity_here":
            return {"status": "not_enrolled", "delivery": "off"}
        self.mtls["did:a"] = True
        return {"status": "enrolled"}

    def getMyMtlsStatus(self, args, jwt):
        return {"enrolled": self.mtls.get("did:a", False)}

    def disableMyMtls(self, args, jwt):
        if not self.mtls.get("did:a"):             # the route answers a second disable 200 and says nothing was done
            if self.lie == "second_disable_ok":
                return {"status": "unenrolled"}
            return {"status": "not_enrolled", "message": "Agent is not enrolled for mTLS."}
        if self.lie != "mtls_stays":
            self.mtls["did:a"] = False
            self.mtls["was"] = True
        return {"status": "unenrolled"}


class Own:
    def __init__(self, rpc, parse, bag, tag):
        self.dev = 2 if tag == "stranger" else 1

    async def developer(self, role):
        return {"developer_id": self.dev, "access_token": f"dev{self.dev}"}

    async def agent(self, dev, label):
        return {"did": "did:" + label, "agent_jwt": "jwt-" + label, "client_id": "c", "client_secret": "secret-of-" + label}

    async def close(self):
        pass


def run(target, monkeypatch):
    for module in (own, mine):
        monkeypatch.setattr(module, "Throwaways", Own)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)

    async def tick(seconds):
        target.waited += seconds
    monkeypatch.setattr(mine, "asyncio", SimpleNamespace(sleep=tick))
    # an agent's token stands in the args, not in the row: the fake balance read takes the agent's own jwt as live
    target.tokens["jwt-a"] = True
    asyncio.run(mine.lifecycle_compared_rights(target.rpc, lambda body: body, bag, outcomes))
    return outcomes


def red(outcomes):
    return {t for t in mine.RIGHT_TOOLS
            if not outcomes[effect_name(t)].get("healthy") and not outcomes[effect_name(t)].get("skip_reason")}


def test_an_honest_target_is_green_on_all_six(monkeypatch):
    outcomes = run(Target(), monkeypatch)
    said = {t: (outcomes[effect_name(t)].get("fail_reason"), outcomes[effect_name(t)].get("skip_reason")) for t in mine.RIGHT_TOOLS}
    assert red(outcomes) == set(), said
    assert not any(outcomes[effect_name(t)].get("skip_reason") for t in mine.RIGHT_TOOLS), said


@pytest.mark.parametrize("lie, tools", [
    ("key_stays", {mine.ACCOUNT_KEY, mine.DEVELOPER_KEY}), ("key_of_another", {mine.ACCOUNT_KEY, mine.DEVELOPER_KEY}),
    ("key_not_stored", {mine.ACCOUNT_KEY, mine.DEVELOPER_KEY}),
    ("token_stays", {mine.TOKEN}), ("token_dead", {mine.TOKEN}), ("any_secret", {mine.TOKEN}),
    ("assign_does_nothing", {mine.ASSIGN}), ("unassign_does_nothing", {mine.ASSIGN}), ("org_open_to_all", {mine.ASSIGN}),
    ("stranger_assigns", {mine.ASSIGN}), ("members_refused_for_state", {mine.ASSIGN}),
    ("review_stays", {mine.SUPPORT}), ("review_empty", {mine.SUPPORT}), ("review_refused_other_words", {mine.SUPPORT}),
    ("mtls_stays", {mine.MTLS}), ("mtls_row_stays", {mine.MTLS}), ("second_disable_ok", {mine.MTLS}),
])
def test_each_right_that_does_not_end_or_is_not_given_is_red(lie, tools, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    assert red(outcomes) == tools, {t: outcomes[effect_name(t)].get("fail_reason") for t in mine.RIGHT_TOOLS}


@pytest.mark.parametrize("lie, tool", [("no_identity_here", mine.MTLS), ("admin_never_reads", mine.SUPPORT)])
def test_what_the_target_cannot_give_is_not_measured_and_says_why(lie, tool, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    row = outcomes[effect_name(tool)]
    assert "NOT MEASURED" in str(row.get("skip_reason")), row
    assert red(outcomes) == set()


@pytest.mark.parametrize("lie", ["", "key_stays", "token_stays", "review_stays", "key_of_another", "any_secret"])
def test_no_key_token_secret_or_message_stands_in_the_record(lie, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    text = str(outcomes)
    assert not [s for s in SECRETS if s in text]


def test_the_keys_of_the_run_are_revoked_whatever_the_row_says(monkeypatch):
    for lie in ("", "key_of_another", "key_not_stored"):
        target = Target(lie)
        run(target, monkeypatch)
        assert target.keys and not any(k["active"] for k in target.keys.values()), lie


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


def not_green(outcomes):
    return [t for t in mine.RIGHT_TOOLS if not outcomes[effect_name(t)].get("healthy")]


def unmeasured_only(outcomes, tool):
    row = outcomes[effect_name(tool)]
    return bool(row.get("skip_reason")) and "BUG-FIND" not in str(row.get("fail_reason"))


@pytest.mark.parametrize("how", sorted(CRASHES))
def test_a_crash_where_a_refusal_is_claimed_leaves_that_row_not_measured(how, monkeypatch):
    honest = own._Run.asked
    claims = 6                  # the new token, a wrong secret, a revoked token, the stranger twice, a second disable
    for at in range(claims):
        monkeypatch.setattr(own._Run, "asked", honest)
        seen = crashed(monkeypatch, at, CRASHES[how])
        outcomes = run(Target(), monkeypatch)
        bad = not_green(outcomes)
        assert len(bad) == 1 and unmeasured_only(outcomes, bad[0]), (at, seen, {t: outcomes[effect_name(t)] for t in bad})
    assert len(seen) == claims, seen


@pytest.mark.parametrize("lie, tools", [
    ("key_answer_500", {mine.ACCOUNT_KEY, mine.DEVELOPER_KEY}), ("review_500", {mine.SUPPORT}),
])
def test_a_server_error_over_rest_after_the_right_ended_is_not_measured(lie, tools, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    assert set(not_green(outcomes)) == tools and all(unmeasured_only(outcomes, t) for t in tools), outcomes


def test_a_revoked_key_still_answered_for_a_moment_is_waited_for_and_one_that_stays_is_red(monkeypatch):
    target = Target("key_stays_briefly")
    outcomes = run(target, monkeypatch)
    assert not_green(outcomes) == [] and target.waited == 4, (target.waited, outcomes)      # 2 s for each of the two keys
    target = Target("key_stays")
    outcomes = run(target, monkeypatch)
    assert target.waited == 2 * mine.KEY_END_SEC == 10
    assert "5 s after revokeApiKey the key is still answered" in outcomes[effect_name(mine.ACCOUNT_KEY)]["fail_reason"]


@pytest.mark.parametrize("tool, nth", [("listOrganizationAgents", 1), ("listOrganizationAgents", 2), ("getMyMtlsStatus", 1)])
def test_a_list_or_status_that_cannot_be_read_is_not_a_fault(tool, nth, monkeypatch):
    """The owner's read after a change (the `nth` of its reads) fails: nothing is known, so nothing is claimed."""
    target, calls = Target(), []
    real = getattr(target, tool)

    def flaky(args, jwt):
        if tool == "listOrganizationAgents" and jwt != "dev1":      # the stranger's read is a claim of its own
            return real(args, jwt)
        calls.append(1)
        return {"error": "x returned HTTP 500: Internal Server Error"} if len(calls) - 1 == nth else real(args, jwt)
    setattr(target, tool, flaky)
    outcomes = run(target, monkeypatch)
    wanted = mine.ASSIGN if tool == "listOrganizationAgents" else mine.MTLS
    assert len(calls) > nth and not_green(outcomes) == [wanted] and unmeasured_only(outcomes, wanted), outcomes


def test_a_fault_is_neither_erased_by_a_later_skip_nor_hidden_by_an_earlier_one():
    outcomes = {}
    run_ = own._Run(None, None, SimpleNamespace(), outcomes)
    run_.skip(("theprotocol_first",), "not measured")
    run_.fault("theprotocol_first", "wrong")
    run_.fault("theprotocol_then", "wrong")
    run_.skip(("theprotocol_then",), "not measured")
    for tool in ("theprotocol_first", "theprotocol_then"):
        row = outcomes[effect_name(tool)]
        assert not row["healthy"] and not row.get("skip_reason") and "BUG-FIND" in row["fail_reason"], row


def _said(text):
    return {"_text": "Error: " + text}


@pytest.mark.parametrize("took, body, answer, code, wanted", [
    (True, {}, {"ok": True}, "200", "done"),
    (False, {}, _said("x returned HTTP 403: not yours"), "403", "refused"),
    (False, {}, _said("x returned HTTP 402: Insufficient balance"), "402", "refused"),
    (False, {}, _said("x returned HTTP 404: Organization not found"), "404", "refused"),
    (False, {}, _said("HTTP 409: Order is settled"), "409", "refused"),
    (False, {}, _said("x returned HTTP 400: unknown peer"), "400", "refused"),
    (False, {"error": {"code": -32001}}, {}, "200", "refused"),
    (False, {"error": {"code": -32602}}, {}, "200", "unknown"),
    (False, {"error": {"code": -32603}}, {}, "200", "unknown"),
    (False, {}, _said("x returned HTTP 404: Not Found"), "404", "unknown"),
    (False, {}, _said("order_id is required"), "400", "unknown"),
    (False, {}, _said("x returned HTTP 422: field required"), "422", "unknown"),
    (False, {}, _said("x returned HTTP 429: slow down"), "429", "unknown"),
    (False, {}, _said("x returned HTTP 408: timeout"), "408", "unknown"),
    (False, {}, _said("x returned HTTP 500: Internal Server Error"), "500", "unknown"),
    (False, {}, _said("Request timed out after 30.0s"), "504", "unknown"),
    (False, {}, {}, "", "unknown"),
    (False, {}, {}, "000", "unknown"),
    (False, {}, {}, "200", "unknown"),
])
def test_only_the_products_own_no_counts_as_a_refusal(took, body, answer, code, wanted):
    assert call_verdict(took, body, answer, code) == wanted


def test_a_rest_answer_is_refused_only_by_the_routes_own_4xx():
    assert [rest_verdict(st, {"detail": "no"}) for st in (200, 201, 401, 403, 404, 422, 500, 503, 0)] \
        == ["done", "done", "refused", "refused", "refused", "unknown", "unknown", "unknown", "unknown"]
    assert rest_verdict(404, {"detail": "Not Found"}) == "unknown"


def test_90mv_the_revoked_reviews_refusal_is_read_whole_not_cut_at_160(monkeypatch):
    """90-MV: the refusal after the revocation is the administrator's envelope; "revoked" stands at about character 174 of it,
    past the 160 that said() keeps. Read in the cut, the honest door was red; read whole, it holds, and a 403 without the
    word is still red."""
    import json
    assert json.dumps(_envelope(GRANT, "this review grant was revoked (by the granter)"), default=str).index("revoked") > 160
    outcomes = run(Target(), monkeypatch)
    row = outcomes[effect_name(mine.SUPPORT)]
    assert row.get("healthy") is True and not row.get("fail_reason"), row
    outcomes = run(Target("review_refused_other_words"), monkeypatch)
    row = outcomes[effect_name(mine.SUPPORT)]
    assert row.get("healthy") is False and "refused, but not for who asked (HTTP 403" in str(row.get("fail_reason")), row
