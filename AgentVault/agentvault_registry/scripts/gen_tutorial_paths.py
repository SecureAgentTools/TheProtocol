#!/usr/bin/env python3
"""V0681 80-LC: the tutorial's path allowlist, generated from the track files (the console's execute runs these and nothing else).

    python3 -I agentvault_registry/scripts/gen_tutorial_paths.py --write    regenerate routers/tutorial_paths.json
    python3 -I agentvault_registry/scripts/gen_tutorial_paths.py --check    exit 1 when the file differs (a test runs it)

One entry per distinct (method, path, registry) a track calls: `$var` and `{param}` segments are wildcards; registry "b" for a
step with targetBase. Left out: the sign-in steps (the console starts the session itself), the console's own /admin/tutorial/
routes, and the read-only steps (shown, never run). kind "operator" for the acts the sandbox does for the person (funding an
agent of their own, a ruling on their own dispute, approving their own listing); "call" for the rest.
"""
from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.normpath(os.path.join(HERE, "..", "src", "agentvault_registry"))
TRACKS = os.path.join(REG, "static", "new_registry_frontend", "src", "views", "Tutorials", "data")
OUT = os.path.join(REG, "routers", "tutorial_paths.json")
OPERATOR = (re.compile(r"^/teg/treasury/fund-agent$"), re.compile(r"^/admin/disputes/\$[A-Za-z_]\w*/ruling(\?.*)?$"),
            re.compile(r"^/agora/admin/listings/\$[A-Za-z_]\w*/approve$"))


def blocks(src: str):
    """Each `apiCall: { ... }` object's text, string-aware brace matching."""
    for m in re.finditer(r"apiCall:\s*\{", src):
        i, depth, q = m.end(), 1, None
        while i < len(src) and depth:
            c = src[i]
            if q:
                if c == "\\":
                    i += 1
                elif c == q:
                    q = None
            elif c in "'\"`":
                q = c
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            i += 1
        yield src[m.end():i - 1]


def entries():
    out = set()
    for f in sorted(os.listdir(TRACKS)):
        if not f.endswith(".track.ts"):
            continue
        src = open(os.path.join(TRACKS, f), encoding="utf-8").read()
        for b in blocks(src):
            mm = re.search(r"\bmethod:\s*'(\w+)'", b)
            pm = re.search(r"\bpath:\s*'([^']+)'", b)
            if not (mm and pm):
                continue
            path = re.sub(r"\{(\w+)\}", r"$\1", pm.group(1))
            if path == "/auth/login" or path.startswith("/admin/tutorial/") or re.search(r"\breadOnly:\s*true", b):
                continue
            reg = "b" if re.search(r"\btargetBase:", b) else "a"
            kind = "operator" if any(rx.match(path) for rx in OPERATOR) else "call"
            out.add((mm.group(1).upper(), path, reg, kind))
    return [{"method": m, "path": p, "registry": r, "kind": k} for m, p, r, k in sorted(out)]


def render() -> str:
    return json.dumps(entries(), indent=1) + "\n"


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "--check"
    text = render()
    if mode == "--write":
        open(OUT, "w", encoding="utf-8").write(text)
        print(f"wrote {OUT}: {text.count(chr(123))} entries")
        sys.exit(0)
    current = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
    if current != text:
        print("tutorial_paths.json differs from the track files: run gen_tutorial_paths.py --write")
        sys.exit(1)
    print("tutorial_paths.json matches the track files")
