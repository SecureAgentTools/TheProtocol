#!/usr/bin/env python3
"""Docker removal gate (V0674 74-CI1, order gwo_347eddc0e4226518694e29e2).

`docker rm NAME` leaves a container's ANONYMOUS volumes behind: postgres:16-alpine and postgres:18.6 declare a VOLUME, so every throwaway Postgres leaves one
(about 67 MB; 7 image-build runs on 2026-11-22 did, on branches whose workflow still had `docker rm -f "$PG"`). `-v` (or `--volumes`) takes them with it, and `--rm`
does not save them (its removal races the explicit one).

The rule, over the workflow files and the shell scripts this repository tracks: every `docker rm` / `docker container rm` carries -v or --volumes, unless its line says
why it need not with `# volumes-ok: <reason>`. Comment lines and trailing comments are not code. Python scripts that call docker through subprocess lists are held by their own
tests (scripts/test_databases.py, tests/test_test_databases_helper.py). The runtime half is .forgejo/checks/job_volumes.sh, which a CI step uses to FAIL when a volume
it recorded is still there.

  python3 .forgejo/checks/docker_rm_volumes.py [ROOT]      exit 1, naming each file:line, when a removal lacks it
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

RM = re.compile(r"\bdocker\s+(?:container\s+)?rm\b((?:\s+-[A-Za-z-]+)*)")
OK_MARK = re.compile(r"#\s*volumes-ok:\s*\S")
SCOPES = (".forgejo/workflows/", ".forgejo/checks/")


def has_v(flags: str) -> bool:
    return any(t == "--volumes" or (t.startswith("-") and not t.startswith("--") and "v" in t[1:]) for t in flags.split())


def code_of(line: str) -> str:
    """The line without its comment: a full-line comment is nothing, a trailing ` # ...` is cut (the ok-mark is read from the whole line)."""
    s = line.strip()
    if s.startswith("#"):
        return ""
    return re.split(r"\s#\s", line, maxsplit=1)[0]


def offenders_in(text: str, name: str = "<text>"):
    bad = []
    for n, line in enumerate(text.splitlines(), 1):
        code = code_of(line)
        for m in RM.finditer(code):
            if not has_v(m.group(1)) and not OK_MARK.search(line):
                bad.append(f"{name}:{n}: {line.strip()[:130]}")
    return bad


def _in_scope(p: str) -> bool:
    return bool(p) and (p.endswith(".sh") or (p.endswith((".yml", ".yaml")) and p.startswith(SCOPES))) and "/tests/" not in p and not p.startswith("tests/")


def tracked(root: pathlib.Path):
    """The workflow and shell files to read: what git tracks; and where git is absent or lists nothing (a `git archive` export, a staged copy, an image without git) a walk of the
    same tree with the same scope. A gate that listed nothing used to print `read 0 files` and pass."""
    try:
        out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.split("\n")
    except OSError:
        out = []
    files = [p for p in out if _in_scope(p)]
    if files:
        return files
    skip = {".git", "node_modules"}
    walked = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), root)
            if _in_scope(rel) and "/tests/" not in "/" + rel:
                walked.append(rel)
    return sorted(walked)


def main(argv) -> int:
    root = pathlib.Path(argv[1] if len(argv) > 1 else ".").resolve()
    files = tracked(root)
    bad = []
    for rel in files:
        try:
            bad += offenders_in((root / rel).read_text(encoding="utf-8"), rel)
        except (OSError, UnicodeDecodeError):
            continue
    print(f"docker removals: {len(files)} workflow and shell files read, {len(bad)} without -v")
    if not files:
        print(f"FATAL: read 0 files under {root}: a gate that reads nothing proves nothing (no workflow or shell file found, with or without git)")
        return 1
    for b in bad:
        print("  " + b)
    if bad:
        print("FATAL: `docker rm` without -v leaves the container's anonymous volumes (a throwaway Postgres: ~67 MB a run). Add -v, or say why not with `# volumes-ok: <reason>`.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
