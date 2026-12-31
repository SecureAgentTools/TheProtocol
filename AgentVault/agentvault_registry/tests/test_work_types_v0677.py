"""V0677 77-A10 (order gwo_ff6b2a3a229c1d58f275021f; DESIGN_2026-11-25_AGREED_TESTS.md, part A10): work types, without a database.

  - a template version may carry its test (for the work as a whole, or per milestone) INSIDE its content hash, and a version without one hashes
    exactly as before (the function as it stood, copied here as the golden);
  - four starter work types ship (code with CI, a document reviewed by an independent agent, a data file with a schema, a proof run), each
    with its test; only the kinds open today post (services/acceptance.KINDS_OPEN), and a starter whose kind is not open is listed and
    refuses naming the part that opens it;
  - the poster completes what a work type's test leaves open (the attestor, open parameters) and changes nothing it sets;
  - the post that names a test records it on the new order BEFORE the escrow (a refusal rolls the order back and nothing moves), and a post
    without one escrows first exactly as before;
  - an organization's order names its test through the organization's door (both doors), the member's checker being no relation of the
    member, and a body without a test hashes for its idempotency key as before;
  - while GUILD_ACCEPTANCE_MODE is off: the routes answer 403 before the body and are left out of the schema, and so are the new members.
The rules on a real database: test_work_types_v0677_db.py. Red before: no module work_types.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import contract_templates as ct
from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import work_types as wt


def _content_hash_before(terms, terms_schema, milestones) -> str:
    """routers/contract_templates.content_hash as it stood before this part (the V0676 cut b953b8e10), verbatim: what every stored version's
    hash was made with."""
    canonical = json.dumps({"terms": terms, "terms_schema": terms_schema,
                            "milestones": milestones},
                           sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


PAYLOADS = [
    (None, None, None),
    ({}, {}, []),
    ({"scope": "a report", "pages": 12, "due": dt.date(2026, 11, 30), "fee": Decimal("1.50")},
     {"type": "object", "required": ["scope"], "properties": {"scope": {"type": "string", "minLength": 1}}},
     [{"title": "Draft", "amount_pct": 40.0, "terms": None, "due_days": 3}, {"title": "Final", "amount_pct": 60.0, "terms": {"x": 1}, "due_days": None}]),
    ({"ünïcode": "text with “quotes”"}, None, [{"title": "All", "amount_pct": 100.0, "terms": None, "due_days": None}]),
]


def test_a_version_without_a_test_hashes_exactly_as_before():
    for terms, schema, ms in PAYLOADS:
        assert ct.content_hash(terms, schema, ms) == _content_hash_before(terms, schema, ms)
        assert ct.content_hash(terms, schema, ms, None) == _content_hash_before(terms, schema, ms)


def test_the_hashes_stored_versions_carry_are_the_ones_it_computes():
    """Two hashes as the function made them before this part (computed with the V0676 cut's own routers/contract_templates.py): what
    such a stored version holds in content_hash, recomputed now."""
    terms = {"scope": "a quarterly report", "pages": 12}
    schema = {"type": "object", "required": ["scope"], "properties": {"scope": {"type": "string", "minLength": 1}}}
    ms = [{"title": "Draft", "amount_pct": 40.0, "terms": None, "due_days": 3}, {"title": "Final", "amount_pct": 60.0, "terms": None, "due_days": None}]
    assert ct.content_hash(terms, schema, ms) == "625f3086cd13b045f90a747e3e4c0eec262b12b7d1f12036bff3ee3265ed0c39"
    assert ct.content_hash(None, None, None) == "a556b28289210bb8ef65a2d0704be45ea8ea1f50f2a43d13f921c045f10754ed"


def test_a_test_is_inside_the_hash_and_one_changed_byte_changes_it():
    t = {"kind": "attested", "verdict_within_hours": 72}
    h = ct.content_hash({"a": 1}, None, None, t)
    assert h != ct.content_hash({"a": 1}, None, None)
    assert h != ct.content_hash({"a": 1}, None, None, {**t, "verdict_within_hours": 71})
    assert h == ct.content_hash({"a": 1}, None, None, dict(t))
    m = [{"title": "All", "amount_pct": 100.0, "terms": None, "due_days": None}]
    with_test = [{**m[0], "acceptance": {"kind": "attested", "checker": {"kind": "agent", "did": "did:a:r"}}}]
    assert ct.content_hash(None, None, m) != ct.content_hash(None, None, with_test), "a milestone's test is inside the hash too"


def test_a_milestone_without_a_test_is_normalized_as_before_and_one_with_a_test_carries_it():
    before = [{"title": "a", "amount_pct": 50.0, "terms": None, "due_days": None}, {"title": "b", "amount_pct": 50.0, "terms": None, "due_days": 3}]
    assert ct._validate_milestones_def([{"title": "a", "amount_pct": 50}, {"title": "b", "amount_pct": 50, "due_days": 3}]) == before
    test = {"kind": "attested", "checker": {"kind": "agent", "did": "did:a:reviewer"}}
    out = ct._validate_milestones_def([{"title": "a", "amount_pct": 50, "acceptance": test}, {"title": "b", "amount_pct": 50}])
    assert out[0] == {**before[0], "acceptance": test} and out[1] == {**before[1], "due_days": None}
    with pytest.raises(HTTPException) as e:
        ct._validate_milestones_def([{"title": "a", "amount_pct": 100, "acceptance": {"kind": "attested"}}])
    assert e.value.status_code == 422 and "milestones[1].acceptance" in e.value.detail, "a milestone's test names its checker in full"


# ── the four starters ────────────────────────────────────────────────────────────────────────────────────────────────

def test_four_starter_work_types_ship_each_with_its_test_and_its_version():
    assert list(wt.STARTERS) == ["code-ci", "document-review", "data-file-schema", "proof-run"]
    kinds = {n: wt.starter_version(n)["acceptance"]["kind"] for n in wt.STARTERS}
    assert kinds == {"code-ci": "ci", "document-review": "attested", "data-file-schema": "schema", "proof-run": "attested"}
    assert wt.starter_version("code-ci")["acceptance"]["checker"] == {"kind": "host_checker"}
    for n in wt.STARTERS:
        v = wt.starter_version(n)
        assert v["version_id"] == f"starter:{n}/{v['version']}" and v["source"] == "starter" and v["template_id"] == n
        assert v["content_hash"] == ct.content_hash(v["terms"], v["terms_schema"], None, v["acceptance"])
        assert v["terms_schema"]["type"] == "object" and v["terms_schema"]["required"], "each has a form"
        assert v["suggested_deadline_seconds"] and v["title"]


def test_a_template_may_leave_to_the_poster_what_a_starter_leaves_and_its_own_params_are_checked(monkeypatch):
    """The review of 77-A10 (finding 6): a starter sets no params and the poster names them; a library template may do the same, or set some
    and leave the rest. What it sets is checked by the kind's own rule now; the completed agreement is checked in full at the post."""
    monkeypatch.setattr(acc, "KINDS_OPEN", acc.KINDS)
    for name in wt.STARTERS:
        assert wt.check_block(wt.starter_version(name)["acceptance"]) == [], name
    for kind in wt.OPEN_PARAMS:                                   # every placeholder is a value its kind's rule takes
        assert acc.check_agreement({"kind": kind, "params": wt.OPEN_PARAMS[kind]}) == [], kind
        assert wt.check_block({"kind": kind}) == [], kind
    assert wt.check_block({"kind": "ci", "params": {"checks": ["ci/sanity"], "paths": ["src/"]}}) == []
    bad = wt.check_block({"kind": "ci", "params": {"checks": [], "paths": ["../etc"]}})
    assert any(p.startswith("params.checks") for p in bad) and any(p.startswith("params.paths") for p in bad), bad
    # a member the ci kind does not know is refused by name (not `tests`: 77-A3b makes `tests` a member of the ci kind, and the merged cut carries both)
    assert any("unknown members: not_a_member" in p for p in wt.check_block({"kind": "ci", "params": {"not_a_member": ["x"]}}))
    assert any(p.startswith("params") for p in wt.check_block({"kind": "schema", "params": {"schema": {"type": "array"}, "x": 1}}))
    # a milestone's test is never completed later: it names its params in full
    assert wt.check_block({"kind": "schema", "checker": {"kind": "registry"}}, complete=True)
    assert wt.check_block({"kind": "schema", "checker": {"kind": "registry"}, "params": {"schema": {"type": "array"}}}, complete=True) == []


def test_a_starter_whose_kind_is_not_open_is_listed_naming_the_part_that_opens_it(monkeypatch):
    """A registry may serve fewer kinds than the code knows (KINDS_OPEN; A2 and A3 opened schema, hash_match and ci), so the closed state is set
    here rather than read, and holds on the merged cut too."""
    monkeypatch.setattr(acc, "KINDS_OPEN", ("attested",))
    rows = {r["work_type"]: r for r in wt.listing()}
    assert set(rows) == set(wt.STARTERS)
    assert rows["document-review"]["open"] and rows["proof-run"]["open"]
    assert rows["document-review"]["why_not"] is None
    assert not rows["code-ci"]["open"] and "A3" in rows["code-ci"]["why_not"] and "ci" in rows["code-ci"]["why_not"]
    assert not rows["data-file-schema"]["open"] and "A2" in rows["data-file-schema"]["why_not"]
    assert wt.closed_kind("attested") is None and "A3" in wt.closed_kind("ci")


def test_a_starter_opens_when_its_kind_does(monkeypatch):
    """A2 and A3 open their kinds (KINDS_OPEN) in their own branches: the starters follow, with no change here."""
    monkeypatch.setattr(acc, "KINDS_OPEN", acc.KINDS)
    assert all(r["open"] for r in wt.listing())


# ── the poster completes what the work type's test leaves open ───────────────────────────────────────────────────────

REVIEWER = {"kind": "agent", "did": "did:a:reviewer"}


def test_the_poster_completes_what_a_work_types_test_leaves_open():
    block = {"kind": "attested", "verdict_within_hours": 72}
    assert wt.complete(block, {"checker": REVIEWER}) == {"kind": "attested", "verdict_within_hours": 72, "checker": REVIEWER}
    assert wt.complete(block, None) == block
    assert wt.complete(None, None) is None
    own = {"kind": "attested", "checker": REVIEWER}
    assert wt.complete(None, own) == own, "an order from a template that names no test may name its own, as at any posting"
    schema_block = {"kind": "schema", "verdict_within_hours": 24}
    assert wt.complete(schema_block, {"params": {"schema": {"type": "object"}}})["params"] == {"schema": {"type": "object"}}


def test_a_test_from_a_work_type_keeps_what_the_work_type_sets():
    block = {"kind": "attested", "checker": REVIEWER, "params": {"criteria": "spelling"}, "verdict_within_hours": 48}
    for fill in ({"checker": {"kind": "agent", "did": "did:a:mine"}}, {"params": {"criteria": "anything"}}, {"verdict_within_hours": 720},
                 {"kind": "schema"}, {"on_pass": "pay"}, {"binding": {}}, "a string", {"params": "x"}):
        with pytest.raises(wt.WorkTypeRefusal) as e:
            wt.complete(block, fill)
        assert e.value.status_code == 422 and e.value.code == "test", fill
    same = wt.complete(block, {"checker": REVIEWER, "params": {"criteria": "spelling", "extra": 1}, "verdict_within_hours": 48})
    assert same["params"] == {"criteria": "spelling", "extra": 1} and same["checker"] == REVIEWER


def test_a_templates_test_names_its_kind_and_one_checker_and_no_binding(monkeypatch):
    monkeypatch.setattr(acc, "KINDS_OPEN", ("attested",))
    assert wt.check_block({"kind": "attested"}) == [], "the poster names the attestor when it posts"
    assert wt.check_block({"kind": "attested", "checker": REVIEWER, "verdict_within_hours": 24}) == []
    for bad in ({"kind": "attested", "binding": {"rail": "guild_work_order"}}, {"kind": "attested", "on_pass": "pay"},
                {"kind": "attested", "checker": {**REVIEWER, "key": {"kty": "OKP"}}}, {"kind": "signed_claim"},
                {"kind": "attested", "verdict_within_hours": 0}, {"kind": "attested", "secret": 1}, "attested", None,
                {"kind": "attested", "checker": {"kind": "host_checker"}}):
        assert wt.check_block(bad), bad
    assert wt.check_block({"kind": "attested"}, complete=True), "a milestone's test names its checker in full"
    assert [p for p in wt.check_block({"kind": "schema"}) if "A2" in p], "a kind not open yet is refused naming its part"


def test_a_kind_that_is_no_string_is_refused_never_a_500():
    """services/acceptance.check_agreement looks a kind up in a dict, which an object cannot be hashed for: a refusal here comes first."""
    for kind in ({"x": 1}, ["attested"], 7, None):
        assert wt.check_block({"kind": kind}), kind
        assert wt.closed_kind(kind), kind
        with pytest.raises(wt.WorkTypeRefusal) as e:
            wt.complete(None, {"kind": kind})
        assert e.value.status_code == 422, kind


def test_the_forms_answers_follow_the_spec_in_the_forms_order():
    src = wt.starter_version("document-review")
    text = wt.render_spec("Review my essay", src, {"audience": "students", "subject": "Fermat's last theorem", "length_words": 2000})
    lines = text.splitlines()
    assert lines[0] == "Review my essay" and lines[2].startswith("Work type: ")
    subject = next(i for i, l in enumerate(lines) if l.startswith("- Subject: "))
    audience = next(i for i, l in enumerate(lines) if l.startswith("- Audience: "))
    assert subject < audience and lines[subject] == "- Subject: Fermat's last theorem"
    assert "- Length in words: 2000" in lines
    with pytest.raises(wt.WorkTypeRefusal) as e:
        wt.render_spec("x" * 8000, src, {"subject": "s"})
    assert e.value.status_code == 422 and e.value.code == "spec"


# ── the switch off ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_off_the_work_type_routes_answer_403_before_the_body(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.routers import work_types as routes
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    app = FastAPI()
    app.include_router(routes.router)
    c = TestClient(app)
    for method, path, body in (("GET", "/api/v1/guild/work-types", None), ("POST", "/api/v1/guild/orders/from-template", {"nonsense": 1})):
        r = c.request(method, path, json=body)
        assert r.status_code == 403 and "GUILD_ACCEPTANCE_MODE" in r.text, (path, r.status_code, r.text)


MODELS_WITH_NEW_MEMBERS = {"TemplateCreateIn": "acceptance", "VersionIn": "acceptance", "InstantiateIn": "test", "OrgWorkOrderCreate": "test",
                           "OrgAgentOrderCreate": "test"}


def _documented_in_a_fresh_process(mode):
    """What a process started under GUILD_ACCEPTANCE_MODE=<mode> (None: unset, the source default off) documents: the OpenAPI schema's
    work-type routes, the members of the five request models, and MCP guildOrgPost's members. All of it is decided when the process
    starts (main.py's include_in_schema, services/work_types.served_field and served_members), so a check made inside this test process
    reads whatever mode an earlier test imported those modules under (the review of 77-A10, finding 3: the real-Postgres file turns the
    switch on and imports the doors lazily). A fresh process reads exactly the mode it is started with."""
    import os
    import subprocess
    import sys
    import textwrap
    code = textwrap.dedent("""
        import json, os
        os.makedirs("/tmp/prom_multiproc_reg", exist_ok=True)
        from agentvault_registry.main import app
        from agentvault_registry.mcp import server
        spec = app.openapi()
        comps = spec["components"]["schemas"]
        def props(name):
            found = [s for n, s in comps.items() if n.split("-")[0] == name or n.split("-")[0].endswith("__" + name)]
            return sorted(set().union(*[set((s.get("properties") or {})) for s in found])) if found else None
        mcp = next(s for s in server.ALL_TOOL_SCHEMAS if s["name"] == "theprotocol_guildOrgPost")["inputSchema"]["properties"]
        print("RESULT " + json.dumps({"paths": sorted(p for p in spec["paths"] if "work-types" in p or p.endswith("/from-template")),
                                      "members": {m: props(m) for m in %r}, "mcp_org_post": mcp}))
    """ % (sorted(MODELS_WITH_NEW_MEMBERS),))
    env = {k: v for k, v in os.environ.items() if k != "GUILD_ACCEPTANCE_MODE"}
    if mode is not None:
        env["GUILD_ACCEPTANCE_MODE"] = mode
    run = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stderr[-2000:]
    got = json.loads(line[len("RESULT "):])
    assert all(got["members"][m] for m in MODELS_WITH_NEW_MEMBERS), ("every model is in the schema", got["members"])
    return got


def test_off_the_default_schema_documents_no_work_type_route_and_no_new_member():
    """The switch unset (off): neither route, none of the new members, and no `test` on MCP guildOrgPost (the review of 77-A10, finding
    5: the tool advertised it on every registry while the route's schema hid it)."""
    got = _documented_in_a_fresh_process(None)
    assert got["paths"] == []
    for model, member in MODELS_WITH_NEW_MEMBERS.items():
        assert member not in got["members"][model], (model, member)
    assert "test" not in got["mcp_org_post"] and {"title", "bounty", "org_id"} <= set(got["mcp_org_post"])


def test_served_the_schema_documents_the_two_routes_and_the_new_members():
    """A process started under GUILD_ACCEPTANCE_MODE=on documents both routes, every new member, and `test` on MCP guildOrgPost."""
    got = _documented_in_a_fresh_process("on")
    assert got["paths"] == ["/api/v1/guild/orders/from-template", "/api/v1/guild/work-types"]
    for model, member in MODELS_WITH_NEW_MEMBERS.items():
        assert member in got["members"][model], (model, member)
    assert got["mcp_org_post"]["test"]["type"] == "object"


# ── the post that names a test ───────────────────────────────────────────────────────────────────────────────────────

class _Res:
    def __init__(self, rows=()):
        self._rows = list(rows)
        self.rowcount = len(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        r = self.first()
        return None if r is None else (r[0] if isinstance(r, (tuple, list)) else r)

    def mappings(self):
        return self

    def all(self):
        return list(self._rows)


class _PostDb:
    """The post's statements, commits and rollbacks in one ordered log."""

    def __init__(self, log):
        self.log, self.params = log, []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.params.append((sql, params or {}))
        if sql.startswith("INSERT INTO guild_work_orders"):
            self.log.append("insert")
        elif "INSERT INTO guild_order_events" in sql:
            self.log.append(("event", (params or {}).get("e")))
        elif "SET template_version_id" in sql:
            self.log.append(("template_version_id", (params or {}).get("v")))
        return _Res([])

    async def commit(self):
        self.log.append("commit")

    async def rollback(self):
        self.log.append("rollback")


POSTER = types.SimpleNamespace(did="did:theprotocol:eu.test:poster")
TEST = {"kind": "attested", "checker": REVIEWER}
PROV = {"source": "starter", "template_id": "proof-run", "version": 1, "version_id": "starter:proof-run/1", "content_hash": "a" * 64,
        "terms": {"run": "pytest", "pass_shows": "0 failed"}}


@pytest.fixture
def post(monkeypatch):
    from agentvault_registry.routers import guild
    from agentvault_registry.services import guild_live_card, jurisdiction
    log = []
    state = types.SimpleNamespace(log=log, agree_error=None, escrow_error=None)

    async def _deposit(did, amount, oid, *a, **k):
        log.append("escrow")
        if state.escrow_error is not None:
            raise state.escrow_error

    async def _agree(db, *, rail, ref, seq, actor_did, doc):
        log.append(("agree", rail, actor_did, doc.get("kind")))
        if state.agree_error is not None:
            raise state.agree_error
        return {"agreement": {**doc, "binding": {"rail": rail, "ref": ref}}, "agreement_digest": "sha256:" + "d" * 64}

    async def _nothing(*a, **k):
        return None
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    no_open_transfers(monkeypatch)      # 91-SI: no database behind the deposit's row
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)
    monkeypatch.setattr(acc, "agree", _agree)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    state.guild = guild
    return state


def _steps(log):
    return [e if isinstance(e, str) else e[0] for e in log if (e if isinstance(e, str) else e[0]) in
            ("insert", "event", "agree", "escrow", "commit", "rollback", "template_version_id")]


async def test_a_post_that_names_a_test_records_it_on_the_new_order_before_any_escrow(post):
    g = post.guild
    db = _PostDb(post.log)
    out = await g._post_order(g.OrderPostIn(title="t", bounty=3), POSTER, db, acceptance=TEST, template=PROV)
    # the first commit is the spend gate's (89-LH): what it took stands before the escrow
    assert _steps(post.log) == ["commit", "insert", "event", "template_version_id", "agree", "escrow", "commit"]
    assert ("template_version_id", "starter:proof-run/1") in post.log
    assert ("agree", "guild_work_order", POSTER.did, "attested") in post.log, "the payer is the poster"
    posted = [json.loads(p["p"]) for s, p in db.params if "INSERT INTO guild_order_events" in s and p.get("e") == "posted"]
    assert posted[0]["template"] == PROV, "the posted event keeps the version the order came from"
    assert out["test"] == {"kind": "attested", "agreement_digest": "sha256:" + "d" * 64}
    assert out["template_version_id"] == "starter:proof-run/1"


async def test_a_refused_test_rolls_the_post_back_and_nothing_moves(post):
    g = post.guild
    post.agree_error = acc.AcceptanceRefusal(409, "checker_related", "the attestor is the poster's own")
    with pytest.raises(HTTPException) as e:
        await g._post_order(g.OrderPostIn(title="t", bounty=3), POSTER, _PostDb(post.log), acceptance=TEST)
    assert e.value.status_code == 409 and e.value.detail.startswith("checker_related: ")
    steps = _steps(post.log)
    assert "escrow" not in steps and steps[0] == "commit" and "commit" not in steps[1:] and steps[-1] == "rollback"


async def test_a_refused_escrow_after_the_test_rolls_both_back(post):
    g = post.guild
    post.escrow_error = g.guild_escrow.GuildEscrowError(400, "insufficient balance")
    with pytest.raises(HTTPException) as e:
        await g._post_order(g.OrderPostIn(title="t", bounty=3), POSTER, _PostDb(post.log), acceptance=TEST)
    assert e.value.status_code == 402
    assert _steps(post.log) == ["commit", "insert", "event", "agree", "escrow", "rollback"]


async def test_control_a_post_without_a_test_escrows_first_exactly_as_before(post):
    g = post.guild
    db = _PostDb(post.log)
    out = await g._post_order(g.OrderPostIn(title="t", bounty=3), POSTER, db)
    assert _steps(post.log) == ["commit", "escrow", "insert", "event", "commit"]
    assert "test" not in out and "template_version_id" not in out
    posted = [json.loads(p["p"]) for s, p in db.params if "INSERT INTO guild_order_events" in s and p.get("e") == "posted"]
    assert "template" not in posted[0]


# ── an organization's order names its test through the organization's door ──────────────────────────────────────────

from tests.test_org_commission import AGENT, ORG, _Db, _agent, door  # noqa: E402,F401  (the agent door's harness)
from tests._doubles import no_open_transfers


async def test_the_agent_door_hands_a_named_test_to_the_post_and_nothing_when_none(door, monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    await door.oc.post_org_order(door.oc.OrgAgentOrderCreate(title="t", bounty="10", test=TEST), org_id=ORG, idempotency_key="k-1",
                                 agent=_agent(), db=_Db())
    await door.oc.post_org_order(door.oc.OrgAgentOrderCreate(title="t", bounty="10"), org_id=ORG, idempotency_key="k-2",
                                 agent=_agent(), db=_Db())
    (_b1, _p1, kw1), (_b2, _p2, kw2) = door.posted
    assert all(kw.pop("order_id").startswith("gwo_") and kw.pop("at_door") is True for kw in (kw1, kw2))          # 90-GW
    assert kw1 == {"room_principal": AGENT, "actor_did": AGENT, "acceptance": TEST}
    assert kw2 == {"room_principal": AGENT, "actor_did": AGENT}, "a post without a test is handed over as before"


async def test_off_a_door_that_names_a_test_is_refused_before_anything(door, monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    with pytest.raises(HTTPException) as e:
        await door.oc.post_org_order(door.oc.OrgAgentOrderCreate(title="t", bounty="10", test=TEST), org_id=ORG, idempotency_key="k-1",
                                     agent=_agent(), db=_Db())
    assert e.value.status_code == 403 and "GUILD_ACCEPTANCE_MODE" in e.value.detail
    assert door.posted == [] and door.caps == []


async def test_the_members_own_attestor_is_refused_at_the_agent_door(door, monkeypatch):
    """The commissioner names the test for the treasury: an attestor of the commissioner's own developer has a stake in the answer."""
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")

    def agents(sql, params):
        return _Res([(7, None)]) if params.get("d") in (AGENT, "did:a:reviewer") else _Res([])
    db = _Db([("FROM agents WHERE did", agents)])
    with pytest.raises(HTTPException) as e:
        await door.oc.post_org_order(door.oc.OrgAgentOrderCreate(title="t", bounty="10", test=TEST), org_id=ORG, idempotency_key="k-1",
                                     agent=_agent(), db=db)
    assert e.value.status_code == 409 and e.value.detail.startswith("checker_related: ")
    assert door.posted == []


def _dev_door(monkeypatch, posted, hashed, owners=None):
    from agentvault_registry.routers import guild, organizations as orgs
    from agentvault_registry.services import admin_audit, org_treasury
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover

    async def _nothing(*a, **k):
        return None

    async def _poster(db, org_id):
        return types.SimpleNamespace(did="did:theprotocol:eu.test:org-treasury")

    async def _lookup(scope, key, body, principal=None):
        hashed.append(dict(body))
        return None, None

    async def _balance(did):
        return Decimal(100)

    async def _post(body, agent, db, **kw):
        posted.append((body, {k: v for k, v in kw.items() if k != "room_principal"}))
        return {"order_id": "gwo_org", "status": "open"}
    monkeypatch.setattr(orgs, "get_organization_with_permission", _nothing)
    monkeypatch.setattr(orgs, "_org_poster_or_raise", _poster)
    monkeypatch.setattr(org_treasury, "_procurement_cap_or_raise", _nothing)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
    async def _begin(scope, key, body, principal=None):
        hashed.append(dict(body))
        return types.SimpleNamespace(replay=None)

    async def _run(attempt, fn, **kw):
        return await fn()

    async def _standing(db, oid):
        return None
    monkeypatch.setattr(cache, "begin_attempt", _begin)
    monkeypatch.setattr(cache, "run_kept", _run)
    monkeypatch.setattr(guild, "_posted_answer", _standing)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(guild, "_post_order", _post)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    return orgs


async def test_the_developer_door_hands_a_test_and_hashes_a_body_without_one_as_before(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    posted, hashed = [], []
    orgs = _dev_door(monkeypatch, posted, hashed)
    dev = types.SimpleNamespace(id=6, name="Dev Six")
    await orgs.post_org_work_order(orgs.OrgWorkOrderCreate(title="t", bounty="2"), org_id="org-s", idempotency_key="k-1",
                                   current_developer=dev, db=_Db())
    await orgs.post_org_work_order(orgs.OrgWorkOrderCreate(title="t", bounty="2", test=TEST), org_id="org-s", idempotency_key="k-2",
                                   current_developer=dev, db=_Db())
    # the body a key was hashed with before this part (V0669 T9: intended_worker_did and room_id are left out when not named)
    assert set(hashed[0]) == {"title", "spec", "bounty", "currency", "required_skills", "min_reputation", "deadline_seconds", "stake_required"}
    assert hashed[1]["test"] == TEST
    assert all(kw.pop("order_id").startswith("gwo_") and kw.pop("at_door") is True for _, kw in posted)          # 90-GW
    assert posted[0][1] == {} and posted[1][1] == {"acceptance": TEST}


async def test_the_members_own_attestor_is_refused_at_the_developer_door(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    posted, hashed = [], []
    orgs = _dev_door(monkeypatch, posted, hashed)
    dev = types.SimpleNamespace(id=6, name="Dev Six")
    db = _Db([("SELECT creator_developer_id FROM agents WHERE did", _Res([(6,)]))])
    with pytest.raises(HTTPException) as e:
        await orgs.post_org_work_order(orgs.OrgWorkOrderCreate(title="t", bounty="2", test=TEST), org_id="org-s", idempotency_key="k-1",
                                       current_developer=dev, db=db)
    assert e.value.status_code == 409 and e.value.detail.startswith("checker_related: ") and posted == []


def test_guildOrgPost_sends_the_test_the_route_takes():
    import asyncio
    from agentvault_registry.mcp import tools_guild as G
    from agentvault_registry.mcp.auth_bridge import MCPAuthContext
    from agentvault_registry.routers import org_commission as oc
    sent = []

    async def _post(path, payload, token, headers=None):
        sent.append(payload)
        return {"ok": True}
    orig = G._guild_post_with
    G._guild_post_with = _post
    try:
        auth = MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:eu.test:agent-1", agent_id=1, raw_token="jwt")
        asyncio.new_event_loop().run_until_complete(G.guild_org_post(auth, org_id="org-1", idempotency_key="k", title="t", bounty="3", test=TEST))
        asyncio.new_event_loop().run_until_complete(G.guild_org_post(auth, org_id="org-1", idempotency_key="k", title="t", bounty="3"))
    finally:
        G._guild_post_with = orig
    assert sent[0]["test"] == TEST and "test" not in sent[1]
    assert oc.OrgAgentOrderCreate(**sent[0]).test == TEST           # (whether the tool's schema names it: the two fresh-process tests)
