"""V0680 80-AU2: the WebSocket welcome's frames are the same rows GET /api/auditor/frames serves.

After 80-AU filed Rosa and Nila under PROD, the public dashboard showed TPSA-1 ✗ with ROSA ✗ and NILA ✗ (his screenshot, 2026-11-30).
The page keeps the welcome's frame list in place of the one it fetched (stores/wsStore.ts, on "connected"), and the welcome's rows were
{id, name, mode, currency}: public_only was gone, so the seal tried to verify the chains of two public-only frames this host never signs
(§MTLSHOPS (a)), found none, and marked them, and the badge, failed. The page already shows a public-only frame with a neutral
"own auditor" mark and leaves it out of the badge's verdict; it needs the row to say so. One row shape (`_frame_row`) now serves both.
RED on master: the welcome's rows carry no public_only.
    cd Agents/TheAuditor && python -m pytest tests/test_welcome_frames_are_the_frames_rows.py -q
"""
import asyncio
import importlib
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE = os.getenv("AUDITOR_TREE") or HERE


def _purge():
    for name in [n for n in sys.modules if n == "src" or n.startswith("src.")]:
        del sys.modules[name]


FRAMES = [
    {"mode": "prod", "id": "eu", "name": "EU", "currency": "ECU", "url": "http://eu-event-store:8200", "key": "k",
     "dsn": "postgresql://ro:x@eu-es-db:5432/events", "registry_url": "https://eu.example.org"},
    {"mode": "sandbox", "id": "rosa", "name": "Rosa Regulator", "currency": "RRU", "url": "https://rosa-es.example.org",
     "public_only": True, "registry_url": "https://rosa.example.org"},
]


@pytest.fixture()
def main(tmp_path, monkeypatch):
    _purge()
    for k in list(os.environ):
        if (k.endswith("_EVENT_STORE_URL") or k.endswith("_ES_DSN") or k.endswith("_REG_DSN")
                or (k.startswith("AUDITOR_") and k != "AUDITOR_TREE")):
            monkeypatch.delenv(k, raising=False)
    (tmp_path / "frames").mkdir()
    (tmp_path / "frames" / "frames.json").write_text(json.dumps(FRAMES))
    (tmp_path / "frame_statements.json").write_text(json.dumps({"eu": "production", "rosa": "production"}))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FRONTEND_DIR", os.path.join(TREE, "frontend"))
    monkeypatch.setenv("AUDITOR_SOLO", "true")
    monkeypatch.setenv("AUDITOR_EXTRA_FRAMES_FILE", str(tmp_path / "frames" / "frames.json"))
    monkeypatch.syspath_prepend(TREE)
    return importlib.import_module("src.auditor.main")


def _welcome(main):
    from starlette.testclient import TestClient
    with TestClient(main.app).websocket_connect("/ws") as ws:
        return ws.receive_json()


def test_red_the_welcome_carries_the_frames_rows_whole(main):
    msg = _welcome(main)
    assert msg["type"] == "connected"
    rows = asyncio.run(main.api_frames(mode=None))
    assert msg["frames"] == rows, "the page keeps the welcome's list: it must be the same rows the frames route serves"
    rosa = next(r for r in msg["frames"] if r["id"] == "rosa")
    assert (rosa["mode"], rosa["public_only"]) == ("prod", True), "a public-only frame says so, or the seal judges a chain it never signs"


def test_control_a_frame_this_host_signs_is_not_public_only(main):
    eu = next(r for r in _welcome(main)["frames"] if r["id"] == "eu")
    assert (eu["mode"], eu["public_only"]) == ("prod", False)
