"""87-TS, what of ours stays: the run's own account, organization and agents on each side carry values nothing else carries.

A scripted rig stands in for the registry's MCP surfaces (no network). What is pinned: every value is unmistakable and none holds another (one hit in the
other network's database must read as one kind), the account is registered with exactly the name and e-mail the values name, the profile and the
organization are written with the other values, every agent the rows make is created UNDER that account (and its retirement goes through that label)
and put in that organization, and whatever cannot be made is named in `not_made`, never left out silently."""
import asyncio
import re

import pytest

from agentvault_registry.api_tests.federation_suite import throwaways
from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.treaty import fixtures
from agentvault_registry.api_tests.federation_suite.treaty.sides import Side

VALUE_RE = re.compile(r"^[^\"'\\\r\n\x00]{8,200}$")      # the host's search carries exactly these (scripts/distribution/treaty_stays.py)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _Client:
    def __init__(self, rig, label):
        self.rig, self.label = rig, label

    async def call(self, tool, args, timeout=60):
        self.rig.calls.append((self.label, tool, args))
        return self.rig.answer(self.label, tool, args)


class Rig:
    def __init__(self, **refusals):
        self.calls, self.refusals, self.n = [], refusals, 0

    def mcp(self, label):
        return _Client(self, label)

    def base_of(self, label):
        return label.split("~")[0]

    def answer(self, label, tool, args):
        if tool in self.refusals:
            return {"status_code": 409, "response": self.refusals[tool]}
        if tool == "createOrganization":
            return {"id": "9b2f6c1e-0000-4000-8000-0000000000aa", "name": args["name"], "slug": "x"}
        if tool == "createAgent":
            self.n += 1
            return {"did": f"did:theprotocol:agent{self.n}", "client_id": f"c{self.n}", "client_secret": f"s{self.n}"}
        if tool == "getAgentToken":
            return {"access_token": "jwt-" + args["client_id"]}
        return {"ok": True}


def side(rig, key="A"):
    return Side(rig, key=key, admin=f"sandbox-{key}-admin", agent_label=f"sandbox-{key}")


@pytest.fixture
def registered(monkeypatch):
    seen = []

    async def register(rig, label, admin_label, tag, owners, *, name=None, email=None):
        seen.append({"label": label, "admin": admin_label, "tag": tag, "name": name, "email": email})
        owners.append((f"{label}~m1", "pw"))
        return f"{label}~m1"
    monkeypatch.setattr(fixtures.own_developer, "register", register)
    return seen


def test_every_value_is_searchable_unmistakable_and_holds_no_other_value():
    both = {}
    for key in ("A", "B"):
        v = fixtures.values_for(key, "1a2b3c4d5e")
        both[key] = v
        assert set(v) == {"account_name", "account_email", "account_display", "account_text", "org_name", "org_text", "agent_text"}
        for kind, val in v.items():
            assert VALUE_RE.match(val), (kind, val)
            assert "1a2b3c4d5e" in val, (kind, val)                              # the run's letters: nothing else carries it
            assert re.search(rf"(?i)(\b{key}\b|-{key}-)", val), (kind, val)    # and the side it belongs to
        for k1, v1 in v.items():
            for k2, v2 in v.items():
                assert k1 == k2 or v2.lower() not in v1.lower(), (k1, k2)
    assert not set(both["A"].values()) & set(both["B"].values()), "the two sides must not share a value"


def test_the_account_is_registered_with_the_values_and_the_profile_and_organization_carry_the_others(registered):
    rig, a = Rig(), None
    a = side(rig)
    owners = []
    run(fixtures.open_fixtures(rig, a, owners))
    assert registered[0]["label"] == "sandbox-A" and registered[0]["admin"] == "sandbox-A-admin"
    name, email = registered[0]["name"], registered[0]["email"]
    assert a.marks["account_name"] == name and a.marks["account_email"] == email and name.startswith("treatysuite-a-person-")
    profile = next(args for _l, t, args in rig.calls if t == "updateMyDeveloperProfile")["profile_updates"]
    assert profile == {"display_name": a.marks["account_display"], "bio": a.marks["account_text"]}
    org = next(args for _l, t, args in rig.calls if t == "createOrganization")
    assert org == {"name": a.marks["org_name"], "description": a.marks["org_text"]}
    assert a.marks["org_id"] == a.org_id == "9b2f6c1e-0000-4000-8000-0000000000aa"
    assert a.owner == "sandbox-A~m1" and a.agent_text == a.marks["agent_text"] and a.not_made == {}
    assert all(label == a.owner for label, t, _ in rig.calls if t in ("updateMyDeveloperProfile", "createOrganization")), "written as the run's own account"
    assert owners == [("sandbox-A~m1", "pw")]


def test_agents_are_made_under_the_run_account_put_in_its_organization_and_retired_through_it(registered):
    rig = Rig()
    a = side(rig)
    run(fixtures.open_fixtures(rig, a, []))
    made = throwaways.begin(rig)
    first, second = run(a.new_agent("a")), run(a.new_agent("a"))
    creates = [(l, args) for l, t, args in rig.calls if t == "createAgent"]
    assert [l for l, _ in creates] == ["sandbox-A~m1", "sandbox-A~m1"], "created as the run's own account, not the standing agent account"
    assert all(args["description"] == a.marks["agent_text"] for _, args in creates)
    assigned = [(l, args) for l, t, args in rig.calls if t == "assignAgentToOrg"]
    assert [args["agent_did"] for _, args in assigned] == [first.did, second.did] and all(args["org_id"] == a.org_id and l == a.owner for l, args in assigned)
    assert a.marks["agent_name"] == first.name and a.marks["agent_name#2"] == second.name
    assert made.agents == [("sandbox-A~m1", first.did), ("sandbox-A~m1", second.did)], "retirement goes through the account that owns them"


def test_without_a_run_account_the_agents_are_the_standing_accounts_and_the_missing_values_are_named(monkeypatch):
    async def register(*_a, **_k):
        raise PreconditionUnmet("registration on sandbox-B asks for a Terms acceptance")
    monkeypatch.setattr(fixtures.own_developer, "register", register)
    rig = Rig()
    b = side(rig, "B")
    run(fixtures.open_fixtures(rig, b, []))
    assert b.owner is None and set(b.marks) == {"agent_text"}
    assert set(b.not_made) == {"account_name", "account_email", "account_display", "account_text", "org_name", "org_text", "org_id"}
    assert all("Terms acceptance" in why for why in b.not_made.values())
    throwaways.begin(rig)
    run(b.new_agent("b"))
    assert [l for l, t, _ in rig.calls if t == "createAgent"] == ["sandbox-B"]


def test_a_refused_profile_or_organization_is_named_and_the_values_that_were_made_stay(registered):
    rig = Rig(updateMyDeveloperProfile="profile closed", createOrganization="no organizations here")
    a = side(rig)
    run(fixtures.open_fixtures(rig, a, []))
    assert {"account_name", "account_email", "agent_text"} <= set(a.marks) and "account_display" not in a.marks and "org_id" not in a.marks
    assert "profile closed" in a.not_made["account_display"] and "no organizations here" in a.not_made["org_name"]
    assert a.org_id is None
    throwaways.begin(rig)
    run(a.new_agent("a"))
    assert not [1 for _l, t, _a in rig.calls if t == "assignAgentToOrg"], "no organization, no assignment"


def test_an_agent_the_organization_refuses_is_named(registered):
    rig = Rig(assignAgentToOrg="in another organization")
    a = side(rig)
    run(fixtures.open_fixtures(rig, a, []))
    throwaways.begin(rig)
    run(a.new_agent("a"))
    assert "in another organization" in a.not_made["org_assignment"]


def test_the_organization_is_deleted_as_the_account_and_a_refusal_is_named(registered):
    rig = Rig()
    a = side(rig)
    run(fixtures.open_fixtures(rig, a, []))
    assert run(fixtures.close_fixtures(rig, a)) == []
    assert ("sandbox-A~m1", "deleteOrganization", {"org_id": a.org_id}) in rig.calls
    rig2 = Rig(deleteOrganization="owner only")
    a2 = side(rig2)
    run(fixtures.open_fixtures(rig2, a2, []))
    left = run(fixtures.close_fixtures(rig2, a2))
    assert len(left) == 1 and "owner only" in left[0] and a2.org_id in left[0]


def test_the_report_carries_both_sides_values_and_what_was_not_made(registered):
    rig = Rig()
    a, b = side(rig), side(rig, "B")
    run(fixtures.open_fixtures(rig, a, []))
    b.not_made["account_name"] = "no"
    rep = fixtures.report(a, b)
    assert set(rep) == {"A", "B"} and rep["A"]["values"]["account_email"] == a.marks["account_email"] and rep["B"]["not_made"] == {"account_name": "no"}
