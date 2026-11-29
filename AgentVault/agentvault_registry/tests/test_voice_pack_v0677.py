"""V0677 77-M4 (order gwo_468dadc694f63c667d800a3a, DESIGN_2026-11-25_MICROPHONE.md part M4): the speech pack, served from the
registry's own origin, every file pinned.

The design's proof for M4: "a model whose bytes were changed is refused before it loads". Pinned here, through the real routes
(routers/voice_pack.py) on a pin of small files:
  - a pinned file is served with its sha256 as its ETag, immutable; ONE byte changed (same size) and it is refused (409) and the
    manifest says "changed", so no browser ever receives it; restored, it is served again;
  - nothing is served while VOICE_INPUT_MODE is off (or unknown), the manifest still answers (the kit reads the pin from it);
  - a missing file, a path the pin does not name, a path that walks out, another version: 404;
and the REAL pin: 17 files, each with a sha256, every source pinned (a Hugging Face commit, or the npm tarball's sha512 and the member),
the paths Transformers.js reads, the three groups' sizes as measured in 77-M0.

RED before: no services/speech_pack.py, no routers/voice_pack.py.
"""
from __future__ import annotations

import ast
import hashlib
import pathlib
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.routers import voice_pack
from agentvault_registry.services import speech_pack as sp

SRC = pathlib.Path(sp.__file__).resolve().parents[1]
BODY_A = bytes(range(256)) * 64          # 16 KiB
BODY_B = b'{"model_type": "whisper"}'


def _pin(group, path, body):
    return sp.PackFile(group, path, len(body), hashlib.sha256(body).hexdigest(), "https://example.invalid/" + path)


@pytest.fixture
def pack(tmp_path, monkeypatch):
    files = (_pin("runtime", "runtime/ort-wasm-simd-threaded.jsep.wasm", BODY_A),
             _pin("whisper-tiny", "models/onnx-community/whisper-tiny/config.json", BODY_B))
    monkeypatch.setattr(sp, "FILES", files)
    monkeypatch.setattr(sp, "BY_PATH", {f.path: f for f in files})
    monkeypatch.setenv("VOICE_PACK_DIR", str(tmp_path))
    monkeypatch.setenv("VOICE_INPUT_MODE", "device")
    for f, body in zip(files, (BODY_A, BODY_B)):
        p = tmp_path / f.path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
    app = FastAPI()
    app.include_router(voice_pack.router)
    c = TestClient(app)
    c.root = tmp_path
    c.files = files
    return c


def _url(path, version=None):
    return f"/api/v1/voice/pack/{version or sp.VERSION}/files/{path}"


def test_a_pinned_file_is_served_with_its_checksum_and_one_changed_byte_is_refused(pack):
    wasm = pack.files[0]
    r = pack.get(_url(wasm.path))
    assert r.status_code == 200 and r.content == BODY_A, r.text[:200]
    assert r.headers["etag"] == f'"{wasm.sha256}"' and "immutable" in r.headers["cache-control"]
    assert r.headers["content-type"] == "application/wasm"
    changed = bytearray(BODY_A)
    changed[1000] ^= 0x01                                         # one bit of one byte, the same size
    (pack.root / wasm.path).write_bytes(bytes(changed))
    r = pack.get(_url(wasm.path))
    assert r.status_code == 409 and "does not match its pinned checksum" in r.json()["detail"], r.text
    assert BODY_A[:64] not in r.content                          # nothing of the file in the refusal
    m = pack.get("/api/v1/voice/pack").json()
    assert [f["state"] for f in m["groups"]["runtime"]["files"]] == ["changed"] and m["groups"]["runtime"]["installed"] is False
    (pack.root / wasm.path).write_bytes(BODY_A)                    # restored: served again
    assert pack.get(_url(wasm.path)).status_code == 200


def test_a_file_of_another_size_is_refused_without_reading_it(pack):
    cfg = pack.files[1]
    (pack.root / cfg.path).write_bytes(BODY_B + b" ")
    assert pack.get(_url(cfg.path)).status_code == 409


def test_nothing_is_served_while_the_switch_is_off_and_the_manifest_still_answers(pack, monkeypatch):
    for m in ("off", "", "maybe"):
        monkeypatch.setenv("VOICE_INPUT_MODE", m)
        assert pack.get(_url(pack.files[0].path)).status_code == 404
        man = pack.get("/api/v1/voice/pack").json()
        assert man["mode"] == "off" and man["serving"] is False and man["groups"]["runtime"]["installed"] is True
    monkeypatch.setenv("VOICE_INPUT_MODE", "device+frame")
    assert pack.get(_url(pack.files[0].path)).status_code == 200


def test_missing_unpinned_escaping_and_other_version_paths_are_404(pack):
    (pack.root / pack.files[1].path).unlink()
    assert pack.get(_url(pack.files[1].path)).status_code == 404
    man = pack.get("/api/v1/voice/pack").json()
    assert man["groups"]["whisper-tiny"]["files"][0]["state"] == "missing" and man["groups"]["whisper-tiny"]["installed"] is False
    (pack.root / "runtime" / "extra.js").write_text("alert(1)")
    for path in ("runtime/extra.js", "../speech-pack/runtime/ort-wasm-simd-threaded.jsep.wasm", "runtime/../runtime/extra.js"):
        assert pack.get(_url(path)).status_code == 404, path
    assert pack.get(_url(pack.files[0].path, version="2020-01-01.1")).status_code == 404


def test_the_manifest_names_the_files_url_sizes_checksums_and_sources(pack):
    m = pack.get("/api/v1/voice/pack")
    assert m.headers["cache-control"] == "no-store"
    m = m.json()
    assert m["version"] == sp.VERSION and m["files_url"] == f"/api/v1/voice/pack/{sp.VERSION}/files/" and m["serving"] is True
    f = m["groups"]["runtime"]["files"][0]
    assert f == {"path": pack.files[0].path, "size": len(BODY_A), "sha256": pack.files[0].sha256, "state": "ok",
                 "source": {"url": pack.files[0].url}}
    assert {x["licence"] for x in m["licences"]} >= {"MIT", "Apache-2.0"}


def test_the_real_pin_is_complete_and_every_source_is_pinned():
    assert len(sp.FILES) == 17 and len(sp.BY_PATH) == 17
    sizes = {}
    for f in sp.FILES:
        assert re.fullmatch(r"[0-9a-f]{64}", f.sha256) and f.size > 0, f
        sizes[f.group] = sizes.get(f.group, 0) + f.size
        if f.group == "runtime":
            assert f.path.startswith("runtime/") and f.member == "package/dist/" + f.path.split("/", 1)[1], f
            assert f.url == "https://registry.npmjs.org/@huggingface/transformers/-/transformers-3.8.1.tgz"
            assert f.integrity and f.integrity.startswith("sha512-")
        else:
            assert f.path.startswith(f"models/onnx-community/{f.group}/"), f
            assert re.fullmatch(rf"https://huggingface\.co/onnx-community/{f.group}/resolve/[0-9a-f]{{40}}/.+", f.url), f.url
            assert f.url.endswith("/" + f.path.split(f"{f.group}/", 1)[1]) and f.member is None
    assert sizes == {"runtime": 22528676, "whisper-tiny": 43613734, "whisper-base": 79664191}       # 77-M0's measured files
    for g in ("whisper-tiny", "whisper-base"):                                                      # what Transformers.js reads
        have = {f.path.split(f"{g}/", 1)[1] for f in sp.FILES if f.group == g}
        assert have == {"config.json", "generation_config.json", "preprocessor_config.json", "tokenizer.json", "tokenizer_config.json",
                        "onnx/encoder_model_quantized.onnx", "onnx/decoder_model_merged_quantized.onnx"}


def test_the_router_is_mounted_before_the_console_catch_all():
    tree = ast.parse((SRC / "main.py").read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "include_router"
             and ast.unparse(n.args[0]) == "voice_pack.router"]
    assert len(calls) == 1
