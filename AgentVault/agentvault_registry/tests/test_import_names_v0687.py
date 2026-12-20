"""V0687 87-IM: which names are agents' names, which rows of `agents` sign in, and the DID an imported agent gets.

The rule is identifiers.no_sign_in (with is_no_agents_name and is_registry_account); it is asked by the sign-in, by every request with an
agent's token, by an owner's session token, and by whatever would give a row new credentials. Here without a Postgres: the rule itself, who
asks it, and the agent import over an in-memory database. Every way in, through the routes: tests/test_import_names_v0687_db.py.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import re
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry import identifiers, models, security
from agentvault_registry.config import settings
from tests._agent_names import HERE, KEPT_HERE, LEDGERS, NAMES, some
from tests._sqlite_db import sqlite_db

LEDGER_SOURCE = (pathlib.Path(__file__).resolve().parents[2] / "agentvault_teg_layer_mvp" / "src" / "teg_core_service" / "database"
                 / "home_frame_resolver.py")
FRESH = re.compile(r"did:theprotocol:here\.example:[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def row(did, **more):
    return SimpleNamespace(**{"id": 5, "did": did, "client_id": "c", "hashed_client_secret": "h", "status": "active", "creator_developer_id": 7,
                              "enforcement_status": "active", "is_federated_mirror": False, **more})


# ── the rule ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_every_kind_of_name_is_one_of_three():
    for kind, name in NAMES.items():
        for spelt in (name(), name().upper(), f" {name()} "):
            assert identifiers.is_no_agents_name(spelt) is (kind in LEDGERS), (kind, spelt)
            assert identifiers.is_registry_account(spelt) is (kind in KEPT_HERE), (kind, spelt)
            assert bool(identifiers.no_sign_in(row(spelt))) is (kind in LEDGERS + KEPT_HERE), (kind, spelt)


def test_names_that_only_look_like_it_are_agents():
    for did in (some(), some("did:theprotocol:agora-gateway.example:{}"), some("did:theprotocol:treasury.example:{}"), "did:wba:x.example:a_at_b",
                "did:theprotocol:org-chart", "did:theprotocol:treasury", "mint-condition", None, "", 7):
        assert identifiers.no_sign_in(row(did)) is None and not identifiers.is_no_agents_name(did) and not identifiers.is_registry_account(did), did
    assert identifiers.is_registry_account("did:theprotocol:agora-gateway")


def test_the_treasurys_name_is_the_one_in_the_settings(monkeypatch):
    assert not identifiers.is_ledger_account("did:theprotocol:the-bank")
    monkeypatch.setattr(settings, "TEG_SYSTEM_TREASURY_DID", "did:theprotocol:The-Bank")
    assert identifiers.is_ledger_account("did:theprotocol:the-bank") and identifiers.no_sign_in(row("did:theprotocol:the-bank"))
    monkeypatch.setattr(settings, "TEG_SYSTEM_TREASURY_DID", "")
    assert not identifiers.is_ledger_account("") and not identifiers.is_ledger_account("did:theprotocol:the-bank")


def test_what_the_ledger_calls_its_own_is_an_account_here_too():
    """The ledger's own rule (home_frame_resolver.is_system_account), read from its source and asked about the same names."""
    rule = next(n for n in ast.parse(LEDGER_SOURCE.read_text(encoding="utf-8")).body
                if isinstance(n, ast.FunctionDef) and n.name == "is_system_account")
    words = sorted(v for s in ast.walk(rule) if isinstance(s, ast.Set) for v in (e.value for e in s.elts))
    assert words == sorted(identifiers._LEDGER_NAMES)
    space: dict = {}
    exec(compile(ast.Module([rule], []), "the ledger's rule", "exec"), space)
    theirs = [n for n in (*words, "teg:system:mint", "did:teg:system", *(NAMES[k]() for k in NAMES)) if space["is_system_account"](n)]
    assert len(theirs) >= 8 and all(identifiers.is_ledger_account(n) for n in theirs)


def test_an_agent_whose_home_is_another_registry_signs_in_there():
    said = identifiers.no_sign_in(row(some("did:theprotocol:peer.example:{}"), is_federated_mirror=True))
    assert "the home of this agent is another registry" in said
    assert identifiers.no_sign_in(SimpleNamespace(did=some())) is None and identifiers.no_sign_in(None) is None
    column = models.Agent.__table__.c.is_federated_mirror
    assert (column.nullable, column.default.arg) == (False, False) and column.server_default is not None


# ── who asks it ──────────────────────────────────────────────────────────────────────────────────────────────────

def silent():
    return {**{k: row(NAMES[k]()) for k in LEDGERS + KEPT_HERE}, "a mirror": row(some("did:theprotocol:peer.example:{}"), is_federated_mirror=True)}


def test_the_sign_in_asks_the_secret_first_then_the_status_then_the_rule(monkeypatch):
    from agentvault_registry.crud import agent as crud
    seen = []

    async def last_active(db, number):
        seen.append(number)
    monkeypatch.setattr(security, "verify_password", lambda given, kept: given == "right")
    monkeypatch.setattr(crud, "update_agent_last_active", last_active)

    def says(agent, secret="right"):
        async def found(db, client_id):
            return agent
        monkeypatch.setattr(crud, "get_agent_by_client_id", found)
        return run(crud.agent_credentials_status(None, "c", secret))
    for kind, agent in silent().items():
        assert says(agent) == (None, "no_sign_in"), kind
        assert says(agent, "wrong") == (None, "invalid"), kind
        agent.status = "suspended"
        assert says(agent) == (None, "suspended"), kind
    assert seen == []
    agent = row(some())
    assert says(agent) == (agent, "ok") and seen == [5]


def test_a_token_is_refused_but_for_an_act_of_the_registrys_own():
    for kind, agent in silent().items():
        for act in (None, {"sub": "agent:x"}, {"sub": "dev:7"}, {"sub": "org:service:x"}, {"sub": None}, "service:x", {}):
            assert run(security.agent_token_refusal(None, {"act": act}, agent)) == identifiers.no_sign_in(agent), (kind, act)
        own = run(security.agent_token_refusal(None, {"act": {"sub": "service:exchange-gateway"}}, agent))
        assert (own is None) is (kind in KEPT_HERE), kind
    assert run(security.agent_token_refusal(None, {}, row(some()))) is None


def test_the_credential_of_a_kept_account_still_counts_for_the_registrys_own_token():
    """A token of the registry's own ends with the credential it was made from, like every agent token."""
    agent = row(NAMES["an exchange's gateway"]())
    claims = security.agent_token_claims(agent, act={"sub": "service:exchange-gateway"})
    assert run(security.agent_token_refusal(None, claims, agent)) is None
    agent.hashed_client_secret = "another"
    assert "credentials were reset" in run(security.agent_token_refusal(None, claims, agent))


def test_an_owner_gets_no_session_token_for_it():
    from agentvault_registry.routers.developers import owner_mint_refusal
    owner = SimpleNamespace(id=7)
    for kind, agent in silent().items():
        assert owner_mint_refusal(agent, owner, "a.session.token") == (403, f"No token is minted: {identifiers.no_sign_in(agent)}."), kind
    assert owner_mint_refusal(row(some()), owner, "a.session.token") is None


def test_the_ledger_is_never_asked_for_a_token_in_the_name_of_its_own_accounts(monkeypatch):
    import datetime as dt

    from agentvault_registry.routers import teg_integration as teg
    monkeypatch.setattr(teg.httpx, "AsyncClient", lambda **k: pytest.fail("the ledger was asked"))
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    monkeypatch.setattr(teg, "_teg_token_cache", {5: ("kept from before", later)})
    for kind, name in NAMES.items():
        if kind in LEDGERS:
            with pytest.raises(HTTPException) as e:
                run(teg.get_teg_token_for_agent(5, name()))
            assert e.value.status_code == 403, kind
        else:
            assert run(teg.get_teg_token_for_agent(5, name())) == "kept from before", kind


def test_the_anp_enrollment_takes_a_did_wba_name_whose_key_was_checked():
    from agentvault_registry.services import anp_enrollment as anp
    for kind, name in {**NAMES, "none": lambda: None, "a reserve with a did:wba name": lambda: "did:wba:x.example:teg_system_reserve"}.items():
        for checked in (True, False, None):
            refused = anp.not_enrolled(name(), checked)
            assert (refused is None) is (kind == "a did:wba agent" and checked is True), (kind, checked)
            if refused:
                with pytest.raises(ValueError, match="did:wba"):
                    run(anp.auto_enroll_foreign_agent(None, name(), key_checked=checked))
    with pytest.raises(ValueError, match="cannot check the key"):
        run(anp.auto_enroll_foreign_agent(None, NAMES["a did:wba agent"](), {"kty": "OKP"}))


def test_a_header_says_a_key_was_checked_only_when_it_was(monkeypatch):
    import base64
    import datetime as dt

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from agentvault_registry.middleware import anp_auth
    key, at, did = Ed25519PrivateKey.generate(), dt.datetime.now(dt.timezone.utc).isoformat(), NAMES["a did:wba agent"]()

    def b64(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    jwk = {"kty": "OKP", "crv": "Ed25519", "x": b64(key.public_key().public_bytes_raw())}
    header = (f'DIDWba did="{did}", nonce="n", timestamp="{at}", '
              f'signature="{b64(key.sign(f"did={did}&nonce=n&timestamp={at}".encode()))}"')

    def said(agent):
        async def found(did, db):
            return agent

        class Session:
            async def __aenter__(self):
                return None

            async def __aexit__(self, *a):
                return False
        monkeypatch.setattr(anp_auth, "_lookup_agent_by_did", found)
        monkeypatch.setattr(anp_auth, "AsyncSessionLocal", Session)
        return run(anp_auth.get_didwba_identity(SimpleNamespace(headers={"Authorization": header})))
    assert (said(row(did, public_key_jwk=jwk)).is_new, said(row(did, public_key_jwk=jwk)).key_checked) == (False, True)
    assert (said(row(did, public_key_jwk=None)).is_new, said(row(did, public_key_jwk=None)).key_checked) == (False, False)
    assert (said(None).is_new, said(None).key_checked) == (True, False)


# ── the agent import, over a database in memory ──────────────────────────────────────────────────────────────────

@pytest.fixture
def imports(monkeypatch):
    from agentvault_registry.core import secret_hash
    from agentvault_registry.services.export_import_service import ExportImportService
    from tests._doubles import StrictEmitter
    monkeypatch.setenv(identifiers.DID_ISSUER_ENV, HERE)
    salt = secret_hash.bcrypt.gensalt
    monkeypatch.setattr(secret_hash.bcrypt, "gensalt", lambda: salt(4))
    service = ExportImportService()
    service.event_emitter = StrictEmitter()
    db = sqlite_db(models.Developer, models.Agent, models.AgentCard, models.AgentCapability, models.AgentEndpoint, models.AgentTag,
                   models.AgentVersion, models.AgentMetrics)
    for number in (7, 8):
        db.add(models.Developer(id=number, name=f"d{number}", email=f"d{number}@test.local", hashed_password="x", is_verified=True))

    def stands(did, owner=7, **more):
        db.add(models.Agent(did=did, client_id=f"c-{did}", hashed_client_secret="h", creator_developer_id=owner, status="active", **more))
        return did

    def take(did, conflict="skip", **more):
        agent, said = run(service.import_agent({"export_version": service.EXPORT_VERSION, "agent": {"did": did, "name": "x"},
                                                "metadata": {"original_did": did}}, 7, db, conflict_resolution=conflict, **more))
        return SimpleNamespace(did=agent.did if agent else None, ok=said["success"], said=" ".join(said["warnings"] + said["errors"]),
                               new=said.get("new_credentials"), named=said.get("agent_did"))

    def dids():
        return sorted(d for d, in run(db.execute(models.Agent.__table__.select().with_only_columns(models.Agent.did))).all())
    return SimpleNamespace(db=db, service=service, stands=stands, take=take, dids=dids)


@pytest.mark.parametrize("conflict", ["skip", "rename", "overwrite"])
def test_an_imported_agent_gets_a_did_of_this_registry(imports, conflict):
    made = []
    for kind, name in NAMES.items():
        did = name()
        got = imports.take(did, conflict)
        form = re.compile(r"did:cos:here\.example:[0-9a-f-]{36}") if kind == "a did:cos agent" else FRESH
        assert got.ok and form.fullmatch(got.did) and did in got.said and got.did in got.said, (kind, vars(got))
        made.append(got.did)
    assert imports.dids() == sorted(made)


def test_only_ones_own_agent_is_replaced_and_keeps_its_did(imports):
    mine = imports.stands(some())
    others = [imports.stands(some(), owner=8), imports.stands(NAMES["an organization's treasury"]()), imports.stands(NAMES["the ledger's treasury"]()),
              imports.stands(some("did:theprotocol:peer.example:{}"), is_federated_mirror=True)]
    mirrored = some("did:theprotocol:peer.example:{}")
    imports.db.add(models.AgentCard(developer_id=8, agent_did=mirrored, name="it", description="", is_active=True, card_data={"did": mirrored}))
    before = imports.dids()
    for did in (*others, mirrored):
        for conflict in ("skip", "overwrite"):
            got = imports.take(did, conflict)
            assert (got.ok, got.did, got.new) == (False, None, None) and did in got.said, (did, conflict)
    assert not imports.take(mine, "skip").ok and imports.dids() == before
    got = imports.take(mine, "overwrite")
    assert (got.ok, got.did) == (True, mine) and got.new["client_secret"] and imports.dids() == before
    for did in (mine, *others, mirrored):
        got = imports.take(did, "rename")
        assert got.ok and FRESH.fullmatch(got.did), did
    assert len(imports.dids()) == len(before) + len(others) + 2


@pytest.mark.parametrize("status", ["suspended", "revoked", "template", "", None, 7])
def test_the_status_in_a_file_is_not_read(imports, status):
    mine = imports.stands(some())
    for did, conflict in ((some(), "skip"), (mine, "rename"), (mine, "overwrite")):
        file = {"export_version": imports.service.EXPORT_VERSION, "agent": {"did": did, "name": "x", "status": status}, "metadata": {"original_did": did}}
        agent, said = run(imports.service.import_agent(file, 7, imports.db, conflict_resolution=conflict))
        assert said["success"] and agent.status == "active", (did, conflict)


def test_the_check_before_an_import_names_no_did_it_has_not_given(imports):
    mine = imports.stands(some())
    for kind, name in NAMES.items():
        got = imports.take(name(), dry_run=True)
        assert got.ok and got.did is got.named is None and "with a DID given by this registry" in got.said, kind
    got = imports.take(mine, "overwrite", dry_run=True)
    assert (got.ok, got.did, got.named) == (True, None, mine) and imports.dids() == [mine]


def test_a_clone_asks_for_a_new_agent_beside_its_source(imports):
    mine = imports.stands(some())
    agent, said = run(imports.service.clone_agent(mine, 7, imports.db))
    assert said["success"] and FRESH.fullmatch(agent.did) and imports.dids() == sorted((mine, agent.did))


def test_the_tests_of_names_are_quick():
    """The rule is asked with every request of an agent: ten thousand answers well under a second."""
    agent, began = row(some()), time.perf_counter()
    for _ in range(10_000):
        identifiers.no_sign_in(agent)
    assert time.perf_counter() - began < 2
