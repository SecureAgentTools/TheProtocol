#!/usr/bin/env python3
"""The speech pack: the files the console's microphone runs on the device (Whisper, in the browser), installed into a frame.

The registry serves the pack from its own origin, and only files whose bytes are exactly the ones it pins (size and sha256); the
browser checks them again before it loads one. This command puts the files there: it reads the pin from the frame's own registry
(GET /api/v1/voice/pack), takes each file from its project's release at the pinned revision (Whisper's ONNX models from Hugging
Face at a commit, the runtime from the npm tarball of Transformers.js, checked against its sha512 first), checks each file's sha256,
and writes it into the frame's speech-pack folder, which the registry reads at /app/speech-pack. A file that does not match is
never written. The registry serves nothing until the frame's VOICE_INPUT_MODE (FT_REG_VOICE_INPUT_MODE) is device or device+frame.

    ./frame-speech-pack.py install --stack-dir DIR --registry http://127.0.0.1:PORT [--groups runtime,whisper-tiny]
    ./frame-speech-pack.py verify  --stack-dir DIR --registry http://127.0.0.1:PORT
    ./frame-speech-pack.py remove  --stack-dir DIR --registry http://127.0.0.1:PORT
    (--pin FILE: a saved copy of the registry's manifest instead of --registry)

Groups: runtime (22.5 MB, always needed), whisper-tiny (43.6 MB), whisper-base (79.7 MB); the default is runtime and whisper-tiny.
Exit: 0 done; 1 a file was refused (it did not match its pin) or, for verify, a file is missing or changed; 2 the pin could not be read.
"""
import argparse
import base64
import hashlib
import json
import os
import pathlib
import shutil
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request

DEFAULT_GROUPS = ("runtime", "whisper-tiny")
CHUNK = 1 << 20


def read_pin(registry=None, pin=None):
    """The registry's manifest (its pin): every file with its group, path, size, sha256 and source."""
    if pin:
        return json.loads(pathlib.Path(pin).read_text())
    url = registry.rstrip("/") + "/api/v1/voice/pack"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=30) as r:
        return json.load(r)


def pinned_files(manifest, groups=None):
    out = []
    for g, body in sorted(manifest.get("groups", {}).items()):
        if groups is None or g in groups:
            out.extend(dict(f, group=g) for f in body.get("files", []))
    return out


def _source_ok(url):
    """Only https, or plain http to this host itself (a frame's loopback, a test's server)."""
    u = urllib.parse.urlparse(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"))


def _fetch(url, into):
    if not _source_ok(url):
        raise ValueError(f"refused source {url}: https only (plain http to this host itself for a test)")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "frame-speech-pack/1"}), timeout=120) as r:
        shutil.copyfileobj(r, into, CHUNK)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def file_state(root, f):
    p = root / f["path"]
    if not p.is_file():
        return "missing"
    if p.stat().st_size != f["size"]:
        return "changed"
    return "ok" if sha256_file(p) == f["sha256"] else "changed"


def _write_checked(root, f, data_path):
    """Move a downloaded file into place only when its size and sha256 are the pinned ones."""
    size, digest = os.path.getsize(data_path), sha256_file(data_path)
    if size != f["size"] or digest != f["sha256"]:
        raise ValueError(f"refused {f['path']}: got {size} bytes sha256 {digest[:16]}..., pinned {f['size']} bytes "
                         f"sha256 {f['sha256'][:16]}... (nothing written)")
    dst = root / f["path"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(data_path, 0o644)
    os.replace(data_path, dst)


def _tarball(url, integrity, tmp, cache):
    """A tarball downloaded once per run, its sha512 checked against npm's integrity before any member is read."""
    if url in cache:
        return cache[url]
    path = tmp / ("tarball-%d.tgz" % len(cache))
    with open(path, "wb") as fh:
        _fetch(url, fh)
    algo, _, want = (integrity or "").partition("-")
    if algo != "sha512" or not want:
        raise ValueError(f"refused {url}: no sha512 integrity pinned for it")
    h = hashlib.sha512()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    if base64.b64encode(h.digest()).decode() != want:
        raise ValueError(f"refused {url}: the tarball's sha512 is not its pinned integrity (nothing written)")
    cache[url] = tarfile.open(path, "r:gz")
    return cache[url]


def install(root, files, say=print):
    refused = 0
    with tempfile.TemporaryDirectory(dir=root.parent if root.parent.exists() else None, prefix=".speech-pack-") as t:
        tmp, tars = pathlib.Path(t), {}
        for f in files:
            if file_state(root, f) == "ok":
                say(f"  ok        {f['path']} ({f['size']:,} bytes)")
                continue
            src = f.get("source") or {}
            part = tmp / "part"
            try:
                if src.get("member"):
                    tar = _tarball(src["url"], src.get("integrity"), tmp, tars)
                    m = tar.getmember(src["member"])
                    if not m.isfile():
                        raise ValueError(f"refused {f['path']}: {src['member']} is not a file in the tarball")
                    with tar.extractfile(m) as r, open(part, "wb") as out:
                        shutil.copyfileobj(r, out, CHUNK)
                else:
                    with open(part, "wb") as out:
                        _fetch(src["url"], out)
                _write_checked(root, f, part)
                say(f"  installed {f['path']} ({f['size']:,} bytes, sha256 {f['sha256'][:16]}...)")
            except (ValueError, KeyError, OSError, tarfile.TarError) as e:
                refused += 1
                say(f"  REFUSED   {f['path']}: {e}")
                if part.exists():
                    part.unlink()
        for tar in tars.values():
            tar.close()
    return refused


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install, check or remove the speech pack of a frame (the microphone's on-device model).")
    ap.add_argument("action", choices=("install", "verify", "remove"))
    ap.add_argument("--stack-dir", required=True, help="the frame's stack directory; the pack goes into its speech-pack folder")
    ap.add_argument("--registry", help="the frame's registry, e.g. http://127.0.0.1:8350 (its manifest is the pin)")
    ap.add_argument("--pin", help="a saved copy of the registry's manifest, instead of --registry")
    ap.add_argument("--groups", default=",".join(DEFAULT_GROUPS), help="install: runtime, whisper-tiny, whisper-base (comma-separated)")
    a = ap.parse_args(argv)
    if not (a.registry or a.pin):
        ap.error("--registry or --pin is needed: the registry's manifest is the pin")
    try:
        manifest = read_pin(a.registry, a.pin)
    except (OSError, ValueError) as e:
        print(f"could not read the pin: {e}")
        return 2
    root = pathlib.Path(a.stack_dir) / "speech-pack"
    print(f"speech pack {manifest.get('version')} in {root} (the registry's switch reads {manifest.get('mode')})")
    if a.action == "install":
        groups = {g.strip() for g in a.groups.split(",") if g.strip()}
        unknown = groups - set(manifest.get("groups", {}))
        if unknown:
            print(f"no such group: {', '.join(sorted(unknown))} (the pin has {', '.join(sorted(manifest.get('groups', {})))})")
            return 2
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o755)
        files = pinned_files(manifest, groups)
        refused = install(root, files)
        print(f"{len(files) - refused} of {len(files)} files in place" + (f", {refused} REFUSED" if refused else ""))
        if not refused and manifest.get("mode") == "off":
            print("the registry serves nothing yet: set FT_REG_VOICE_INPUT_MODE=device in the frame's env file and recreate it")
        return 1 if refused else 0
    files = pinned_files(manifest)
    if a.action == "verify":
        bad = 0
        for g in sorted({f["group"] for f in files}):
            states = [(f, file_state(root, f)) for f in files if f["group"] == g]
            if all(s == "missing" for _, s in states):
                print(f"  {g}: not installed")
                continue
            for f, s in states:
                if s != "ok":
                    bad += 1
                    print(f"  {g}: {s.upper()} {f['path']}")
            if all(s == "ok" for _, s in states):
                print(f"  {g}: ok ({sum(f['size'] for f, _ in states):,} bytes)")
        return 1 if bad else 0
    removed = 0
    for f in files:                                      # remove: only the files the pin names, then the folders they leave empty
        p = root / f["path"]
        if p.is_file():
            p.unlink()
            removed += 1
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
        if not any(d.iterdir()):
            d.rmdir()
    print(f"removed {removed} file(s); anything else in {root} is left as it was")
    return 0


if __name__ == "__main__":
    sys.exit(main())
