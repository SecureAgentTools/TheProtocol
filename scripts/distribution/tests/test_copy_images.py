"""The copy of a release's images to GitHub's package registry (90-PU): what it refuses, the order it keeps, what it
deletes, and the rules of the workflow that runs it. No network: skopeo and GitHub are stand-ins."""
from __future__ import annotations

import base64
import re
import sys
import urllib.error
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import copy_images as ci  # noqa: E402
import release_channel as rc  # noqa: E402

NAMES = ("auditor", "cert-writer", "directory", "event-store", "registry", "teg-layer")
PREFIX, DEST = "images.example/theprotocol", "ghcr.io/owner/theprotocol"
KEY = Ed25519PrivateKey.generate()
PUB = KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def dg(*parts) -> str:
    return "sha256:" + (("".join(parts)).encode().hex() * 64)[:64]


def release(version: str) -> dict:
    return {"version": version, "kind": "stable",
            "images": {"prefix": PREFIX, "tag": version, "digests": {n: dg(n, version) for n in NAMES}}}


def signed(*versions: str) -> dict:
    doc = {"schema": rc.SCHEMA, "version": versions[0], "releases": [release(v) for v in versions]}
    doc["signature"] = {"alg": "Ed25519", "kid": rc.kid_of(PUB), "sig": base64.b64encode(KEY.sign(rc.canonical(doc))).decode()}
    return doc


def listed(*versions: str) -> dict:
    return ci.checked(signed(*versions), base64.b64encode(PUB).decode())


DENIED = "reading manifest: errcode denied: requested access to the resource is denied"
#: what GitHub's registry said on 2026-12-27 to a stranger asking for a package that does not exist (skopeo 1.13.3)
TOKEN_REFUSED = "Requesting bearer token: invalid status code from registry 403 (Forbidden)"


class Registry:
    """skopeo, over a dictionary of tags. Our host holds the images of every release it is asked for by digest."""

    def __init__(self, *, private=(), lie=None, fail_copy_of=None, stranger_says=DENIED, unmade_says=None):
        self.tags, self.calls, self.slept, self.private, self.lie, self.fail_copy_of = {}, [], [], set(private), lie, fail_copy_of
        self.stranger_says, self.unmade_says = stranger_says, unmade_says      # unmade_says: of a package nobody made yet

    def run(self, args):
        self.calls.append(args)
        ref = args[-1][len("docker://"):]
        if args[0] == "copy":
            src = args[-2][len("docker://"):]
            if self.fail_copy_of and self.fail_copy_of in src:
                return 1, "", "connection reset"
            digest = src.split("@")[1]
            self.tags[ref] = self.lie or digest
            return 0, "", ""
        name = ref.rsplit("/", 1)[1].split(":")[0]
        if "--no-creds" in args and name in self.private:
            return 1, "", self.stranger_says
        if ref in self.tags:
            return 0, self.tags[ref] + "\n", ""
        if self.unmade_says and not any(t.startswith(ref.rsplit(":", 1)[0] + ":") for t in self.tags):
            return 1, "", self.unmade_says
        return 1, "", "reading manifest x: manifest unknown"

    def go(self, doc, version):
        return ci.publish(doc, version, DEST, run=self.run, sleep=self.slept.append, say=lambda *_: None)

    def copies(self):
        return [c[-1][len("docker://"):] for c in self.calls if c[0] == "copy"]


def test_a_list_with_a_broken_signature_copies_nothing():
    doc = signed("1.0.0-beta.44")
    doc["releases"][0]["images"]["digests"]["registry"] = dg("another")          # changed after it was signed
    with pytest.raises(ci.Refused, match="does not verify"):
        ci.checked(doc, base64.b64encode(PUB).decode())
    with pytest.raises(ci.Refused):
        ci.checked(signed("1.0.0-beta.44"))                                       # signed by a key this kit does not carry
    with pytest.raises(ci.Refused):
        ci.checked({"releases": [release("1.0.0-beta.44")]}, base64.b64encode(PUB).decode())


def test_a_version_the_list_does_not_name_is_refused():
    reg = Registry()
    for version in ("1.0.0-beta.45", "latest", "1.0.0-beta.44; rm -rf /", ""):
        with pytest.raises(ci.Refused, match="names no version"):
            reg.go(listed("1.0.0-beta.44", "1.0.0-beta.43"), version)
    assert reg.calls == []
    reg.go(listed("1.0.0-beta.44"), "v1.0.0-beta.44")                             # a tag written with a v is the same version
    assert f"{DEST}/registry:1.0.0-beta.44" in reg.tags


def test_every_image_is_copied_by_its_digest_and_a_second_run_copies_nothing():
    reg, doc = Registry(), listed("1.0.0-beta.44")
    assert reg.go(doc, "1.0.0-beta.44") == []
    srcs = [c[-2] for c in reg.calls if c[0] == "copy" and c[-2].startswith(f"docker://{PREFIX}")]
    assert srcs == [f"docker://{PREFIX}/{n}@{dg(n, '1.0.0-beta.44')}" for n in NAMES]
    assert all("--preserve-digests" in c for c in reg.calls if c[0] == "copy")
    for n in NAMES:
        for tag in ("1.0.0-beta.44", "stable", "latest"):
            assert reg.tags[f"{DEST}/{n}:{tag}"] == dg(n, "1.0.0-beta.44")
    before = len(reg.copies())
    reg.go(doc, "1.0.0-beta.44")
    assert len(reg.copies()) == before


class Stalls(Registry):
    """The copy of one image stands still `times` times before it goes through."""

    def __init__(self, image, times):
        super().__init__()
        self.image, self.left = image, times

    def run(self, args):
        if args[0] == "copy" and self.image in args[-1] and self.left:
            self.calls.append(args)
            self.left -= 1
            raise ci.subprocess.TimeoutExpired("skopeo", ci.TRY_SECONDS)
        return super().run(args)


def test_a_try_that_runs_into_its_limit_is_repeated():
    reg, said = Stalls("directory", 2), []
    assert ci.publish(listed("1.0.0-beta.44"), "1.0.0-beta.44", DEST, run=reg.run, sleep=reg.slept.append, say=said.append) == []
    assert reg.tags[f"{DEST}/directory:1.0.0-beta.44"] == dg("directory", "1.0.0-beta.44")
    assert len([c for c in reg.copies() if c == f"{DEST}/directory:1.0.0-beta.44"]) == 3
    assert sum("ran into its limit" in line for line in said) == 2


def test_after_the_third_try_the_job_fails_and_names_the_image():
    reg = Stalls("directory", 99)
    with pytest.raises(ci.Failed, match="directory:1.0.0-beta.44 ran into its limit of 300 s 3 times"):
        reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    assert len([c for c in reg.copies() if "directory" in c]) == 3
    assert not any("event-store" in c for c in reg.copies())


def test_every_call_to_skopeo_has_the_limit(monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw)
        return ci.subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(ci.subprocess, "run", fake)
    ci.run_skopeo(["inspect", "docker://x"])
    assert seen["timeout"] == 300 and ci.TRIES == 3


def test_another_digest_after_the_copy_is_red():
    reg = Registry(lie=dg("another"))
    with pytest.raises(ci.Failed, match="reads back"):
        reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    assert len(reg.copies()) == 1 and not any(t.endswith((":stable", ":latest")) for t in reg.tags)


def test_a_published_version_is_not_written_over():
    reg = Registry()
    reg.tags[f"{DEST}/registry:1.0.0-beta.44"] = dg("another")
    with pytest.raises(ci.Failed, match="not written over"):
        reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    assert reg.tags[f"{DEST}/registry:1.0.0-beta.44"] == dg("another")


def test_stable_and_latest_move_only_when_all_images_are_there():
    reg = Registry(fail_copy_of="teg-layer")                                      # the last of the six
    with pytest.raises(ci.Failed):
        reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    assert [t for t in reg.tags if t.endswith((":stable", ":latest"))] == []
    assert len(reg.tags) == 5
    good = Registry()
    good.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    order = good.copies()
    first_moving = next(i for i, ref in enumerate(order) if ref.endswith((":stable", ":latest")))
    assert first_moving == len(NAMES), order


def test_an_older_release_does_not_take_stable_back():
    reg, doc = Registry(), listed("1.0.0-beta.44", "1.0.0-beta.43")
    reg.go(doc, "1.0.0-beta.44")
    reg.go(doc, "1.0.0-beta.43")
    assert reg.tags[f"{DEST}/registry:1.0.0-beta.43"] == dg("registry", "1.0.0-beta.43")
    assert reg.tags[f"{DEST}/registry:stable"] == dg("registry", "1.0.0-beta.44")


def test_the_pause_stands_between_two_images_read_from_our_host():
    reg = Registry()
    reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    assert reg.slept == [ci.PAUSE_SECONDS] * (len(NAMES) - 1) and ci.PAUSE_SECONDS >= 10
    again = Registry()
    again.tags.update({f"{DEST}/{n}:1.0.0-beta.44": dg(n, "1.0.0-beta.44") for n in NAMES[:5]})
    again.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    assert again.slept == []                                                      # one image read: nothing to wait between


def test_a_stranger_who_is_refused_is_not_a_failure():
    reg = Registry(private={"registry", "auditor"})
    assert reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44") == ["auditor", "registry"]
    assert any("--no-creds" in c for c in reg.calls)


@pytest.mark.parametrize("words", [
    TOKEN_REFUSED, DENIED, "unauthorized: authentication required", "received unexpected HTTP status: 401 Unauthorized",
    "Forbidden", "received unexpected HTTP status: 403", "invalid status code from registry 401"])
def test_a_refusal_in_any_words_is_not_public_yet(words):
    reg = Registry(private={"registry"}, stranger_says=words)
    assert reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44") == ["registry"]


def test_a_package_that_is_not_there_yet_may_be_refused_and_is_copied():
    reg = Registry(unmade_says=TOKEN_REFUSED)
    reg.go(listed("1.0.0-beta.44"), "1.0.0-beta.44")
    assert {r for r in reg.copies() if r.endswith(":1.0.0-beta.44")} == {f"{DEST}/{n}:1.0.0-beta.44" for n in NAMES}


def test_a_number_inside_a_version_or_a_digest_is_no_refusal():
    reg = Registry()
    reg.run = lambda args: (1, "", f"reading manifest 1.0.0-beta.403 in {DEST}/x@sha256:ab403cd: i/o timeout")
    with pytest.raises(ci.Failed, match="could not read"):
        ci.digest_at(reg.run, f"{DEST}/x:1.0.0-beta.403")


def test_an_answer_that_is_neither_is_a_failure():
    reg = Registry()
    reg.run = lambda args: (1, "", "dial tcp: i/o timeout")
    with pytest.raises(ci.Failed, match="could not read"):
        ci.publish(listed("1.0.0-beta.44"), "1.0.0-beta.44", DEST, run=reg.run, sleep=lambda *_: None, say=lambda *_: None)


@pytest.mark.parametrize("name,digest", [("registry; true", dg("x")), ("../x", dg("x")), ("registry", "sha256:abc"),
                                         ("registry", "latest")])
def test_an_entry_that_is_not_a_name_and_a_digest_is_refused(name, digest):
    r = release("1.0.0-beta.44")
    r["images"]["digests"] = {name: digest}
    with pytest.raises(ci.Refused):
        ci.images_of(r)


def version(vid: int, digest: str, *tags: str) -> dict:
    return {"id": vid, "name": digest, "metadata": {"container": {"tags": list(tags)}}}


def test_what_the_list_names_is_never_in_the_delete_list():
    doc = listed("1.0.0-beta.44", "1.0.0-beta.43")
    have = [version(1, dg("registry", "1.0.0-beta.44"), "1.0.0-beta.44", "stable", "latest"),
            version(2, dg("registry", "1.0.0-beta.43")),                          # named by its digest, its tag gone
            version(3, dg("registry", "rebuilt"), "1.0.0-beta.43"),               # named by its tag
            version(4, dg("registry", "old"), "1.0.0-beta.42"),
            version(5, dg("registry", "loose")),
            version(6, dg("registry", "pointed"), "stable")]
    assert [v["id"] for v in ci.old_versions(doc, "registry", have)] == [4, 5]


@pytest.mark.parametrize("at_users", [404, 403])
def test_old_versions_are_deleted_and_a_refusal_is_only_a_warning(at_users):
    doc, calls, said = listed("1.0.0-beta.44"), [], []

    def api(method, path):
        calls.append((method, path))
        if path.startswith("/users/"):
            raise urllib.error.HTTPError(path, at_users, "no", None, None)
        if method == "GET":
            return [version(7, dg("old"), "1.0.0-beta.1")]
        if "%2Fregistry/" in path:
            raise urllib.error.HTTPError(path, 403, "Forbidden", None, None)
        return None
    assert ci.delete_old(doc, "1.0.0-beta.44", DEST, api, say=said.append) == len(NAMES) - 1
    assert ("DELETE", "/orgs/owner/packages/container/theprotocol%2Fauditor/versions/7") in calls
    assert any(s.startswith("::warning::registry") and "403" in s for s in said)


def test_the_workflow_keeps_its_rules():
    text = (ROOT / ".github" / "workflows" / "packages.yml").read_text(encoding="utf-8")
    code = "\n".join(line.split(" #")[0] for line in text.splitlines() if not line.lstrip().startswith("#"))
    uses = re.findall(r"uses:\s*(\S+)", code)
    assert uses and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u) for u in uses), uses
    assert "pull_request" not in code and "push:" not in code and "secrets." not in code
    assert re.search(r"^permissions: \{\}$", code, re.M)
    assert re.findall(r"^\s+(\w[\w-]*): write$", code, re.M) == ["packages"]
    assert "if: github.repository == 'SecureAgentTools/TheProtocol'" in code
    # a typed value reaches a shell only through env: no run line holds an expression
    runs = re.findall(r"^\s*(?:- )?run: (.*)$", code, re.M)
    assert runs and not any("${{" in r for r in runs), runs
    jobs = re.findall(r"^  ([\w-]+):$", code.split("\njobs:")[1], re.M)
    assert jobs == ["copy-images"]
    other = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "packages: write" not in other
