"""V0677 77-B1 (order gwo_4dc3de3b1963d721b364bffb; sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B1): the backlog, part 1,
without a database. The rules are pure and read here; the rail itself runs on a REAL Postgres in tests/test_backlog_v0677_db.py.

  - CODE_BACKLOG_ENABLED is off unless set: off, every route answers 403 with the switch's sentence before the body is read and the routes are
    left out of the schema; the public registry-config states the switch, read from the function the routes refuse on.
  - The gate: no link answers 403 with the sentence; a paused link reads and does not act; a closed one does neither (one rule for a member
    and a passport contributor).
  - Who sees and who decides: the protocol's backlog is public; an organization's is its members' alone (never-do 5); a security-sensitive
    item is seen by its deciders alone (its proposer too sees it no more: the decisions, org room seq 7073) until the release that carried
    its fix is recorded; a contributor never decides; the maintainer's authority, as every admin authority, asks REQUIRE_ADMIN_2FA.
  - A proposal's body names no member the rail does not know, on the member's route and on the contributor's (the review of 77-B1).
  - A proposal is checked field by field; what proves it done is words, and optionally a test of design 1 (services/acceptance's own check)
    or a work type's template version; the suggested bounty is a plain number.
  - Filters and their counts.
  - Nothing here moves a unit or posts an order (never-do 1 and 2), read from the code.
  - The treasury of protocol-scope items is a named setting, never guessed.
  - The passport carries the backlog's acts, and a paused contributor reads.
RED on 6fe179462 (77-A1's follow-up): there is no services/backlog nor routers/backlog.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import os
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import pytest

from agentvault_registry.services import backlog as bl

ROUTES = [
    ("GET", "/api/v1/backlog", None),
    ("GET", "/api/v1/backlog/bli_000000000000000000000000", None),
    ("POST", "/api/v1/backlog", {"nonsense": 1}),
    ("POST", "/api/v1/backlog/bli_000000000000000000000000/accept", None),
    ("POST", "/api/v1/backlog/bli_000000000000000000000000/drop", {"reason": 7}),
    ("POST", "/api/v1/backlog/bli_000000000000000000000000/shipped", None),
    ("POST", "/api/v1/backlog/bli_000000000000000000000000/security-sensitive", None),
    ("POST", "/api/v1/backlog/bli_000000000000000000000000/hands", None),
    ("POST", "/api/v1/backlog/bli_000000000000000000000000/schedule", None),          # V0677 77-B2
    ("GET", "/api/v1/developers/me/backlog", None),
    ("GET", "/api/v1/developers/me/code-passport/backlog", None),
    ("POST", "/api/v1/code-passport/backlog", {"nonsense": 1}),
    ("POST", "/api/v1/code-passport/backlog/bli_000000000000000000000000/hands", None),
]
PATHS = sorted({p.replace("bli_000000000000000000000000", "{item_id}") for _m, p, _b in ROUTES})


# ── the switch ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_switch_is_off_unless_set(monkeypatch):
    monkeypatch.delenv("CODE_BACKLOG_ENABLED", raising=False)
    assert bl.enabled() is False
    for word, want in (("true", True), ("ON", True), ("1", True), ("yes", True), ("", False), ("false", False), ("shadow", False),
                       ("no", False)):
        monkeypatch.setenv("CODE_BACKLOG_ENABLED", word)
        assert bl.enabled() is want, word


def test_off_every_route_answers_403_with_the_switch_sentence_before_the_body(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.routers import backlog as routes
    monkeypatch.setenv("CODE_BACKLOG_ENABLED", "false")
    app = FastAPI()
    app.include_router(routes.router)
    c = TestClient(app)
    for method, path, body in ROUTES:
        r = c.request(method, path, json=body)
        assert r.status_code == 403, (path, r.status_code, r.text)
        assert r.json() == {"code": "switched_off", "detail": bl.SWITCHED_OFF}, (path, r.text)
    assert "CODE_BACKLOG_ENABLED" in bl.SWITCHED_OFF
    from agentvault_registry.services.admin_route_rule import served_routes
    served = sorted({r.path for r in served_routes(app) if r.path.startswith("/api/v1/")})   # not FastAPI's own /docs
    assert served == PATHS, served                                      # the list above is every route of the module


def test_the_service_refuses_too_while_off(monkeypatch):
    """A caller that is not a route (the passport's act, a later MCP tool) meets the same switch."""
    monkeypatch.delenv("CODE_BACKLOG_ENABLED", raising=False)
    with pytest.raises(bl.BacklogRefusal) as e:
        bl.require_enabled()
    assert (e.value.status, e.value.code) == (403, "switched_off")
    out = asyncio.run(bl.passport_act(None, -3, "backlog_read", {}))
    assert out == (403, {"code": "switched_off", "detail": bl.SWITCHED_OFF})


def test_off_leaves_the_routes_out_of_the_schema():
    from agentvault_registry.main import app
    app.openapi_schema = None
    try:
        spec = app.openapi()
    finally:
        app.openapi_schema = None
    assert not [p for p in spec["paths"] if "backlog" in p], [p for p in spec["paths"] if "backlog" in p]


def test_on_the_schema_documents_the_routes():
    """A fresh process under CODE_BACKLOG_ENABLED=true (the schema follows the switch the process was started with)."""
    code = textwrap.dedent("""
        import json, os
        os.makedirs("/tmp/prom_multiproc_reg", exist_ok=True)
        from agentvault_registry.main import app
        spec = app.openapi()
        print("RESULT " + json.dumps(sorted(p for p in spec["paths"] if "backlog" in p)))
    """)
    run = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, CODE_BACKLOG_ENABLED="true"), capture_output=True, text=True,
                         timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stderr[-2000:]
    assert json.loads(line[len("RESULT "):]) == PATHS


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [(None, False), ("", False), ("false", False), ("shadow", False), ("true", True), ("ON", True)])
def test_registry_config_states_the_switch(registry_config, monkeypatch, value, want):
    """The batch plan's rule 4: a new switch is off unless set and published, read from the function its routes refuse on."""
    if value is None:
        monkeypatch.delenv("CODE_BACKLOG_ENABLED", raising=False)
    else:
        monkeypatch.setenv("CODE_BACKLOG_ENABLED", value)
    assert registry_config()["code_backlog_enabled"] is want
    assert bl.enabled() is want


# ── the gate ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_no_link_answers_403_with_the_sentence_a_paused_link_reads_and_cannot_act(monkeypatch):
    monkeypatch.setenv("REPO_ACCOUNTS_ENABLED", "true")
    for to_act in (False, True):
        r = bl.link_refusal(None, to_act=to_act)
        assert (r.status, r.code, r.sentence) == (403, "repo_account_required", bl.NO_LINK), to_act
    assert "Link repository account" in bl.NO_LINK and "code host" in bl.NO_LINK
    paused = {"state": "paused", "username": "cy"}
    assert bl.link_refusal(paused, to_act=False) is None                                  # a paused link reads
    r = bl.link_refusal(paused, to_act=True)
    assert (r.status, r.code) == (403, "repo_account_paused") and r.sentence == bl.PAUSED  # and does not act
    for to_act in (False, True):
        r = bl.link_refusal({"state": "closed"}, to_act=to_act)
        assert (r.status, r.code) == (403, "repo_account_closed")
        assert bl.link_refusal({"state": "active"}, to_act=to_act) is None
    r = bl.link_refusal({"state": "unknown-word"}, to_act=True)                         # never read as active
    assert r is not None and r.code == "repo_account_paused"


def test_no_link_where_linking_is_not_open_says_so(monkeypatch):
    monkeypatch.delenv("REPO_ACCOUNTS_ENABLED", raising=False)
    r = bl.link_refusal(None, to_act=True)
    assert r.code == "repo_account_required" and r.sentence.startswith(bl.NO_LINK) and bl.NOT_OPEN_HERE in r.sentence


def test_the_gate_reads_a_member_and_a_contributor_through_one_reader():
    """A passport contributor through its linked contributor account: services/repo_accounts.DbStore.account reads a negative key from
    contributor_repo_accounts and a positive one from repo_accounts, and the backlog asks that reader alone."""
    src = inspect.getsource(bl._link)
    assert "repo_accounts.DbStore(db).account(key)" in src, src


# ── who sees, who decides ──────────────────────────────────────────────────────────────────────────────────────────────────

def _item(**over):
    it = {"id": "bli_" + "1" * 24, "scope": "protocol", "organization_id": None, "code_distribution_id": None, "security_sensitive": False,
          "released_in": None, "proposer_key": 1, "state": "proposed", "kind": "code", "size": "M", "paths": []}
    it.update(over)
    return it


ORG, LINE_A, LINE_B = "org-k", "cdst_a", "cdst_b"
ANON = bl.Viewer()
MEMBER = bl.Viewer(key=10, orgs={ORG: bl.OrgFacts(role="member")})
LEAD = bl.Viewer(key=7, orgs={ORG: bl.OrgFacts(role="member", decides_lines=frozenset({LINE_A}))})
OWNER = bl.Viewer(key=6, orgs={ORG: bl.OrgFacts(role="owner", decides_all=True, decides_lines=frozenset({LINE_A, LINE_B}))})
GUEST = bl.Viewer(key=8, orgs={ORG: bl.OrgFacts(role="guest")})
OUTSIDER = bl.Viewer(key=9)
PLATFORM = bl.Viewer(key=5, protocol_decider=True)
CONTRIBUTOR = bl.Viewer(key=-3)


def test_the_protocols_backlog_is_public_and_decided_by_its_deciders():
    it = _item()
    for v in (ANON, MEMBER, OUTSIDER, CONTRIBUTOR, PLATFORM):
        assert bl.sees(v, it), v
    assert [v for v in (ANON, MEMBER, OWNER, OUTSIDER, CONTRIBUTOR, PLATFORM) if bl.decides(v, it)] == [PLATFORM]


def test_an_organizations_backlog_is_its_members_alone():
    it = _item(scope="organization", organization_id=ORG)
    assert [v.key for v in (ANON, MEMBER, LEAD, OWNER, GUEST, OUTSIDER, PLATFORM, CONTRIBUTOR) if bl.sees(v, it)] == [10, 7, 6, 8]
    assert not bl.sees(PLATFORM, it)                                    # a platform administrator who is not a member: no (never-do 5)
    assert [v.key for v in (MEMBER, LEAD, OWNER, GUEST, PLATFORM) if bl.decides(v, it)] == [6]   # no line named: owners and admins
    on_a = _item(scope="organization", organization_id=ORG, code_distribution_id=LINE_A)
    assert [v.key for v in (MEMBER, LEAD, OWNER, GUEST, PLATFORM) if bl.decides(v, on_a)] == [7, 6]   # the line's deciders: its team's lead
    on_b = _item(scope="organization", organization_id=ORG, code_distribution_id=LINE_B)
    assert [v.key for v in (MEMBER, LEAD, OWNER) if bl.decides(v, on_b)] == [6]
    other = _item(scope="organization", organization_id="org-other")
    assert not [v for v in (ANON, MEMBER, LEAD, OWNER, GUEST, OUTSIDER, PLATFORM, CONTRIBUTOR) if bl.sees(v, other)]


def test_a_security_sensitive_item_is_seen_by_its_deciders_until_its_fix_ships():
    hidden = _item(security_sensitive=True, proposer_key=1)
    # only its deciders: its proposer too sees it no more until its fix ships (the decisions, org room seq 7073; the review of 77-B1)
    assert [v.key for v in (ANON, MEMBER, OUTSIDER, CONTRIBUTOR, PLATFORM, bl.Viewer(key=1)) if bl.sees(v, hidden)] == [5]
    shipped = _item(security_sensitive=True, released_in="V0678", state="done")
    assert all(bl.sees(v, shipped) for v in (ANON, MEMBER, OUTSIDER, CONTRIBUTOR, PLATFORM))
    org_hidden = _item(scope="organization", organization_id=ORG, code_distribution_id=LINE_A, security_sensitive=True, proposer_key=10)
    assert [v.key for v in (ANON, MEMBER, LEAD, OWNER, GUEST, OUTSIDER, PLATFORM) if bl.sees(v, org_hidden)] == [7, 6]   # MEMBER proposed it
    org_hidden_b = {**org_hidden, "code_distribution_id": LINE_B, "proposer_key": 99}
    assert [v.key for v in (MEMBER, LEAD, OWNER, GUEST) if bl.sees(v, org_hidden_b)] == [6]
    outsider_proposer = bl.Viewer(key=99)                               # its own item, in an organization it left: still a member's thing
    assert not bl.sees(outsider_proposer, org_hidden_b)


def test_a_contributor_from_another_registry_never_decides():
    hidden = _item(security_sensitive=True, proposer_key=-4)
    assert not bl.sees(bl.Viewer(key=-4), hidden) and not bl.decides(bl.Viewer(key=-4), hidden)   # its own item, marked: its deciders'
    assert not bl.sees(CONTRIBUTOR, hidden)


def test_the_protocols_deciders_are_the_maintainer_and_the_platforms_administrators(monkeypatch):
    def dev(i, **over):
        base = dict(id=i, email=f"d{i}@example.org", is_admin=False, admin_platform=False, admin_treasury=False, admin_support=False,
                    admin_enforcement=False, admin_federation=False, must_change_password=False, two_fa_enabled=False)
        base.update(over)
        return SimpleNamespace(**base)
    monkeypatch.setenv("CODE_CHANGES_MAINTAINER", "4")
    assert bl.protocol_decider(dev(4)) is True                          # the maintainer's account
    assert bl.protocol_decider(dev(5, admin_platform=True)) is True     # a platform administrator
    assert bl.protocol_decider(dev(6, is_admin=True)) is True           # legacy is_admin passes every flag, as require_admin_flag
    assert bl.protocol_decider(dev(7, admin_treasury=True)) is False    # another admin flag decides nothing here
    assert bl.protocol_decider(dev(8)) is False
    assert bl.protocol_decider(dev(5, admin_platform=True, must_change_password=True)) is False
    from agentvault_registry import security
    # REQUIRE_ADMIN_2FA (D6-621): the maintainer's authority is admin authority, so it asks the second factor as the administrators' does
    monkeypatch.setattr(security.settings, "REQUIRE_ADMIN_2FA", True, raising=False)
    assert bl.protocol_decider(dev(4)) is False
    assert bl.protocol_decider(dev(5, admin_platform=True)) is False
    assert bl.protocol_decider(dev(4, two_fa_enabled=True)) is True
    assert bl.protocol_decider(dev(5, admin_platform=True, two_fa_enabled=True)) is True
    monkeypatch.setattr(security.settings, "REQUIRE_ADMIN_2FA", False, raising=False)
    monkeypatch.delenv("CODE_CHANGES_MAINTAINER", raising=False)
    assert bl.protocol_decider(dev(4)) is False
    token = security._PRESENTED_KEY_SCOPES.set(["mcp:read"])            # a narrow key never carries the authority (§MCPSCOPE)
    try:
        monkeypatch.setenv("CODE_CHANGES_MAINTAINER", "4")
        assert bl.protocol_decider(dev(4)) is False
        assert bl.protocol_decider(dev(5, admin_platform=True)) is False
    finally:
        security._PRESENTED_KEY_SCOPES.reset(token)


# ── the proposal ───────────────────────────────────────────────────────────────────────────────────────────────────────────

GOOD = {"scope": "protocol", "title": "  Success legs for   two tools  ", "problem": "Both pass the lifecycle only on a refusal.",
        "proof": "Each tool's success leg passes in the MCP lifecycle suite.", "paths": ["agentvault_registry/tests/", "scripts/x.py"],
        "kind": "test", "size": "S", "suggested_bounty": 5, "security_sensitive": False}


def _problems(**over):
    body = {**GOOD, **over}
    body = {k: v for k, v in body.items() if v is not _ABSENT}
    with pytest.raises(bl.BacklogRefusal) as e:
        bl.check_proposal(body)
    assert e.value.status == 422 and e.value.code == "invalid", e.value.sentence
    return e.value.sentence


_ABSENT = object()


def test_a_good_proposal_is_normalized():
    out = bl.check_proposal(GOOD)
    assert out["title"] == "Success legs for two tools"
    assert out["scope"] == "protocol" and out["organization_id"] is None and out["code_distribution"] is None
    assert out["paths"] == GOOD["paths"] and out["kind"] == "test" and out["size"] == "S"
    assert str(out["suggested_bounty"]) == "5" and out["security_sensitive"] is False and out["proof_test"] is None
    assert bl.check_proposal({**GOOD, "suggested_bounty": None, "paths": None, "security_sensitive": None})["paths"] == []


@pytest.mark.parametrize("over,needle", [
    ({"scope": "everyone"}, "scope:"),
    ({"scope": _ABSENT}, "scope:"),
    ({"organization_id": "org-k"}, "organization_id:"),                   # only for the organization scope
    ({"scope": "organization"}, "organization_id:"),
    ({"code_distribution": "line-a"}, "code_distribution:"),
    ({"scope": "organization", "organization_id": "org-k", "code_distribution": "Not A Slug"}, "code_distribution:"),
    ({"title": ""}, "title:"),
    ({"title": "x" * 201}, "title:"),
    ({"title": 7}, "title:"),
    ({"problem": "   "}, "problem:"),
    ({"problem": "p" * 6001}, "problem:"),
    ({"proof": None}, "proof:"),
    ({"proof": "p" * 4001}, "proof:"),
    ({"paths": "a/b"}, "paths:"),
    ({"paths": ["a/../b"]}, "paths:"),
    ({"paths": ["/abs"]}, "paths:"),
    ({"paths": ["a", "a"]}, "paths:"),
    ({"paths": [f"p{i}" for i in range(51)]}, "paths:"),
    ({"kind": "feature"}, "kind:"),
    ({"size": "XL"}, "size:"),
    ({"suggested_bounty": 0}, "suggested_bounty:"),
    ({"suggested_bounty": -1}, "suggested_bounty:"),
    ({"suggested_bounty": 1_000_001}, "suggested_bounty:"),
    ({"suggested_bounty": "0.0000001"}, "suggested_bounty:"),
    ({"suggested_bounty": "a lot"}, "suggested_bounty:"),
    ({"suggested_bounty": True}, "suggested_bounty:"),
    ({"suggested_bounty": float("nan")}, "suggested_bounty:"),
    ({"security_sensitive": "yes"}, "security_sensitive:"),
    ({"bounty": 5}, "unknown members: bounty"),
])
def test_a_proposal_is_checked_field_by_field(over, needle):
    assert needle in _problems(**over)


def test_a_proposals_body_names_no_member_the_rail_does_not_know_on_either_route():
    """A misspelled member is refused, never dropped: `bounty` for `suggested_bounty` would otherwise make an item with no suggested bounty
    and answer 201. The member's route and the contributor's (on its home) read the same body model, so both refuse it; the governing
    registry's own check (check_proposal, the unknown-members line above) still holds a relayed body from any home."""
    import typing
    from pydantic import ValidationError
    from agentvault_registry.routers import backlog as R
    R.ProposeIn(**GOOD)
    for extra in ({"bounty": 5}, {"titel": "x"}, {"security_sensitve": True}):
        with pytest.raises(ValidationError) as e:
            R.ProposeIn(**{**GOOD, **extra})
        assert "extra" in str(e.value).lower() and next(iter(extra)) in str(e.value), str(e.value)
    for model, good in ((R.DropIn, {"reason": "a duplicate"}), (R.ShippedIn, {"release": "V0678"})):
        model(**good)
        with pytest.raises(ValidationError):
            model(**good, why="x")
    for fn in (R.propose, R.relay_backlog_propose):
        assert typing.get_type_hints(fn)["body"] is R.ProposeIn, fn.__name__


def test_every_problem_is_named_at_once():
    s = _problems(title="", kind="feature", size="XL")
    assert "title:" in s and "kind:" in s and "size:" in s


def test_the_suggested_bounty_is_a_plain_number_kept_exactly():
    for given, want in ((5, "5"), ("12.5", "12.5"), (0.1, "0.1"), ("1000000", "1000000"), ("0.000001", "0.000001")):
        assert str(bl.check_proposal({**GOOD, "suggested_bounty": given})["suggested_bounty"]) == want, given


def test_what_proves_it_done_may_carry_a_test_of_design_1_or_a_work_types_template():
    attested = {"kind": "attested", "checker": {"kind": "agent", "did": "did:theprotocol:eu:attestor"}}
    out = bl.check_proposal({**GOOD, "proof_test": {"agreement": attested}})
    assert out["proof_test"] == {"agreement": attested}
    assert bl.check_proposal({**GOOD, "proof_test": {"template_version_id": "ctpv_0123abcd"}})["proof_test"] == {
        "template_version_id": "ctpv_0123abcd"}
    # the agreement is checked by design 1's own rule (services/acceptance.check_agreement), never a copy of it
    from agentvault_registry.services import acceptance as acc
    for bad in ({"kind": "signed_claim"}, {**attested, "on_pass": "pay"}, {**attested, "checker": {"kind": "agent", "did": "x", "key": "k"}}):
        s = _problems(proof_test={"agreement": bad})
        assert s.startswith("proof_test:") and acc.check_agreement(bad)[0] in s, s
    s = _problems(proof_test={"agreement": {**attested, "binding": {"rail": "guild_work_order", "ref": "gwo_x"}}})
    assert "binding" in s and "scheduled" in s                           # the registry writes the binding when the order exists
    assert "floating-point" in _problems(proof_test={"agreement": {**attested, "params": {"threshold": 0.5}}})
    for bad in ({}, {"agreement": attested, "template_version_id": "ctpv_0123abcd"}, {"template_version_id": "gwo_x"},
                {"agreement": "attested"}, "attested", {"test": attested}):
        assert "proof_test:" in _problems(proof_test=bad), bad


# ── filters and counts ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_filters_and_their_counts():
    items = [_item(id="a", kind="code", size="S", state="proposed", paths=["agentvault_registry/src/x/"]),
             _item(id="b", kind="code", size="M", state="accepted", paths=["agentvault_registry/src/x/y.py"]),
             _item(id="c", kind="docs", size="M", state="dropped", paths=["docs-site/"]),
             _item(id="d", kind="ops", size="L", state="proposed", paths=[], scope="organization", organization_id=ORG)]
    counts = bl.facet_counts(items)
    assert counts["state"] == {"proposed": 2, "accepted": 1, "scheduled": 0, "in_work": 0, "done": 0, "dropped": 1}
    assert counts["kind"] == {"code": 2, "test": 0, "docs": 1, "design": 0, "ops": 1, "research": 0}
    assert counts["size"] == {"S": 1, "M": 2, "L": 1} and counts["scope"] == {"protocol": 3, "organization": 1}

    def pick(**q):
        f = bl.check_filters(q)
        return [it["id"] for it in items if bl.matches(it, f)]
    assert pick() == ["a", "b", "c", "d"]
    assert pick(kind="code") == ["a", "b"] and pick(kind="code", size="M") == ["b"] and pick(state="proposed") == ["a", "d"]
    assert pick(path="agentvault_registry/src") == ["a", "b"]           # under the path
    assert pick(path="agentvault_registry/src/x/y.py") == ["a", "b"]     # the path itself, or a declared directory above it
    assert pick(path="docs-site/index.md") == ["c"] and pick(path="nowhere") == []
    assert pick(scope="organization") == ["d"] and pick(scope="protocol", kind="code") == ["a", "b"]
    assert pick(organization_id=ORG) == ["d"] and pick(organization_id="org-other") == []
    assert bl.check_filters({})["limit"] == bl.PAGE_DEFAULT and bl.check_filters({"limit": None, "offset": None})["offset"] == 0
    for bad in ({"kind": "feature"}, {"size": "XL"}, {"state": "in work"}, {"path": "../etc"}, {"scope": "everyone"}, {"limit": 0},
                {"limit": bl.PAGE_MAX + 1}, {"offset": -1}, {"limit": "many"}, {"organization_id": 7}):
        with pytest.raises(bl.BacklogRefusal) as e:
            bl.check_filters(bad)
        assert e.value.status == 422, bad


# ── nothing moves a unit, nothing is an order ──────────────────────────────────────────────────────────────────────────────

def _imports(mod):
    tree = ast.parse(inspect.getsource(mod))
    out = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    out |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    out |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    return tree, out


def _money_functions(mod):
    """The top-level functions of a module whose code (docstrings left out) imports a money path or the Guild, or names an order, a bid, an
    escrow or a TEG in a statement; and the module's own top-level imports that do."""
    money = ("teg", "escrow", "transfer", "treasury", "guild", "settle", "payout", "fund", "balance", "exchange")
    words = ("guild_work_orders", "guild_bids", "escrow", "teg_", "/teg/")
    tree = ast.parse(inspect.getsource(mod))
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    out = set()
    for fn in [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        imported = {x.module or "" for x in ast.walk(fn) if isinstance(x, ast.ImportFrom)}
        imported |= {a.name for x in ast.walk(fn) if isinstance(x, (ast.Import, ast.ImportFrom)) for a in x.names}
        strings = [x.value.lower() for x in ast.walk(fn) if isinstance(x, ast.Constant) and isinstance(x.value, str) and id(x) not in docs]
        if any(w in m.lower() for m in imported for w in money) or any(t in v for v in strings for t in words):
            out.add(fn.name)
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    top_imported = {x.module or "" for x in top if isinstance(x, ast.ImportFrom)} | {a.name for x in top for a in x.names}
    return out, [m for m in top_imported if any(w in m.lower() for w in money)]


def test_money_enters_only_when_a_decider_schedules_and_a_change_takes_only_a_scheduled_items_order():
    """Never-do 1 and 2, read from the code (not the prose). Until V0677 77-B2 neither module reached a money path or the Guild; since
    B2 exactly three functions do: schedule (the item's order posted through the organization's door, the only escrow), take_for_change
    (a change takes a SCHEDULED item's order, checked by the Guild's own self-dealing rule; the bid, the award and the hand-in are the
    code change's, through the Guild), and _order_row (a read: the order's status, and its bounty for 77-B4's scheduled notice). Every other act on an item (propose, accept, drop, a hand, ship) moves
    nothing, and the routes module reaches the money only through schedule. V0679 79-LO adds a fourth that READS: _order_standing, the
    page's one statement naming the items' orders (status, end, whether the bounty is back) for the item's read; it writes nothing."""
    from agentvault_registry.routers import backlog as routes
    assert _money_functions(bl) == ({"schedule", "take_for_change", "_order_row", "_order_standing"}, [])
    standing = inspect.getsource(bl._order_standing).upper()
    assert "SELECT" in standing and not any(w in standing for w in ("UPDATE ", "INSERT ", "DELETE ", "ESCROW", "COMMIT", "PAYOUT"))
    assert _money_functions(routes) == (set(), [])
    assert "_decision(db, actor, item_id)" in inspect.getsource(bl.schedule)            # a decider's act, the item locked
    assert bl.STATES == ("proposed", "accepted", "scheduled", "in_work", "done", "dropped")


def test_an_item_id_is_never_an_order_id():
    assert bl.new_item_id().startswith("bli_") and bl.ID.match(bl.new_item_id())
    assert not bl.ID.match("gwo_" + "0" * 24)


# ── the treasury, named ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_treasury_of_protocol_items_is_a_named_setting_never_guessed(monkeypatch):
    monkeypatch.delenv("CODE_BACKLOG_TREASURY_ORGANIZATION_ID", raising=False)
    assert bl.treasury_organization_id() is None
    monkeypatch.setenv("CODE_BACKLOG_TREASURY_ORGANIZATION_ID", "   ")
    assert bl.treasury_organization_id() is None
    monkeypatch.setenv("CODE_BACKLOG_TREASURY_ORGANIZATION_ID", " d3d2d8e6-17f7-43ab-abc4-15b44143a021 ")
    assert bl.treasury_organization_id() == "d3d2d8e6-17f7-43ab-abc4-15b44143a021"
    assert bl.TREASURY_SETTING == "CODE_BACKLOG_TREASURY_ORGANIZATION_ID"


# ── the passport ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_passport_carries_the_backlogs_acts_and_a_paused_contributor_reads():
    from agentvault_registry.services import code_passport as cp
    for act in bl.PASSPORT_ACTS:
        assert act in cp.ACTS and cp.act_refusal(act) is None, act
    assert cp.READ_ACTS == ("backlog_read",)
    src = inspect.getsource(cp.accept)
    # the standing refuses every act but a read, and the backlog's acts run as the backlog's own steps under the contributor's key
    assert 'if c.standing != "active" and act not in READ_ACTS' in src, src
    assert "backlog.passport_act(db, key, act, args, standing=c.standing)" in src
    assert src.index("act not in READ_ACTS") < src.index("backlog.passport_act(")
