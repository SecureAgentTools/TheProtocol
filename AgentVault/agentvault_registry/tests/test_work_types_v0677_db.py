"""V0677 77-A10 (order gwo_ff6b2a3a229c1d58f275021f; DESIGN_2026-11-25_AGREED_TESTS.md, part A10): work types on a REAL PostgreSQL.

The design's proof for A10, through the routes' own functions:
  - a template version published before this release keeps its hash: a version written as the routes wrote it, on a schema the migrations
    built up to this part's down revision, reads the same hash after migration 0290 and recomputes to it;
  - an order posted from each starter carries the starter's test and its version (the two attested ones today; the code-with-CI and the
    data-file ones once A3 and A2 open their kinds, and until then each refuses naming its part and posts nothing);
  - an order posted from a library template carries that version's test and its version; what the Guild cannot post from is refused
    before any escrow (a royalty-priced template, a staged version, a draft), and so is a template whose terms the library keeps from
    the public (sold, an organization's, unlisted: a Guild order is public, its spec and its posted event carry the terms), unless the
    poster is its owner;
  - a refused test posts nothing and moves nothing;
  - an organization's order names its test through its door: the treasury's agreement, the member's own attestor refused, nobody after;
  - a contract instantiated from a template carries each milestone's test on its own log;
  - while GUILD_ACCEPTANCE_MODE is off nothing changes: a version with a test, a door's test and a contract from a tested version are
    refused, and everything without a test runs as before.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no module work_types.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import types
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
POSTER, WORKER, ATTESTOR, OWN_ATTESTOR, AUTHOR = "did:a:poster", "did:a:worker", "did:a:attestor", "did:a:own-attestor", "did:a:author"
TREASURY, COMMISSIONER, ORG_ATTESTOR, MEMBER_ATTESTOR = "did:a:treasury", "did:a:commissioner", "did:a:org-attestor", "did:a:member-attestor"
ORG = "org-w"
BY_ATTESTOR = {"checker": {"kind": "agent", "did": ATTESTOR}}


def _content_hash_before(terms, terms_schema, milestones) -> str:
    """routers/contract_templates.content_hash as it stood before this part (the V0676 cut b953b8e10), verbatim."""
    canonical = json.dumps({"terms": terms, "terms_schema": terms_schema,
                            "milestones": milestones},
                           sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry.routers import guild
    from agentvault_registry.services import admin_audit, contract_settlement as cs, escrow, guild_live_card, jurisdiction, organization_service
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    for name, value in (("GUILD_ACCEPTANCE_MODE", "on"), ("GUILD_ENABLED", "true"), ("CONTRACT_TEMPLATES_ENABLED", "true"),
                        ("CONTRACTS_V2_ENABLED", "true"), ("ORG_AGENT_COMMISSION_ENABLED", "true")):
        monkeypatch.setenv(name, value)
    state = types.SimpleNamespace(deposits=[])

    async def _deposit(did, amount, oid, *a, **k):
        state.deposits.append((did, Decimal(str(amount)), oid))

    async def _moved(db, refs):                  # the ledger's rows: asked before a post with an order id sends its bounty
        return {f"guildref:{o}:hold": a for _, a, o in state.deposits if f"guildref:{o}:hold" in refs}

    async def _nothing(*a, **k):
        return None

    async def _lookup(scope, key, body, principal=None):
        return None, None

    async def _balance(did):
        return Decimal(1000)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)
    monkeypatch.setattr(escrow, "moved_under", _moved)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(cs, "emit", lambda *a, **k: None)
    monkeypatch.setattr(cs, "webhook", lambda *a, **k: None)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    monkeypatch.setattr(organization_service, "_emit_org_event", _nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # the server defaults migrations 0129 and 0131 set (the model's are client-side; the template and contract routes write raw SQL)
        await conn.execute(text("ALTER TABLE contract_milestones ALTER COLUMN status SET DEFAULT 'pending'"))
        await conn.execute(text("ALTER TABLE contract_templates ALTER COLUMN verified SET DEFAULT false"))
        await conn.execute(text("ALTER TABLE contract_templates ALTER COLUMN usage_count SET DEFAULT 0"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", mk)      # 91-SI: what runs in a session of its own
    async with mk() as s:
        for i in (1, 2, 3, 4, 5, 6, 7):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True,
                                   is_admin=(i == 7)))
        await s.flush()
        for did, dev, key in ((POSTER, 1, False), (WORKER, 2, False), (ATTESTOR, 3, True), (OWN_ATTESTOR, 1, True), (AUTHOR, 6, False),
                              (TREASURY, 4, False), (COMMISSIONER, 5, False), (ORG_ATTESTOR, 4, True), (MEMBER_ATTESTOR, 5, True)):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=THEN, public_key_jwk=qr.public_jwk(_key()) if key else None))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Works", slug="works", owner_id=4, treasury_agent_did=TREASURY, is_active=True, settings={},
                                  created_at=THEN, updated_at=THEN))
        await s.flush()
        await s.execute(text("UPDATE agents SET organization_id = :o WHERE did IN (:c, :a)"), {"o": ORG, "c": COMMISSIONER, "a": ORG_ATTESTOR})
        s.add(models.AgentDelegationGrant(principal_type="org", principal_ref=f"org:{ORG}", delegate_agent_did=COMMISSIONER,
                                          permissions=["guild.post_for_org"]))
        # every attestor holds the attestor role an admin of this registry (developer 7) granted it (part A4's rule for who may be one), so
        # each refusal below is the one this part asserts, whichever of A1's and A4's rules the registry runs
        for did in (ATTESTOR, OWN_ATTESTOR, ORG_ATTESTOR, MEMBER_ATTESTOR):
            s.add(models.AgentRoleGrant(agent_did=did, grant_type="role", value="attestor", granted_by_dev_id=7))
        await s.commit()
    state.mk = mk
    yield state
    await engine.dispose()


async def _from(w, *, agent=POSTER, **body):
    from agentvault_registry.routers import work_types as R
    async with w.mk() as s:
        return await R.post_from_template(R.FromTemplateIn(**body), agent=types.SimpleNamespace(did=agent), db=s)


async def _order(w, oid):
    async with w.mk() as s:
        row = (await s.execute(text("SELECT * FROM guild_work_orders WHERE id = :o"), {"o": oid})).mappings().first()
        evs = (await s.execute(text("SELECT event_type, actor_did, payload FROM guild_order_events WHERE order_id = :o ORDER BY seq"),
                               {"o": oid})).all()
    return dict(row), [(e, a, p if isinstance(p, dict) else json.loads(p or "{}")) for e, a, p in evs]


async def _count(w, table):
    async with w.mk() as s:
        return (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar()


async def _refused(coro):
    with pytest.raises(HTTPException) as e:
        await coro
    return e.value.status_code, str(e.value.detail)


# ── 1. a version published before this release keeps its hash ─────────────────────────────────────────────────────────

def _migration():
    spec = importlib.util.spec_from_file_location("m0290", ALEMBIC / "versions" / "0290_template_acceptance.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _upgrade(target):
    code = ("from alembic.config import Config; from alembic import command; c = Config(); "
            f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.upgrade(c, {target!r})")
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


async def test_a_version_published_before_this_release_keeps_its_hash(monkeypatch):
    from agentvault_registry.routers import contract_templates as ct
    monkeypatch.setenv("CONTRACT_TEMPLATES_ENABLED", "true")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    m = _migration()
    _upgrade(m.down_revision)                               # the schema as it stood before this part
    terms = {"scope": "a quarterly report", "pages": 12}
    schema = {"type": "object", "required": ["scope"], "properties": {"scope": {"type": "string", "minLength": 1}}}
    ms = [{"title": "Draft", "amount_pct": 40.0, "terms": None, "due_days": 3}, {"title": "Final", "amount_pct": 60.0, "terms": None, "due_days": None}]
    stored = _content_hash_before(terms, schema, ms)
    async with engine.begin() as conn:                      # written as create_template and publish_version wrote them before this part
        await conn.execute(text("INSERT INTO contract_templates (id, slug, title, owner_agent_did, contract_type, visibility, pricing_model, "
                                "royalty_bps, current_version_id, updated_at) VALUES ('ctpl_old', 'old', 'An old form', 'did:a:author', "
                                "'work_order', 'public', 'free', 0, 'ctpv_old', now())"))
        await conn.execute(text("INSERT INTO contract_template_versions (id, template_id, version, terms, terms_schema, milestones, "
                                "suggested_amount, suggested_currency, suggested_deadline_seconds, changelog, content_hash, published_at) "
                                "VALUES ('ctpv_old', 'ctpl_old', 1, CAST(:tm AS JSONB), CAST(:ts AS JSONB), CAST(:ms AS JSONB), 10, 'ECU', "
                                "86400, 'initial draft', :h, now())"),
                           {"tm": json.dumps(terms), "ts": json.dumps(schema), "ms": json.dumps(ms), "h": stored})
    _upgrade(m.revision)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", mk)      # 91-SI: what runs in a session of its own
    async with mk() as s:
        row = (await s.execute(text("SELECT content_hash, acceptance FROM contract_template_versions WHERE id = 'ctpv_old'"))).one()
        assert tuple(row) == (stored, None), "the migration leaves the stored version as it was"
        out = await ct.get_template_version("ctpl_old", 1, actor={"kind": "agent", "agent_did": POSTER}, db=s)
    assert out["content_hash"] == stored and "acceptance" not in out, "the version reads as before"
    assert ct.content_hash(out["terms"], out["terms_schema"], out["milestones"], out.get("acceptance")) == stored
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


# ── 2. an order posted from each starter carries its test and its version ──────────────────────────────────────────

STARTER_TERMS = {"document-review": {"subject": "a field guide to the Guild", "language": "English", "length_words": 1800},
                 "proof-run": {"run": "pytest -q tests/test_work_types_v0677.py", "pass_shows": "0 failed"},
                 "code-ci": {"change": "the work types"},
                 "data-file-schema": {"description": "the registry's agents", "format": "json"}}


async def _check_starter_order(w, name, out, *, kind, checker, params=None):
    from agentvault_registry.services import work_types as wt
    v = wt.starter_version(name)
    row, events = await _order(w, out["order_id"])
    assert row["template_version_id"] == f"starter:{name}/1" == out["template_version_id"], name
    assert (row["acceptance_kind"], row["acceptance_state"]) == (kind, "agreed"), name
    posted = next(p for e, _a, p in events if e == "posted")
    assert posted["template"] == {"source": "starter", "template_id": name, "version": 1, "version_id": f"starter:{name}/1",
                                  "content_hash": v["content_hash"], "terms": STARTER_TERMS[name]}, name
    agreed = next(p for e, _a, p in events if e == "test_agreed")["agreement"]
    assert agreed["kind"] == kind and agreed["checker"] == checker, name
    assert agreed["verdict_within_hours"] == v["acceptance"]["verdict_within_hours"], "the starter's own time"
    assert agreed["binding"]["ref"] == out["order_id"] and agreed["binding"]["spec_digest"] == qr.digest_of({"title": row["title"], "spec": row["spec"]})
    if params is not None:
        assert agreed["params"] == params, name
    assert [e for e, _a, _p in events][:2] == ["posted", "test_agreed"], "the test is the order's from its first moment"
    assert out["test"]["kind"] == kind


async def test_an_order_posted_from_each_open_starter_carries_its_test_and_its_version(w):
    for name in ("document-review", "proof-run"):
        out = await _from(w, work_type=name, terms=STARTER_TERMS[name], bounty=5, test=BY_ATTESTOR)
        await _check_starter_order(w, name, out, kind="attested", checker=BY_ATTESTOR["checker"])
        row, _e = await _order(w, out["order_id"])
        assert row["poster_did"] == POSTER and row["status"] == "open" and row["title"] == out_title(name)
        assert "- " in row["spec"] and row["spec"].startswith("Work type: ")
    assert [(d, a) for d, a, _o in w.deposits] == [(POSTER, Decimal(5)), (POSTER, Decimal(5))]


def out_title(name):
    from agentvault_registry.services import work_types as wt
    return wt.starter_version(name)["title"]


async def test_a_starter_whose_kind_is_not_open_refuses_naming_its_part_and_posts_nothing(w, monkeypatch):
    monkeypatch.setattr(acc, "KINDS_OPEN", ("attested",))    # the closed state, set (A2 and A3 open these kinds in their own branches)
    for name, part in (("code-ci", "A3"), ("data-file-schema", "A2")):
        st, detail = await _refused(_from(w, work_type=name, terms=STARTER_TERMS[name], bounty=5, test={"params": {"x": 1}}))
        assert st == 409 and detail.startswith("work_type_not_open: ") and part in detail, (name, detail)
    assert await _count(w, "guild_work_orders") == 0 and w.deposits == []


# the params part A3's rule takes (services/acceptance_ci.params_problems, v0677/a3-ci-kind f9c901916: the repository owner/name, the base
# commit's full id, 1 to 20 checks, 1 to 50 declared paths, nothing else); part A2's takes the data file's ({schema} and nothing else)
CI_PARAMS = {"repository": "theprotocol/AgentVault", "base": "6fe179462" + "0" * 31, "checks": ["ci/sanity"],
             "paths": ["agentvault_registry/src/agentvault_registry/services"]}


async def test_once_a2_and_a3_open_their_kinds_the_other_two_starters_carry_theirs(w, monkeypatch):
    from agentvault_registry.services import code_change_checker as ccc
    monkeypatch.setattr(acc, "KINDS_OPEN", acc.KINDS)
    monkeypatch.setattr(ccc, "public_key", lambda: b"\x07" * 32)
    ci = await _from(w, work_type="code-ci", terms=STARTER_TERMS["code-ci"], bounty=5, test={"params": CI_PARAMS})
    await _check_starter_order(w, "code-ci", ci, kind="ci", checker={"kind": "host_checker"}, params=CI_PARAMS)
    data = await _from(w, work_type="data-file-schema", terms=STARTER_TERMS["data-file-schema"], bounty=5,
                       test={"params": {"schema": {"type": "array"}}})
    await _check_starter_order(w, "data-file-schema", data, kind="schema", checker={"kind": "registry"}, params={"schema": {"type": "array"}})


async def test_a_refused_test_posts_nothing_and_moves_nothing(w):
    st, detail = await _refused(_from(w, work_type="document-review", terms=STARTER_TERMS["document-review"], bounty=5,
                                      test={"checker": {"kind": "agent", "did": OWN_ATTESTOR}}))
    assert st == 409 and detail.startswith("checker_related: "), detail
    st, detail = await _refused(_from(w, work_type="document-review", terms={"language": "English"}, bounty=5, test=BY_ATTESTOR))
    assert st == 422, "the form's required answer"
    st, detail = await _refused(_from(w, work_type="document-review", terms=STARTER_TERMS["document-review"], bounty=5,
                                      test={"checker": {"kind": "host_checker"}}))
    assert st == 422, detail
    assert await _count(w, "guild_work_orders") == 0 and await _count(w, "guild_order_events") == 0 and w.deposits == []


# ── 3. an order posted from a library template ──────────────────────────────────────────────────────────────────────

TRANSLATION_SCHEMA = {"type": "object", "required": ["to", "source"], "properties": {"to": {"type": "string", "title": "Into"},
                                                                                 "source": {"type": "string", "title": "The text"}}}


async def _template(w, slug, *, pricing="free", price=None, royalty=0, acceptance=None, milestones=None, publish=True, visibility="public",
                    by=AUTHOR):
    from agentvault_registry.routers import contract_templates as ct
    author = types.SimpleNamespace(did=by)
    async with w.mk() as s:
        out = await ct.create_template(ct.TemplateCreateIn(slug=slug, title=f"Work type {slug}", visibility=visibility, pricing_model=pricing,
                                                           price=price, royalty_bps=royalty, terms={"from": "English"},
                                                           terms_schema=TRANSLATION_SCHEMA, suggested_amount=7,
                                                           suggested_deadline_seconds=3 * 86400, acceptance=acceptance,
                                                           milestones=milestones), agent=author, db=s)
    if publish:
        async with w.mk() as s:
            await ct.publish_version(out["template_id"], 1, agent=author, db=s)
    return out


async def test_an_order_posted_from_a_library_template_carries_its_test_and_its_version(w):
    from agentvault_registry.routers import contract_templates as ct
    test = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}, "verdict_within_hours": 48}
    tpl = await _template(w, "translation", acceptance=test)
    async with w.mk() as s:
        v = (await s.execute(text("SELECT id, content_hash, acceptance, terms, terms_schema FROM contract_template_versions WHERE template_id = :t"),
                             {"t": tpl["template_id"]})).mappings().one()
    assert v["acceptance"] == test and v["content_hash"] == ct.content_hash(v["terms"], v["terms_schema"], None, test), "the test is inside the hash"
    assert v["content_hash"] != _content_hash_before(v["terms"], v["terms_schema"], None)
    out = await _from(w, template_id=tpl["template_id"], terms={"to": "German", "source": "the Guild's chapter"})
    row, events = await _order(w, out["order_id"])
    assert row["template_version_id"] == v["id"] and float(row["bounty"]) == 7.0, "the suggested bounty"
    assert row["deadline"] is not None
    posted = next(p for e, _a, p in events if e == "posted")
    assert posted["template"] == {"source": "library", "template_id": tpl["template_id"], "version": 1, "version_id": v["id"],
                                  "content_hash": v["content_hash"], "terms": {"from": "English", "to": "German", "source": "the Guild's chapter"}}
    agreed = next(p for e, _a, p in events if e == "test_agreed")["agreement"]
    assert agreed["checker"] == test["checker"] and agreed["verdict_within_hours"] == 48
    st, detail = await _refused(_from(w, template_id=tpl["template_id"], terms={"to": "French", "source": "x"},
                                      test={"checker": {"kind": "agent", "did": MEMBER_ATTESTOR}}))
    assert st == 422 and detail.startswith("test: "), "a test from a work type keeps the checker it names"
    async with w.mk() as s:                                  # a fork carries the test, and so the same content hash
        fork = await ct.fork_template(tpl["template_id"], ct.ForkIn(slug="translation-fork"), agent=types.SimpleNamespace(did=POSTER), db=s)
    async with w.mk() as s:
        f = (await s.execute(text("SELECT content_hash, acceptance FROM contract_template_versions WHERE template_id = :t"),
                             {"t": fork["template_id"]})).mappings().one()
    assert f["acceptance"] == test and f["content_hash"] == v["content_hash"]
    async with w.mk() as s:                                  # a staged version names each milestone's test, never one for the whole
        st, detail = await _refused(ct.create_version(tpl["template_id"], ct.VersionIn(
            terms={"from": "English"}, acceptance=test, milestones=[{"title": "Half", "amount_pct": 50}, {"title": "Rest", "amount_pct": 50}]),
            agent=types.SimpleNamespace(did=AUTHOR), db=s))
    assert st == 422 and detail.startswith("acceptance: "), detail


async def test_a_template_names_only_a_test_the_agreement_takes(w):
    """The review of 77-A10 (finding 4): the template routes refuse a test that A1's rules or this part's refuse (a binding, a kind that is
    not one, the wrong kind of checker), on a new template and on a new version, and write nothing."""
    from agentvault_registry.routers import contract_templates as ct
    tpl = await _template(w, "versioned")
    templates, versions = await _count(w, "contract_templates"), await _count(w, "contract_template_versions")
    for bad, says in (({"kind": "attested", "binding": {"ref": "x"}}, "binding: "), ({"kind": "nope"}, "kind: "),
                      ({"kind": "attested", "checker": {"kind": "registry"}}, "checker")):
        st, detail = await _refused(_template(w, "bad-test", acceptance=bad))
        assert st == 422 and detail.startswith("acceptance: ") and says in detail, (bad, detail)
        async with w.mk() as s:
            st, detail = await _refused(ct.create_version(tpl["template_id"], ct.VersionIn(terms={"from": "English"}, acceptance=bad),
                                                          agent=types.SimpleNamespace(did=AUTHOR), db=s))
        assert st == 422 and detail.startswith("acceptance: ") and says in detail, (bad, detail)
    assert (await _count(w, "contract_templates"), await _count(w, "contract_template_versions")) == (templates, versions)


async def test_what_the_guild_cannot_post_from_is_refused_before_any_escrow(w):
    priced = await _template(w, "priced", pricing="purchase", price="3")
    royalty = await _template(w, "royalty", pricing="royalty", royalty=100)
    staged = await _template(w, "staged", milestones=[{"title": "Half", "amount_pct": 50}, {"title": "Rest", "amount_pct": 50}])
    draft = await _template(w, "draft", publish=False)
    private = await _template(w, "private", visibility="private")
    answer = {"to": "German", "source": "s"}
    st, detail = await _refused(_from(w, template_id=priced["template_id"], terms=answer, bounty=2))
    assert st == 409 and detail.startswith("terms_not_public: "), "sold terms: a Guild order would publish them, bought or not"
    st, detail = await _refused(_from(w, template_id=royalty["template_id"], terms=answer, bounty=2))
    assert st == 409 and "royalty" in detail, detail
    st, detail = await _refused(_from(w, template_id=staged["template_id"], terms=answer, bounty=2))
    assert st == 409 and "milestones" in detail, detail
    assert (await _refused(_from(w, template_id=draft["template_id"], terms=answer, bounty=2)))[0] == 409
    assert (await _refused(_from(w, template_id=private["template_id"], terms=answer, bounty=2)))[0] == 403
    assert (await _refused(_from(w, template_id="ctpl_none", terms=answer, bounty=2)))[0] == 404
    assert (await _refused(_from(w, work_type="no-such-type", bounty=2)))[0] == 404
    assert (await _refused(_from(w, work_type="proof-run", template_id=priced["template_id"], bounty=2)))[0] == 422
    assert await _count(w, "guild_work_orders") == 0 and w.deposits == []
    # the author's own purchase-priced template posts (the purchase rule's owner case), and with no test of its own the order has none
    out = await _from(w, agent=AUTHOR, template_id=priced["template_id"], terms=answer, bounty=2)
    assert out["status"] == "open" and "test" not in out, "a template without a test posts an order without one"


async def test_the_board_never_carries_terms_the_library_withholds(w):
    """The review of 77-A10 (finding 1): a Guild order is public (order_detail answers anyone, and its spec and its posted event carry the
    version's terms), so the Guild posts only from a template whose terms the library shows anyone: a public one that is not sold. A buyer
    of a sold template, a member reading its organization's template and a holder of an unlisted one's id may read the terms, and may not
    publish them through the board. The owner posts from its own: what it publishes is its own."""
    from agentvault_registry.routers import contract_templates as ct
    from agentvault_registry.routers import guild
    answer = {"to": "German", "source": "s"}
    sold = await _template(w, "sold", pricing="purchase", price="3")
    async with w.mk() as s:                                  # POSTER bought it (the purchase rail's receipt, done)
        await s.execute(text("INSERT INTO contract_template_purchases (template_id, buyer_did, price, currency, status, done_at) "
                             "VALUES (:t, :b, 3, 'ECU', 'done', now())"), {"t": sold["template_id"], "b": POSTER})
        await s.commit()
    async with w.mk() as s:                                  # the control: the library shows the buyer its terms, and nobody else
        bought = await ct.get_template_version(sold["template_id"], 1, actor={"kind": "agent", "agent_did": POSTER}, db=s)
        assert bought["terms"] == {"from": "English"}
        st, _d = await _refused(ct.get_template_version(sold["template_id"], 1, actor={"kind": "agent", "agent_did": WORKER}, db=s))
        assert st == 402
    org_tpl = await _template(w, "works-only", visibility="org", by=COMMISSIONER)
    unlisted = await _template(w, "by-hand", visibility="unlisted")
    for tpl, poster, kept in ((sold, POSTER, "its owner and its buyers"), (org_tpl, ORG_ATTESTOR, "its organization"),
                              (unlisted, POSTER, "those who hold its id")):
        st, detail = await _refused(_from(w, agent=poster, template_id=tpl["template_id"], terms=answer, bounty=2))
        assert st == 409 and detail.startswith("terms_not_public: ") and kept in detail, (tpl["template_id"], detail)
    assert await _count(w, "guild_work_orders") == 0 and await _count(w, "guild_order_events") == 0 and w.deposits == []
    # the owner posts from its own organization's template and from its own unlisted one; the public read shows what the owner published
    mine = await _from(w, agent=COMMISSIONER, template_id=org_tpl["template_id"], terms=answer, bounty=2)
    own = await _from(w, agent=AUTHOR, template_id=unlisted["template_id"], terms=answer, bounty=2)
    async with w.mk() as s:
        read = await guild.order_detail(own["order_id"], db=s, dev=None, reader=None)
    assert mine["status"] == own["status"] == "open" and "- from: English" in read["order"]["spec"]


# ── 4. an organization's order names its test through its door ──────────────────────────────────────────────────────

def _commissioner():
    return types.SimpleNamespace(did=COMMISSIONER, organization_id=ORG)


async def _door(w, test=None, key="k-1"):
    from agentvault_registry.routers import org_commission as oc
    body = {"title": "Review the policy", "bounty": "6", **({"test": test} if test is not None else {})}
    async with w.mk() as s:
        return await oc.post_org_order(oc.OrgAgentOrderCreate(**body), org_id=ORG, idempotency_key=key, agent=_commissioner(), db=s)


async def _dev_door(w, monkeypatch, test, key="d-1"):
    from agentvault_registry.routers import organizations as orgs

    async def _nothing(*a, **k):
        return None
    monkeypatch.setattr(orgs, "get_organization_with_permission", _nothing)
    body = {"title": "Review the policy", "bounty": "6", **({"test": test} if test is not None else {})}
    async with w.mk() as s:
        return await orgs.post_org_work_order(orgs.OrgWorkOrderCreate(**body), org_id=ORG, idempotency_key=key,
                                              current_developer=types.SimpleNamespace(id=5, name="d5"), db=s)


async def test_an_organizations_order_names_its_test_through_its_door(w, monkeypatch):
    test = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}}
    out = await _door(w, test)
    row, events = await _order(w, out["order_id"])
    assert row["poster_did"] == TREASURY and (row["acceptance_kind"], row["acceptance_state"]) == ("attested", "agreed")
    assert [(e, a) for e, a, _p in events] == [("posted", COMMISSIONER), ("test_agreed", TREASURY)], "the treasury's agreement, posted by the member"
    assert [(d, a) for d, a, _o in w.deposits] == [(TREASURY, Decimal(6))]
    # nobody names or changes it after: the generic route answers only the payer, the keyless treasury
    async with w.mk() as s:
        with pytest.raises(acc.AcceptanceRefusal) as e:
            await acc.agree(s, rail="guild_work_order", ref=out["order_id"], seq=None, actor_did=COMMISSIONER, doc=test)
    assert e.value.code == "not_the_payer"
    dev = await _dev_door(w, monkeypatch, test)
    row, events = await _order(w, dev["order_id"])
    assert row["acceptance_kind"] == "attested" and [e for e, _a, _p in events] == ["posted", "test_agreed"]


async def test_the_members_own_attestor_is_refused_though_unrelated_to_the_treasury(w, monkeypatch):
    mine = {"kind": "attested", "checker": {"kind": "agent", "did": MEMBER_ATTESTOR}}
    async with w.mk() as s:                                 # the control: A1's rule alone reads it independent of the treasury
        assert await acc._unrelated(s, MEMBER_ATTESTOR, TREASURY) is True
    st, detail = await _refused(_door(w, mine))
    assert st == 409 and detail.startswith("checker_related: "), detail
    st, detail = await _refused(_dev_door(w, monkeypatch, mine))
    assert st == 409 and detail.startswith("checker_related: "), detail
    st, detail = await _refused(_door(w, {"kind": "attested", "checker": {"kind": "agent", "did": ORG_ATTESTOR}}, key="k-2"))
    assert st == 409 and detail.startswith("checker_related: "), "the organization's own agent is related to its member and its treasury"
    assert await _count(w, "guild_work_orders") == 0 and w.deposits == []


# ── 5. a contract from a template carries each milestone's test ────────────────────────────────────────────────────

async def test_a_contract_from_a_template_carries_each_milestones_test(w):
    from agentvault_registry.routers import contract_templates as ct
    test = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}, "verdict_within_hours": 96}
    tpl = await _template(w, "staged-tested", milestones=[{"title": "Draft", "amount_pct": 40, "acceptance": test},
                                                          {"title": "Final", "amount_pct": 60}])
    async with w.mk() as s:
        c = await ct.instantiate_template(tpl["template_id"], ct.InstantiateIn(total_amount=10, provider_did=WORKER,
                                                                               terms_overrides={"to": "German", "source": "s"}),
                                          request=None, agent=types.SimpleNamespace(did=POSTER), db=s)
    async with w.mk() as s:
        one, _v = await acc.recorded(s, "contract_milestone", c["id"], 1)
        two, _v = await acc.recorded(s, "contract_milestone", c["id"], 2)
        n = (await s.execute(text("SELECT count(*) FROM contract_events WHERE contract_id = :c AND event_type = 'test_agreed'"),
                             {"c": c["id"]})).scalar()
    assert one["agreement"]["checker"] == test["checker"] and one["agreement"]["binding"]["seq"] == 1 and one["agreement"]["verdict_within_hours"] == 96
    assert two is None and n == 1
    # the review of 77-A10 (finding 4): its milestones name their tests in full, so a test sent to instantiate is refused, never dropped
    before = await _count(w, "contracts")
    async with w.mk() as s:
        st, detail = await _refused(ct.instantiate_template(tpl["template_id"], ct.InstantiateIn(
            total_amount=10, provider_did=WORKER, terms_overrides={"to": "German", "source": "s"}, test=BY_ATTESTOR),
            request=None, agent=types.SimpleNamespace(did=POSTER), db=s))
    assert st == 422 and detail.startswith("test: ") and await _count(w, "contracts") == before, detail
    # a version with an open test for the whole (its attestor left to the client) and no milestones: the client completes it at instantiate,
    # and the single milestone the mint makes carries it; not completed, it is refused and nothing is minted
    whole = await _template(w, "open-review", acceptance={"kind": "attested", "verdict_within_hours": 24})
    before = await _count(w, "contracts")
    async with w.mk() as s:
        st, detail = await _refused(ct.instantiate_template(whole["template_id"], ct.InstantiateIn(
            total_amount=4, provider_did=WORKER, terms_overrides={"to": "German", "source": "s"}),
            request=None, agent=types.SimpleNamespace(did=POSTER), db=s))
    assert st == 422 and await _count(w, "contracts") == before, detail
    async with w.mk() as s:
        c2 = await ct.instantiate_template(whole["template_id"], ct.InstantiateIn(
            total_amount=4, provider_did=WORKER, terms_overrides={"to": "German", "source": "s"}, test=BY_ATTESTOR),
            request=None, agent=types.SimpleNamespace(did=POSTER), db=s)
    async with w.mk() as s:
        only, _v = await acc.recorded(s, "contract_milestone", c2["id"], 1)
    assert only["agreement"]["checker"] == BY_ATTESTOR["checker"] and only["agreement"]["verdict_within_hours"] == 24


# ── 6. while the switch is off nothing changes ─────────────────────────────────────────────────────────────────────

async def test_off_nothing_changes(w, monkeypatch):
    from agentvault_registry.routers import contract_templates as ct
    test = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}}
    tested = await _template(w, "tested-before", milestones=[{"title": "All", "amount_pct": 100, "acceptance": test}])
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    before = await _count(w, "contract_templates")
    st, detail = await _refused(_template(w, "tested-now", acceptance=test))
    assert st == 403 and "GUILD_ACCEPTANCE_MODE" in detail and await _count(w, "contract_templates") == before
    plain = await _template(w, "plain")
    async with w.mk() as s:
        v = (await s.execute(text("SELECT content_hash, terms, terms_schema, milestones, acceptance FROM contract_template_versions "
                                  "WHERE template_id = :t"), {"t": plain["template_id"]})).mappings().one()
        read = await ct.get_template_version(plain["template_id"], 1, actor={"kind": "agent", "agent_did": POSTER}, db=s)
    assert v["acceptance"] is None and v["content_hash"] == _content_hash_before(v["terms"], v["terms_schema"], v["milestones"])
    assert "acceptance" not in read
    st, detail = await _refused(_door(w, test))
    assert st == 403 and "GUILD_ACCEPTANCE_MODE" in detail
    assert await _count(w, "guild_work_orders") == 0 and w.deposits == []
    out = await _door(w, None, key="k-plain")
    row, events = await _order(w, out["order_id"])
    assert [(e, a) for e, a, _p in events] == [("posted", COMMISSIONER)] and row["acceptance_kind"] is None and row["template_version_id"] is None
    before = await _count(w, "contracts")
    async with w.mk() as s:
        st, detail = await _refused(ct.instantiate_template(tested["template_id"], ct.InstantiateIn(
            total_amount=10, provider_did=WORKER, terms_overrides={"to": "German", "source": "s"}),
            request=None, agent=types.SimpleNamespace(did=POSTER), db=s))
    assert st == 403 and await _count(w, "contracts") == before
    templates = await _count(w, "contract_templates")
    async with w.mk() as s:
        st, detail = await _refused(ct.fork_template(tested["template_id"], ct.ForkIn(slug="tested-fork"), agent=types.SimpleNamespace(did=POSTER),
                                                     db=s))
    assert st == 403 and await _count(w, "contract_templates") == templates, "a version with a test is made only where tests are served"
