"""V0678 78-SP (Guild gwo_503b3baacb0134541ddd14ac): one route and one shape for the microphone's speech pack.

V0677's console (77-M1, services/voice/speechPack.ts) asks GET /api/v1/public/speech-pack for {mode, runtime{path, entry, files},
models{tiny, base}, frame}; the registry (77-M4) served /api/v1/voice/pack in another shape and nothing at the console's route, so
every page that mounts useVoice made a 404 request and the console suite's clean-page rule failed 15 tests (V0677's console proof).

The registry now answers the console's route in the console's shape, from the same pin, 200 always ("off" when the pack is switched
off). The shape is pinned on both sides by ONE vector, src/services/voice/speechPack.contract.json in the console's tree, which the
console's test (speechPack.contract.test.ts) parses with the console's own parser:
  - each of the vector's cases (off, an unknown mode, everything in place, a model not installed, a file changed, nothing installed)
    answers exactly the vector's answer, through the real route;
  - every file an answer names is served by the files route at exactly the URL the console builds (path + name);
  - the registry's own pin, every file in place, answers the vector's `real` answer;
  - /api/v1/voice/pack still answers (the frame kit's frame-speech-pack.py reads the pin from it);
  - main.py mounts the route.
RED on v0677/cut: no route at /api/v1/public/speech-pack.
"""
from __future__ import annotations

import json
import pathlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.routers import voice_pack
from agentvault_registry.services import speech_pack as sp

PKG = pathlib.Path(sp.__file__).resolve().parents[1]
VECTOR = PKG / "static" / "new_registry_frontend" / "src" / "services" / "voice" / "speechPack.contract.json"
ROUTE = "/api/v1/public/speech-pack"


def _vector() -> dict:
    assert VECTOR.is_file(), f"the speech pack's contract vector is missing: {VECTOR}"
    return json.loads(VECTOR.read_text(encoding="utf-8"))


def _app():
    app = FastAPI()
    app.include_router(voice_pack.public_router)
    app.include_router(voice_pack.router)
    return TestClient(app)


@pytest.fixture
def small(tmp_path, monkeypatch):
    v = _vector()["small"]
    files = tuple(sp.PackFile(f["group"], f["path"], f["bytes"], f["sha256"], "https://example.invalid/" + f["path"]) for f in v["files"])
    monkeypatch.setattr(sp, "FILES", files)
    monkeypatch.setattr(sp, "BY_PATH", {f.path: f for f in files})
    monkeypatch.setattr(sp, "VERSION", v["version"])
    monkeypatch.setenv("VOICE_PACK_DIR", str(tmp_path))

    def lay(case):
        monkeypatch.setenv("VOICE_INPUT_MODE", case["voice_input_mode"])
        for f in v["files"]:
            p = tmp_path / f["path"]
            if f["path"] in case["absent"]:
                if p.exists():
                    p.unlink()
                continue
            body = bytearray(f["content"].encode("utf-8"))
            if f["path"] in case["changed"]:
                body[0] ^= 0x01                                   # one bit of one byte, the same size
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(bytes(body))
    return v, lay


@pytest.mark.parametrize("name", [c["name"] for c in _vector()["small"]["cases"]])
def test_each_case_answers_exactly_the_vectors_answer(small, name):
    v, lay = small
    case = next(c for c in v["cases"] if c["name"] == name)
    lay(case)
    r = _app().get(ROUTE)
    assert r.status_code == 200, r.text[:300]
    assert r.json() == case["answer"]
    assert r.headers["cache-control"] == "no-store"


def test_every_file_an_answer_names_is_served_at_the_url_the_console_builds(small):
    v, lay = small
    case = next(c for c in v["cases"] if c["name"] == "device_everything_in_place")
    lay(case)
    c = _app()
    ans = c.get(ROUTE).json()
    contents = {f["path"]: f["content"].encode("utf-8") for f in v["files"]}
    parts = [ans["runtime"], *ans["models"].values()]
    urls = [p["path"] + f["name"] for p in parts for f in p["files"]]
    assert len(urls) == len(v["files"])
    prefix = f"/api/v1/voice/pack/{v['version']}/files/"
    for url in urls:
        assert url.startswith(prefix)
        r = c.get(url)
        assert r.status_code == 200 and r.content == contents[url[len(prefix):]], url


def test_the_registrys_own_pin_answers_the_vectors_real_answer(monkeypatch):
    real = _vector()["real"]
    assert real["version"] == sp.VERSION, "the pin's version moved: write the vector again with its generator"
    monkeypatch.setenv("VOICE_INPUT_MODE", "device")
    monkeypatch.setattr(sp, "state", lambda f, root=None: ("ok", None))
    assert _app().get(ROUTE).json() == real["answer"]


def test_the_kits_route_still_answers(small):
    v, lay = small
    lay(v["cases"][0])
    r = _app().get("/api/v1/voice/pack")
    assert r.status_code == 200 and {"mode", "version", "files_url", "groups"} <= set(r.json())


def test_main_mounts_the_consoles_route():
    src = (PKG / "main.py").read_text(encoding="utf-8")
    assert "app.include_router(voice_pack.public_router)" in src
