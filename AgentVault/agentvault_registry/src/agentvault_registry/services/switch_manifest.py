"""The switch manifest (V0682 82-ST): config/switches.json, read and checked with the standard library alone.

Every environment name the registry and the TEG read is declared once there: a switch (how its reader takes the value,
its default, what it needs to work, whether it is env-only) or a plain setting in the bulk `config` list. The database
rows that already act as switches stand beside them under a `db:<table>.<column>` name (`db:<table>[<key>]` for one row of
a key/value table); the switches stay in the env files
and nothing new moves into the database, so a later staging step can offer a database step only for these rows.

scripts/switch_scan.py finds the names in the source; tests/test_switch_manifest_v0682.py compares the two both ways;
services/switch_tree resolves each switch for the admin view (GET /api/v1/admin/switches).

A switch entry (only `name` and `component` are required; an entry the scan added and nobody has described yet carries
`"backfilled": true`):
  component      registry | teg | both (both read it, each from its own environment)
  type           bool | mode | number | text | secret (a text or secret value is never shown, only whether it is set)
  parser         bool: the name of an entry of the manifest's `parsers` (which words read as on, what any other word reads as)
  values, other  mode: the words its reader takes, and what it reads any other word as
  states         mode: a word's state when not the usual one (off is OFF, shadow and observe are SHADOW, the rest ON)
  default        the value the code uses when the name is unset
  case           exact: its reader compares the value with its case kept (otherwise every reader here lowercases it)
  read_via       knob: read through core/network_profile (the env first, then the selected network profile file)
  zero_means     number: off | unlimited;  null_means: a database column's NULL, in words
  depends_on     what it needs to work: "NAME=on|off|<word>", "NAME=set", "db:<name>=<word>", "probe:<id>"
  depends_on_when  {word: [needs]}: needs that apply only while the switch reads that word
  env_only       true: changed only in the env file, never from a console (with env_only_reason)
  pair           the switch it must move together with
  scope          frame | operator (from the env catalog: who decides it)
  posture_key    the key /public/registry-config states it under (the registry card's posture block carries the keys of
                 services/registry_card_posture.POSTURE_KEYS; the regulation keys are stated in registry-config alone)
  posture_invert the posture key states the opposite (ledger_gate_inert: true while the outbox switch is off;
                 is_federated_operator: true while minting is disabled)
  catalog_key    the env catalog entry that writes it (services/env_catalog)
  profiles       {profile: value} from config/operator_switches.json
  retired        true: retired, its routes gone or refusing
  tree           the id of the worked example it heads in the admin view
  shows          the names its worked example shows beside its needs (they decide nothing)
  note, refusal  one line each: what it does; how a caller sees it while off
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA = 1
COMPONENTS = ("registry", "teg", "both")
TYPES = ("bool", "mode", "number", "text", "secret")
SCOPES = ("frame", "operator")
ZERO_MEANS = ("off", "unlimited")
STATES = ("ON", "OFF", "SHADOW", "BLOCKED", "UNKNOWN")
PROBES = ("speech_pack", "speech_socket", "opa_audit_policy")
FIELDS = frozenset({
    "name", "component", "type", "parser", "values", "other", "states", "default", "read_via", "zero_means", "null_means",
    "depends_on", "depends_on_when", "env_only", "env_only_reason", "pair", "scope", "posture_key", "posture_invert",
    "catalog_key", "profiles", "retired", "tree", "shows", "note", "refusal", "backfilled", "case",
})
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
DB_NAME = re.compile(r"^db:(?P<table>[a-z][a-z0-9_]*)(?:\.(?P<column>[a-z][a-z0-9_]*)|\[(?P<key>[a-z0-9_]+)\])$")
NEED = re.compile(r"^(?:probe:(?P<probe>[a-z_]+)|(?P<name>db:[a-z0-9_.\[\]]+|[A-Z][A-Z0-9_]+)=(?P<want>[a-z0-9+_-]+))$")


def default_path() -> Path:
    """config/ beside src/: in the image /app/config/switches.json, in a checkout agentvault_registry/config."""
    try:
        here = Path(__file__).resolve().parents[3] / "config" / "switches.json"
        if here.exists():
            return here
    except IndexError:
        pass
    return Path("/app/config/switches.json")


def read(path: Optional[Path] = None) -> Dict[str, Any]:
    with open(path or default_path(), encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=1)
def manifest() -> Dict[str, Any]:
    """This registry's manifest, read once per process (it ships with the image)."""
    return read()


def by_name(m: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    m = manifest() if m is None else m
    return {s["name"]: s for s in m["switches"]}


def parse_need(need: str) -> Tuple[str, str, str]:
    """("probe", id, "") or ("name", NAME, wanted word) for one depends_on entry; ValueError for anything else."""
    g = NEED.match(need or "")
    if not g:
        raise ValueError(f"not a need: {need!r}")
    if g.group("probe"):
        return "probe", g.group("probe"), ""
    return "name", g.group("name"), g.group("want")


def needs_of(entry: Dict[str, Any], word: Optional[str] = None) -> List[str]:
    """What a switch needs to work while it reads `word`: its depends_on, then the needs for that word."""
    out = list(entry.get("depends_on") or [])
    if word is not None:
        out += list((entry.get("depends_on_when") or {}).get(word) or [])
    return out


def validate(m: Dict[str, Any]) -> List[str]:
    """Every problem with a manifest's own shape, in words (an empty list is a valid manifest)."""
    problems: List[str] = []
    if m.get("schema") != SCHEMA:
        problems.append(f"schema is {m.get('schema')!r}, not {SCHEMA}")
    parsers = m.get("parsers") or {}
    for pname, p in parsers.items():
        if p.get("other") not in ("on", "off", "boot_fails"):
            problems.append(f"parser {pname}: other must be on, off or boot_fails")
        if not p.get("on") or not p.get("off") or set(p["on"]) & set(p["off"]):
            problems.append(f"parser {pname}: needs its on words and its off words, no word in both")
    switches = m.get("switches") or []
    config = m.get("config") or []
    names = [s.get("name") for s in switches]
    seen = set()
    for n in names:
        if n in seen:
            problems.append(f"{n}: declared twice")
        seen.add(n)
    for n in config:
        if n in seen:
            problems.append(f"{n}: declared as a switch and as config")
        if not ENV_NAME.match(str(n)):
            problems.append(f"config name {n!r} is not an environment name")
    if len(set(config)) != len(config):
        problems.append("the config list names a name twice")
    declared = set(names) | set(config)
    for s in switches:
        n = s.get("name")
        where = str(n)
        unknown = set(s) - FIELDS
        if unknown:
            problems.append(f"{where}: unknown field(s) {', '.join(sorted(unknown))}")
        if not (isinstance(n, str) and (ENV_NAME.match(n) or DB_NAME.match(n))):
            problems.append(f"{where}: not an environment name, a db:<table>.<column> or a db:<table>[<key>] name")
        if s.get("component") not in COMPONENTS:
            problems.append(f"{where}: component must be one of {', '.join(COMPONENTS)}")
        t = s.get("type")
        if t is None and not s.get("backfilled"):
            problems.append(f"{where}: no type and not marked backfilled")
        if t is not None and t not in TYPES:
            problems.append(f"{where}: type {t!r} is not one of {', '.join(TYPES)}")
        if t == "bool" and s.get("parser") not in parsers:
            problems.append(f"{where}: a bool names no parser of the manifest's parsers")
        if t != "bool" and "parser" in s:
            problems.append(f"{where}: only a bool has a parser")
        if t == "mode":
            vals = s.get("values") or []
            if not vals:
                problems.append(f"{where}: a mode lists no values")
            if s.get("other") is not None and s.get("other") not in vals:
                problems.append(f"{where}: other {s.get('other')!r} is not one of its values")
            for w, st in (s.get("states") or {}).items():
                if w not in vals or st not in ("ON", "OFF", "SHADOW"):
                    problems.append(f"{where}: states maps {w!r} to {st!r}")
            if s.get("default") is not None and s.get("default") not in vals:
                problems.append(f"{where}: default {s.get('default')!r} is not one of its values")
        elif any(k in s for k in ("values", "other", "states")):
            problems.append(f"{where}: values, other and states belong to a mode")
        if "zero_means" in s and (t != "number" or s["zero_means"] not in ZERO_MEANS):
            problems.append(f"{where}: zero_means needs type number and off or unlimited")
        if s.get("case") not in (None, "exact"):
            problems.append(f"{where}: case must be exact")
        if s.get("read_via") not in (None, "knob"):
            problems.append(f"{where}: read_via must be knob")
        if s.get("scope") not in (None,) + SCOPES:
            problems.append(f"{where}: scope must be frame or operator")
        if s.get("env_only") and not s.get("env_only_reason"):
            problems.append(f"{where}: env_only without a reason")
        if s.get("env_only") and str(n).startswith("db:"):
            problems.append(f"{where}: a database row cannot be env-only")
        if s.get("pair") and s.get("pair") not in seen:
            problems.append(f"{where}: pairs with {s.get('pair')}, which the manifest does not declare")
        needs: List[str] = list(s.get("depends_on") or [])
        for w, extra in (s.get("depends_on_when") or {}).items():
            if t == "mode" and w not in (s.get("values") or []):
                problems.append(f"{where}: depends_on_when names {w!r}, not one of its values")
            needs += list(extra or [])
        for shown in s.get("shows") or []:
            if shown not in declared:
                problems.append(f"{where}: shows {shown}, which the manifest does not declare")
        for need in needs:
            try:
                kind, target, _ = parse_need(need)
            except ValueError as e:
                problems.append(f"{where}: {e}")
                continue
            if kind == "probe" and target not in PROBES:
                problems.append(f"{where}: needs probe {target}, which the resolver does not have")
            if kind == "name" and target not in declared:
                problems.append(f"{where}: needs {target}, which the manifest does not declare")
    return problems


def env_names(m: Optional[Dict[str, Any]] = None) -> Iterable[str]:
    """Every environment name the manifest declares (switches and config), never a db: name."""
    m = manifest() if m is None else m
    for s in m["switches"]:
        if not s["name"].startswith("db:"):
            yield s["name"]
    yield from m["config"]


__all__ = ["SCHEMA", "STATES", "PROBES", "default_path", "read", "manifest", "by_name", "parse_need", "needs_of",
           "validate", "env_names"]
