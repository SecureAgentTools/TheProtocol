#!/usr/bin/env python3
"""No undefined name in the registry or the TEG: hard zero.

WHY a script: the step stood only in ci.yml, so a missing import (V0692, `Any` in routers/fiat_onramp.py) was found by CI
after the push. Run it before a push; ci.yml calls the same file.

A syntax error is a refusal too (exit 2): pyflakes reads nothing of such a file, so a zero would say nothing about it. That can
happen on a host whose python is older than the image's.

    python3 .forgejo/checks/undefined_names.py                 check the repository this runs in
    python3 .forgejo/checks/undefined_names.py --root DIR      the same for the repository at DIR
    python3 .forgejo/checks/undefined_names.py --full FILE     also write every pyflakes finding to FILE (CI's full report)
    python3 .forgejo/checks/undefined_names.py --self-test     the control: a missing import and a syntax error are refused

Needs pyflakes (`pip install pyflakes`). Exit 0 clean, 1 an undefined name, 2 the check could not read its subject.
"""
import argparse
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile

TREES = ("agentvault_registry/src/agentvault_registry", "agentvault_teg_layer_mvp/src")
UNDEFINED = re.compile(r"undefined name|referenced before assignment")


def run(root, trees=TREES, full=None):
    missing = [t for t in trees if not os.path.isdir(os.path.join(root, t))]
    if missing:
        print(f"NOT MEASURED: no such folder under {root}: {', '.join(missing)}")
        return 2
    done = subprocess.run([sys.executable, "-m", "pyflakes", *trees], cwd=root, capture_output=True, text=True)
    if full:
        with open(full, "w", encoding="utf-8") as f:
            f.write(done.stdout)
    # pyflakes exits 0 with nothing to say and 1 with findings; a file it cannot read or parse goes to stderr
    if done.returncode not in (0, 1) or done.stderr.strip():
        print(f"NOT MEASURED (python {sys.version.split()[0]}):")
        print(done.stderr.strip()[:2000] or f"pyflakes ended with {done.returncode}")
        return 2
    found = [line for line in done.stdout.splitlines() if UNDEFINED.search(line)]
    print(f"undefined-name findings: {len(found)} (limit 0)")
    if found:
        print("REGRESSION, undefined names:")
        print("\n".join(found))
        return 1
    return 0


def self_test():
    cases = (("from typing import Dict\n\ndef f() -> Dict[str, Any]:\n    return {}\n", 1, "a missing import"),
             ("def f(:\n    pass\n", 2, "a syntax error"),
             ("from typing import Any, Dict\n\ndef f() -> Dict[str, Any]:\n    return {}\n", 0, "a clean file"))
    bad = []
    for source, want, what in cases:
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "pkg"))
            with open(os.path.join(d, "pkg", "m.py"), "w", encoding="utf-8") as f:
                f.write(source)
            with contextlib.redirect_stdout(io.StringIO()):  # its refusals are expected: keep them out of the log
                got = run(d, trees=("pkg",))
        if got != want:
            bad.append(f"{what}: expected {want}, got {got}")
    print("self-test FAILED: " + "; ".join(bad) if bad else "self-test ok")
    return 1 if bad else 0


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    p.add_argument("--full")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    try:
        import pyflakes  # noqa: F401
    except ImportError:
        print("NOT MEASURED: pyflakes is not installed (pip install pyflakes)")
        return 2
    return self_test() if a.self_test else run(a.root, full=a.full)


if __name__ == "__main__":
    sys.exit(main())
