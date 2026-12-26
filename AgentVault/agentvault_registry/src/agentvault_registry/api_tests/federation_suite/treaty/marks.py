"""The mark of every check that uses both sides, for the case "two networks" (87-TS, section 3 of the order).

    works         the act is open under a treaty; the check runs as it is, and it really crosses the border
    own           it reads what a registry says about itself; the treaty changes nothing about the answer; the check runs as it is
    refused       the act is not open; a row of the refused table measures the refusal (`treaty/refused.py`)
    one_network   it asks something that only exists inside one network (a shared root, one unit of account); not run here
    not_measured  it could not be measured here; named with the reason, never counted as passed

A check that uses both sides and has no mark is named and the run is red, so a new check cannot slip through unmarked. Which checks
use both sides is read from the registered checks (`uses_both_sides`: the registries they require stand on both frames); the marks file
may name more (a check that dials the other side without saying so in `requires`), and every name in it must be a registered check.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

WORKS, OWN, REFUSED, ONE_NETWORK, NOT_MEASURED = "works", "own", "refused", "one_network", "not_measured"
MARKS = (WORKS, OWN, REFUSED, ONE_NETWORK, NOT_MEASURED)
RUN_AS_THEY_ARE = (WORKS, OWN)
MARKS_FILE = Path(__file__).with_name("treaty_marks.json")


def load_marks(path: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    """{check id: {"mark": ..., "reason": ...}} from the marks file (the id is "category/name")."""
    doc = json.loads((path or MARKS_FILE).read_text(encoding="utf-8"))
    return dict(doc.get("marks") or {})


DOOR_SHAPE = re.compile(r"^(registry|ledger|store) (GET|POST|PUT|PATCH|DELETE) /\S+$")


def doors_of(marks: Dict[str, Dict[str, Any]], cid: str) -> List[str]:
    """The doors (lane, method, path as the doors part of the suite lists them) that refuse what a one_network check asks across the border."""
    return [d for d in (marks.get(cid) or {}).get("doors") or [] if isinstance(d, str)]


def _bad_doors(v: Any) -> bool:
    """A one_network mark must name at least one door, each of the form `lane METHOD /path`; a mark of another kind must not carry any."""
    if not isinstance(v, dict):
        return True
    ds = v.get("doors")
    if v.get("mark") == ONE_NETWORK:
        return not (isinstance(ds, list) and ds and all(isinstance(d, str) and DOOR_SHAPE.match(d) for d in ds))
    return ds is not None


def check_id(spec: Any) -> str:
    return f"{spec.category}/{spec.name}"


def uses_both_sides(spec: Any, registries: Dict[str, Any]) -> bool:
    """True when the check's required registries stand on both frames (a frame-a one and a frame-b one)."""
    frames = {registries[label].frame for label in (spec.requires or []) if label in registries}
    return {"frame-a", "frame-b"} <= frames


def both_sided(specs: Iterable[Any], registries: Dict[str, Any], marks: Dict[str, Dict[str, str]]) -> List[Any]:
    """The checks that use both sides: those the rule finds and those the marks file names."""
    return [s for s in specs if uses_both_sides(s, registries) or check_id(s) in marks]


def problems(specs: Iterable[Any], registries: Dict[str, Any], marks: Dict[str, Dict[str, str]]) -> Dict[str, List[str]]:
    """What is wrong with the marks against the registered checks: `unmarked` (a both-sided check with no mark: the run is red),
    `unknown` (a mark that names no registered check), `invalid` (a mark outside the five, with no reason, a one_network mark that names no door
    of the doors part, or any other mark that names one)."""
    specs = list(specs)
    ids = {check_id(s) for s in specs}
    unmarked = sorted(check_id(s) for s in specs if uses_both_sides(s, registries) and check_id(s) not in marks)
    unknown = sorted(k for k in marks if k not in ids)
    invalid = sorted(k for k, v in marks.items()
                     if not isinstance(v, dict) or v.get("mark") not in MARKS or not str(v.get("reason") or "").strip() or _bad_doors(v))
    return {"unmarked": unmarked, "unknown": unknown, "invalid": invalid}


def split(specs: Iterable[Any], marks: Dict[str, Dict[str, str]]) -> Dict[str, List[Any]]:
    """The marked checks by mark, in registration order."""
    out: Dict[str, List[Any]] = {m: [] for m in MARKS}
    for s in specs:
        v = marks.get(check_id(s))
        if v and v.get("mark") in out:
            out[v["mark"]].append(s)
    return out
