"""V0677 77-K5 (design 7): the TEG states its own gates (the ledger gate, the partner rule) to its registry, so the card
can state them.

- the registry asks its TEG (GET /api/v1/gates) through the one TEG client, at most once a minute per worker;
- only the three keys reach the posture, each checked against the words the TEG can say; before the first answer each
  is null, and a failed read keeps the last answer (a TEG restart does not move the card's tag);
- the public configuration and the 0.7 card's signed posture say the same three values; the 0.6 card is unchanged.

RED control: on 77-K1's tip services/teg_gates.py does not exist and the posture has eleven keys.
"""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry import teg_client
from agentvault_registry.crud import crud_enforcement
from agentvault_registry.database import get_db
from agentvault_registry.routers import registry_card as rc
from agentvault_registry.services import jurisdiction, regulatory_auth, regulatory_certificates, regulator_role
from agentvault_registry.services import registry_card_builder as rcb
from agentvault_registry.services import teg_gates as tg
from agentvault_registry.services.registry_card_posture import POSTURE_KEYS, posture_fields
from agentvault_registry.services.registry_card_signer import signed_paths_for

STATED = {"ledger_gate_mode": "enforce", "ledger_gate_inert": False, "partner_rule_mode": "enforce"}


class _Teg:
    """The TEG client's get_gates, answering what the test says and counting the asks."""

    def __init__(self, answer):
        self.answer, self.asked = answer, 0

    async def get_gates(self):
        self.asked += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return dict(self.answer)


@pytest.fixture
def teg(monkeypatch):
    tg._reset_for_tests()
    t = _Teg(STATED)
    monkeypatch.setattr(teg_client, "get_teg_client", lambda: t)
    yield t
    tg._reset_for_tests()


# ── the registry's reading of the TEG's statement

async def test_the_statement_is_read_once_a_minute_and_checked(teg):
    assert await tg.teg_gates(now=1000.0) == STATED
    assert await tg.teg_gates(now=1059.0) == STATED and teg.asked == 1   # cached
    teg.answer = {"ledger_gate_mode": "shadow", "ledger_gate_inert": True, "partner_rule_mode": "off",
                  "something_else": "never stated"}
    assert await tg.teg_gates(now=1061.0) == {"ledger_gate_mode": "shadow", "ledger_gate_inert": True,
                                               "partner_rule_mode": "off"}
    assert teg.asked == 2


async def test_a_word_the_teg_cannot_say_is_null(teg):
    teg.answer = {"ledger_gate_mode": "<script>", "ledger_gate_inert": "yes", "partner_rule_mode": "x" * 5000}
    assert await tg.teg_gates(now=1.0) == {"ledger_gate_mode": None, "ledger_gate_inert": None, "partner_rule_mode": None}


async def test_unknown_before_the_first_answer_and_the_last_answer_kept_after(teg):
    teg.answer = teg_client.TEGClientError("TEG gates query failed with status 404")   # a TEG on an older release
    assert await tg.teg_gates(now=0.0) == tg.unknown() == {k: None for k in tg.GATE_KEYS}
    teg.answer = STATED
    assert await tg.teg_gates(now=61.0) == STATED
    teg.answer = teg_client.TEGClientError("Failed to connect to TEG Layer: ConnectError")   # the TEG restarting
    assert await tg.teg_gates(now=122.0) == STATED and teg.asked == 3


async def test_the_client_asks_the_teg_route(monkeypatch):
    seen = []

    def _handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json=STATED)
    c = teg_client.TEGClient(base_url="https://nginx-teg:8443")
    c._client_instance = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    assert await c.get_gates() == STATED and seen == ["https://nginx-teg:8443/api/v1/gates"]
    c._client_instance = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404, json={})))
    with pytest.raises(teg_client.TEGClientError):
        await c.get_gates()


# ── what the public configuration and the card say

class _Rows:
    def scalar_one_or_none(self):
        return None

    def scalar(self):
        return 0

    def all(self):
        return []

    def first(self):
        return None

    def scalars(self):
        return self


class _Db:
    async def execute(self, *_a, **_k):
        return _Rows()


@pytest.fixture
def card_env(monkeypatch, teg):
    async def _empty(*_a, **_k):
        return {}

    async def _none(*_a, **_k):
        return None

    async def _no_list(*_a, **_k):
        return []

    async def _no(*_a, **_k):
        return False

    monkeypatch.setattr(rcb, "_fetch_supply_audit", _empty)
    monkeypatch.setattr(rcb, "_fetch_fee_config", _empty)
    monkeypatch.setattr(rcb, "_build_stats_block", _empty)
    monkeypatch.setattr(rcb, "_FOUNDED_AT_CACHE", None)
    monkeypatch.setattr(crud_enforcement, "get_active_policy", _none)
    monkeypatch.setattr(jurisdiction, "get_profile", _none)
    monkeypatch.setattr(regulatory_auth, "active_card_authorizations", _no_list)
    monkeypatch.setattr(regulatory_certificates, "card_certificates", _no_list)
    monkeypatch.setattr(regulator_role, "holds_role", _no)
    for k in ("REGISTRY_CARD_DEFAULT_VERSION", "IMAGE_TAG", "EXTERNAL_AUDITOR_ENDPOINT", "EXTERNAL_AUDITOR_FRAME",
              "READONLY_MODE", "EXCHANGE_ENABLED", "RC_PUBLISH_PEER_ROSTER", "SPIRE_BUNDLE_ENDPOINT"):
        monkeypatch.delenv(k, raising=False)
    persona = rcb.operator_persona
    monkeypatch.setattr(rcb, "operator_persona", lambda stored, admin: {**persona(stored, admin),
                                                                        "display_name": "Example Frame"})
    return teg


async def test_the_posture_states_the_tegs_gates_and_the_public_configuration_the_same(card_env):
    assert POSTURE_KEYS[-3:] == tg.GATE_KEYS
    posture = await posture_fields()
    assert {k: posture[k] for k in tg.GATE_KEYS} == STATED
    from agentvault_registry.main import app
    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/v1/public/registry-config")
    config = await route.endpoint()
    config = json.loads(config.body) if hasattr(config, "body") else json.loads(json.dumps(config, default=str))
    assert {k: config[k] for k in tg.GATE_KEYS} == STATED


async def test_the_newest_card_signs_them_and_the_frozen_card_is_unchanged(card_env):
    card = json.loads(json.dumps(await rcb.build_registry_card(_Db(), sign=False, version="0.7"), default=str))
    assert {k: card["posture"][k] for k in tg.GATE_KEYS} == STATED and "posture" in signed_paths_for(card)
    frozen = await rcb.build_registry_card(_Db(), sign=False)
    assert "posture" not in frozen


def test_a_changed_gate_turns_the_newest_tag_and_not_the_frozen_one(card_env):
    app = FastAPI()
    app.include_router(rc.router)

    async def _db():
        yield _Db()
    app.dependency_overrides[get_db] = _db
    rc._CARD_CACHE.clear()
    c = TestClient(app)
    newest, frozen = (c.get("/.well-known/registry-card.json?version=0.7").headers["etag"],
                      c.get("/.well-known/registry-card.json").headers["etag"])
    card_env.answer = {**STATED, "ledger_gate_mode": "shadow"}
    tg._reset_for_tests()
    after = c.get("/.well-known/registry-card.json?version=0.7", headers={"If-None-Match": newest})
    assert after.status_code == 200 and after.json()["posture"]["ledger_gate_mode"] == "shadow"
    assert c.get("/.well-known/registry-card.json", headers={"If-None-Match": frozen}).status_code == 304
    rc._CARD_CACHE.clear()
