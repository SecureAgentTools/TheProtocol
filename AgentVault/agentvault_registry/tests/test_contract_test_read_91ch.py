"""V0691 91-CH: who reads a contract's agreed test, without a database (services/contract_test_read.py).

The host checker's signed request (its bytes are pinned here and, word for word, in the stack's scripts/codecheck), the names an agreement
gives, the trim of a copy that would be too large, and that the two read tools carry the caller's sign-in.
"""
from __future__ import annotations

import base64
import datetime as dt
import json

import pytest

from agentvault_registry.services import contract_test_read as tests
from agentvault_registry.services import contract_views
from agentvault_registry.services import quantum_receipts as qr

AT = dt.datetime(2026, 12, 28, 6, 0, 0, tzinfo=dt.timezone.utc)
# the checker's key of this vector: 32 bytes 0x01..0x20; the same constant and the same value stand in the stack's test of the script
SEED = bytes(range(1, 33))
PINNED = ("eyJhdCI6IjIwMjYtMTItMjhUMDY6MDA6MDBaIiwicmFpbCI6ImNvbnRyYWN0X21pbGVzdG9uZSIsInJlZiI6ImN0cl92ZWN0b3IiLCJyZWdpc3RyeSI6InZl"
          "Y3Rvci1yZWdpc3RyeSIsInNlcSI6Miwic2lnbmF0dXJlIjp7ImFsZ29yaXRobSI6IkVkMjU1MTkiLCJwdWJsaWNfa2V5Ijp7ImNydiI6IkVkMjU1MTkiLCJr"
          "dHkiOiJPS1AiLCJ4IjoiZWJWV0xvX21WUGxBZUxFUzZLbUxwNUFmaFRybWxiN1g0T09SQzYwRWxtUSJ9LCJ2YWx1ZSI6InNRWVFkYlRhSlBCanpILTVxaTl6"
          "XzlwX05vOFBmSU1ONlB2Ny1NSWRLb1BDQngtUmNTVEZPcFAydnF6OE1zTkhiVXJMeDJiZ0J0ZDlJb1Raa0RLcEF3In0sInR5cGUiOiJ0aGVwcm90b2NvbC5h"
          "Y2NlcHRhbmNlLXJlYWQvMSJ9")


def _key(seed: bytes = SEED):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.from_private_bytes(seed)


@pytest.fixture
def checker(monkeypatch):
    from cryptography.hazmat.primitives import serialization
    key = _key()
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setenv("CODE_CHANGES_CHECKER_PUBLIC_KEY", base64.b64encode(raw).decode())
    return key


def _proof(key, **over):
    args = dict(rail="contract_milestone", ref="ctr_vector", seq=2, registry="vector-registry", at=AT)
    args.update(over)
    return tests.checker_proof(key, **args)


def _holds(value, *, ref="ctr_vector", seq=2, registry="vector-registry", now=AT):
    return tests.checker_proof_holds(value, rail="contract_milestone", ref=ref, seq=seq, registry=registry, now=now)


def test_the_requests_bytes_are_pinned():
    assert _proof(_key()) == PINNED


def test_the_checkers_request_holds_for_its_work_registry_and_five_minutes(checker):
    value = _proof(checker)
    assert _holds(value)
    assert _holds(value, now=AT + dt.timedelta(seconds=tests.PROOF_SECONDS))
    assert _holds(value, now=AT - dt.timedelta(seconds=tests.PROOF_AHEAD))
    assert not _holds(value, now=AT + dt.timedelta(seconds=tests.PROOF_SECONDS + 1))
    assert not _holds(value, now=AT - dt.timedelta(seconds=tests.PROOF_AHEAD + 1))
    assert not _holds(value, ref="ctr_other")
    assert not _holds(value, seq=1)
    assert not _holds(value, registry="another-registry")


def test_a_request_signed_by_another_key_or_changed_does_not_hold(checker):
    assert not _holds(_proof(_key(bytes(range(2, 34)))))
    doc = json.loads(base64.urlsafe_b64decode(_proof(checker) + "=="))
    doc["seq"] = 3
    changed = base64.urlsafe_b64encode(qr.canonical(doc)).decode().rstrip("=")
    assert not _holds(changed, seq=3)
    assert not _holds(None) and not _holds("") and not _holds("not-base64-!!") and not _holds("x" * 5000)
    assert not _holds(base64.urlsafe_b64encode(b'{"type": 1}').decode())


def test_without_a_checker_key_no_request_holds(monkeypatch):
    monkeypatch.delenv("CODE_CHANGES_CHECKER_PUBLIC_KEY", raising=False)
    assert not _holds(_proof(_key()))


def test_the_names_an_agreement_gives():
    assert tests.named_in(None) == set() and tests.named_in({"agreement": None}) == set()
    assert tests.named_in({"agreement": {"checker": {"kind": "agent", "did": "did:a:att"}}}) == {"did:a:att"}
    assert tests.named_in({"agreement": {"checker": {"kind": "witnesses"}, "params": {"k": 2, "witnesses": ["did:a:w1", "did:a:w2"]}}}) == {
        "did:a:w1", "did:a:w2"}
    assert tests.named_in({"agreement": {"checker": {"kind": "registry"}}}) == set()
    assert tests.named_in({"agreement": {"verifier": "did:a:v", "participants": {"did:a:p": {"kty": "OKP"}}}}) == {"did:a:v", "did:a:p"}


def test_a_copy_too_large_keeps_the_agreement_and_leaves_the_verdicts_at_home():
    big = "x" * (contract_views.AGREED_MAX_BYTES // 2)
    view = {"events": [], "terms": {"note": "t"}, "parts": [{"seq": 1, "deliverable": {"text": "d"}, "terms": None,
                                                              "test": {"agreement": {"a": "kept"}, "verdicts": [{"v": big}, {"v": big}]}}]}
    out = contract_views._fitted(view)
    part = out["parts"][0]
    assert part["test"]["agreement"] == {"a": "kept"} and part["test"]["verdicts"] == [] and part["test"]["verdicts_at_home"] is True
    assert part["deliverable"] == {"text": "d"} and out["terms"] == {"note": "t"}, "nothing else had to go"


async def test_the_two_read_tools_carry_the_callers_sign_in(monkeypatch):
    from agentvault_registry.mcp import tools_acceptance, tools_quantum
    from agentvault_registry.mcp.auth_bridge import set_mcp_bearer
    seen = []

    async def call(method, path, *, token=None, body=None, params=None):
        seen.append((path, token))
        return {"ok": True}

    async def get(path, params=None, token=None):
        seen.append((path, token))
        return {"ok": True}
    monkeypatch.setattr(tools_acceptance, "_call", call)
    monkeypatch.setattr(tools_quantum, "_get", get)
    set_mcp_bearer("the-clients-token")
    try:
        await tools_acceptance.get_acceptance_test("ctr_abcd", "contract_milestone", 1)
        await tools_quantum.get_quantum_acceptance("contract_milestone", "ctr_abcd", 1)
        await tools_acceptance.get_acceptance_test("ctr_abcd", "contract_milestone", 1, agent_jwt="an-agent")
        await tools_quantum.get_quantum_acceptance("contract_milestone", "ctr_abcd", 1, agent_jwt="an-agent")
    finally:
        set_mcp_bearer(None)
    assert [t for _p, t in seen] == ["the-clients-token", "the-clients-token", "an-agent", "an-agent"]


def test_both_read_tools_declare_the_optional_sign_in():
    from agentvault_registry.mcp.tools_acceptance import ACCEPTANCE_PUBLIC_TOOL_SCHEMAS
    from agentvault_registry.mcp.tools_quantum import QUANTUM_TOOL_SCHEMAS
    for name, schemas in (("theprotocol_getAcceptanceTest", ACCEPTANCE_PUBLIC_TOOL_SCHEMAS),
                          ("theprotocol_getQuantumAcceptance", QUANTUM_TOOL_SCHEMAS)):
        props = next(s for s in schemas if s["name"] == name)["inputSchema"]
        assert "agent_jwt" in props["properties"] and "agent_jwt" not in props["required"], name


async def test_a_caller_without_a_sign_in_that_holds_reads_as_nobody():
    from agentvault_registry.routers.acceptance import contract_test_reader
    for header in (None, "", "Basic abc", "Bearer", "Bearer not-a-token"):
        assert await contract_test_reader(authorization=header, db=None) is None, header
