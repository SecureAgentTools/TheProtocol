"""D6-291 (V0666 docs package, gwo_3e8149aa1bbcfaab7f7c4300, session-tester): the store never guesses its registry.

_refresh_skip_policies read REGISTRY_URL with the default http://registry-a:8000, a registry of the retired network, so a
store that was not told its registry (every frame and the standalone kit, until their composes said it) dialled that
host every refresh and failed at debug level. Unset now means no fetch, said once at WARNING (the built-in defaults
stand); set, the store asks that registry. Red on master a6c508ce.

Run: python -m pytest tests/test_registry_url_never_guessed.py -q
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.services import projections  # noqa: E402


class _Dialled(Exception):
    pass


def _session_recorder(dialled):
    class _Session:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def get(self, url, **k):
            dialled.append(url)
            raise _Dialled(url)
    return _Session


def test_unset_dials_nothing_and_says_so_once(monkeypatch, caplog):
    import aiohttp
    dialled = []
    monkeypatch.delenv("REGISTRY_URL", raising=False)
    monkeypatch.setattr(aiohttp, "ClientSession", _session_recorder(dialled))
    monkeypatch.setattr(projections, "_registry_url_unset_said", False, raising=False)
    with caplog.at_level(logging.WARNING, logger=projections.logger.name):
        asyncio.run(projections._refresh_skip_policies())
        asyncio.run(projections._refresh_skip_policies())
    assert dialled == []
    said = [r for r in caplog.records if "REGISTRY_URL" in r.getMessage()]
    assert len(said) == 1 and said[0].levelno == logging.WARNING, [r.getMessage() for r in said]


def test_set_asks_that_registry(monkeypatch):
    import aiohttp
    dialled = []
    monkeypatch.setenv("REGISTRY_URL", "http://sbx-beta-registry:8000")
    monkeypatch.setattr(aiohttp, "ClientSession", _session_recorder(dialled))
    asyncio.run(projections._refresh_skip_policies())
    assert dialled == ["http://sbx-beta-registry:8000/api/v1/agents/locations/emission-policies"]


def test_the_retired_registry_is_named_nowhere_in_the_store():
    src = (ROOT / "src").rglob("*.py")
    hits = [str(p) for p in src if "registry-a:8000" in p.read_text()]
    assert hits == [], hits
