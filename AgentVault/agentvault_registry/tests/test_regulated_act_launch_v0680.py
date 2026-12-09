"""V0680 80-RC point 2 (order gwo_79b8ac4ff2b4ad9e987ce6c4; session-lead's rulings, work room 2026-11-30 02:03Z): the regulated act of opening
a launch is named exchange.launch. exchange.ipo, its id until V0680, is read as the same act wherever a stored record names it (a
certificate a regulator signed, a profile an operator declared, a recorded authorization); a new profile or record is stored under the
current id; a new certificate must name it.

- The gate (services/regulatory_auth.check_regulatory_authorization) asks for exchange.launch whatever id the caller used, finds a
  profile declared under exchange.ipo, a row recorded under it, and a certificate whose permitted actions name it.
- The catalogue (/public/registry-config `regulation_catalogue`) publishes the earlier id as an alias, so a reader maps an older
  certificate or card without carrying the old id itself.
- Not renamed: the IRONKEY permission exchange.ipo and the launch purchase's idempotency scope (routers/exchange.py says why).
RED before: REG_ACTIONS named exchange.ipo, nothing knew exchange.launch, and no alias existed.
"""
import ast
import datetime as dt
import pathlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from agentvault_registry.services import jurisdiction, regulatory_auth, regulatory_certificates

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"


# ── the vocabulary

def test_the_act_is_named_launch_and_its_earlier_id_is_an_alias():
    assert regulatory_auth.REG_ACTIONS == ("exchange.listing", "exchange.launch", "fiat.lane", "registry.operation",
                                           "fx.conversion", "transfer.cross_registry")      # with 79-RB's two acts
    assert regulatory_auth.ACTION_ALIASES == {"exchange.ipo": "exchange.launch"}
    assert regulatory_auth.canonical_action("exchange.ipo") == "exchange.launch"
    assert regulatory_auth.canonical_action("exchange.launch") == "exchange.launch"
    assert regulatory_auth.canonical_action("fiat.lane") == "fiat.lane"
    assert regulatory_auth.canonical_action(None) is None
    assert regulatory_auth.action_ids("exchange.ipo") == ("exchange.launch", "exchange.ipo")
    assert regulatory_auth.action_ids("fiat.lane") == ("fiat.lane",)
    assert regulatory_auth.declared_scope("exchange.ipo", {}) == regulatory_auth.declared_scope("exchange.launch", {}) == "per_subject"


def test_the_catalogue_publishes_the_alias_beside_the_act():
    acts = {a["action"]: a for a in regulatory_auth.regulation_catalogue()["actions"]}
    assert list(acts) == list(regulatory_auth.REG_ACTIONS)
    assert acts["exchange.launch"]["aliases"] == ["exchange.ipo"]
    assert all("aliases" not in a for k, a in acts.items() if k != "exchange.launch")       # only an act that had another id


def test_the_card_names_the_act_by_the_id_its_frozen_shapes_were_published_with():
    """session-lead's ruling 2026-11-30 02:04Z: the card keeps exchange.ipo until a later card step (tests/test_registry_card_frozen_acts_v0680.py)."""
    assert regulatory_auth.card_action("exchange.launch") == "exchange.ipo"
    assert regulatory_auth.card_action("exchange.ipo") == "exchange.ipo"
    assert regulatory_auth.card_action("fiat.lane") == "fiat.lane"
    assert regulatory_auth.card_action(None) is None


# ── profiles

def test_a_profile_declared_under_either_id_validates_and_naming_the_act_twice_is_refused():
    one = {"authority": "Example Authority", "mode": "enforce"}
    assert regulatory_auth.validate_requirements_block({"exchange.ipo": one}) == []
    assert regulatory_auth.validate_requirements_block({"exchange.launch": one}) == []
    twice = regulatory_auth.validate_requirements_block({"exchange.ipo": one, "exchange.launch": one})
    assert len(twice) == 1 and "a second time" in twice[0], twice
    assert regulatory_auth.validate_requirements_block({"exchange.ipo.old": one})[0].endswith(
        "unknown action (known: exchange.listing, exchange.launch, fiat.lane, registry.operation, fx.conversion, transfer.cross_registry)")


def test_a_stored_profile_under_the_earlier_id_still_declares_the_act():
    profile = {"requires_authorization": {"exchange.ipo": {"authority": "A", "mode": "enforce"}}}
    assert regulatory_auth.declared_requirement(profile, "exchange.launch") == {"authority": "A", "mode": "enforce"}
    assert regulatory_auth.declared_requirement(profile, "exchange.ipo") == {"authority": "A", "mode": "enforce"}
    assert regulatory_auth.declared_requirement(profile, "exchange.listing") is None
    # the jurisdiction module reads it as a valid profile (an invalid one is read as no profile at all)
    assert jurisdiction.validate_profile({"name": "p", "version": 1, "features": {}, **profile}) == []


def test_a_profile_is_stored_under_the_current_id():
    doc = {"name": "p", "requires_authorization": {"exchange.ipo": {"authority": "A"}, "fiat.lane": {"authority": "B"}}}
    assert regulatory_auth.normalize_requirements_block(doc) == {
        "name": "p", "requires_authorization": {"exchange.launch": {"authority": "A"}, "fiat.lane": {"authority": "B"}}}
    assert doc["requires_authorization"].keys() == {"exchange.ipo", "fiat.lane"}              # the caller's document is not changed
    assert regulatory_auth.normalize_requirements_block({"name": "p"}) == {"name": "p"}
    # the profile PUT stores the normalized document (routers/admin_jurisdiction.put_jurisdiction_profile)
    tree = ast.parse((SRC / "routers" / "admin_jurisdiction.py").read_text())
    put = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "put_jurisdiction_profile")
    assert "normalize_requirements_block" in {n.func.id for n in ast.walk(put) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}


# ── the gate

class _Db:
    pass


async def test_the_gate_asks_for_the_current_id_whatever_the_caller_said(monkeypatch):
    asked = []

    async def _profile(db, fresh=False):
        return {"requires_authorization": {"exchange.ipo": {"authority": "A", "mode": "enforce"}}}

    async def _active(db, action, subject_ref):
        asked.append((action, subject_ref))
        return SimpleNamespace(id=1, reference_id="REF-1")

    monkeypatch.setattr(jurisdiction, "mode", lambda: "shadow")
    monkeypatch.setattr(jurisdiction, "get_profile", _profile)
    monkeypatch.setattr(regulatory_auth, "active_authorization", _active)
    await regulatory_auth.check_regulatory_authorization(_Db(), "exchange.launch", subject_ref="ACME")
    await regulatory_auth.check_regulatory_authorization(_Db(), "exchange.ipo", subject_ref="ACME")
    assert asked == [("exchange.launch", "ACME"), ("exchange.launch", "ACME")]


async def test_a_declared_launch_with_no_cover_is_parked_under_its_current_id(monkeypatch):
    async def _profile(db, fresh=False):
        return {"requires_authorization": {"exchange.ipo": {"authority": "A", "mode": "enforce"}}}

    async def _none(db, action, subject_ref):
        return None

    monkeypatch.setattr(jurisdiction, "mode", lambda: "shadow")
    monkeypatch.setattr(jurisdiction, "get_profile", _profile)
    monkeypatch.setattr(regulatory_auth, "active_authorization", _none)
    with pytest.raises(HTTPException) as e:
        await regulatory_auth.check_regulatory_authorization(_Db(), "exchange.launch", subject_ref="ACME")
    assert e.value.status_code == 409 and e.value.detail["blockers"][0]["action"] == "exchange.launch"


def test_the_authorization_lookup_reads_a_row_recorded_under_either_id():
    from agentvault_registry.models import RegulatoryAuthorization
    from sqlalchemy import select
    q = select(RegulatoryAuthorization).where(RegulatoryAuthorization.action.in_(regulatory_auth.action_ids("exchange.launch")))
    sql = str(q.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "'exchange.launch'" in sql and "'exchange.ipo'" in sql
    # and it is the gate's own statement that asks it so (an AST check: the lookup's where clause uses action_ids)
    tree = ast.parse((SRC / "services" / "regulatory_auth.py").read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "active_authorization")
    assert "action_ids" in {n.func.id for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}


async def test_a_certificate_signed_under_the_earlier_id_covers_the_act(monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    cert = SimpleNamespace(hash="ab" * 32, issuer_trust_domain="rosa.theprotocol.cloud",
                           payload={"permitted_actions": ["exchange.listing", "exchange.ipo"], "demonstration": False},
                           expires_at=now + dt.timedelta(days=30))

    async def _held(db):
        return [cert]

    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "enforce")
    monkeypatch.setattr(regulatory_certificates, "live_held_naming_this", _held)
    cover, cmode = await regulatory_auth.certificate_cover(_Db(), "exchange.launch", {"authority_frame": "rosa.theprotocol.cloud"})
    assert cover is cert and cmode == "enforce"
    none, _ = await regulatory_auth.certificate_cover(_Db(), "fiat.lane", {"authority_frame": "rosa.theprotocol.cloud"})
    assert none is None


# ── records and certificates written from now on

def test_a_record_is_stored_and_published_under_the_current_id():
    rec = regulatory_auth.validate_record_payload({"action": "exchange.ipo", "authority": "A", "jurisdiction": "DE",
                                                   "reference_id": "R-1"})
    assert rec["action"] == "exchange.launch"
    row = SimpleNamespace(action="exchange.ipo", subject_ref=None, authority="A", jurisdiction="DE", reference_id="R-1",
                          valid_from=None, valid_until=None, evidence_hash=None, contract_ref=None)
    assert regulatory_auth.to_public(row)["action"] == "exchange.launch"


def test_a_new_certificate_must_name_the_current_id():
    role = {"binding": {"sha256": "b" * 64}}
    facts = {"kind": regulatory_certificates.KIND,
             "subject": {"trust_domain": "eu.theprotocol.cloud"},
             "regulator": {"trust_domain": "rosa.theprotocol.cloud", "licence_hash": "l" * 64, "binding_sha256": "b" * 64},
             "permitted_actions": ["exchange.listing", "exchange.ipo"], "jurisdiction": "DE", "domain": "financial"}
    with pytest.raises(regulatory_certificates.CertRefusal) as e:
        regulatory_certificates.validate_facts(facts, own_td="rosa.theprotocol.cloud", own_licence_hash="l" * 64, role=role)
    assert "exchange.ipo is named exchange.launch since V0680" in str(e.value.args) + str(getattr(e.value, "detail", ""))


def test_a_held_certificate_lists_its_acts_under_their_current_ids(monkeypatch):
    from agentvault_registry.core import provider_facts
    monkeypatch.setattr(provider_facts, "provider_facts", lambda: SimpleNamespace(country_code=None))
    now = dt.datetime.now(dt.timezone.utc)
    row = SimpleNamespace(hash="cd" * 32, issuer_name="Rosa", issuer_trust_domain="rosa.theprotocol.cloud", withdrawn_at=None,
                          withdrawn_reason=None, expires_at=now + dt.timedelta(days=3),
                          payload={"permitted_actions": ["exchange.ipo", "fiat.lane"], "jurisdiction": "DE"})
    assert regulatory_certificates.held_view(row)["permitted_actions"] == ["exchange.launch", "fiat.lane"]


# ── what keeps its name, and why

def test_the_launch_purchase_keeps_its_permission_and_idempotency_scope():
    src = (SRC / "routers" / "exchange.py").read_text()
    assert 'require_agent_permission("exchange.ipo")' in src                    # the IRONKEY permission (stored grants, signed caveats)
    assert 'idempotency_lookup("exchange.ipo"' in src and 'idempotency_store("exchange.ipo"' in src   # a retry across the roll hits
    assert '"exchange.launch", subject_ref=l.symbol' in src                     # the regulated act at the approval seam
