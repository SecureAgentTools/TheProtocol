"""V0677 77-M4 (order gwo_468dadc694f63c667d800a3a): the kit's frame-speech-pack.py puts the speech pack into a frame, every file
checked against the registry's pin before it is written.

Driven for real against a local HTTP server standing in for the projects' releases (a model file at a "commit" URL, and an npm
tarball whose sha512 is the pin's integrity), with a pin in the registry's manifest shape (GET /api/v1/voice/pack):
  - install writes every file with its pinned sha256, verify says ok, a second install takes nothing again;
  - a source serving ONE changed byte, or a tarball whose sha512 is not the pinned integrity, is refused and NOTHING is written there;
  - verify finds a changed installed file (exit 1), remove takes only the files the pin names;
  - a plain-http source on another host is refused.
RED before: no frame-speech-pack.py.
"""
import base64
import hashlib
import http.server
import importlib.util
import io
import json
import pathlib
import tarfile
import threading

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("frame_speech_pack", HERE.parent / "frame-speech-pack.py")
fsp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fsp)

MODEL = bytes(range(256)) * 40
RUNTIME = b"export const ort = 'wasm';\n" * 50


def _tgz(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, body in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(body)
            t.addfile(ti, io.BytesIO(body))
    return buf.getvalue()


@pytest.fixture
def srv():
    served = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = served.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    s.served = served
    s.base = f"http://127.0.0.1:{s.server_address[1]}"
    yield s
    s.shutdown()


def _pin(srv, model=MODEL, tarball=None, integrity=None):
    tarball = tarball if tarball is not None else _tgz({"package/dist/rt.mjs": RUNTIME})
    srv.served["/onnx-community/whisper-tiny/resolve/" + "a" * 40 + "/onnx/enc.onnx"] = model
    srv.served["/t/transformers-3.8.1.tgz"] = tarball
    integ = integrity or "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode()
    f = lambda group, path, body, src: {"path": path, "size": len(body), "sha256": hashlib.sha256(body).hexdigest(), "state": "missing",
                                         "source": src}
    return {"mode": "off", "version": "test.1", "groups": {
        "runtime": {"files": [f("runtime", "runtime/rt.mjs", RUNTIME,
                                {"url": srv.base + "/t/transformers-3.8.1.tgz", "member": "package/dist/rt.mjs", "integrity": integ})]},
        "whisper-tiny": {"files": [f("whisper-tiny", "models/onnx-community/whisper-tiny/onnx/enc.onnx", MODEL,
                                     {"url": srv.base + "/onnx-community/whisper-tiny/resolve/" + "a" * 40 + "/onnx/enc.onnx"})]}}}


def _run(tmp_path, pin, *args):
    p = tmp_path / "pin.json"
    p.write_text(json.dumps(pin))
    return fsp.main([args[0], "--stack-dir", str(tmp_path / "frame"), "--pin", str(p), *args[1:]])


def test_install_writes_every_file_with_its_pinned_checksum_and_verify_says_ok(srv, tmp_path, capsys):
    pin = _pin(srv)
    assert _run(tmp_path, pin, "install") == 0
    root = tmp_path / "frame" / "speech-pack"
    assert (root / "runtime/rt.mjs").read_bytes() == RUNTIME
    assert (root / "models/onnx-community/whisper-tiny/onnx/enc.onnx").read_bytes() == MODEL
    assert oct((root / "runtime/rt.mjs").stat().st_mode & 0o777) == "0o644"
    assert _run(tmp_path, pin, "verify") == 0
    srv.served.clear()                                            # a second install takes nothing again
    assert _run(tmp_path, pin, "install") == 0
    out = capsys.readouterr().out
    assert "2 of 2 files in place" in out and "set FT_REG_VOICE_INPUT_MODE=device" in out


def test_a_source_with_one_changed_byte_is_refused_and_nothing_is_written(srv, tmp_path, capsys):
    pin = _pin(srv)
    bad = bytearray(MODEL)
    bad[777] ^= 0x40
    srv.served["/onnx-community/whisper-tiny/resolve/" + "a" * 40 + "/onnx/enc.onnx"] = bytes(bad)
    assert _run(tmp_path, pin, "install") == 1
    root = tmp_path / "frame" / "speech-pack"
    assert not (root / "models/onnx-community/whisper-tiny/onnx/enc.onnx").exists()
    assert (root / "runtime/rt.mjs").read_bytes() == RUNTIME                       # the good file still installs
    out = capsys.readouterr().out
    assert "REFUSED   models/onnx-community/whisper-tiny/onnx/enc.onnx" in out and "nothing written" in out
    assert not list((tmp_path / "frame").glob(".speech-pack-*"))                  # no temporary file left behind


def test_a_tarball_whose_sha512_is_not_its_pinned_integrity_is_refused(srv, tmp_path, capsys):
    pin = _pin(srv, integrity="sha512-" + base64.b64encode(hashlib.sha512(b"another tarball").digest()).decode())
    assert _run(tmp_path, pin, "install", "--groups", "runtime") == 1
    assert not (tmp_path / "frame" / "speech-pack" / "runtime/rt.mjs").exists()
    assert "the tarball's sha512 is not its pinned integrity" in capsys.readouterr().out


def test_verify_finds_a_changed_file_and_remove_takes_only_the_pinned_files(srv, tmp_path, capsys):
    pin = _pin(srv)
    assert _run(tmp_path, pin, "install") == 0
    root = tmp_path / "frame" / "speech-pack"
    p = root / "models/onnx-community/whisper-tiny/onnx/enc.onnx"
    b = bytearray(p.read_bytes())
    b[0] ^= 1
    p.write_bytes(bytes(b))
    assert _run(tmp_path, pin, "verify") == 1
    assert "CHANGED models/onnx-community/whisper-tiny/onnx/enc.onnx" in capsys.readouterr().out
    (root / "notes.txt").write_text("the operator's own")
    assert _run(tmp_path, pin, "remove") == 0
    assert sorted(x.name for x in root.rglob("*")) == ["notes.txt"]


def test_a_plain_http_source_on_another_host_is_refused():
    assert fsp._source_ok("https://huggingface.co/x") and fsp._source_ok("http://127.0.0.1:9/x")
    assert not fsp._source_ok("http://huggingface.co/x") and not fsp._source_ok("ftp://127.0.0.1/x")


def test_an_unknown_group_and_no_pin_are_refused(srv, tmp_path, capsys):
    assert _run(tmp_path, _pin(srv), "install", "--groups", "whisper-huge") == 2
    with pytest.raises(SystemExit):
        fsp.main(["install", "--stack-dir", str(tmp_path)])
