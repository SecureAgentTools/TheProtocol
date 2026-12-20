"""V0680 79-RB: the settlement marker, and where every gate sits on the money path (DESIGN_2026-11-29_MORE_REGULATED_ACTS.md sections 2.1,
2.2 and 6; the lead's picks).

The marker: this registry's own HMAC over a request's Idempotency-Key and the SHA-256 of its exact body, under a key derived from
API_KEY_SECRET (refused by shape, never logged), compared in constant time. A forged marker, or one replayed on another key or another body, is
no marker, so that request is checked as a commitment (and parks where the act is declared: test_regulated_transfers_v0680_db). /teg/send carries a
true marker on to the inner route, made again over the inner body.

The sites (source pins, read from the functions' own code): the FX check sits right before each of the five FX dispatches of the
cross-registry route; the route checks the cross-registry act only when the request does not settle an earlier commitment; the A2A
authorization checks its commitment before it reads the payer's balance, and the Guild award before it writes the award; every settlement of
an earlier commitment (the A2A settle both ways, the Guild's settle and dispute payouts, the held payout's replay) sends the marker.
"""
from __future__ import annotations

import ast
import hashlib
import inspect
import json
import logging
import textwrap
from types import SimpleNamespace

import pytest

from agentvault_registry.services import regulated_transfers as rt

SECRET = "s" * 40


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("API_KEY_SECRET", SECRET)
    monkeypatch.setattr(rt, "_refusal_logged", False)


def _req(body: bytes, headers: dict):
    async def _body():
        return body
    return SimpleNamespace(headers={k: v for k, v in headers.items()}, body=_body)


# ---- the marker ---------------------------------------------------------------------------------------------------------------------

def test_a_settlement_request_carries_a_marker_over_its_own_key_and_exact_body():
    body, headers = rt.settlement_request({"receiver_did": "did:x", "amount": "5"}, "guild-o1-xfsettle")
    assert json.loads(body) == {"receiver_did": "did:x", "amount": "5"} and headers["Idempotency-Key"] == "guild-o1-xfsettle"
    m = headers[rt.MARKER_HEADER]
    assert rt.marker_settles(m, "guild-o1-xfsettle", body)
    assert SECRET not in m and len(m) == 64


@pytest.mark.parametrize("case", ["forged", "another_key", "another_body", "absent", "no_key"])
def test_a_forged_or_replayed_marker_is_no_marker(case):
    body, headers = rt.settlement_request({"receiver_did": "did:x", "amount": "5"}, "k-1")
    m, key = headers[rt.MARKER_HEADER], "k-1"
    if case == "forged":
        m = hashlib.sha256(b"guess").hexdigest()
    elif case == "another_key":
        key = "k-2"                                                     # the marker replayed on another request's key
    elif case == "another_body":
        body = body.replace(b'"5"', b'"500"')                           # the marker replayed on another amount
    elif case == "absent":
        m = None
    else:
        key = None
    assert rt.marker_settles(m, key, body) is False


@pytest.mark.parametrize("secret", ["", "short", "x" * 31, "change-me-" + "y" * 40, "an-example-secret-" + "z" * 30])
def test_a_secret_refused_by_shape_makes_and_accepts_no_marker(monkeypatch, caplog, secret):
    monkeypatch.setenv("API_KEY_SECRET", secret)
    with caplog.at_level(logging.ERROR):
        body, headers = rt.settlement_request({"a": 1}, "k-1")
    assert rt.MARKER_HEADER not in headers
    assert rt.marker_settles(hashlib.sha256(b"x").hexdigest(), "k-1", body) is False
    if secret:
        assert secret not in caplog.text, "the secret is never logged"


def test_the_marker_is_compared_in_constant_time():
    assert "hmac.compare_digest" in inspect.getsource(rt.marker_settles)


async def test_request_settles_reads_the_marker_against_the_request_itself(caplog):
    body, headers = rt.settlement_request({"receiver_did": "did:x", "amount": "5"}, "k-1")
    assert await rt.request_settles(_req(body, headers), "k-1") is True
    with caplog.at_level(logging.WARNING):
        assert await rt.request_settles(_req(body + b" ", headers), "k-1") is False      # one byte more
    assert "does not match its request" in caplog.text and headers[rt.MARKER_HEADER] not in caplog.text
    assert await rt.request_settles(_req(body, {"Idempotency-Key": "k-1"}), "k-1") is False


# ---- /teg/send carries a true marker on, made again over the inner body ---------------------------------------------------------------

class _SelfCall:
    is_closed = False

    def __init__(self):
        self.calls = []

    async def post(self, url, json=None, headers=None, content=None):
        import httpx
        self.calls.append({"url": url, "json": json, "content": content, "headers": dict(headers or {})})
        return httpx.Response(200, json={"status": "completed", "transaction_id": "t-1"})


def _smart_send(monkeypatch, outer_headers, outer_body):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import teg_send
    from agentvault_registry.routers.utils import get_current_agent       # the one smart_send depends on
    selfcall = _SelfCall()
    monkeypatch.setattr(teg_send, "_get_send_client", lambda: selfcall)

    async def _route(db, **kw):
        return SimpleNamespace(method="2pc", endpoint="/api/v1/teg/cross-registry-transfer?backend=2pc",
                               body={"receiver_did": kw["receiver_did"], "amount": kw["amount"], "message": ""},
                               target_registry="far", currency_sent="ECU", currency_received="ECU", currency_source="card",
                               notes=[], refusal_detail=None)
    monkeypatch.setattr(teg_send, "derive_route", _route)
    app = FastAPI()
    app.include_router(teg_send.router)

    async def _db():
        yield None
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_agent] = lambda: SimpleNamespace(id=1, did="did:theprotocol:sender-0001")
    r = TestClient(app, raise_server_exceptions=False).post("/api/v1/teg/send", content=outer_body,
                                                           headers={"Authorization": "Bearer agent-jwt", **outer_headers})
    return r, selfcall


def test_the_smart_send_carries_a_true_marker_on_made_again_over_the_inner_body(monkeypatch):
    payload = {"receiver_did": "did:theprotocol:receiver-0002", "amount": "1.5"}
    body, headers = rt.settlement_request(payload, "a2a-settle-1")
    r, selfcall = _smart_send(monkeypatch, headers, body)
    assert r.status_code == 200, r.text[:300]
    (call,) = selfcall.calls
    assert call["content"] is not None and call["json"] is None
    assert rt.marker_settles(call["headers"][rt.MARKER_HEADER], "a2a-settle-1", call["content"]), "a marker over the inner body"
    assert call["headers"][rt.MARKER_HEADER] != headers[rt.MARKER_HEADER], "made again, never passed on as it came"


def test_the_smart_send_passes_on_no_marker_for_a_forged_one(monkeypatch):
    payload = {"receiver_did": "did:theprotocol:receiver-0002", "amount": "1.5"}
    body, headers = rt.settlement_request(payload, "a2a-settle-1")
    headers[rt.MARKER_HEADER] = hashlib.sha256(b"forged").hexdigest()
    r, selfcall = _smart_send(monkeypatch, headers, body)
    (call,) = selfcall.calls
    assert rt.MARKER_HEADER not in call["headers"] and call["json"] is not None, "checked as a commitment at the inner route"


# ---- where each gate sits ------------------------------------------------------------------------------------------------------------

def _src(fn) -> str:
    return textwrap.dedent(inspect.getsource(fn))


def test_the_fx_check_sits_right_before_each_of_the_five_fx_dispatches():
    from agentvault_registry.routers import teg_integration as ti
    lines = _src(ti._cross_registry_transfer_run).split("\n")
    marks = [i for i, ln in enumerate(lines) if ln.strip() == "attempt.mark_dispatched()"]
    fx_marks = [i for i in marks if any(f in lines[i + 1] for f in ("_fx_route_origin(", "_fx_route_origin_reserve(", "_fx_cross_currency_swap("))]
    assert len(fx_marks) == 5, fx_marks
    for i in fx_marks:
        assert lines[i - 1].strip().startswith("await _rt_fx(db, request"), lines[i - 1]
    for i in set(marks) - set(fx_marks):                                 # the same-currency dispatches are not FX
        assert "_rt_fx" not in lines[i - 1]


def test_the_route_checks_the_cross_registry_act_only_for_a_request_that_settles_nothing():
    from agentvault_registry.routers import teg_integration as ti
    src = _src(ti.cross_registry_transfer)
    a, b, c = src.index("request_settles(request, idempotency_key)"), src.index("if not _settles:"), src.index("_rt.check_cross_registry(")
    assert src.index("_rt.mark_settles(request, _settles)") < b, "the FX dispatches read the same answer"
    assert a < b < c < src.index("begin_attempt(")
    assert "_juris.check_jurisdiction(" not in src, "the feature is read inside check_cross_registry, once"


def test_the_a2a_authorization_checks_its_commitment_before_it_reads_the_purse():
    from agentvault_registry.routers import a2a_payment as ap
    src = _src(ap.authorize_payment)
    assert src.index("_rt.check_commitment(") < src.index("_get_agent_balance(purse_agent)")


def test_the_guild_award_checks_its_commitment_before_it_writes_the_award():
    from agentvault_registry.routers import guild
    src = _src(guild._award_bid)
    assert src.index("_rt.check_commitment(") < src.index("SET status='awarded'")
    assert src.index("_rt.check_commitment(") > src.index('if bid["home_registry_url"]:'), "a local bid is never checked"


@pytest.mark.parametrize("module, needle", [("a2a_payment", "/api/v1/teg/cross-registry-transfer"), ("a2a_payment", "/api/v1/teg/send"),
                                            ("guild", "-xfsettle"), ("guild", "-xfdispute"), ("org_commission", "cross-registry-transfer")])
def test_every_settlement_of_an_earlier_commitment_sends_the_marker(module, needle):
    import importlib
    src = inspect.getsource(importlib.import_module(f"agentvault_registry.routers.{module}"))
    tree = ast.parse(src)
    lines = src.split("\n")
    hits = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "post":
            seg = ast.get_source_segment(src, node) or ""
            near = "\n".join(lines[max(0, node.lineno - 6): node.end_lineno])      # the call and the lines that build its request
            if needle in near and "localhost:8000" in near:
                hits += 1
                kws = {k.arg for k in node.keywords}
                assert "content" in kws and "json" not in kws, seg[:200]
                assert "settlement_request(" in near, seg[:200]
    assert hits >= 1, f"no settlement post near {needle} in {module}"


# ---- the names outside the gate: the card schemas and the console's lists ----------------------------------------------------------------

def _root():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"


@pytest.mark.parametrize("rel", ["static_schemas/registry_card_v0.6.schema.json", "static_schemas/registry_card_v0.7.schema.json",
                                 "static/new_registry_frontend/src/assets/docs/specs/registry-card-v0.6.schema.json"])
def test_every_card_schema_names_both_acts_in_each_of_its_lists(rel):
    def enums(o):
        if isinstance(o, dict):
            if isinstance(o.get("enum"), list) and "registry.operation" in o["enum"]:
                yield o["enum"]
            for v in o.values():
                yield from enums(v)
        elif isinstance(o, list):
            for v in o:
                yield from enums(v)
    found = list(enums(json.loads((_root() / rel).read_text(encoding="utf-8"))))
    assert len(found) == 2 and all({"fx.conversion", "transfer.cross_registry"} <= set(e) for e in found), found


def test_the_consoles_lists_name_regauths_whole_vocabulary_in_english():
    import re
    from agentvault_registry.services import regulatory_auth as ra
    fe = _root() / "static/new_registry_frontend/src"
    flow = (fe / "services/regulator/issueFlow.ts").read_text(encoding="utf-8")
    listed = re.search(r"export const REG_ACTIONS = \[(.*?)\] as const", flow, re.S).group(1)
    assert set(re.findall(r"'([a-z_.]+)'", listed)) == set(ra.REG_ACTIONS)
    regulation = (fe / "services/registryCard/regulation.ts").read_text(encoding="utf-8")
    assert set(re.findall(r"action: '([a-z_.]+)'", regulation)) == set(ra.REG_ACTIONS)
    en = json.loads((fe / "i18n/locales/en.json").read_text(encoding="utf-8"))
    assert en["registryRegulation"]["action"]["fxConversion"] == "Exchanging currency"
    assert en["registryRegulation"]["action"]["transferCrossRegistry"] == "Transfers to another registry"
    words = (fe / "services/permissionLabel.ts").read_text(encoding="utf-8")
    assert "'fx.conversion': ['regulatedAct.fxConversion'" in words and "'transfer.cross_registry': ['regulatedAct.transferCrossRegistry'" in words
    assert en["regulatedAct"]["fxConversion"] and en["regulatedAct"]["transferCrossRegistry"]
    scope = (fe / "views/AdminJurisdiction.vue").read_text(encoding="utf-8")
    assert "'fx.conversion': 'registry'" in scope and "'transfer.cross_registry': 'registry'" in scope
