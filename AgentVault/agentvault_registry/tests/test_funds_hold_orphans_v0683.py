"""V0683 83-FE: the funds hold's orphan sweep (services/funds_hold.release_orphans), no database.

- The mark a registry puts on the holds it places at the TEG (placed_by) is made from its own identity, the one it signs
  its card as (its trust domain and its federation name): two registries left on the default base URL carry different
  marks, and a registry whose base URL changes keeps its mark (so its sweep still knows its holds).
- A hold the TEG keeps that has no record here and names no placer is left to a person and reported once, not at every
  pass of the sweep.

RED on 4fc4669c5: the mark came from the base URL alone; an orphan naming no placer was reported at every pass.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from agentvault_registry.config import settings
from agentvault_registry.services import funds_hold as fh


def _mark(monkeypatch, trust_domain, name, base="http://localhost:8000"):
    monkeypatch.setattr(settings, "BASE_URL", base)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", trust_domain)
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", name)
    return fh.placer_tag()


def test_the_placer_mark_is_the_registrys_own_identity_not_its_base_url(monkeypatch):
    eu, asia = _mark(monkeypatch, "eu.example", "eu"), _mark(monkeypatch, "asia.example", "asia")
    assert eu != asia, "two registries left on the default base URL carry different marks"
    assert _mark(monkeypatch, "eu.example", "eu-op") != eu, "another registry of the same trust domain has its own"
    assert _mark(monkeypatch, "eu.example", "eu", base="https://eu.example") == eu, "a new base URL keeps the mark"
    assert eu.startswith("reg-") and len(eu) == 20, eu


class _Scalars:
    def all(self):
        return []


class _Res:
    def scalars(self):
        return _Scalars()


class _Db:
    """No hold is recorded here."""

    async def execute(self, *a, **k):
        return _Res()


async def test_an_orphan_that_names_no_placer_is_reported_once(monkeypatch, caplog):
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    listed = [{"hold_id": "fh_untagged_00001", "act_id": "fhp_lost-0009", "placed_at": old, "placed_by": None,
               "active": True},
              {"hold_id": "fh_another_000001", "act_id": "fhp_lost-0010", "placed_at": old,
               "placed_by": "reg-0000ffff0000ffff", "active": True}]
    calls = []

    async def teg(method, path, body=None):
        calls.append((method, path))
        return (200, [dict(h) for h in listed]) if method == "GET" else (500, {"detail": "not in this test"})

    monkeypatch.setattr(fh, "_teg", teg)
    monkeypatch.setattr(fh, "_ORPHANS_TOLD", set(), raising=False)
    caplog.set_level(logging.ERROR, logger=fh.logger.name)
    for _ in range(3):
        assert await fh.release_orphans(_Db()) == 0
    told = [r.getMessage() for r in caplog.records if "names no placer" in r.getMessage()]
    assert len(told) == 1 and "fh_untagged_00001" in told[0], told
    assert [c for c in calls if c[0] != "GET"] == [], "neither hold is released by this registry"
    assert len([c for c in calls if c[0] == "GET"]) == 3, "each pass read the list"
