"""V0677 77-A7 review fixes (order gwo_c8e0a15a562dcb8d88a68305; DESIGN_2026-11-25_AGREED_TESTS.md, part A7): what an agreement may hold is said
in a 422, never raised as a 500, and the kinds a poster may name are stated in the public configuration.

The review of A7's first pass found, beside the SDK's and chat_link's own holes, two shapes A1's check_agreement (services/acceptance.py) let
through to an exception, both reachable from POST /api/v1/acceptance and so from the agreeAcceptanceTest tool:
  * a kind that is no string (["attested"], an object): `kind in CHECKER_OF_KIND` raised TypeError (unhashable), a 500;
  * a value canonical JSON does not carry (a floating-point number, an integer past 2^53 - 1, a key that is not ASCII) in the params or the
    checker: agree's canonical size check raised ReceiptError, a 500 (77-A2's hand-in named it as found).
And chat_link's pre-check (stack scripts/sessions/chat_link.py v2.31) could not tell which kinds a registry has opened, so a kind not open there
was refused only after the order was posted and its bounty escrowed: registry-config now states them as `guild_acceptance_kinds`, read from
KINDS_OPEN (the constant check_agreement refuses on), none while GUILD_ACCEPTANCE_MODE is off.
RED before: the TypeError, the agreement passing check_agreement, and registry-config naming no such field.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.services import acceptance as acc

ATTEST = {"kind": "attested", "checker": {"kind": "agent", "did": "did:theprotocol:6f1e3c2a-9b8d-4e7f-a1c2-b3d4e5f60718"},
          "verdict_within_hours": 48}


@pytest.mark.parametrize("kind", [["attested"], {"attested": 1}, 7, None, True])
def test_a_kind_that_is_no_string_is_refused_never_a_type_error(kind):
    problems = acc.check_agreement({**ATTEST, "kind": kind})
    assert any(p.startswith("kind: one of schema, hash_match, ci, attested") for p in problems), problems


@pytest.mark.parametrize("doc,words", [
    ({**ATTEST, "params": {"weight": 0.5}}, '$.params.weight: a floating-point number; write a fraction as a decimal string such as "0.05"'),
    ({**ATTEST, "params": {"rows": [1, 2 ** 60]}}, "$.params.rows[1]: an integer past 2^53 - 1; write it as a decimal string"),
    ({**ATTEST, "params": {"größe": 1}}, "$.params: keys are ASCII strings"),
])
def test_a_value_canonical_json_does_not_carry_is_refused_never_a_500(doc, words):
    problems = acc.check_agreement(doc)
    assert problems == [f"the agreement has no canonical JSON form ({words}), and the registry records and digests it in that form"], problems
    with pytest.raises(acc.qr.ReceiptError):           # what agree's size check raised on it before (a 500)
        acc.qr.canonical(acc.normalized(doc, {"rail": "guild_work_order", "ref": "gwo_x", "seq": None, "spec_digest": "sha256:" + "0" * 64}))


def test_a_sound_agreement_is_still_taken():
    assert acc.check_agreement(ATTEST) == []
    assert acc.check_agreement({**ATTEST, "params": {"rows": 2 ** 53 - 1, "note": "fünf"}}) == []


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("mode,served", [("on", True), ("shadow", True), ("off", False), ("", False)])
def test_registry_config_states_the_kinds_a_poster_may_name_now(registry_config, monkeypatch, mode, served):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", mode)
    assert registry_config()["guild_acceptance_kinds"] == (list(acc.KINDS_OPEN) if served else [])
    monkeypatch.setattr(acc, "KINDS_OPEN", ("schema", "hash_match", "attested"))      # a kind opening (77-A2, 77-A3) needs no second edit
    assert registry_config()["guild_acceptance_kinds"] == (["schema", "hash_match", "attested"] if served else [])
