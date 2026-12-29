#!/usr/bin/env python3
"""Copy the images of a release from our image host to GitHub's package registry, by digest (90-PU).

    copy_images.py --version 1.0.0-beta.44 --dest ghcr.io/secureagenttools/theprotocol

What is copied is decided by the signed release list alone: the script reads it, checks its signature with the key in
release_channel.py, and takes a version and the digests from it. A version the list does not name is refused. The copy
keeps every digest, so the image at GitHub is the same image, byte for byte.

Order of work: every image under the version's tag; then, for the newest release only and only when all are there,
`stable` and `latest`; then every digest is read back, once signed in and once as a stranger; last, versions the list
no longer names are deleted. Run it twice and the second run copies nothing.

Needs skopeo (signed in to the destination) and `cryptography`. .github/workflows/packages.yml runs it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_channel as rc  # noqa: E402

#: Between two images read from our host: it limits how fast one address reads.
PAUSE_SECONDS = 10
MOVING = ("stable", "latest")
_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_PREFIX_RE = re.compile(r"^[a-z0-9.-]+(?::[0-9]+)?(?:/[a-z0-9._-]+)+$")
# a registry words a refusal in several ways; a 401 or 403 counts wherever it stands alone, never inside a version or a digest
_NOT_PUBLIC_RE = re.compile(r"(?<![\w.-])40[13](?![\w.-])|forbidden|denied|unauthorized")
_ABSENT = ("manifest unknown", "name unknown", "not found")


class Refused(Exception):
    """Nothing was copied: what was asked for is not what the signed list says."""


class Failed(Exception):
    """A step did not leave what it should have."""


def fetch_list(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "release-copy"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read(rc.MAX_BYTES + 1)
    if len(raw) > rc.MAX_BYTES:
        raise Refused("the release list is larger than any release list")
    return json.loads(raw)


def checked(doc: Any, pubkey_b64: Optional[str] = None) -> Dict[str, Any]:
    ok, why = rc.verify(doc, pubkey_b64)
    if not ok:
        raise Refused(f"the release list does not verify: {why}")
    return doc


def release_of(doc: Dict[str, Any], version: str) -> Dict[str, Any]:
    wanted = version[1:] if version.startswith("v") else version
    for r in doc["releases"]:
        if r["version"] == wanted:
            return r
    raise Refused(f"the release list names no version {version!r} (it names: {', '.join(r['version'] for r in doc['releases'])})")


def is_newest(doc: Dict[str, Any], release: Dict[str, Any]) -> bool:
    mine = rc.parse_kit_version(release["version"])
    return mine is not None and all((rc.parse_kit_version(r["version"]) or (0,)) <= mine for r in doc["releases"])


def images_of(release: Dict[str, Any]) -> Tuple[str, List[Tuple[str, str]]]:
    """(prefix, [(name, digest)]) as the list gives them, each one shaped as it must be before it reaches a command."""
    images = release.get("images") or {}
    prefix, digests = str(images.get("prefix") or ""), images.get("digests")
    if not _PREFIX_RE.match(prefix) or not isinstance(digests, dict) or not digests:
        raise Refused(f"release {release.get('version')} names no images")
    out = []
    for name in sorted(digests):
        if not _NAME_RE.match(name) or not _DIGEST_RE.match(str(digests[name])):
            raise Refused(f"release {release.get('version')}: the entry for {name!r} is not an image name and a digest")
        out.append((name, str(digests[name])))
    return prefix, out


Run = Callable[[List[str]], Tuple[int, str, str]]

#: an upload can stand still with both ends connected, and skopeo has no limit of its own for that: each call gets one, and an image gets
#: three tries. A new try skips the parts that have already arrived.
TRY_SECONDS = 300
TRIES = 3


def run_skopeo(args: List[str]) -> Tuple[int, str, str]:
    p = subprocess.run(["skopeo", *args], capture_output=True, text=True, timeout=TRY_SECONDS)
    return p.returncode, p.stdout, p.stderr


def digest_at(run: Run, ref: str, *, stranger: bool = False) -> Tuple[str, Optional[str]]:
    """('there', digest) | ('absent', None) | ('not public', None). Anything else is a Failed: could not read."""
    args = ["inspect", "--no-tags", "--format", "{{.Digest}}"] + (["--no-creds"] if stranger else []) + [f"docker://{ref}"]
    code, out, err = run(args)
    if code == 0:
        return "there", out.strip()
    low = err.lower()
    if any(w in low for w in _ABSENT):
        return "absent", None
    if _NOT_PUBLIC_RE.search(low):
        return "not public", None
    raise Failed(f"could not read {ref}: {err.strip()[-200:]}")


def copy(run: Run, src: str, dst: str, say=print) -> None:
    for attempt in range(1, TRIES + 1):
        try:
            code, _out, err = run(["copy", "--preserve-digests", "--retry-times", "2", f"docker://{src}", f"docker://{dst}"])
        except subprocess.TimeoutExpired:
            if attempt == TRIES:
                raise Failed(f"the copy to {dst} ran into its limit of {TRY_SECONDS} s {TRIES} times")
            say(f"::warning::the copy to {dst} ran into its limit of {TRY_SECONDS} s (try {attempt} of {TRIES}): once more")
            continue
        if code != 0:
            raise Failed(f"the copy to {dst} failed: {err.strip()[-300:]}")
        return


def read_back(run: Run, ref: str, digest: str) -> None:
    state, have = digest_at(run, ref)
    if state != "there" or have != digest:
        raise Failed(f"{ref} reads back {have or state}, the list says {digest}")


def publish(doc: Dict[str, Any], version: str, dest: str, *, run: Run = run_skopeo, sleep=time.sleep, say=print) -> List[str]:
    """Copy, move the tags, read back. Returns the names a stranger cannot read yet."""
    release = release_of(doc, version)
    tag = release["version"]
    prefix, images = images_of(release)
    read_from_us = 0
    for name, digest in images:
        ref = f"{dest}/{name}:{tag}"
        state, have = digest_at(run, ref)
        if state == "there" and have == digest:
            say(f"{name}: already there")
            continue
        if state == "there":
            raise Failed(f"{ref} holds {have}, the list says {digest}: a published version is not written over")
        if read_from_us:
            sleep(PAUSE_SECONDS)
        copy(run, f"{prefix}/{name}@{digest}", ref, say)
        read_from_us += 1
        read_back(run, ref, digest)
        say(f"{name}: copied ({digest[:19]})")

    if is_newest(doc, release):
        for name, digest in images:          # every image is there under its version: only now do the moving tags move
            for moving in MOVING:
                ref = f"{dest}/{name}:{moving}"
                if digest_at(run, ref) != ("there", digest):
                    copy(run, f"{dest}/{name}@{digest}", ref, say)
                    read_back(run, ref, digest)
        say(f"{' and '.join(MOVING)} point at {tag}")
    else:
        say(f"{tag} is not the newest release: {' and '.join(MOVING)} stay where they are")

    hidden = []
    for name, digest in images:
        state, have = digest_at(run, f"{dest}/{name}:{tag}", stranger=True)
        if state == "not public":
            hidden.append(name)
            say(f"::warning::{name}: not public yet, a stranger is refused (package settings, change visibility)")
        elif have != digest:
            raise Failed(f"a stranger reads {have or state} for {name}:{tag}, the list says {digest}")
    return hidden


def old_versions(doc: Dict[str, Any], name: str, versions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The package's versions the list no longer names: not one of its digests, not one of its versions' tags, and not
    what `stable` or `latest` points at."""
    digests: Set[str] = set()
    tags: Set[str] = set(MOVING)
    for r in doc["releases"]:
        tags.add(r["version"])
        digests.add(str(((r.get("images") or {}).get("digests") or {}).get(name)))
    out = []
    for v in versions:
        its_tags = set((((v.get("metadata") or {}).get("container") or {}).get("tags")) or [])
        if v.get("name") not in digests and not (its_tags & tags):
            out.append(v)
    return out


Api = Callable[[str, str], Any]


def github_api(token: str) -> Api:
    def call(method: str, path: str) -> Any:
        req = urllib.request.Request(f"https://api.github.com{path}", method=method, headers={
            "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}", "User-Agent": "release-copy"})
        with urllib.request.urlopen(req, timeout=40) as resp:
            body = resp.read()
        return json.loads(body) if body else None
    return call


def delete_old(doc: Dict[str, Any], version: str, dest: str, api: Api, *, say=print) -> int:
    """Delete what the list no longer names. A refusal is a warning: the images that count are out by then."""
    host, _, path = dest.partition("/")
    owner, _, space = path.partition("/")
    if host != "ghcr.io" or not owner:
        return 0
    deleted = 0
    for name, _digest in images_of(release_of(doc, version))[1]:
        package = urllib.parse.quote(f"{space}/{name}" if space else name, safe="")
        try:
            base = f"/users/{owner}/packages/container/{package}"
            try:
                versions = api("GET", f"{base}/versions?per_page=100")
            except urllib.error.HTTPError as e:
                if e.code not in (403, 404):
                    raise
                base = f"/orgs/{owner}/packages/container/{package}"
                versions = api("GET", f"{base}/versions?per_page=100")
            for old in old_versions(doc, name, versions or []):
                api("DELETE", f"{base}/versions/{int(old['id'])}")
                deleted += 1
                say(f"{name}: deleted {str(old.get('name'))[:19]}, which the list no longer names")
        except Exception as e:  # noqa: BLE001 - tidying: every failure here is said, none stops the run
            say(f"::warning::{name}: old versions were not deleted ({type(e).__name__} {getattr(e, 'code', '')})".rstrip())
    return deleted


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", required=True, help="a version the signed release list names")
    ap.add_argument("--dest", required=True, help="e.g. ghcr.io/<owner>/theprotocol")
    ap.add_argument("--list", default=rc.DEFAULT_URL, help="the release list (default: %(default)s)")
    args = ap.parse_args(argv)
    try:
        doc = checked(fetch_list(args.list))
        publish(doc, args.version, args.dest.rstrip("/"))
    except Refused as e:
        print(f"::error::refused: {e}")
        return 1
    except (Failed, OSError, ValueError, subprocess.TimeoutExpired) as e:
        print(f"::error::{e}")
        return 1
    token = os.environ.get("GH_TOKEN")
    if token:
        delete_old(doc, args.version, args.dest.rstrip("/"), github_api(token))
    return 0


if __name__ == "__main__":
    sys.exit(main())
