"""Every "my" tool in one table, one engine (order 89-MT10), against a stand-in that keeps the rows: an honest one leaves
every row green, and each way of being wrong turns the row of its tool red."""
import asyncio
import copy
import inspect
import json
import pathlib
import re
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_mine as mine
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name
from agentvault_registry.api_tests.contracts.zk_v2_attestations import FAIR_MARKUP
from agentvault_registry.mcp import tools_developer

PACKAGE = pathlib.Path(mine.__file__).resolve().parents[2]
SECRET = "whsec-SECRET-of-the-hook"
WRAPPER = "SELECT json_agg(x)::text FROM ("
NUMBERS = {"amount", "total_deployments", "statistics.total", "reward_amount", "voting_power", "qty", "remaining",
           "lockPeriod", "offense_count", "rotation_seq", "reputation_bond.amount", "owner_id", "source_dev_id",
           "creator_developer_id", "interval_hours"}
BOOLS = {"is_active", "is_stable", "enabled", "cicd_enabled", "delivery_email", "delivery_in_app", "verified"}
ROWS = {row.name: row for row in mine.TABLE}


def columns(sql):
    """The names a row's statement gives its values."""
    if sql.startswith(WRAPPER):
        sql = sql[len(WRAPPER):-len(") x")]
    body, depth, part, parts = sql[len("SELECT "):], 0, "", []
    for i, c in enumerate(body):
        depth += (c == "(") - (c == ")")
        if depth == 0 and body[i:i + 6] == " FROM ":
            break
        if depth == 0 and c == ",":
            parts.append(part)
            part = ""
        else:
            part += c
    parts.append(part)
    named = []
    for p in parts:
        alias = re.search(r' AS "?([\w.]+)"?\s*$', p.strip())
        named.append(alias.group(1) if alias else re.findall(r"\w+", p)[-1])
    return named


def nest(flat):
    out = {}
    for key, value in flat.items():
        *path, last = key.split(".")
        at = out
        for step in path:
            at = at.setdefault(step, {})
        at[last] = value
    return out


class World:
    """`lie` names the one thing done wrong, `at` the tool it is done to. `many` things of a kind make a list page."""

    def __init__(self, lie="", at="", many=1, refuse=(), environment="sandbox"):
        self.lie, self.at, self.many, self.refuse = lie, at, many, set(refuse)
        self.environment, self.locked, self.funded, self.owners = environment, {}, 0, set()
        self.dev_of, self.agent_of, self.sides, self.calls = {}, {}, {}, []

    # ── who ─────────────────────────────────────────────�
    def side(self, label):
        return self.sides[label]

    def label_of(self, params):
        for label, s in self.sides.items():
            if params.get("did") == s["did"] or str(params.get("dev", params.get("devtext", ""))) == str(s["dev"]):
                return label
        raise AssertionError(params)

    def other(self, label):
        return "b" if label == "a" else "a"

    # ── the rows ─────────────────────────────────────────�
    def value(self, column, row, label, n):
        s = self.side(label)
        if column == "id" and row.name in ("getMyApiKeys", "getMyApiKeyDetail"):
            return f"{s['dev']}{n}" if n else str(s["dev"]) + "7"
        if column == "id" and row.name == "getMyVoteOnProposal":
            return f"vote-{label}"
        if column in ("did", "agent_did", "complainant_did", "owner_agent_did", "owner_did", "poster_did", "actor_id"):
            return s["did"] if column != "actor_id" else str(s["dev"])
        if column in NUMBERS:
            return (7 if label == "a" else 11) + n
        if column in BOOLS:
            return True
        return f"{column}-{row.name}-{label}-{n}"

    def data(self, row, label):
        """The things of one kind one side has."""
        if self.lie == "empty" and self.at == row.name and label == "a":
            return []
        sql = row.rows
        if row.name in ("getMyDisputes", "getMyAgentDisputes"):
            row = ROWS["getMyDisputes"]
        things = self.many if row.page or row.cursor else 1
        return [{c: self.value(c, row, label, n) for c in columns(sql)} for n in range(things)]

    async def db(self, sql, params, write=False):
        label = self.label_of(params)
        s = self.side(label)
        if "FROM developer_api_keys WHERE developer_id = :dev AND description" in sql:
            return str(s["dev"]) + "7", None
        if sql.startswith("SELECT id::text FROM stakes"):
            return f"stake-{label}", None
        if "coalesce(sum(amount), 0)" in sql:
            return "7", None
        if "AS held" in sql:
            return json.dumps([{"held": f"stake-{label}", "amount": 7}]), None
        for row in mine.TABLE:
            if row.rows == sql:
                return json.dumps(self.data(row, label)), None
        raise AssertionError(sql)

    async def ledger(self, rpc, parse, bag, did, owner_jwt):
        return Decimal(20), Decimal(20 if did == self.side("a")["did"] else 23)

    async def events(self, run, dids):
        label = next(k for k, s in self.sides.items() if s["did"] in dids)
        return {f"ev-{label}": {"event": "TokensTransferred", "transaction": f"tx-{label}", "amount": Decimal(20)},
                f"ev-{label}-lock": {"event": "TokensStaked", "transaction": f"lock-{label}", "amount": Decimal(7)}}

    # ── the tools ─────────────────────────────────────────�
    def items(self, row, label):
        s = self.side(label)
        if row.name == "getMyAgentBalance":
            return [{"agent_did": s["did"], "balance": "20" if label == "a" else "23"}]
        if row.name == "getMyBalance":
            return [{"agent_did": s["did"], "liquid_balance": "20" if label == "a" else "23", "staked_balance": "7"}]
        if row.name == "getMyIncome":
            # the history also lists a move no event names
            return [{"transaction_id": f"tx-{label}", "amount": "20.000000"},
                    {"transaction_id": f"payout-{label}", "amount": "1"}]
        if row.name == "getMyTegDisputes":
            return [{"dispute_log_id": s["made"]["tegdispute"], "claimant_agent_did": s["did"],
                     "defendant_agent_did": "did:x:c", "reason_code": "test_dispute", "status": "open"}]
        if row.name == "getMyVotingPower":
            return [{"held": f"stake-{label}", "amount": 7}]
        if row.name == "getMyDeveloperActivityEventstore":
            return [{"id": f"e-{label}", "aggregate_id": s["did"]}]
        return self.data(row, label)

    def shape(self, row, items, args):
        total = len(items)
        sums = {said: str(sum(Decimal(str(i[part])) for i in items)) for said, part in row.sums.items()}
        if "limit" in args and (row.page or row.cursor):
            start = int(args.get("cursor") or args.get("offset") or 0)
            more = start + args["limit"] < total
            items = items[start:start + args["limit"]]
        else:
            start, more = 0, False
        items = [nest(i) for i in items]
        if row.name == "getMyNotificationMatrix":
            return {"types": [{"key": i["type_key"], "effective": {i["channel"]: {"enabled": i["enabled"], "source": "row"}}}
                              for i in items]}
        if row.name == "getMyVoteOnProposal":
            return {"has_voted": True, "vote": items[0]}
        if row.name == "getMyApiKeyDetail":
            return items[0]
        if row.name == "listMyOrgRooms":                # a new organization has no room yet
            return {"rooms": [], "enableable": items}
        if row.name == "getMyVotingPower":
            return {"mode": "locked", "positions": [{"stake_id": i["held"], "amount": i["amount"]} for i in items]}
        if not row.items:
            return items[0] if items else {}
        out = {row.items[0]: items, row.total or "total": total, **sums}
        if row.cursor:
            out["next_cursor"] = str(start + args["limit"]) if more else None
        if row.name == "getMyWebhooks":
            out[row.items[0]] = [{**i, "secret": SECRET} for i in items]
        return out

    def answer(self, row, args, jwt):
        agent_tool = row.who == "agent"
        token = args.get("agent_jwt") if agent_tool else jwt
        person, agent = token in self.dev_of, token in self.agent_of
        right = agent if agent_tool else person
        if not right and not (row.both and (person or agent)):
            if self.lie == "wrong_sign_in" and self.at == row.name:
                label = "a"
                return True, self.shape(row, self.items(row, label), args), "200"
            if self.lie == "wrong_sign_in_for_state" and self.at == row.name:     # 90-MZ: says nothing about who asked
                return False, {"error": "HTTP 409: the account is being moved"}, "409"
            return False, {"error": "not allowed"}, "403"
        label = self.agent_of[token] if token in self.agent_of else self.dev_of[token]
        mine_ = self.at == row.name
        if mine_ and self.lie == "refused_b" and label == "b":
            return False, {"error": "not allowed"}, "403"
        named = [args[k] for k in ("agent_did", "key_id") if args.get(k)]
        asked_of = next((k for k, s in self.sides.items() if k != label and (
            s["did"] in named or s["made"].get("key") in named)), None)
        if asked_of:
            if mine_ and self.lie == "others_id":
                return True, self.shape(row, self.items(row, asked_of), args), "200"
            if mine_ and self.lie == "others_id_empty":
                return True, {row.items[0]: [], "total": 0} if row.items and not callable(row.items) else {}, "200"
            if row.name == "getMyApiKeyDetail":
                return True, {"error": f"API key {args['key_id']} not found"}, "200"
            if row.name == "getMyAgentLogs":
                return True, {"logs": [], "total": 0}, "200"
            return False, {"error": "HTTP 403: not allowed"}, "403"
        items = copy.deepcopy(self.items(row, label))
        theirs = copy.deepcopy(self.items(row, self.other(label))) if mine_ else []
        ident = row.ident or ()
        if mine_ and label == "a":
            if self.lie == "missing":
                items = items[1:]
            if self.lie == "others_thing":
                items += theirs
            if self.lie == "extra_thing":
                items += [{**items[0], **{f: "made-up" for f in ident}}]
            if self.lie == "wrong_field":
                field = next(c for c in items[0] if c not in ident)
                was = items[0][field]
                items[0][field] = (not was) if isinstance(was, bool) else was + 1 if isinstance(was, int) else was + "x"
        out = self.shape(row, items, args)
        if mine_ and label == "a":
            if self.lie == "wrong_number":
                out[row.total] += 1
            if self.lie == "wrong_sum":
                out[next(iter(row.sums))] = "1000"
            if self.lie == "names_other":
                out["note"] = self.side("b")["did"]
            if self.lie == "wrong_shape":
                out = {"something": "else"}
        return True, out, "200"

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        self.calls.append((name, dict(args)))
        if name in ROWS:
            return self.answer(ROWS[name], args, jwt)
        if name in self.refuse:
            return False, {"error": "not here"}, "403"
        label = self.agent_of.get(args.get("agent_jwt")) or self.dev_of.get(jwt) or "a"
        if name == "getPublicRegistryConfig":
            return True, {"environment": self.environment}, "200"
        if name == "createOrganization":
            self.owners.add(label)
        if name == "requestAccountDeletion" and label in self.owners:      # refused to who owns an organization
            return False, {"error": "HTTP 409: You own an organization"}, "409"
        if name == "createVersion" and len(args["version"]) > 20:          # the column of a version's name
            return False, {"error": "HTTP 500: A database error occurred"}, "500"
        if name == "lockUnits" and Decimal(args["amount"]) < 10:           # the registry's smallest lock
            return False, {"error": "HTTP 400: Minimum lock amount is 10.0"}, "400"
        if name == "lockUnits":                       # as the registry has it: no period means 30 days
            self.locked[f"stake-{label}"] = args.get("lock_period_days", 30)
            return True, {"id": f"stake-{label}"}, "200"
        if name == "unlockUnits":
            if self.locked.get(args["stake_id"]) != 0:
                return False, {"error": "HTTP 403: locked until its period ends"}, "403"
            del self.locked[args["stake_id"]]
            return True, {"id": args["stake_id"]}, "200"
        if name == "getTegDisputeDetail":
            return True, {"dispute_log_id": args["dispute_log_id"], "claimant_agent_did": self.side(label)["did"],
                          "defendant_agent_did": "did:x:c", "reason_code": "test_dispute", "status": "open"}, "200"
        if name == "setup2FA":
            return True, {"secret": "JBSWY3DPEHPK3PXP"}, "200"
        if name == "getAchievementCatalog":
            return True, {"achievements": [{"type": "first"}, {"type": "second"}]}, "200"
        if name == "getNotificationCatalog":
            return True, {"types": [{"key": "kind", "mandatory": False, "legacy_managed": False, "audience": "all"}]}, "200"
        if name == "getCircuits":
            return True, {"circuits": [{"circuit_id": FAIR_MARKUP}]}, "200"
        made = "5" if name in ("createProposal", "composeBroadcast") else f"{name}-{label}"
        if name == "logTegDispute":
            return True, {"dispute_log_id": made}, "200"
        return True, {"id": made}, "200"

    async def admin(self, tool, args, jwt=None, timeout=30):
        return await self.rpc(tool, args, jwt=jwt, timeout=timeout)

    async def http(self, method, path, *, body=None, bearer="", **_kw):
        self.calls.append((f"{method} {path.rsplit('/', 1)[-1]}", {}))
        return ("403", "") if "http" in self.refuse else ("200", "")


def stand_in(world):
    class Own:
        def __init__(self, rpc, parse, bag, what):
            pass

        async def developer(self, role, verify=True):
            label = role.rsplit("-", 1)[1]
            n = 1 + "abc".index(label)
            world.dev_of[f"dev-{label}"] = label
            return {"developer_id": n, "access_token": f"dev-{label}", "email": f"{label}@x.test", "password": "Pw!-first"}

        async def agent(self, dev, label):
            did, jwt = f"did:x:{label}-agent", f"agent-jwt-{label}"
            world.agent_of[jwt] = label
            world.sides[label] = {"did": did, "dev": dev["developer_id"], "made": {}}
            return {"did": did, "agent_jwt": jwt, "owner_jwt": dev["access_token"]}

        async def close(self):
            pass

    return Own


def run(world, monkeypatch, table=None, ephemeral=True, listing=True):
    Own = stand_in(world)

    async def none(*_a, **_kw):
        return None

    async def funded(*_a, **_kw):
        world.funded += 1
        return 200, {}

    async def proof(run_, agent):
        return {"proof_bytes_base64": "cHJvb2Y=", "public_inputs": {}}, ""

    real = mine.Env.side

    async def side(env, label):
        got = await real(env, label)
        world.sides[label]["made"] = got["made"]
        return got

    monkeypatch.setattr(mine, "Throwaways", Own)
    monkeypatch.setattr(mine.Env, "side", side)
    monkeypatch.setattr(mine, "_settled", world.ledger)
    monkeypatch.setattr(mine, "events_of", world.events)
    monkeypatch.setattr(mine, "_backstop", none)
    monkeypatch.setattr(mine, "_rest", funded)
    monkeypatch.setattr(mine, "_generated", proof)
    monkeypatch.setattr(mine, "ephemeral_target", lambda: ephemeral)
    if table is not None:
        monkeypatch.setattr(mine, "TABLE", table)
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=world.admin, target_db=world.db, http_in_target=world.http,
                          flow_values={"scratch_listing": "P3TEST"} if listing else {})
    outcomes = {}
    asyncio.run(mine.lifecycle_earn_compared_mine(world.rpc, lambda body: body, bag, outcomes))
    return outcomes


def row_of(outcomes, name):
    return outcomes.get(effect_name("theprotocol_" + name)) or {}


def red(outcomes):
    return {name for name, r in outcomes.items() if "BUG-FIND" in str(r.get("fail_reason"))}


def unmeasured(outcomes):
    return {r: str(row_of(outcomes, r).get("skip_reason")) for r in ROWS if row_of(outcomes, r).get("skip_reason")}


WORDS = {r.name: r.word for r in mine.TABLE if r.word}


# ── the table ─────────────────────────────────────────────────────�


def test_every_tool_named_my_has_a_row_or_a_line():
    names = set()
    for source in (PACKAGE / "mcp").glob("*.py"):
        names |= set(re.findall(r'"name": "theprotocol_(\w*My\w*)"', source.read_text(encoding="utf-8")))
    held, elsewhere, acts = set(ROWS), set(mine.ELSEWHERE), set(mine.ACTS)
    assert len(names) > 70
    assert not names - held - elsewhere - acts, "a new tool named \"my\" needs a row in the table"
    assert not (held | elsewhere | acts) - names, "a line for a tool the catalogue does not have"
    assert not (held & elsewhere) and not (held & acts) and not (elsewhere & acts)
    assert len(mine.TABLE) == len(held)


def test_what_is_held_elsewhere_is_named_by_another_batch():
    others = "".join(p.read_text(encoding="utf-8") for p in (PACKAGE / "api_tests" / "contracts").glob("*.py")
                     if p.name != "earned_ad_compared_mine.py")
    assert [n for n in mine.ELSEWHERE if f"{n}" not in others] == []


def test_every_row_names_things_that_can_be_made_and_one_word_when_it_cannot():
    for row in mine.TABLE:
        assert row.who in ("person", "agent"), row.name
        assert not set(row.things) - set(mine.MAKERS), row.name
        if row.word:
            assert row.word in mine._WHY and " " not in row.word, row.name
        else:
            assert row.rows is not None or row.window, row.name
        if isinstance(row.rows, str):
            assert set(mine._PARAM.findall(row.rows)) <= {"dev", "devtext", "did", "key", "proposal"}, row.name
            assert set(row.ident) <= set(columns(row.rows)), row.name


def test_the_column_reader_of_this_file_reads_what_the_statements_name():
    assert columns(ROWS["getMyAgentCicdStats"].rows) == ["cicd_enabled", "total_deployments", "statistics.total"]
    assert columns(ROWS["getMyVoteOnProposal"].rows) == ["id", "choice", "voting_power"]
    assert columns(ROWS["getMyNotificationPrefs"].rows) == ["delivery_email", "delivery_in_app"]


# ── an honest target ──────────────────────────────────────────────────�


def test_an_honest_target_leaves_every_row_green_and_the_others_say_one_word(monkeypatch):
    outcomes = run(World(), monkeypatch)
    skipped = unmeasured(outcomes)
    assert not red(outcomes), {n: outcomes[n]["fail_reason"] for n in red(outcomes)}
    assert set(skipped) == set(WORDS), skipped
    for name, why in skipped.items():
        assert why.startswith(f"{WORDS[name]}: ") or f" {WORDS[name]}: " in why, why
    for name in set(ROWS) - set(WORDS):
        assert row_of(outcomes, name).get("healthy"), (name, row_of(outcomes, name))


def test_no_value_of_an_answer_reaches_the_evidence(monkeypatch):
    kept = json.dumps(run(World(), monkeypatch), default=str)
    assert SECRET not in kept
    assert "Pw!-first" not in kept and "agent-jwt-a" not in kept and "JBSWY3DPEHPK3PXP" not in kept


def test_a_list_with_pages_is_read_to_its_end(monkeypatch):
    world = World(many=120)
    outcomes = run(world, monkeypatch)
    assert not red(outcomes), {n: outcomes[n]["fail_reason"] for n in red(outcomes)}
    for name in ("getMyAgentLogs", "getMySupportTickets", "getMyMcpAuditLog"):
        assert sum(1 for called, _ in world.calls if called == name) >= 5, name


def test_no_statement_casts_a_parameter():
    """The driver types a cast parameter from the cast and then refuses the text the run gives it."""
    statements = [r.rows for r in mine.TABLE if isinstance(r.rows, str)]
    assert statements and not [s for s in statements if "CAST(:" in s]


def test_the_agents_row_compares_only_what_the_tool_answers():
    tool = inspect.getsource(tools_developer.get_my_agents)
    missing = [c for c in columns(ROWS["getMyAgents"].rows) if f'"{c}": ' not in tool]
    assert not missing, missing


def test_a_deletion_is_asked_before_an_organization_and_taken_back_at_once(monkeypatch):
    world = World()
    run(world, monkeypatch)
    called = [c for c, _ in world.calls]
    assert called.index("cancelAccountDeletion") < called.index("createOrganization")


def test_what_was_made_is_taken_back(monkeypatch):
    world = World()
    run(world, monkeypatch)
    called = [c for c, _ in world.calls]
    for undo in ("revokeApiKey", "deleteWebhook", "deleteOrganization", "unlockUnits", "deleteBundle", "retractBroadcast",
                 "cancelAgoraOrder", "guildCancelOrder", "cancelWorkflow", "disableMyAttestationSchedule",
                 "cancelAccountDeletion", "disable2FASelf"):
        assert undo in called, undo
    assert called.count("lockUnits") == 2 and not world.locked, "a lock of the run is still held after it"


def test_a_target_that_does_not_state_sandbox_is_left_alone(monkeypatch):
    world = World(environment="production")
    outcomes = run(world, monkeypatch)
    assert not world.dev_of and not world.sides and not world.funded
    assert [c for c, _ in world.calls] == ["getPublicRegistryConfig"]
    assert all("sandbox" in str(outcomes[effect_name(t)].get("skip_reason")) for t in mine.MINE_TOOLS)


def test_on_a_target_that_stays_nothing_that_stays_is_made(monkeypatch):
    world = World()
    outcomes = run(world, monkeypatch, ephemeral=False)
    standing = {r.name for r in mine.TABLE if r.standing}
    skipped = unmeasured(outcomes)
    assert {n for n, why in skipped.items() if why.startswith("standing: ") or " standing: " in why} == standing
    assert not red(outcomes)
    made = {c for c, _ in world.calls}
    assert not made & {"submitSupportTicket", "submitDispute", "submitAttestation", "createProposal", "logTegDispute",
                       "createWorkflowTemplate"}


@pytest.mark.parametrize("kw, name, word", [
    ({"refuse": ("createWebhook",)}, "getMyWebhooks", "maker: createWebhook did not make it"),
    ({"refuse": ("http",)}, "getMyPayoutRelock", "switched: "),
    ({"lie": "empty", "at": "getMyPayoutHistory"}, "getMyPayoutHistory", "empty: A has nothing"),
])
def test_what_cannot_be_given_is_not_measured_and_says_why(kw, name, word, monkeypatch):
    outcomes = run(World(**kw), monkeypatch)
    assert word in str(row_of(outcomes, name).get("skip_reason")), row_of(outcomes, name)
    assert not red(outcomes)


def test_a_run_with_no_listing_says_so(monkeypatch):
    outcomes = run(World(), monkeypatch, listing=False)
    assert "listing: " in str(row_of(outcomes, "getMyAgoraOrders").get("skip_reason"))


def test_a_runner_with_no_rows_measures_nothing():
    outcomes = {}
    asyncio.run(mine.lifecycle_earn_compared_mine(None, None, SimpleNamespace(), outcomes))
    assert set(unmeasured(outcomes)) == set(ROWS)


# ── each way of being wrong ─────────────────────────────────────────────�

LIES = [
    ("missing", "getMyWebhooks", "1 of the asker's own is not in the answer"),
    ("missing", "getMyOrganizations", "of the asker's own is not in the answer"),
    ("missing", "getMyIncome", "of the asker's own is not in the answer"),
    ("others_thing", "getMyIncome", "of the other one's"),
    ("others_thing", "getMyWebhooks", "1 thing(s) of the other one's"),
    ("others_thing", "guildMyWork", "1 thing(s) of the other one's"),
    ("extra_thing", "getMyApiKeys", "1 thing(s) the rows do not give the asker"),
    ("wrong_field", "getMyWebhooks", "not what the rows have: "),
    ("wrong_field", "getMyDeveloperProfile", "not what the rows have: "),
    ("wrong_field", "getMyEnforcementStatus", "not what the rows have: "),
    ("wrong_number", "guildMyWork", "total is not the rows' number, 1"),
    ("wrong_number", "listMyAttestationSchedules", "count is not the rows' number, 1"),
    ("wrong_sum", "getMyLockStats", "totalStaked is not the sum of the rows' amount"),
    ("names_other", "getMyWebhooks", "the answer names the other one"),
    ("wrong_shape", "getMyWebhooks", "not of the shape the table names"),
    ("others_id", "getMyAgentBalance", "with B's id it answers with what is B's"),
    ("others_id", "getMyCicdPipelines", "with B's id it answers with what is B's"),
    ("others_id", "getMyAgentLogs", "with B's id it answers with what is B's"),
    ("others_id", "getMyApiKeyDetail", "with B's id it answers with what is B's"),
    ("others_id_empty", "getMyCicdVersions", "is answered, not refused"),
    ("wrong_sign_in", "getMyWebhooks", "it answered an agent's sign-in on a person's tool"),
    ("wrong_sign_in", "getMyBalance", "it answered a person's sign-in on an agent's tool"),
    ("refused_b", "getMyWebhooks", "B was not answered for their own"),
    ("wrong_sign_in_for_state", "getMyBalance", "refused, but not for who asked (HTTP 409: "),
]


@pytest.mark.parametrize("lie, name, sentence", LIES, ids=[f"{lie}-{name}" for lie, name, _ in LIES])
def test_each_way_of_being_wrong_turns_that_row_red(lie, name, sentence, monkeypatch):
    outcomes = run(World(lie=lie, at=name), monkeypatch)
    assert red(outcomes) == {effect_name("theprotocol_" + name)}, {n: outcomes[n]["fail_reason"] for n in red(outcomes)}
    assert sentence in row_of(outcomes, name)["fail_reason"]


# ── the judge ─────────────────────────────────────────────────────�

_ROW = mine.Mine("getMyThings", items=("things",), total="total")
_A = {"id": "1", "title": "one", "amount": 7, "at": "2026-01-02T03:04:05+00:00"}
_B = {"id": "2", "title": "two", "amount": 11, "at": "2026-01-02T03:04:06+00:00"}


def judged(answer, before=(_A,), after=(_A,), others=(_B,), row=_ROW):
    return mine.judge(row, answer, mine.pick(row, answer), list(before), list(after), list(others), ["did:x:other"])


def test_numbers_and_times_are_held_as_numbers_and_times():
    assert judged({"things": [{**_A, "amount": "7.000000", "at": "2026-01-02T03:04:05.000Z"}], "total": 1}) == []
    assert judged({"things": [{**_A, "amount": "7.5"}], "total": 1}) == ["not what the rows have: amount"]
    assert judged({"things": [{**_A, "at": "2026-01-02T03:05:05Z"}], "total": 1}) == ["not what the rows have: at"]


def test_what_moved_while_the_call_ran_is_not_judged():
    later = {**_A, "title": "changed"}
    assert judged({"things": [{**_A, "title": "changed"}], "total": 1}, after=(later,)) == []
    assert judged({"things": [], "total": 0}, after=()) == []
    assert "of the asker's own" not in " ".join(judged({"things": [], "total": 0}, after=()))


def test_a_window_need_not_hold_everything_but_holds_nothing_of_the_other():
    row = mine.Mine("getMyThings", items=("things",), window=True)
    assert judged({"things": []}, row=row) == []
    assert judged({"things": [_B]}, row=row) == ["the answer holds 1 thing(s) of the other one's"]


def test_a_list_of_everybodys_may_hold_more_but_not_the_others_own():
    row = mine.Mine("getMyThings", items=("things",), shared=True)
    assert judged({"things": [_A, {"id": "9", "title": "public"}]}, row=row) == []
    assert judged({"things": [_A, _B]}, row=row) == ["the answer holds 1 thing(s) of the other one's"]


def test_a_window_of_events_is_the_askers_agents_and_nobody_elses():
    a, b = {"did": "did:x:a"}, {"did": "did:x:b"}
    assert mine._window([], a, b) is None
    assert mine._window([{"aggregate_id": "did:x:a"}], a, b) == []
    assert mine._window([{"aggregate_id": "did:x:b"}], a, b) == ["1 event(s) do not name an agent of the asker's",
                                                                "the answer names the other one"]
