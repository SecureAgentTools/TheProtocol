"""90-OP: the switch table of the operator chapter on chat, the Guild and organizations, made from config/switches.json.

The chapter holds one table, right after the sentence MARKER. It lists every switch of the three areas (by the names'
prefixes below, plus a few named ones) with its default in the code as the manifest records it, and the values the
manifest names. It states no live value: what a registry runs is read from that registry.

    python scripts/gen_operator_switch_table.py --check     exit 1 when the chapter's table is not what the manifest makes
    python scripts/gen_operator_switch_table.py --write     write the table into the chapter
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent                       # agentvault_registry/
MANIFEST = ROOT / "config" / "switches.json"
CHAPTER = (ROOT / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "assets" / "docs"
           / "operator" / "23_chat_guild_organizations.md")
MARKER = ("The table below is made from `agentvault_registry/config/switches.json` by "
          "`agentvault_registry/scripts/gen_operator_switch_table.py`; do not edit it by hand.")

# area, the name prefixes that belong to it, and the names outside those prefixes that belong to it too
AREAS = (
    ("Chat", ("CHAT_",), ()),
    ("Guild", ("GUILD_",), ("TREATY_GUILD_MODE", "TRUST_FOLD_MODE")),
    ("Organizations", ("ORG_",), ("FIAT_ORG_TOPUP_ENABLED", "LIABILITY_ISSUE_ORG_ADMIN_ONLY",
                                  "REACTOR_ORG_LIFECYCLE_NOTIFICATION_ENABLED")),
)


def manifest(path: Path = MANIFEST) -> list:
    return json.loads(path.read_text(encoding="utf-8"))["switches"]


def area_of(name: str) -> str | None:
    for area, prefixes, named in AREAS:
        if name.startswith(prefixes) or name in named:
            return area
    return None


def _values(s: dict) -> str:
    if s.get("values"):
        return ", ".join(f"`{v}`" for v in s["values"])
    d = str(s.get("default", "")).lower()
    if s.get("type") == "number" or d.lstrip("-").replace(".", "", 1).isdigit():
        return "a number"
    if d in ("true", "false"):
        return "`true` or `false`"
    return ""


def rows(switches: list) -> list:
    order = {a[0]: i for i, a in enumerate(AREAS)}
    picked = [s for s in switches if area_of(s["name"]) and not s.get("retired")]
    picked.sort(key=lambda s: (order[area_of(s["name"])], s["name"]))
    return [(area_of(s["name"]), s["name"], s.get("default"), _values(s)) for s in picked]


def table(switches: list) -> str:
    out = ["| Area | Switch | Default in the code | Values |", "|---|---|---|---|"]
    for area, name, default, values in rows(switches):
        shown = f"`{default}`" if default not in (None, "") else "unset"
        out.append(f"| {area} | `{name}` | {shown} | {values} |")
    return "\n".join(out)


def split(text: str) -> tuple:
    """The chapter around its table: (before and the marker, the table, after). The table is every line from the first
    one after the marker's blank line up to the next blank line."""
    head, sep, rest = text.partition(MARKER + "\n\n")
    if not sep:
        raise SystemExit(f"{CHAPTER.name}: the marker sentence is missing")
    body, nl, tail = rest.partition("\n\n")
    return head + sep, body, nl + tail


def check(text: str, switches: list) -> list:
    _, body, _ = split(text)
    want = table(switches)
    if body == want:
        return []
    have_lines, want_lines = body.splitlines(), want.splitlines()
    for i, (h, w) in enumerate(zip(have_lines, want_lines)):
        if h != w:
            return [f"table line {i + 1}: the chapter has {h!r}, the manifest makes {w!r}"]
    return [f"the chapter's table has {len(have_lines)} lines, the manifest makes {len(want_lines)}"]


def main(argv: list) -> int:
    text = CHAPTER.read_text(encoding="utf-8")
    switches = manifest()
    if argv[1:] == ["--check"]:
        problems = check(text, switches)
        for p in problems:
            print(p)
        return 1 if problems else 0
    if argv[1:] == ["--write"]:
        head, _, tail = split(text)
        CHAPTER.write_text(head + table(switches) + tail, encoding="utf-8")
        print(f"wrote the table of {CHAPTER.name}: {len(rows(switches))} switches")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
