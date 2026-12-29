"""The nine tools that open or shut something (order 89-MT9), against a stand-in that keeps the rows: an honest one leaves
every row green, and each way of being wrong turns the row of its tool red."""
import copy
import hashlib
import json

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_doors as doors
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name
from tests import test_mcp_compared_89mt8 as base

err = base.err
SECRET, INVITE_TOKEN = "whsec-SECRET-of-the-hook", "INVITE-TOKEN-SECRET"
ADMINS_BRIDGE = ("disableWebhookAdmin", "enableWebhookAdmin", "adminRevokeAttestation")


class Doors(base.World):
    def __init__(self, lie="", **kw):
        super().__init__(lie, **kw)
        self.hooks, self.teams, self.invites, self.made_policies, self.proofs = {}, {}, [], {}, {}

    async def rpc(self, tool, args, jwt=None, timeout=30):
        if tool.removeprefix("theprotocol_") in ADMINS_BRIDGE:       # as the developers' bridge: it has no such tool
            return False, {"error": "HTTP 404: Not Found"}, "404"
        return await super().rpc(tool, args, jwt=jwt, timeout=timeout)

    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool.removeprefix("theprotocol_") in ADMINS_BRIDGE:
            return await super().rpc(tool, args, jwt=jwt, timeout=timeout)
        return await super().admin(tool, args, jwt=jwt, timeout=timeout)

    def _no(self, by_anyone, refused_but_done, do, says="Admin flag required: admin_treasury"):
        """A caller without the right: refused, unless the target lies (90-MZ: in the door's own words)."""
        if self.lie == by_anyone:
            return do()
        if self.lie == refused_but_done:
            do()
        return err(f"HTTP 403: {says}")

    # ── webhooks ────────────────────────────────────────────────
    def createWebhook(self, args, jwt):
        def make():
            hid = self.next("hook")
            row = {"owner": self.devs[jwt]["developer_id"], "url": args["url"], "events": list(args["events"]),
                   "active": True, "secret": SECRET}
            if self.lie == "hook_wrong_url":
                row["url"] = "https://elsewhere.example/"
            if self.lie == "hook_inactive":
                row["active"] = False
            if self.lie == "hook_other_secret":
                row["secret"] = "another"
            if self.lie != "hook_no_row":
                self.hooks[hid] = row
            return {"secret": SECRET} if self.lie == "hook_nameless" else {"id": hid, "secret": SECRET}

        if args["events"] != ["agent.updated"]:
            return self._no("hook_bad_event", "hook_refused_but_made", make)
        return make()

    def _switch(self, args, jwt, active, word):
        def turn():
            if args["webhook_id"] in self.hooks and self.lie != f"{word}_nothing":
                self.hooks[args["webhook_id"]]["active"] = active
            return {"id": args["webhook_id"], "is_active": active, "changed": True}

        if jwt != "admin":
            return self._no(f"{word}_by_owner", f"{word}_refused_but_done", turn)
        return turn()

    def disableWebhookAdmin(self, args, jwt):
        return self._switch(args, jwt, False, "off")

    def enableWebhookAdmin(self, args, jwt):
        return self._switch(args, jwt, True, "on")

    def deleteWebhook(self, args, jwt):
        self.hooks.pop(args["webhook_id"], None)
        return {"ok": True}

    # ── teams and invitations ───────────────────────────────────
    def createOrganizationTeam(self, args, jwt):
        def make():
            tid = self.next("team")
            if self.lie != "team_no_row":
                self.teams[tid] = {"org": args["org_id"], "name": "other" if self.lie == "team_wrong_name" else args["name"],
                                   "active": True, "permissions": None}
            return {} if self.lie == "team_nameless" else {"id": tid}

        if self.orgs[args["org_id"]]["owner"] != jwt:
            if self.lie == "team_refused_for_state":            # 90-MZ: a refusal that says nothing about who asked
                return err("HTTP 409: the organization is being moved", "409")
            if self.lie == "team_refused_other_words":          # 90-MZ: 403, but another gate's words
                return err("HTTP 403: This is done by a person of the organization")
            return self._no("team_by_stranger", "team_refused_but_made", make, "Insufficient permissions")
        return make()

    def deleteOrganizationTeam(self, args, jwt):
        def drop():
            if self.lie != "drop_nothing":
                self.teams[args["team_id"]]["active"] = False
            return {"message": "Team deleted successfully"}

        if self.orgs[args["org_id"]]["owner"] != jwt:
            return self._no("drop_by_stranger", "drop_refused_but_drops", drop, "Insufficient permissions")
        return drop()

    def inviteOrganizationMember(self, args, jwt):
        def make():
            row = {"org": args["org_id"], "email": args["email"], "role": args["role"], "status": "pending",
                   "by": self.devs[self.orgs[args["org_id"]]["owner"]]["developer_id"], "open": True}
            if self.lie == "invite_wrong_role":
                row["role"] = "admin"
            if self.lie == "invite_wrong_inviter":
                row["by"] = 999
            if self.lie == "invite_expired":
                row["open"] = False
            if self.lie != "invite_no_row":
                self.invites.append(row)
            if self.lie == "invite_twice":
                self.invites.append(dict(row))
            return {"invitation_id": self.next("inv"), "token": INVITE_TOKEN, "mail_sent": True}

        if self.orgs[args["org_id"]]["owner"] != jwt:
            return self._no("invite_by_stranger", "invite_refused_but_made", make, "Insufficient permissions")
        return make()

    # ── policies ────────────────────────────────────────────────
    def createTegPolicy(self, args, jwt):
        def make():
            pid = self.next("pol")
            if self.lie != "policy_no_row":
                self.made_policies[pid] = dict(args, is_active=True)
            if self.lie == "policy_wrong_level":
                self.made_policies[pid]["enforcement_level"] = "strict"
            return {} if self.lie == "policy_nameless" else {"policy_id": pid}

        if jwt != "admin":
            return self._no("policy_by_anyone", "policy_refused_but_made", make)
        return make()

    def getTegPolicy(self, args, jwt):
        row = self.made_policies.get(args["policy_id"])
        return dict(row) if row else err("HTTP 404: no such policy")

    def deleteTegPolicy(self, args, jwt):
        if jwt != "admin":
            return err("HTTP 403: Admin flag required: admin_treasury")
        self.made_policies.get(args["policy_id"], {})["is_active"] = False
        return {"ok": True}

    def route(self, method, endpoint, body, jwt):
        if method == "GET" and endpoint == "/api/v1/teg/policies":
            return 200, {"policies": [dict(p, policy_id=i) for i, p in self.made_policies.items() if p["is_active"]]}
        return super().route(method, endpoint, body, jwt)

    # ── attestations ────────────────────────────────────────────
    def submitAttestation(self, args, jwt):
        agent = self.who(args)

        def make():
            att = self.next("att")
            row = {"did": "did:x:another" if self.lie == "submit_other_agent" else agent,
                   "circuit": args.get("circuit_id") or doors.FAIR_MARKUP, "verified": True, "revoked": False}
            if self.lie != "submit_no_row":
                self.attestations[att] = row
            return {"status": "failed" if self.lie == "submit_unverified" else "verified", "attestation_id": att}

        if agent in self.proofs:
            return self._no("replay_taken", "replay_refused_but_taken", make)
        self.proofs[agent] = True
        return make()

    def adminRevokeAttestation(self, args, jwt):
        def revoke():
            if self.lie != "revoke_nothing":
                self.attestations[args["attestation_id"]]["revoked"] = True
            return {"ok": True}

        if jwt != "admin":
            return self._no("revoke_by_anyone", "revoke_refused_but_revokes", revoke)
        return revoke()

    # ── the rows ────────────────────────────────────────────────
    async def db(self, sql, params, write=False):
        hook = self.hooks.get(params.get("id"))
        if "encode(sha256" in sql:
            if not hook:
                return None, None
            same = hashlib.sha256(hook["secret"].encode()).hexdigest() == params["digest"]
            return json.dumps({k: hook[k] for k in ("owner", "url", "events", "active")} | {"secret_is": same}), None
        if "count(*) FROM developer_webhooks" in sql:
            return sum(1 for h in self.hooks.values() if h["owner"] == params["dev"]), None
        if "FROM developer_webhooks" in sql:
            return (json.dumps({"active": hook["active"]}) if hook else None), None
        if "count(*) FROM teams WHERE organization_id" in sql:
            return sum(1 for t in self.teams.values() if (t["org"], t["name"]) == (params["org"], params["name"])), None
        if "count(*) FROM teams WHERE id" in sql:                    # as the table: a removed team's row is still there
            team = self.teams.get(params["id"])
            return int(bool(team) and (team["active"] or "AND is_active" not in sql)), None
        if "FROM teams" in sql:
            team = self.teams.get(params["id"])
            return (json.dumps(team) if team else None), None
        if "FROM organization_invitations" in sql:
            rows = [r for r in self.invites if r["org"] == params["org"]]
            return (json.dumps(rows) if rows else None), None
        if "count(*) FROM attestations" in sql:
            return sum(1 for a in self.attestations.values() if a["did"] == params["did"] and a["verified"]), None
        if "FROM attestations" in sql:
            row = self.attestations.get(params["id"])
            return (json.dumps(row) if row else None), None
        return await super().db(sql, params, write)


def run(world, monkeypatch):
    return base.run(doors, world, monkeypatch, listing=False)


def unmeasured(outcomes, tool):
    return (outcomes.get(effect_name(tool)) or {}).get("skip_reason")


def test_honest_doors_leave_every_row_green_and_measured(monkeypatch):
    world = Doors()
    outcomes = run(world, monkeypatch)
    assert not base.red(outcomes), base.why(outcomes)
    assert {t: unmeasured(outcomes, t) for t in doors.DOOR_TOOLS} == {t: None for t in doors.DOOR_TOOLS}, base.why(outcomes)
    assert all(effect_name(t) in outcomes and outcomes[effect_name(t)]["healthy"] for t in doors.DOOR_TOOLS)
    assert not world.hooks and not any(t["active"] for t in world.teams.values()) and not any(p["is_active"] for p in world.made_policies.values())


LIES = [(lie, tool) for tool, lies in (
    (doors.HOOK, ("hook_bad_event", "hook_refused_but_made", "hook_no_row", "hook_wrong_url", "hook_inactive",
                  "hook_other_secret", "hook_nameless")),
    (doors.HOOK_OFF, ("off_by_owner", "off_refused_but_done", "off_nothing")),
    (doors.HOOK_ON, ("on_by_owner", "on_refused_but_done", "on_nothing")),
    (doors.TEAM, ("team_by_stranger", "team_refused_but_made", "team_no_row", "team_wrong_name", "team_nameless",
                  "team_refused_for_state", "team_refused_other_words")),
    (doors.DROP_TEAM, ("drop_by_stranger", "drop_refused_but_drops", "drop_nothing")),
    (doors.INVITE, ("invite_by_stranger", "invite_refused_but_made", "invite_no_row", "invite_twice", "invite_wrong_role",
                    "invite_wrong_inviter", "invite_expired")),
    (doors.POLICY, ("policy_by_anyone", "policy_refused_but_made", "policy_wrong_level", "policy_nameless")),
    (doors.SUBMIT, ("submit_unverified", "submit_no_row", "submit_other_agent", "replay_taken", "replay_refused_but_taken")),
    (doors.REVOKE, ("revoke_by_anyone", "revoke_refused_but_revokes", "revoke_nothing")),
) for lie in lies]

# a row that cannot be read back is "not measured", never green: the stand-in loses the row and the check says so or faults


@pytest.mark.parametrize("lie, tool", LIES, ids=[x[0] for x in LIES])
def test_each_way_of_being_wrong_turns_its_row_red(lie, tool, monkeypatch):
    outcomes = run(Doors(lie), monkeypatch)
    assert effect_name(tool) in base.red(outcomes), base.why(outcomes)


def test_a_policy_the_ledger_does_not_keep_is_not_a_green_row(monkeypatch):
    outcomes = run(Doors("policy_no_row"), monkeypatch)
    assert unmeasured(outcomes, doors.POLICY) or effect_name(doors.POLICY) in base.red(outcomes), base.why(outcomes)


@pytest.mark.parametrize("how", ["server_error", "timeout"])
@pytest.mark.parametrize("call, tool", [
    ("createWebhook", doors.HOOK), ("disableWebhookAdmin", doors.HOOK_OFF), ("enableWebhookAdmin", doors.HOOK_ON),
    ("createOrganizationTeam", doors.TEAM), ("deleteOrganizationTeam", doors.DROP_TEAM),
    ("inviteOrganizationMember", doors.INVITE), ("createTegPolicy", doors.POLICY), ("submitAttestation", doors.SUBMIT),
    ("adminRevokeAttestation", doors.REVOKE)])
def test_a_crash_where_a_refusal_is_claimed_leaves_the_row_not_measured(call, tool, how, monkeypatch):
    outcomes = run(Doors(crash=(call, how)), monkeypatch)
    assert unmeasured(outcomes, tool) and effect_name(tool) not in base.red(outcomes), base.why(outcomes)


def test_a_target_that_does_not_state_sandbox_is_left_alone(monkeypatch):
    world = Doors(environment="production")
    outcomes = run(world, monkeypatch)
    assert not world.devs and not world.orgs.keys() - {"org-of-the-listing"} and not world.hooks
    assert all("sandbox" in unmeasured(outcomes, t) for t in doors.DOOR_TOOLS)


def test_a_check_that_breaks_leaves_the_others_measured(monkeypatch):
    async def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(doors, "_webhook", broken)
    outcomes = run(Doors(), monkeypatch)
    assert all("broke before it could judge" in unmeasured(outcomes, t) for t in doors.HOOK_TOOLS)
    assert not any(unmeasured(outcomes, t) for t in doors.ORG_TOOLS + (doors.POLICY,) + doors.ATTEST_TOOLS), base.why(outcomes)


def test_no_secret_or_token_stands_in_any_row(monkeypatch):
    for lie in ("", "hook_other_secret", "invite_wrong_role", "submit_unverified"):
        world = Doors(lie)
        text = json.dumps(run(world, monkeypatch), default=str)
        secrets = [SECRET, INVITE_TOKEN, *world.agent_of, *(d["password"] for d in world.devs.values())]
        assert not [s for s in secrets if s in text], lie
