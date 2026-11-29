"""V0674 74-X3 (order gwo_0812d4e527c93ccb0790e005; DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.3, decided 2026-11-21 21:37Z): the
Directory read path takes SEVERAL indexes and shows their union; silence is never a deletion.

Pinned (the order's list): `DIRECTORY_MTLS_URLS` names several indexes (the single `DIRECTORY_MTLS_URL` stays the one-index form); every card is
verified here as before; the verified rows are unioned by identity (the registry's name, its trust domain and the card's key id); a card one
index lacks and another serves is shown (verified, the lacking index noted); a registry one index is silent about stays shown; two verified cards
for one registry: the later `signed_at` wins and the row says the indexes disagree, naming the other card; an index that fails is named and the
others still answer; only when every index fails is the read unavailable, each named. One index reads as before (the V0663 tests pass unchanged).

RED before: one index only (`DIRECTORY_MTLS_URLS` unread, no union, no `indexes`).
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.services import directory_registries as dr
from tests.test_directory_registries_v0663 import ASIA, EU, FakeRedis, _card, _row

EU_URL, ASIA_URL = "https://eu.example.org", "https://asia.example.org"
KEYS = {EU_URL: [EU.jwk()], ASIA_URL: [ASIA.jwk()]}
IDX_A, IDX_B = "https://index-a.example.org:8443", "https://index-b.example.org:8443"


def eu_card(etag="e1"):
    return EU.sign(_card("eu-registry", "eu.theprotocol.cloud", EU_URL, etag=etag))


def asia_card(etag="a1"):
    return ASIA.sign(_card("asia-registry", "asia.theprotocol.cloud", ASIA_URL, etag=etag))


def read(answers, *, keys=KEYS):
    """answers: {index url: [rows] or an IndexUnavailable reason (str)}, asked through the real read path."""
    async def index_registries(url=None):
        a = answers[url]
        if isinstance(a, str):
            raise dr.IndexUnavailable(a)
        return a

    async def fetch_jwks(origin):
        k = keys.get(origin)
        if k is None:
            raise dr.JwksUnavailable("http_404")
        return {"keys": k}
    return asyncio.run(dr.read_indexes(urls=list(answers), peers=[], own_public_url="https://here.example.org", redis=FakeRedis(),
                                       fetch_jwks=fetch_jwks, index_registries=index_registries))


def by_name(out):
    return {(r["name"] or r["index"]["name"]): r for r in out["registries"]}


def test_several_indexes_are_named_by_the_list_and_one_is_the_old_form(monkeypatch):
    monkeypatch.delenv("DIRECTORY_MTLS_URL", raising=False)
    monkeypatch.setenv("DIRECTORY_MTLS_URLS", f"{IDX_A}/, {IDX_B}  {IDX_A}")
    assert dr.index_urls() == [IDX_A, IDX_B] and dr.configured()
    monkeypatch.delenv("DIRECTORY_MTLS_URLS")
    monkeypatch.setenv("DIRECTORY_MTLS_URL", IDX_A)
    assert dr.index_urls() == [IDX_A] and dr.configured()
    monkeypatch.setenv("DIRECTORY_MTLS_URL", "")
    assert dr.index_urls() == [] and not dr.configured()


def test_the_union_shows_what_either_index_serves_and_silence_is_never_a_deletion():
    out = read({IDX_A: [_row(eu_card())], IDX_B: [_row(asia_card())]})
    rows = by_name(out)
    assert sorted(rows) == ["asia-registry", "eu-registry"] and all(r["verified"] for r in rows.values())
    assert rows["eu-registry"]["indexes"] == ["index-a.example.org"] and rows["asia-registry"]["indexes"] == ["index-b.example.org"]
    assert [(i["index"], i["answered"], i["registries"]) for i in out["indexes"]] == [
        ("index-a.example.org", True, 1), ("index-b.example.org", True, 1)]


def test_a_card_one_index_lacks_and_another_serves_is_shown_verified_with_the_lacking_index_noted():
    lacking = _row(None, name="eu-registry", url=EU_URL)                   # index B lists the registry, without a card
    lacking["trustDomain"] = "eu.theprotocol.cloud"
    out = read({IDX_A: [lacking], IDX_B: [_row(eu_card())]})
    (row,) = out["registries"]
    assert row["verified"] is True and row["indexes"] == ["index-b.example.org"]
    assert row["listed_without_card_by"] == ["index-a.example.org"]
    assert out["counts"]["verified"] == 1 and out["counts"]["unverified"] == 0


def test_the_same_card_from_two_indexes_is_one_row_naming_both():
    card = eu_card()
    out = read({IDX_A: [_row(card)], IDX_B: [_row(card)]})
    (row,) = out["registries"]
    assert row["indexes"] == ["index-a.example.org", "index-b.example.org"] and row["indexes_disagree"] is False


def test_two_verified_cards_for_one_registry_the_later_wins_and_the_disagreement_is_marked():
    older, newer = eu_card("e-old"), eu_card("e-new")                     # signed in this order: newer's signed_at is later
    out = read({IDX_A: [_row(newer)], IDX_B: [_row(older)]})
    (row,) = out["registries"]
    assert row["card_etag"] == "e-new" and row["indexes_disagree"] is True
    assert row["other_cards"] == [{"index": "index-b.example.org", "card_etag": "e-old", "signed_at": older["signature"]["signed_at"]}]
    out = read({IDX_A: [_row(older)], IDX_B: [_row(newer)]})               # the order of the indexes does not decide
    assert out["registries"][0]["card_etag"] == "e-new"


def test_an_index_that_fails_is_named_and_the_others_still_answer():
    out = read({IDX_A: "the federated index is unreachable", IDX_B: [_row(eu_card())]})
    assert [r["name"] for r in out["registries"]] == ["eu-registry"]
    a, b = out["indexes"]
    assert (a["index"], a["answered"], a["error"]) == ("index-a.example.org", False, "the federated index is unreachable")
    assert (b["answered"], b["error"]) == (True, None)


def test_only_when_every_index_fails_is_the_read_unavailable_each_named():
    with pytest.raises(dr.IndexUnavailable) as e:
        read({IDX_A: "the federated index is unreachable", IDX_B: "the federated index refused the query: boom"})
    assert "index-a.example.org: the federated index is unreachable" in str(e.value) and "index-b.example.org" in str(e.value)
    with pytest.raises(dr.IndexUnavailable) as e:                          # one index: its own reason, as before
        read({IDX_A: "the federated index is unreachable"})
    assert str(e.value) == "the federated index is unreachable"


def test_an_unverified_row_is_kept_as_the_index_said_it():
    forged = _row(eu_card())
    forged["card"] = dict(forged["card"], lifecycle={"card_etag": "tampered"})   # a changed byte: it does not verify
    out = read({IDX_A: [forged], IDX_B: [_row(asia_card())]})
    rows = {r["index"]["name"]: r for r in out["registries"]}
    assert rows["eu-registry"]["verified"] is False and rows["eu-registry"]["indexes"] == ["index-a.example.org"]
    assert rows["asia-registry"]["verified"] is True


# ── the route ────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_route_answers_the_union_and_names_a_broken_index(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from agentvault_registry.routers import public_directory as route

    answers = {IDX_A: "the federated index is unreachable", IDX_B: [_row(eu_card())]}

    async def index_rows(url=None):
        a = answers[url]
        if isinstance(a, str):
            raise dr.IndexUnavailable(a)
        return a

    async def peers(db):
        return []

    async def redis():
        return FakeRedis()

    async def fetch_jwks(origin):
        return {"keys": KEYS[origin]}
    monkeypatch.setattr(dr, "index_registries", index_rows)
    monkeypatch.setattr(dr, "load_peers", peers)
    monkeypatch.setattr(dr, "redis_handle", redis)
    monkeypatch.setattr(dr, "fetch_jwks", fetch_jwks)
    monkeypatch.setenv("DIRECTORY_MTLS_URLS", f"{IDX_A},{IDX_B}")
    monkeypatch.setenv("DIRECTORY_MTLS_URL", IDX_A)
    app = FastAPI()
    app.include_router(route.router)
    from agentvault_registry import database

    async def _db():
        class _S:
            async def rollback(self):
                return None
        yield _S()
    app.dependency_overrides[database.get_db] = _db

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://r.example") as c:
            return await c.get("/api/v1/public/directory/registries")
    resp = asyncio.run(go())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [r["name"] for r in body["registries"]] == ["eu-registry"]
    assert [(i["index"], i["answered"]) for i in body["indexes"]] == [("index-a.example.org", False), ("index-b.example.org", True)]
