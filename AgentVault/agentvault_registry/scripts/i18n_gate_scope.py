#!/usr/bin/env python3
"""The raw-key gate's SCOPE, computed from the router (V0669 T4, order gwo_cc00fc11; gwo_3c8bc2ec).

The gate (i18n_gate_rawkeys.py) read a hand-kept list of files: at V0668 it scanned 213 files, 39 of them views, while src/router/index.ts mounts 170 views, so a view
nobody added to the list (the whole Code changes and Contributions area) was never checked and a pass said nothing about it. The scope is now the files the app can reach:

  seeds     every view the router mounts (a static or dynamic import in src/router/index.ts), the app shell (src/App.vue, src/main.ts) and the layouts it names
  closure   every .vue/.ts file those import inside src (`@/...` and relative paths, a directory's index file), followed until nothing new appears

Not source: a test file, a .d.ts, a .json bundle, a `?raw` markdown import, anything outside src. The hand lists in the gate stay only for what nothing imports.
`mounted_scope(src_dir)` returns {'files': [...], 'mounted_views': [...]} with paths as 'src/...' (the gate's own spelling, relative to the console directory).
"""
from __future__ import annotations

import os
import pathlib
import re
from typing import Dict, List, Optional, Set

_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)(['"])([^'"\n]+)\1""")
_EXTS = (".vue", ".ts", ".js")
_SKIP_SUFFIX = (".test.ts", ".spec.ts", ".d.ts", ".test.js")
_SHELL = ("src/App.vue", "src/main.ts")


def _is_source(rel: str) -> bool:
    return rel.endswith(_EXTS) and not rel.endswith(_SKIP_SUFFIX)


def _resolve(spec: str, importer: pathlib.PurePosixPath, root: pathlib.Path) -> Optional[str]:
    """A module specifier to a 'src/...' path of an existing source file, or None (a package, an asset, a ?raw import, a path outside src, a miss)."""
    if "?" in spec:
        return None
    if spec.startswith("@/"):
        base = pathlib.PurePosixPath("src") / spec[2:]
    elif spec.startswith("."):
        base = pathlib.PurePosixPath(*importer.parent.parts) / spec
    else:
        return None
    parts: List[str] = []
    for p in base.parts:
        if p == "..":
            if not parts:
                return None
            parts.pop()
        elif p != ".":
            parts.append(p)
    if not parts or parts[0] != "src":
        return None
    cand = pathlib.PurePosixPath(*parts)
    for c in [cand] + [cand.with_name(cand.name + e) for e in _EXTS] + [cand / ("index" + e) for e in _EXTS]:
        full = root / pathlib.Path(*c.parts)
        if full.is_file() and _is_source(str(c)):
            return str(c)
    return None


def _imports(text: str) -> List[str]:
    return [m.group(2) for m in _IMPORT.finditer(text)]


def mounted_scope(src_dir) -> Dict[str, List[str]]:
    src = pathlib.Path(os.path.abspath(src_dir))   # not resolve(): CI stages the console's source as a symlink (<console>/src -> /w/fe_src) and '@/' imports resolve under <console>
    root = src.parent
    router = src / "router" / "index.ts"
    seeds: Set[str] = {s for s in _SHELL if (root / s).is_file()}
    mounted: Set[str] = set()
    if router.is_file():
        for spec in _imports(router.read_text(encoding="utf-8", errors="replace")):
            rel = _resolve(spec, pathlib.PurePosixPath("src/router/index.ts"), root)
            if rel:
                seeds.add(rel)
                if rel.startswith("src/views/") and rel.endswith(".vue"):
                    mounted.add(rel)
    seen: Set[str] = set()
    todo = sorted(seeds)
    while todo:
        rel = todo.pop()
        if rel in seen:
            continue
        seen.add(rel)
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for spec in _imports(text):
            nxt = _resolve(spec, pathlib.PurePosixPath(rel), root)
            if nxt and nxt not in seen:
                todo.append(nxt)
    return {"files": sorted(seen), "mounted_views": sorted(mounted)}


if __name__ == "__main__":      # python3 i18n_gate_scope.py [src dir]: print the scope's numbers
    import sys
    r = mounted_scope(sys.argv[1] if len(sys.argv) > 1 else "src")
    print(f"files={len(r['files'])} mounted_views={len(r['mounted_views'])}")
