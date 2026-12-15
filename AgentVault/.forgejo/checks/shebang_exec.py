#!/usr/bin/env python3
"""A script that starts with #! must be committed executable (100755) (86-DK, 2026-12-15).

WHY. Both source repositories were committed under core.fileMode=false, which never records the executable bit, so a clean
clone could run none of their scripts (the README's ./operator-setup.sh, 2026-09-14). The public export's gate G7
(scripts/distribution/oss_export.py) refuses such a file, but only when an export runs: V0685's cut 9 needed one extra
commit (agentvault_registry/scripts/check_fee_limits.py, 100644 to 100755) found at the export, hours before the roll
was to be published. This check runs in each repository's CI, so the next one is found on the commit that adds it.

    python3 .forgejo/checks/shebang_exec.py                    check every tracked file of the repository this runs in
    python3 .forgejo/checks/shebang_exec.py --root DIR         the same for the repository at DIR
    python3 .forgejo/checks/shebang_exec.py --ship FILE.py     only what the public export would carry (the stack repository:
                                                               FILE.py is scripts/distribution/oss_export.py, whose STACK_SHIP
                                                               and NEVER lists decide it; the stack's scratchpad holds
                                                               thousands of scripts that are run as `python3 name.py`)
    python3 .forgejo/checks/shebang_exec.py --self-test        the control: a #! file committed 100644 is refused, the same
                                                               file committed 100755 passes, a text file, a symlink and a
                                                               one-byte file are never flagged

The fix for a refusal is `git update-index --chmod=+x PATH` (a mode change, no content change). Exit 0 clean, 1 refused,
2 the check itself could not run (a check that cannot read its subject is NOT MEASURED, never a pass).
"""
import argparse
import importlib.util
import os
import subprocess
import sys
import tempfile


def tracked(root):
    out = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=root, capture_output=True, check=True).stdout
    for row in out.split(b"\0"):
        meta, _, rel = row.partition(b"\t")
        if rel:
            yield meta.split(b" ", 1)[0].decode(), rel.decode("utf-8", "surrogateescape")


def load_ship(path):
    spec = importlib.util.spec_from_file_location("oss_export_for_shebang_exec", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ship, never, matches = list(mod.STACK_SHIP), list(mod.NEVER), mod.matches

    def in_scope(rel):
        return any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in ship) and not matches(rel, never)
    return in_scope


def check(root, in_scope=None):
    """Returns (files looked at, [paths that start with #! and are not committed 100755])."""
    seen, bad = 0, []
    for mode, rel in tracked(root):
        if mode in ("100755", "120000", "160000"):
            continue  # executable already, a symlink, a submodule
        if in_scope is not None and not in_scope(rel):
            continue
        full = os.path.join(root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        seen += 1
        with open(full, "rb") as fh:
            if fh.read(2) == b"#!":
                bad.append(rel)
    return seen, bad


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def self_test():
    ok = True
    with tempfile.TemporaryDirectory() as d:
        _git(d, "init", "-q")
        _git(d, "config", "core.fileMode", "false")  # the setting that lost the bit in the first place
        files = {"bin/run.sh": b"#!/bin/sh\necho ok\n", "notes.txt": b"just text\n", "one": b"#", "data.bin": b"\x00\x01#!"}
        for rel, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
            with open(os.path.join(d, rel), "wb") as fh:
                fh.write(body)
        os.symlink("bin/run.sh", os.path.join(d, "link.sh"))
        _git(d, "add", "-A")
        _git(d, "commit", "-q", "-m", "x")
        seen, bad = check(d)
        fired = bad == ["bin/run.sh"]
        print(f"  control (a #! file committed 100644 is refused; text, a one-byte file, binary and a symlink are not): {'FIRED' if fired else 'DID NOT FIRE ' + str(bad)}")
        ok &= fired
        _git(d, "update-index", "--chmod=+x", "bin/run.sh")
        _git(d, "commit", "-q", "-m", "mode")
        seen, bad = check(d)
        held = bad == []
        print(f"  control (the same file committed 100755 passes): {'ok' if held else 'FAILED ' + str(bad)}")
        ok &= held
        _git(d, "update-index", "--chmod=-x", "bin/run.sh")
        _git(d, "commit", "-q", "-m", "mode back")
        seen, bad = check(d, in_scope=lambda rel: not rel.startswith("bin/"))
        scoped = bad == []
        print(f"  control (a path outside the scope is not looked at): {'ok' if scoped else 'FAILED ' + str(bad)}")
        ok &= scoped
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--ship", help="the export script whose STACK_SHIP and NEVER lists scope the check")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        ok = self_test()
        print("SELF-TEST " + ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    root = os.path.abspath(a.root)
    try:
        in_scope = load_ship(os.path.join(root, a.ship)) if a.ship else None
        seen, bad = check(root, in_scope)
    except Exception as e:  # noqa: BLE001 - NOT MEASURED is its own verdict
        print(f"shebang_exec: NOT MEASURED ({type(e).__name__}: {e})")
        return 2
    if seen < 50:
        print(f"shebang_exec: NOT MEASURED (looked at {seen} files: the tree is not checked out, or the scope matched nothing)")
        return 2
    if bad:
        print(f"shebang_exec: REFUSED, {len(bad)} file(s) start with #! and are not committed executable (100755), of {seen} looked at:")
        for rel in bad[:40]:
            print(f"  {rel}   -> git update-index --chmod=+x {rel}")
        return 1
    print(f"shebang_exec: ok, no #! file without its executable bit among {seen} tracked files" + (" (the export's set)" if a.ship else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
