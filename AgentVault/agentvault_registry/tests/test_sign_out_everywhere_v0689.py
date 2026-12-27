"""V0689 89-SO: sign an agent out everywhere. DB-free: what the counter does to a token, and where the act is wired.

One act moves `agents.credential_epoch` by one. A token an agent holds ends at its next request when the counter moved after the token was
made (`cv` for the tokens minted from the agent's credential, `ce` for the owner's session tokens), and a token made after the move works.
The fingerprint of an agent with a secret is unchanged (a live token must not end at the roll); an agent with no
stored secret gets one of its own that moves with the counter. Each refusal has its control, and the mutation tests below show the named
tests red when the counter is dropped from a check."""
import ast
import hashlib
import hmac
import pathlib
import re
import types

import jwt
import pytest
from fastapi import HTTPException

from agentvault_registry import security
from agentvault_registry.services import agent_sign_out
from agentvault_registry.mcp import audit, server, server_admin, tool_categories, tools_admin, tools_developer

SRC = pathlib.Path(security.__file__).parent
DID = "did:theprotocol:eu.theprotocol.cloud:3f1c0e8e-0000-4000-8000-000000000007"


class _Row:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _DB:
    """Answers owner_token_refusal's one read about the owner's account."""

    def __init__(self, row=(3, False, None, None)):
        self.row = row

    async def execute(self, *_a, **_k):
        return _Row(self.row)


def _agent(secret="hash-of-a-secret", epoch=None, **over):
    d = dict(id=7, did=DID, creator_developer_id=42, status="active", client_id="c-7", hashed_client_secret=secret,
             credential_epoch=epoch, is_federated_mirror=False)
    d.update(over)
    return types.SimpleNamespace(**d)


def _owner():
    return types.SimpleNamespace(id=42, token_version=3)


def _claims(token):
    return jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])


def _by_hand(stored, epoch):
    """The fingerprint as V0688 wrote it, recomputed here without the function under test."""
    return hmac.new(security.SECRET_KEY.encode(), b"agent-credential\x00" + str(stored).encode()
                    + (b"" if epoch is None else b"\x00" + str(epoch).encode()), hashlib.sha256).hexdigest()[:32]


# ── the fingerprint ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("epoch", [None, 0, 1, 7])
def test_an_agent_with_a_secret_keeps_the_fingerprint_it_had(epoch):
    assert security.agent_credential_version(_agent(epoch=epoch)) == _by_hand("hash-of-a-secret", epoch)


def test_the_counter_moves_the_fingerprint_of_an_agent_with_a_secret():
    assert security.agent_credential_version(_agent(epoch=None)) != security.agent_credential_version(_agent(epoch=1))
    assert security.agent_credential_version(_agent(epoch=1)) != security.agent_credential_version(_agent(epoch=2))


def test_an_agent_with_no_stored_secret_has_a_fingerprint_that_moves_with_the_counter():
    a0, a1, a2 = (security.agent_credential_version(_agent(secret="", epoch=e)) for e in (None, 1, 2))
    assert a0 and a1 and a2 and len({a0, a1, a2}) == 3
    assert security.agent_credential_version(_agent(secret=None, epoch=1)) == a1


def test_the_fingerprint_of_an_agent_with_no_secret_equals_none_of_an_agent_with_one():
    open_one = security.agent_credential_version(_agent(secret="", epoch=3))
    for stored in ("", "x", "hash-of-a-secret", DID):
        assert open_one != security.agent_credential_version(_agent(secret=stored or "s", epoch=3))
    assert open_one != _by_hand(DID, 3)


def test_two_agents_with_no_secret_have_two_fingerprints():
    other = _agent(secret="", did=DID[:-1] + "8")
    assert security.agent_credential_version(_agent(secret="")) != security.agent_credential_version(other)


def test_an_agent_with_no_name_and_no_secret_has_no_fingerprint():
    assert security.agent_credential_version(_agent(secret="", did=None)) is None


# ── the token an agent holds ───────────────────────────────────────────────────

async def test_a_token_made_before_the_counter_moved_ends_and_one_made_after_does_not():
    agent = _agent(epoch=None)
    before = security.agent_token_claims(agent)
    assert before["cv"]
    assert await security.agent_token_refusal(_DB(), before, agent) is None          # control: nothing moved yet
    agent.credential_epoch = (agent.credential_epoch or 0) + 1
    why = await security.agent_token_refusal(_DB(), before, agent)
    assert why == security.AGENT_SIGNED_OUT
    after = security.agent_token_claims(agent)
    assert await security.agent_token_refusal(_DB(), after, agent) is None


async def test_a_token_of_an_agent_with_no_secret_carries_the_check_and_ends_the_same_way():
    agent = _agent(secret="", epoch=None)
    before = security.agent_token_claims(agent)
    assert before.get("cv")
    assert await security.agent_token_refusal(_DB(), before, agent) is None
    agent.credential_epoch = 1
    assert await security.agent_token_refusal(_DB(), before, agent) == security.AGENT_SIGNED_OUT
    assert await security.agent_token_refusal(_DB(), security.agent_token_claims(agent), agent) is None


async def test_a_token_an_agent_with_no_secret_held_from_before_carries_no_check_and_is_not_asked():
    agent = _agent(secret="", epoch=5)
    old = {"sub": DID, "type": "agent", "agent_id": "7"}
    assert await security.agent_token_refusal(_DB(), old, agent) is None


async def test_the_one_sentence_a_refused_token_gets_is_true_for_each_cause():
    s = security.AGENT_SIGNED_OUT
    for part in ("reset or rotated", "own key was released", "signed out everywhere", "sign in again"):
        assert part in s
    agent = _agent(epoch=None)
    claims = security.agent_token_claims(agent)
    agent.hashed_client_secret = "another-hash"                       # a reset: the same sentence
    assert await security.agent_token_refusal(_DB(), claims, agent) == s
    exc = security.agent_token_refusal_exception(claims, s)
    assert exc.status_code == 401 and s in exc.detail


# ── the owner's session token ──────────────────────────────────────────────────

def test_an_owner_session_token_carries_the_counter_it_was_made_at():
    for epoch, ce in ((None, 0), (0, 0), (4, 4)):
        token, _ = security.create_owner_session_token(_agent(epoch=epoch), _owner())
        assert _claims(token)["ce"] == ce
    assert "cv" not in _claims(security.create_owner_session_token(_agent(), _owner())[0])


async def test_an_owner_session_token_ends_when_the_counter_moves_and_a_new_one_works():
    agent = _agent(epoch=None)
    token, _ = security.create_owner_session_token(agent, _owner())
    claims = _claims(token)
    assert await security.owner_token_refusal(_DB(), claims, agent) is None           # control
    agent.credential_epoch = 1
    why = await security.owner_token_refusal(_DB(), claims, agent)
    assert why == security.AGENT_SIGNED_OUT
    assert await security.agent_token_refusal(_DB(), claims, agent) == security.AGENT_SIGNED_OUT
    new_claims = _claims(security.create_owner_session_token(agent, _owner())[0])
    assert await security.owner_token_refusal(_DB(), new_claims, agent) is None


async def test_an_owner_session_token_made_before_the_roll_has_no_counter_and_is_not_asked_about_it():
    agent = _agent(epoch=9)
    old = {"via": "owner", "owner": "42", "owner_tv": 3}
    assert await security.owner_token_refusal(_DB(), old, agent) is None


async def test_an_owner_token_with_a_counter_that_is_not_a_number_is_refused():
    why = await security.owner_token_refusal(_DB(), {"via": "owner", "owner": "42", "owner_tv": 3, "ce": "x"}, _agent())
    assert why and "malformed" in why


async def test_the_other_refusals_of_an_owner_token_stand():
    agent = _agent(epoch=2)
    claims = {"via": "owner", "owner": "42", "owner_tv": 3, "ce": 2}
    assert await security.owner_token_refusal(_DB(), claims, agent) is None
    assert "no longer belongs" in await security.owner_token_refusal(_DB(), claims, _agent(epoch=2, creator_developer_id=9))
    assert "session ended" in await security.owner_token_refusal(_DB(row=(4, False, None, None)), claims, agent)


# ── the claims reach the check ─────────────────────────────────────────────────

def _request():
    return types.SimpleNamespace(state=types.SimpleNamespace())


@pytest.mark.parametrize("which", ["owner", "agent"])
async def test_the_verifier_hands_every_claim_the_check_reads_to_it(which):
    """verify_agent_token passes a few claims on, not the token: a claim it drops is a claim the check never sees."""
    agent = _agent(epoch=3, id=7)
    if which == "owner":
        token = security.create_owner_session_token(agent, _owner())[0]
    else:
        token = security.create_access_token(data=security.agent_token_claims(agent))
    claims = _claims(token)
    info = await security.verify_agent_token(_request(), token)
    for name in ("via", "owner", "owner_tv", "cv", "ce"):
        assert info.get(name) == claims.get(name), name


async def test_the_owner_token_through_the_verifier_ends_when_the_counter_moves():
    agent = _agent(epoch=None, id=7)
    token = security.create_owner_session_token(agent, _owner())[0]
    info = await security.verify_agent_token(_request(), token)
    assert await security.agent_token_refusal(_DB(), info, agent) is None             # control
    agent.credential_epoch = 1
    assert await security.agent_token_refusal(_DB(), info, agent) == security.AGENT_SIGNED_OUT


# ── who moves the counter ──────────────────────────────────────────────────────

def _writers():
    """Every module of the registry that assigns or updates `credential_epoch`, found in the source."""
    found = set()
    for path in SRC.rglob("*.py"):
        if "static" in path.parts or "alembic" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        if "credential_epoch" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            hit = (isinstance(node, ast.Attribute) and node.attr == "credential_epoch" and isinstance(node.ctx, ast.Store)) or \
                  (isinstance(node, ast.keyword) and node.arg == "credential_epoch")
            if hit:
                found.add(str(path.relative_to(SRC)))
    return found


def test_the_counter_has_three_writers_and_the_sign_out_is_one_of_them():
    assert _writers() == {"services/agent_own_key.py", "services/owner_change.py", "services/agent_sign_out.py"}


def test_the_sign_out_moves_the_counter_by_one_in_one_statement_and_touches_nothing_beside_it():
    text = (SRC / "services/agent_sign_out.py").read_text(encoding="utf-8")
    assert "credential_epoch=func.coalesce(models.Agent.credential_epoch, 0) + 1" in text
    for column in ("hashed_client_secret", "client_id", "secret_off_at", "mtls", "agent_own_keys", "status"):
        assert not re.search(rf"\.values\([^)]*{column}", text), column


# ── where the act is wired ─────────────────────────────────────────────────────

def test_the_route_is_beside_the_reset_and_rate_limited():
    text = (SRC / "routers/onboarding.py").read_text(encoding="utf-8")
    assert '"/agents/{agent_did}/sign-out-everywhere"' in text
    block = text[text.index('"/agents/{agent_did}/sign-out-everywhere"'):]
    assert '@limiter.limit("30/hour")' in block[:1500]
    assert "get_current_developer_unified" in block[:2200]


def test_the_two_tools_are_wired_in_every_place():
    owner, admin = "theprotocol_signOutAgentEverywhere", "theprotocol_adminSignOutAgentEverywhere"
    assert owner in server.TOOL_DISPATCH and admin in server_admin.ADMIN_TOOL_DISPATCH
    assert owner not in server_admin.ADMIN_TOOL_DISPATCH and admin not in server.TOOL_DISPATCH
    assert owner in audit._TIER_3_TOOLS and admin not in audit._TIER_3_TOOLS
    names = lambda lst: {t["name"] for t in lst}                                         # noqa: E731
    assert owner in names(tools_developer.DEVELOPER_TOOL_SCHEMAS) and admin in names(tools_admin.ADMIN_TOOL_SCHEMAS)
    assert tool_categories.PUBLIC_TOOL_CATEGORIES["signOutAgentEverywhere"] == "agents"
    assert tool_categories.ADMIN_TOOL_CATEGORIES["adminSignOutAgentEverywhere"]
    for lst, name in ((tools_developer.DEVELOPER_TOOL_SCHEMAS, owner), (tools_admin.ADMIN_TOOL_SCHEMAS, admin)):
        schema = next(t for t in lst if t["name"] == name)["inputSchema"]
        assert schema["required"] == ["agent_did"] and set(schema["properties"]) == {"agent_did"}


async def test_both_tools_call_the_one_route(monkeypatch):
    seen = []

    async def fake(auth, method, path, **kw):
        seen.append((method, path))
        return {"ok": True}

    monkeypatch.setattr(tools_developer, "_dev_request", fake)
    monkeypatch.setattr(tools_admin, "_admin_post", lambda auth, path, **kw: fake(auth, "POST", path, **kw))
    await tools_developer.sign_out_agent_everywhere(None, DID)
    await tools_admin.admin_sign_out_agent_everywhere(None, DID)
    assert [p for _m, p in seen] == [f"/api/v1/onboard/agents/{DID}/sign-out-everywhere"] * 2
    assert await tools_developer.sign_out_agent_everywhere(None, "") == {"error": "agent_did is required"}
    assert await tools_admin.admin_sign_out_agent_everywhere(None, "") == {"error": "agent_did is required"}


# ── who may do it, without a database ────────────────────────────────

class _ActDB:
    """The act's two statements (the locked read, the one update) and the row it adds."""

    def __init__(self, agent):
        self.agent, self.updates, self.added = agent, 0, []

    async def execute(self, statement, *_a, **_k):
        if str(statement).lstrip().upper().startswith("UPDATE"):
            self.updates += 1
            return _Row((self.agent.did,))
        return types.SimpleNamespace(scalar_one_or_none=lambda: self.agent)

    def add(self, row):
        self.added.append(row)


def _developer(**over):
    d = dict(id=42, is_admin=False, admin_support=False, is_suspended=False, deleted_at=None, deletion_status=None,
             must_change_password=False, two_factor_enabled=False)
    d.update(over)
    return types.SimpleNamespace(**d)


async def _refused(agent, developer):
    db = _ActDB(agent)
    with pytest.raises(HTTPException) as e:
        await agent_sign_out.sign_out_everywhere(db, DID, developer)
    assert db.updates == 0 and db.added == []
    return e.value.status_code, e.value.detail


async def test_the_owner_moves_the_counter_once_and_the_act_is_kept():
    db = _ActDB(_agent())
    out = await agent_sign_out.sign_out_everywhere(db, DID, _developer())
    assert db.updates == 1 and len(db.added) == 1 and out["agent_did"] == DID


async def test_an_administrator_with_the_support_flag_may_and_is_named_as_one():
    db = _ActDB(_agent())
    await agent_sign_out.sign_out_everywhere(db, DID, _developer(id=9, admin_support=True))
    assert db.updates == 1 and db.added[0].action.startswith("admin.")


@pytest.mark.parametrize("over", [{}, {"admin_treasury": True}, {"admin_federation": True}])
async def test_a_stranger_and_another_flag_get_the_answer_of_an_agent_that_is_not_there(over):
    assert await _refused(_agent(), _developer(id=9, **over)) == (404, "No such agent")
    assert await _refused(None, _developer(id=9, **over)) == (404, "No such agent")


@pytest.mark.parametrize("over,words", [({"is_suspended": True}, "Account suspended"), ({"deleted_at": "then"}, "Account deleted"),
                                        ({"deletion_status": "anonymized"}, "Account anonymized")])
@pytest.mark.parametrize("who", [{}, {"id": 9, "admin_support": True}, {"id": 9, "is_admin": True}])
async def test_a_closed_account_does_nothing_as_owner_or_as_administrator(who, over, words):
    assert await _refused(_agent(), _developer(**who, **over)) == (401, words)


async def test_an_agent_that_signs_in_elsewhere_is_refused_with_the_reason():
    status, detail = await _refused(_agent(is_federated_mirror=True), _developer())
    assert status == 409 and "another registry" in detail


# ── mutations: each named test goes red when the check loses the counter ───────

def _without_the_counter(agent):
    """security.agent_credential_version as it would read with the counter taken out of it."""
    stored = getattr(agent, "hashed_client_secret", None)
    return hmac.new(security.SECRET_KEY.encode(), b"agent-credential\x00" + str(stored).encode(), hashlib.sha256).hexdigest()[:32]


async def test_mutation_a_fingerprint_without_the_counter_cannot_tell_the_two_tokens_apart(monkeypatch):
    agent = _agent(epoch=None)
    real = security.agent_token_claims(agent)
    agent.credential_epoch = 1
    assert await security.agent_token_refusal(_DB(), real, agent) == security.AGENT_SIGNED_OUT   # the check itself, unmutated
    agent.credential_epoch = None
    monkeypatch.setattr(security, "agent_credential_version", _without_the_counter)
    before = security.agent_token_claims(agent)
    agent.credential_epoch = 1
    assert await security.agent_token_refusal(_DB(), before, agent) is None          # the mutant lets the old token through: the test above is red


async def test_mutation_an_owner_check_without_the_counter_lets_the_old_token_through(monkeypatch):
    agent = _agent(epoch=None)
    claims = _claims(security.create_owner_session_token(agent, _owner())[0])
    agent.credential_epoch = 1
    claims_without = {k: v for k, v in claims.items() if k != "ce"}                  # the check the order adds is asked of `ce`; without it nothing is asked
    assert await security.owner_token_refusal(_DB(), claims_without, agent) is None
    assert await security.owner_token_refusal(_DB(), claims, agent) == security.AGENT_SIGNED_OUT
