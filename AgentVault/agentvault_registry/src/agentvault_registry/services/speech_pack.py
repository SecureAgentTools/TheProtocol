"""V0677 77-M4 (order gwo_468dadc694f63c667d800a3a, DESIGN_2026-11-25_MICROPHONE.md part M4): the speech pack, served from the
registry's own origin, every file pinned.

The microphone's device engine (tier A, part M1) runs Whisper in the browser through Transformers.js and ONNX Runtime Web. The design's
rule 3: the model and every script come from the registry's own origin, never another site. This module is the pack's ONE list: each
file's served path, size, sha256 and the place the frame kit's `frame-speech-pack.py install` takes it from (the projects' own releases at
a pinned revision: Hugging Face commits for the two models, the npm tarball with its sha512 for the runtime).

The files sit in VOICE_PACK_DIR (default /app/speech-pack, the frame's `speech-pack` folder mounted read-only). The registry serves a
file only when VOICE_INPUT_MODE is `device` or `device+frame` AND its bytes on disk are exactly the pinned ones (size and sha256): a
file whose bytes were changed is refused, never served, so a browser cannot load it; M1 checks the sha256 again before it loads. A
file's checksum is computed once per (inode, size, mtime) and kept for the process.

Licences (PUBLIC_DOCS/THIRD_PARTY_SOFTWARE.md): Whisper's weights MIT (OpenAI); the ONNX conversions by onnx-community; Transformers.js
Apache-2.0 (Hugging Face); ONNX Runtime Web MIT (Microsoft).
"""
from __future__ import annotations

import hashlib
import os
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

VERSION = "2026-11-25.1"      # a new pin is a new version: the served URLs carry it, so a browser cache never mixes two packs
MODES = ("off", "device", "device+frame")


@dataclass(frozen=True)
class PackFile:
    group: str                 # runtime | whisper-tiny | whisper-base
    path: str                  # the served path under /api/v1/voice/pack/<VERSION>/files/
    size: int
    sha256: str
    url: str                   # where the kit takes it from
    member: Optional[str] = None       # the file's name inside the tarball at `url`
    integrity: Optional[str] = None    # the tarball's own sha512 (npm's integrity), checked before any member is read


FILES: Tuple[PackFile, ...] = (
    PackFile('runtime', 'runtime/transformers.min.js', 888173, 'aa5002b70e789798da263f5f99c62bd3e8fcd0c119258a493c40c180648365fa',
             'https://registry.npmjs.org/@huggingface/transformers/-/transformers-3.8.1.tgz',
             member='package/dist/transformers.min.js', integrity='sha512-tsTk4zVjImqdqjS8/AOZg2yNLd1z9S5v+7oUPpXaasDRwEDhB+xnglK1k5cad26lL5/ZIaeREgWWy0bs9y9pPA=='),
    PackFile('runtime', 'runtime/ort-wasm-simd-threaded.jsep.mjs', 44484, '08fb86ec433c78bfb032c5d84a68b8e8e5a8d81268fa39e24314179a5767a5b9',
             'https://registry.npmjs.org/@huggingface/transformers/-/transformers-3.8.1.tgz',
             member='package/dist/ort-wasm-simd-threaded.jsep.mjs', integrity='sha512-tsTk4zVjImqdqjS8/AOZg2yNLd1z9S5v+7oUPpXaasDRwEDhB+xnglK1k5cad26lL5/ZIaeREgWWy0bs9y9pPA=='),
    PackFile('runtime', 'runtime/ort-wasm-simd-threaded.jsep.wasm', 21596019, 'c46655e8a94afc45338d4cb2b840475f88e5012d524509916e505079c00bfa39',
             'https://registry.npmjs.org/@huggingface/transformers/-/transformers-3.8.1.tgz',
             member='package/dist/ort-wasm-simd-threaded.jsep.wasm', integrity='sha512-tsTk4zVjImqdqjS8/AOZg2yNLd1z9S5v+7oUPpXaasDRwEDhB+xnglK1k5cad26lL5/ZIaeREgWWy0bs9y9pPA=='),
    PackFile('whisper-tiny', 'models/onnx-community/whisper-tiny/config.json', 2243, '46aeea0a406afbeb563fc8e59ca10609203df4299af6a83f73752fef369efd2d',
             'https://huggingface.co/onnx-community/whisper-tiny/resolve/ff4177021cc41f7db950912b73ea4fdf7d01d8e7/config.json'),
    PackFile('whisper-tiny', 'models/onnx-community/whisper-tiny/generation_config.json', 3772, 'f5c67e5a4f7102f8cb4d058bc95da276bbc19eeec997267c3bb0f25ef68facd1',
             'https://huggingface.co/onnx-community/whisper-tiny/resolve/ff4177021cc41f7db950912b73ea4fdf7d01d8e7/generation_config.json'),
    PackFile('whisper-tiny', 'models/onnx-community/whisper-tiny/preprocessor_config.json', 339, 'a6a76d28c93edb273669eb9e0b0636a2bddbb1272c3261e47b7ca6dfdbac1b8d',
             'https://huggingface.co/onnx-community/whisper-tiny/resolve/ff4177021cc41f7db950912b73ea4fdf7d01d8e7/preprocessor_config.json'),
    PackFile('whisper-tiny', 'models/onnx-community/whisper-tiny/tokenizer.json', 2480466, '27fc476bfe7f17299480be2273fc0608e4d5a99aba2ab5dec5374b4482d1a566',
             'https://huggingface.co/onnx-community/whisper-tiny/resolve/ff4177021cc41f7db950912b73ea4fdf7d01d8e7/tokenizer.json'),
    PackFile('whisper-tiny', 'models/onnx-community/whisper-tiny/tokenizer_config.json', 282683, '2a4c4281cf9f51ac6ccc406fdc711a087afe6530f671fa7b80953edc498275ce',
             'https://huggingface.co/onnx-community/whisper-tiny/resolve/ff4177021cc41f7db950912b73ea4fdf7d01d8e7/tokenizer_config.json'),
    PackFile('whisper-tiny', 'models/onnx-community/whisper-tiny/onnx/encoder_model_quantized.onnx', 10124990, '2af4a414ca47aa30f61246017e5fe82b0a8d229281d1255ba666a2a7f6b84d19',
             'https://huggingface.co/onnx-community/whisper-tiny/resolve/ff4177021cc41f7db950912b73ea4fdf7d01d8e7/onnx/encoder_model_quantized.onnx'),
    PackFile('whisper-tiny', 'models/onnx-community/whisper-tiny/onnx/decoder_model_merged_quantized.onnx', 30719241, '25e807a962b6349356d0ea5d0dfe530b7e5bf0e2a484aeca0359d03143faddd3',
             'https://huggingface.co/onnx-community/whisper-tiny/resolve/ff4177021cc41f7db950912b73ea4fdf7d01d8e7/onnx/decoder_model_merged_quantized.onnx'),
    PackFile('whisper-base', 'models/onnx-community/whisper-base/config.json', 2243, 'f4d0608f7d918166da7edb3e188de5ef1bfe70d9802e785d271fd88111e9cf4b',
             'https://huggingface.co/onnx-community/whisper-base/resolve/27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c/config.json'),
    PackFile('whisper-base', 'models/onnx-community/whisper-base/generation_config.json', 3832, '61070cf8de25b1e9256e8e102ded49d8d24a8369ed36ef84fdf21549e68125a0',
             'https://huggingface.co/onnx-community/whisper-base/resolve/27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c/generation_config.json'),
    PackFile('whisper-base', 'models/onnx-community/whisper-base/preprocessor_config.json', 339, 'a6a76d28c93edb273669eb9e0b0636a2bddbb1272c3261e47b7ca6dfdbac1b8d',
             'https://huggingface.co/onnx-community/whisper-base/resolve/27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c/preprocessor_config.json'),
    PackFile('whisper-base', 'models/onnx-community/whisper-base/tokenizer.json', 2480466, '27fc476bfe7f17299480be2273fc0608e4d5a99aba2ab5dec5374b4482d1a566',
             'https://huggingface.co/onnx-community/whisper-base/resolve/27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c/tokenizer.json'),
    PackFile('whisper-base', 'models/onnx-community/whisper-base/tokenizer_config.json', 282682, '2e036e4dbacfdeb7242c7d4ec4149f4a16e86026048f94d1637e3a8ee9c6a573',
             'https://huggingface.co/onnx-community/whisper-base/resolve/27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c/tokenizer_config.json'),
    PackFile('whisper-base', 'models/onnx-community/whisper-base/onnx/encoder_model_quantized.onnx', 23201314, '5862993336bf33acd23736071aae2b32261d3b1b2f37780194460d4ef974dd46',
             'https://huggingface.co/onnx-community/whisper-base/resolve/27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c/onnx/encoder_model_quantized.onnx'),
    PackFile('whisper-base', 'models/onnx-community/whisper-base/onnx/decoder_model_merged_quantized.onnx', 53693315, 'fa3ef9902734ce5ae6f9ef2bdb2ba9a6c4b5785b09f4f420ce036573dc9d090b',
             'https://huggingface.co/onnx-community/whisper-base/resolve/27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c/onnx/decoder_model_merged_quantized.onnx'),
)
BY_PATH: Dict[str, PackFile] = {f.path: f for f in FILES}
LICENCES = (
    {"what": "Whisper (the models' weights)", "licence": "MIT", "by": "OpenAI"},
    {"what": "the ONNX conversions onnx-community/whisper-tiny and whisper-base", "licence": "as the weights (the base card says Apache-2.0)",
     "by": "onnx-community"},
    {"what": "Transformers.js 3.8.1", "licence": "Apache-2.0", "by": "Hugging Face"},
    {"what": "ONNX Runtime Web (inside Transformers.js)", "licence": "MIT", "by": "Microsoft"},
)


def mode() -> str:
    """VOICE_INPUT_MODE: off, device or device+frame; anything else is off (the design's switch, off unless set)."""
    m = (os.environ.get("VOICE_INPUT_MODE") or "off").strip().lower()
    return m if m in MODES else "off"


def pack_dir() -> Path:
    return Path(os.environ.get("VOICE_PACK_DIR") or "/app/speech-pack")


_LOCK = threading.Lock()
_SEEN: Dict[Tuple[str, int, int, int], str] = {}     # (path, inode, size, mtime_ns) -> sha256


def _sha256_of(p: Path, st: os.stat_result) -> str:
    key = (str(p), st.st_ino, st.st_size, st.st_mtime_ns)
    with _LOCK:
        if key in _SEEN:
            return _SEEN[key]
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    with _LOCK:
        _SEEN[key] = digest
    return digest


def state(f: PackFile, root: Optional[Path] = None) -> Tuple[str, Optional[Path]]:
    """("ok", path) when the file on disk is exactly the pinned one; ("missing", None); ("changed", None) when its size or bytes
    differ. Never raises for a file that cannot be read: that is "missing"."""
    p = (root or pack_dir()) / f.path
    try:
        st = p.stat()
    except OSError:
        return "missing", None
    if not p.is_file():
        return "missing", None
    if st.st_size != f.size:
        return "changed", None
    try:
        return ("ok", p) if _sha256_of(p, st) == f.sha256 else ("changed", None)
    except OSError:
        return "missing", None


def manifest(base_url: str = "/api/v1/voice/pack") -> dict:
    """The pack as the console (M1) and the kit read it: the mode, the version, the URL the files are served under, and per group its
    bytes and files with their checksum and their state on this registry."""
    root = pack_dir()
    groups: Dict[str, dict] = {}
    for f in FILES:
        st, _ = state(f, root)
        g = groups.setdefault(f.group, {"bytes": 0, "installed": True, "files": []})
        g["bytes"] += f.size
        g["installed"] = g["installed"] and st == "ok"
        g["files"].append({"path": f.path, "size": f.size, "sha256": f.sha256, "state": st,
                           "source": {k: v for k, v in (("url", f.url), ("member", f.member), ("integrity", f.integrity)) if v}})
    m = mode()
    return {"mode": m, "version": VERSION, "serving": m != "off",
            "files_url": f"{base_url}/{VERSION}/files/", "groups": groups, "licences": list(LICENCES)}


# ── V0678 78-SP: the pack in the console's shape ─────────────────────────────────────────────────────────────────────────
# The console (services/voice/speechPack.ts, 77-M1) reads GET /api/v1/public/speech-pack: {mode, runtime{path, entry, files},
# models{tiny, base}, frame}. Built here from the same pin as the manifest above, one contract for both sides:
# static/new_registry_frontend/src/services/voice/speechPack.contract.json, which the registry's test and the console's test read.

RUNTIME_ENTRY = "transformers.min.js"                     # the module the console imports; one of the runtime group's files
MODEL_SIZES = (("whisper-tiny", "tiny"), ("whisper-base", "base"))
_MODELS_DIR = "models/onnx-community/"


def _named(f: PackFile, prefix: str) -> dict:
    return {"name": f.path[len(prefix):], "sha256": f.sha256, "bytes": f.size}


# ── tier B: the frame's own speech service (V0677 77-M5), a sidecar on a socket shared only with the registry ──

def speech_socket_path() -> str:
    return os.environ.get("SPEECH_SERVICE_SOCKET") or "/sock/speech/speech.sock"


def frame_service_present() -> bool:
    """The sidecar's socket exists: the sidecar runs and shares its volume with this registry."""
    try:
        return stat.S_ISSOCK(os.stat(speech_socket_path()).st_mode)
    except OSError:
        return False


def frame_offered() -> bool:
    """Tier B is offered: the switch says device+frame and the sidecar's socket is there."""
    return mode() == "device+frame" and frame_service_present()


def console_pack(files_base: str = "/api/v1/voice/pack") -> dict:
    """The pack as the console reads it. `mode` is the switch's word (anything unknown reads off). Off: no runtime, no models.
    Otherwise a group (the runtime, a model) is named only when every file of it is in place with its pinned bytes (state
    "ok"), so the console is never offered a download the files route would refuse; each file is a name under its group's
    path, a path on this registry's origin, and the URL the console builds (path + name) is the files route's own. A model's
    id is the last segment of its folder, so the console's localModelPath + id + "/" is that folder. `frame` is tier B, the
    frame's own speech service (77-M5): available while the switch says device+frame and the sidecar's socket is there, and
    it names this registry, the one place the audio would go."""
    m = mode()
    out: dict = {"mode": m, "runtime": None, "models": {}, "frame": {"available": False, "registry_name": None}}
    if frame_offered():
        from agentvault_registry.services.registry_card_builder import federation_name
        out["frame"] = {"available": True, "registry_name": federation_name()}
    if m == "off":
        return out
    base = f"{files_base}/{VERSION}/files/"
    groups: Dict[str, list] = {}
    for f in FILES:
        groups.setdefault(f.group, []).append(f)

    def ready(fs) -> bool:
        return bool(fs) and all(state(f)[0] == "ok" for f in fs)

    rt = groups.get("runtime") or []
    if ready(rt) and any(f.path == "runtime/" + RUNTIME_ENTRY for f in rt):
        out["runtime"] = {"path": base + "runtime/", "entry": RUNTIME_ENTRY, "files": [_named(f, "runtime/") for f in rt]}
    for group, size in MODEL_SIZES:
        fs = groups.get(group) or []
        prefix = f"{_MODELS_DIR}{group}/"
        if ready(fs) and all(f.path.startswith(prefix) for f in fs):
            out["models"][size] = {"id": group, "path": base + prefix, "files": [_named(f, prefix) for f in fs]}
    return out
