#!/usr/bin/env python3
"""V0678 78-SP: writes the speech pack's contract vector, static/new_registry_frontend/src/services/voice/speechPack.contract.json,
which the registry's test (tests/test_speech_pack_console_route_v0678.py) and the console's (speechPack.contract.test.ts) both read.
The answers are derived HERE, by the rules the console checks (services/voice/speechPack.ts), never by calling the registry's own
console_pack: the registry's test compares its route's answers with them. Run it again when the pin (services/speech_pack.py) changes,
inside a registry image with this tree mounted (it imports the pin):

    docker run --rm --network none -e DATABASE_URL=postgresql+asyncpg://x:x@localhost:5432/x -e API_KEY_SECRET=<32 or more> \\
      -v <the AgentVault tree>:/r -w /r/agentvault_registry --entrypoint python <image> scripts/gen_speech_pack_vector.py
"""
import hashlib
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
from agentvault_registry.services import speech_pack as sp  # noqa: E402

OUT = HERE.parent / "src/agentvault_registry/static/new_registry_frontend/src/services/voice/speechPack.contract.json"
ENTRY = "transformers.min.js"
SIZES = {"whisper-tiny": "tiny", "whisper-base": "base"}
OFF = {"mode": "off", "runtime": None, "models": {}, "frame": {"available": False, "registry_name": None}}


def answer(version, files, mode, ready):
    """The console's shape for a pin `files` [(group, path, bytes, sha256)], `ready(path)` saying a file is in place unchanged."""
    if mode not in ("device", "device+frame"):
        return dict(OFF)
    base = f"/api/v1/voice/pack/{version}/files/"
    out = {"mode": mode, "runtime": None, "models": {}, "frame": {"available": False, "registry_name": None}}
    groups = {}
    for g, p, n, h in files:
        groups.setdefault(g, []).append((p, n, h))
    rt = groups.get("runtime", [])
    if rt and all(ready(p) for p, _, _ in rt):
        out["runtime"] = {"path": base + "runtime/", "entry": ENTRY,
                          "files": [{"name": p[len("runtime/"):], "sha256": h, "bytes": n} for p, n, h in rt]}
    for g, size in SIZES.items():
        fs = groups.get(g, [])
        if not fs or not all(ready(p) for p, _, _ in fs):
            continue
        prefix = f"models/onnx-community/{g}/"
        out["models"][size] = {"id": g, "path": base + prefix,
                               "files": [{"name": p[len(prefix):], "sha256": h, "bytes": n} for p, n, h in fs]}
    return out


def main():
    contents = [
        ("runtime", "runtime/transformers.min.js", "export const pipeline = () => 'the vector's runtime';\n"),
        ("runtime", "runtime/ort-wasm-simd-threaded.jsep.wasm", "\u0000asm the vector's wasm"),
        ("whisper-tiny", "models/onnx-community/whisper-tiny/config.json", '{"model_type": "whisper", "size": "tiny"}'),
        ("whisper-tiny", "models/onnx-community/whisper-tiny/onnx/encoder_model_quantized.onnx", "tiny encoder bytes"),
        ("whisper-base", "models/onnx-community/whisper-base/config.json", '{"model_type": "whisper", "size": "base"}'),
        ("whisper-base", "models/onnx-community/whisper-base/onnx/encoder_model_quantized.onnx", "base encoder bytes"),
    ]
    small = [(g, p, len(c.encode()), hashlib.sha256(c.encode()).hexdigest(), c) for g, p, c in contents]
    pin = [(g, p, n, h) for g, p, n, h, _ in small]
    v = "test.1"
    tiny_onnx = "models/onnx-community/whisper-tiny/onnx/encoder_model_quantized.onnx"
    base_onnx = "models/onnx-community/whisper-base/onnx/encoder_model_quantized.onnx"
    cases = []
    for name, mode, absent, changed in (
        ("off", "off", [], []),
        ("an_unknown_mode_reads_off", "loud", [], []),
        ("device_everything_in_place", "device", [], []),
        ("device_and_frame_everything_in_place", "device+frame", [], []),
        ("device_the_base_model_not_installed", "device", [base_onnx], []),
        ("device_a_tiny_file_changed", "device", [], [tiny_onnx]),
        ("device_nothing_installed", "device", [p for _, p, _, _ in pin], []),
    ):
        bad = set(absent) | set(changed)
        cases.append({"name": name, "voice_input_mode": mode, "absent": absent, "changed": changed,
                      "answer": answer(v, pin, mode, lambda p: p not in bad)})
    real = [(f.group, f.path, f.size, f.sha256) for f in sp.FILES]
    doc = {
        "_what": ("V0678 78-SP: the one contract of GET /api/v1/public/speech-pack, read by the registry's test "
                  "(tests/test_speech_pack_console_route_v0678.py) and the console's (services/voice/speechPack.contract.test.ts). "
                  "`small`: a pin of six files with their contents and the exact answer for each case; `real`: the answer for the "
                  "registry's own pin with every file in place. A pin changed in services/speech_pack.py changes `real` (both tests "
                  "then fail until this file is written again by agentvault_registry/scripts/gen_speech_pack_vector.py)."),
        "route": "/api/v1/public/speech-pack",
        "files_route": "/api/v1/voice/pack/{version}/files/{path}",
        "small": {"version": v, "files": [{"group": g, "path": p, "bytes": n, "sha256": h, "content": c} for g, p, n, h, c in small],
                  "cases": cases},
        "real": {"version": sp.VERSION, "answer": answer(sp.VERSION, real, "device", lambda p: True)},
    }
    OUT.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", OUT, len(cases), "cases,", len(real), "real files")


if __name__ == "__main__":
    main()
