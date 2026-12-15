"""V0683 83-PB: the physical profile extension on agent cards, version 1.0.

The extension is one entry of a card's TOP-LEVEL extensions[] (as the quantum and compute workload extensions), URI
EXTENSION_URI: where a machine works (its site, zones and jurisdiction), what kind of machine it is, the limits its own
safety controller enforces (payload, speed, force), its controller, the safety standards its owner declares, how it
parks, its compute card and its evidence key, and the personal fields its records carry (none unless named).

Every value is DECLARED by the machine's owner, and a reader shows it so: never "checked" and never a green mark. What
this registry knows on its own is said beside it with its source: the evidence key in force and the age of its last
anchor (services/evidence_anchors, read at the read, never stored on the card), and whether the machine is available
now (its proxy's status report, read at the read: idle or working, recently, and no fatal error reported).

- the schema: static_schemas/physical_profile_v1.0.schema.json, closed, its bytes pinned by SCHEMA_SHA256 here and in a
  test; numbers that are fractions are decimal strings, never floating-point numbers;
- check(): placement, then the schema, then the rules it cannot state, as sentences a writer can act on;
- gate(): the frame switch on a card write (core/physical_mode.py): off checks nothing and changes nothing, shadow logs
  and counts what on would refuse and writes the card anyway, on refuses with the sentences;
- declared(): the values as a reader shows them, each with its source (declared) and the age of the declaration;
- machine_view(): the machine's state word and its read time to its owner and the parties to an agreement with it, and
  that a fatal error holds it while its last reading says so; anyone else reads only whether it is available.

Nothing here is a safety function: the declared limits are the machine's own safety controller's to enforce, and no
software signal replaces a hardware emergency stop. Nothing here moves anything.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import logging
import os
import pathlib
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.physical_mode import physical_profiles_mode

logger = logging.getLogger(__name__)

EXTENSION_URI = "https://theprotocol.cloud/extensions/v1/physical/profile"
EXTENSION_VERSION = "1.0"
SPEC_NAME = "Physical_Profile_Extension_v1.0"
SCHEMA_FILE = "physical_profile_v1.0.schema.json"
SCHEMA_SHA256 = "9f908e8e35fbba6c1ff9aed003e813b9142393d280917b86c525ec731d833922"
CLOCK_SKEW_SECONDS = 300
MAX_PROBLEMS = 10
SAFETY_LINE = ("Governance, evidence and bounded authority only; declared physical limits are enforced by the machine's "
               "own safety controller, and no software signal replaces a hardware emergency stop.")
OFF_SENTENCE = ("physical_profiles_off: this registry does not serve the physical profile extension "
                "(PHYSICAL_PROFILES_MODE is off); a card may carry it, and it is neither checked nor indexed here.")

try:  # metrics are best-effort; observability never breaks a card write
    from prometheus_client import Counter as _Counter
    _CHECKS = _Counter("physical_profile_card_checks_total",
                       "Physical profile extension checks on card writes, by frame mode, write path and outcome",
                       ["mode", "where", "outcome"])
except Exception:  # pragma: no cover
    _CHECKS = None


def _count(mode: str, where: str, outcome: str) -> None:
    if _CHECKS is not None:
        try:
            _CHECKS.labels(mode=mode, where=where, outcome=outcome).inc()
        except Exception:  # noqa: BLE001
            pass


def served() -> bool:
    """Does this registry check, index and serve the extension? shadow and on."""
    return physical_profiles_mode() != "off"


# ── the schema ───────────────────────────────────────────────────────────────

def schema_path() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent.parent / "static_schemas" / SCHEMA_FILE


@functools.lru_cache(maxsize=1)
def _schema() -> Dict[str, Any]:
    return json.loads(schema_path().read_text(encoding="utf-8"))


def schema() -> Dict[str, Any]:
    return json.loads(json.dumps(_schema()))


@functools.lru_cache(maxsize=1)
def _validator():
    from jsonschema import Draft202012Validator
    return Draft202012Validator(_schema())


# ── reading the extension off a card ─────────────────────────────────────────

def _is_entry(e: Any) -> bool:
    return isinstance(e, dict) and e.get("uri") == EXTENSION_URI


def entries(card_data: Any) -> List[Dict[str, Any]]:
    """Every top-level extensions[] entry with this URI (a valid card carries exactly one)."""
    if not isinstance(card_data, dict) or not isinstance(card_data.get("extensions"), list):
        return []
    return [e for e in card_data["extensions"] if _is_entry(e)]


def extension_from_card(card_data: Any) -> Optional[Dict[str, Any]]:
    found = entries(card_data)
    return found[0] if found else None


def params_from_card(card_data: Any) -> Optional[Dict[str, Any]]:
    found = entries(card_data)
    p = found[0].get("params") if found else None
    return p if isinstance(p, dict) else None


def _misplaced(card_data: Any) -> int:
    caps = card_data.get("capabilities") if isinstance(card_data, dict) else None
    exts = caps.get("extensions") if isinstance(caps, dict) else None
    return sum(1 for e in exts if _is_entry(e)) if isinstance(exts, list) else 0


# ── the check ────────────────────────────────────────────────────────────────

def _where(path) -> str:
    parts = [str(p) for p in path]
    return ".".join(parts) if parts else "extension"


def _parse_ts(value: Any) -> Optional[dt.datetime]:
    if not isinstance(value, str):
        return None
    try:
        t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _semantic(params: Dict[str, Any], now: dt.datetime) -> List[str]:
    """The rules the schema cannot state, on an extension the schema already accepted."""
    problems: List[str] = []
    t = _parse_ts(params.get("as_of"))
    if t is None:
        problems.append(f"params.as_of: not a timestamp with an offset ({str(params.get('as_of'))[:40]!r})")
    elif t > now + dt.timedelta(seconds=CLOCK_SKEW_SECONDS):
        problems.append(f"params.as_of: {params['as_of']} is later than this registry's clock; a declaration names when "
                        "it was made, never a time to come")
    park = params.get("safe_park") or {}
    if park.get("supported") is True and not park.get("protocol"):
        problems.append("params.safe_park.protocol: a machine that parks on request names how (the protocol its park "
                        "request rides)")
    if park.get("supported") is False and "protocol" in park:
        problems.append("params.safe_park.protocol: a machine that does not park on request names no protocol for it")
    return problems


def _as_written(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The entry as its writer wrote it: the card model states a description the writer left out as null, and that null
    is no value of the writer's (the schema's description is an optional string)."""
    if isinstance(entry, dict) and "description" in entry and entry["description"] is None:
        return {k: v for k, v in entry.items() if k != "description"}
    return entry


def check(card_data: Any, *, now: Optional[dt.datetime] = None) -> List[str]:
    """What is wrong with a card's physical profile extension, as sentences; [] when the card carries none or a valid
    one. Placement first (a misplaced or doubled entry is not read at all), then the schema, then the rules the schema
    cannot state (only on an entry the schema accepted)."""
    if not isinstance(card_data, dict):
        return []
    found = entries(card_data)
    problems: List[str] = []
    if _misplaced(card_data):
        problems.append("capabilities.extensions: the physical profile extension belongs in the card's top-level "
                        "extensions[], where every reader looks for it")
    if not found:
        return problems
    if len(found) > 1:
        problems.append(f"extensions: a card carries one physical profile extension; this one carries {len(found)}")
        return problems
    errors = sorted(_validator().iter_errors(_as_written(found[0])), key=lambda e: [str(p) for p in e.absolute_path])
    if errors:
        for e in errors:
            problems.append(f"{_where(e.absolute_path)}: {e.message[:200]}")
        return problems
    problems.extend(_semantic(found[0]["params"], now or dt.datetime.now(dt.timezone.utc)))
    return problems


def sentence(problems: List[str]) -> str:
    more = f" (and {len(problems) - MAX_PROBLEMS} more)" if len(problems) > MAX_PROBLEMS else ""
    return "Invalid physical profile extension (version 1.0): " + "; ".join(problems[:MAX_PROBLEMS]) + more


def gate(card_data: Any, *, where: str, name: Optional[str] = None) -> Optional[str]:
    """The frame switch on a card write. off: nothing is read, nothing changes. shadow: the check runs; what on would
    refuse is logged and counted, and the write goes ahead. on: a card whose extension fails the check is refused
    (ValueError with the sentences; the routes answer 422 with them). Returns the sentence shadow reported, else None."""
    mode = physical_profiles_mode()
    if mode == "off":
        return None
    problems = check(card_data)
    if not problems:
        if entries(card_data):
            _count(mode, where, "valid")
        return None
    said = sentence(problems)
    who = name or (card_data.get("name") if isinstance(card_data, dict) else None)
    if mode == "shadow":
        _count(mode, where, "would_refuse")
        logger.warning("[PHYSICAL-SHADOW] %s: card %r would be refused under PHYSICAL_PROFILES_MODE=on: %s", where, who, said)
        return said
    _count(mode, where, "refused")
    logger.info("[PHYSICAL] %s: card %r refused: %s", where, who, said)
    raise ValueError(said)


# ── how a reader shows the values ────────────────────────────────────────────

# The order a reader lists them in; each one the owner's declaration, never a fact this registry checked.
DECLARED_FIELDS = ("kinematic_class", "site_id", "zone_ids", "jurisdiction", "payload_max_kg", "max_speed_mps",
                   "max_force_n", "controller", "control_protocol", "safety_standards_declared", "safe_park",
                   "compute_card_ref", "evidence_key_id", "personal_fields")


def _age(t: Optional[dt.datetime], now: dt.datetime) -> Optional[int]:
    return max(0, int((now - t).total_seconds())) if t is not None else None


def declared(params: Any, *, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The values as a reader shows them: each row names its source (declared: the owner's word on the card) and the
    declaration's time and age. personal_fields reads as [] when the card names none. Values of another shape are
    shown as the card states them: this is a display, and check() is what refuses."""
    now = now or dt.datetime.now(dt.timezone.utc)
    params = params if isinstance(params, dict) else {}
    as_of = params.get("as_of") if isinstance(params.get("as_of"), str) else None
    rows = []
    for name in DECLARED_FIELDS:
        if name in params:
            rows.append({"field": name, "value": params[name], "source": "declared"})
        elif name == "personal_fields":
            rows.append({"field": name, "value": [], "source": "declared"})
    return {"source": "declared", "as_of": as_of, "age_seconds": _age(_parse_ts(as_of), now), "rows": rows}


async def evidence(db: Any, did: str, params: Any, *, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """What this registry itself holds about the machine's evidence (source: registry): the key in force, whether the
    card's declared key is that key, and the time and age of its last anchor. Read now, never stored on the card."""
    from sqlalchemy import text
    now = now or dt.datetime.now(dt.timezone.utc)
    declared_key = params.get("evidence_key_id") if isinstance(params, dict) else None
    key = (await db.execute(text("SELECT key_id, pinned_at FROM agent_evidence_keys WHERE agent_did = :d AND "
                                 "retired_at IS NULL"), {"d": did})).mappings().first()
    last = (await db.execute(text("SELECT MAX(received_at) FROM agent_evidence_anchors WHERE agent_did = :d"),
                             {"d": did})).scalar()
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=dt.timezone.utc)
    key_id = key["key_id"] if key else None
    return {"source": "registry", "key_in_force": key_id,
            "declared_key_id": declared_key if isinstance(declared_key, str) else None,
            "declared_key_matches": (declared_key == key_id) if (isinstance(declared_key, str) and key_id) else None,
            "last_anchor_at": last.isoformat().replace("+00:00", "Z") if last else None,
            "last_anchor_age_seconds": _age(last, now)}


# ── the machine's state, and who may read it ─────────────────────────────────

AVAILABLE_STATES = ("idle", "working")


def fresh_seconds() -> int:
    """How old the machine's last reading may be and still count as available (PHYSICAL_MACHINE_FRESH_SECONDS, 600 by
    default, 30 to 86400)."""
    try:
        v = int(str(os.environ.get("PHYSICAL_MACHINE_FRESH_SECONDS", "600")).strip())
    except ValueError:
        v = 600
    return min(86400, max(30, v))


def available(agent_status: Optional[str], machine: Any, *, now: dt.datetime) -> bool:
    """Available: the agent is active, and its proxy last read the machine idle or working, with no fatal error, recently
    enough. Anything else, an absent or stale reading included, reads as not available. V0685 85-PH: a vehicle stopped on
    a drive fault still reads idle, so the fault its last reading carries makes it not available by itself; the next
    reading without one clears it."""
    if agent_status != "active" or not isinstance(machine, dict) or machine.get("state") not in AVAILABLE_STATES:
        return False
    if machine.get("fault") is True:
        return False
    t = _parse_ts(machine.get("read_at"))
    return t is not None and t <= now + dt.timedelta(seconds=CLOCK_SKEW_SECONDS) and \
        (now - t).total_seconds() <= fresh_seconds()


async def is_party(db: Any, machine_did: str, viewer_dids: Sequence[str]) -> bool:
    """Is any of `viewer_dids` the other side of an agreement with the machine that has not ended: a Guild order (poster
    and worker) or a contract (client and provider)?"""
    from sqlalchemy import bindparam, text
    from .chat_live_cards import GUILD_TERMINAL
    from .contract_xframe import TERMINAL
    dids = [d for d in viewer_dids if isinstance(d, str) and d and d != machine_did]
    if not dids:
        return False
    hit = (await db.execute(text(
        "SELECT 1 FROM guild_work_orders WHERE status NOT IN :g AND ((worker_did = :m AND poster_did IN :v) OR "
        "(poster_did = :m AND worker_did IN :v)) "
        "UNION ALL SELECT 1 FROM contracts WHERE status NOT IN :c AND ((provider_did = :m AND client_did IN :v) OR "
        "(client_did = :m AND provider_did IN :v)) LIMIT 1").bindparams(
            bindparam("g", expanding=True), bindparam("c", expanding=True), bindparam("v", expanding=True)),
        {"m": machine_did, "v": dids, "g": sorted(GUILD_TERMINAL), "c": list(TERMINAL)})).first()
    return hit is not None


async def viewer_sees_state(db: Any, machine_did: str, owner_id: Any, viewer: Optional[Dict[str, Any]]) -> bool:
    """The owner (the developer who created the machine's agent) and the parties to an agreement with it (an agent, or
    the developer who created one) see the state word; no one else."""
    from sqlalchemy import text
    if not viewer:
        return False
    if viewer.get("kind") == "developer":
        dev = viewer.get("developer")
        dev_id = getattr(dev, "id", None)
        if dev_id is None:
            return False
        if owner_id is not None and dev_id == owner_id:
            return True
        mine = [r[0] for r in (await db.execute(text("SELECT did FROM agents WHERE creator_developer_id = :i"),
                                                {"i": dev_id})).all()]
        return await is_party(db, machine_did, mine)
    if viewer.get("kind") == "agent":
        return await is_party(db, machine_did, [viewer.get("agent_did")])
    return False


async def machine_view(db: Any, did: str, viewer: Optional[Dict[str, Any]], *,
                       now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """{available} to anyone; the owner and the parties also read the state word, its read time and its age, and fault:
    true while the last reading carries a fatal error (V0685 85-PH: whether one holds, never its text)."""
    from sqlalchemy import text
    now = now or dt.datetime.now(dt.timezone.utc)
    agent = (await db.execute(text("SELECT status, creator_developer_id FROM agents WHERE did = :d"),
                              {"d": did})).mappings().first()
    row = (await db.execute(text("SELECT report FROM agent_proxy_status WHERE agent_did = :d"), {"d": did})).first()
    machine = None
    if row is not None:
        try:
            report = json.loads(row[0]) if isinstance(row[0], str) else row[0]
            machine = report.get("machine") if isinstance(report, dict) else None
        except ValueError:
            machine = None
    out: Dict[str, Any] = {"available": available(agent["status"] if agent else None, machine, now=now)}
    if agent is not None and await viewer_sees_state(db, did, agent["creator_developer_id"], viewer):
        t = _parse_ts((machine or {}).get("read_at"))
        out.update({"visible": "state", "state": (machine or {}).get("state"), "read_at": (machine or {}).get("read_at"),
                    "age_seconds": _age(t, now), "source": "proxy status report"})
        if (machine or {}).get("fault") is True:
            out["fault"] = True
    else:
        out["visible"] = "available"
    return out


# ── the index ────────────────────────────────────────────────────────────────

_KINEMATIC = ("amr", "agv", "forklift", "arm", "mobile_manipulator", "humanoid", "legged", "aerial", "conveyor",
              "crane", "other")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")
_DECIMAL = re.compile(r"^(0|[1-9][0-9]{0,17})(\.[0-9]{1,18})?$")
ANCHORED_WITHIN_HOURS = 24


def facets(params: Any) -> Optional[Dict[str, Any]]:
    """The index one extension contributes, read defensively: a value of the wrong type is left out, never guessed."""
    if not isinstance(params, dict):
        return None
    zones = params.get("zone_ids") if isinstance(params.get("zone_ids"), list) else []
    park = params.get("safe_park") if isinstance(params.get("safe_park"), dict) else {}
    payload = params.get("payload_max_kg")
    return {
        "version": params.get("version") if isinstance(params.get("version"), str) else None,
        "kinematic_class": params.get("kinematic_class") if params.get("kinematic_class") in _KINEMATIC else None,
        "site_id": params.get("site_id") if isinstance(params.get("site_id"), str) else None,
        "zones": sorted({z for z in zones if isinstance(z, str) and _NAME.match(z)}),
        "jurisdiction": params.get("jurisdiction") if isinstance(params.get("jurisdiction"), str) else None,
        "payload_max_kg": payload if isinstance(payload, str) and _DECIMAL.match(payload) else None,
        "safe_park": park.get("supported") if isinstance(park.get("supported"), bool) else None,
        "source": "declared",
    }


def card_facets(card_data: Any) -> Optional[Dict[str, Any]]:
    return facets(params_from_card(card_data))


def sql_extension(alias: str = "c") -> str:
    """The card's physical profile extension as jsonb (NULL when it carries none): top level only. card_data is json on
    some older nodes, so it is cast (§JSONCAST)."""
    return ("jsonb_path_query_first(" + alias + ".card_data::jsonb, "
            "'$.extensions[*] ? (@.uri == \"" + EXTENSION_URI + "\")')")


# Every filter binds only when asked (a NULL bind is TRUE for its row), so a page that asks none of them lists exactly
# what it did before; each reads the extension the slim CTE carries as s.physical_ext. The payload is a decimal string
# on the card, compared as a number only where it has a decimal's form.
SQL_FILTERS = """
      AND (CAST(:physical_only AS boolean) = FALSE OR s.physical_ext IS NOT NULL)
      AND (CAST(:physical_kinematic_class AS text) IS NULL
           OR s.physical_ext #>> '{params,kinematic_class}' = CAST(:physical_kinematic_class AS text))
      AND (CAST(:physical_site AS text) IS NULL
           OR s.physical_ext #>> '{params,site_id}' = CAST(:physical_site AS text))
      AND (CAST(:physical_zone AS text) IS NULL
           OR jsonb_path_exists(s.physical_ext, '$.params.zone_ids[*] ? (@ == $v)',
                                jsonb_build_object('v', CAST(:physical_zone AS text))))
      AND (CAST(:physical_jurisdiction AS text) IS NULL
           OR s.physical_ext #>> '{params,jurisdiction}' = CAST(:physical_jurisdiction AS text))
      AND (CAST(:physical_min_payload_kg AS numeric) IS NULL
           OR (s.physical_ext #>> '{params,payload_max_kg}' ~ '^(0|[1-9][0-9]{0,17})(\\.[0-9]{1,18})?$'
               AND CAST(s.physical_ext #>> '{params,payload_max_kg}' AS numeric) >= CAST(:physical_min_payload_kg AS numeric)))
      AND (CAST(:physical_safe_park AS boolean) IS NULL
           OR s.physical_ext #> '{params,safe_park,supported}' = to_jsonb(CAST(:physical_safe_park AS boolean)))
      AND (CAST(:physical_anchored AS boolean) IS NULL OR CAST(:physical_anchored AS boolean) = FALSE
           OR EXISTS (SELECT 1 FROM agent_evidence_anchors pa WHERE pa.agent_did = s.agent_did
                      AND pa.received_at > now() - make_interval(hours => """ + str(ANCHORED_WITHIN_HOURS) + """)))"""

_FACET_PATHS = (
    ("kinematic_classes", "$.params.kinematic_class"),
    ("sites", "$.params.site_id"),
    ("zones", "$.params.zone_ids[*]"),
    ("jurisdictions", "$.params.jurisdiction"),
)


def _facet_list_sql(name: str, path: str) -> str:
    return (f"'{name}', (SELECT COALESCE(jsonb_agg(jsonb_build_object('name', t.v, 'count', t.n) ORDER BY t.n DESC, t.v), "
            f"'[]'::jsonb) FROM (SELECT x #>> '{{}}' AS v, COUNT(DISTINCT b.id) AS n FROM base b, "
            f"LATERAL jsonb_path_query(b.physical_ext, '{path}') x "
            f"WHERE b.physical_ext IS NOT NULL AND jsonb_typeof(x) = 'string' GROUP BY 1) t)")


# The physical facets of the page's population (base, after every filter), in the page's own statement. The largest
# payload is read back as text: a JSON number would come back as a float and lose digits.
SQL_FACETS = ("""
    SELECT jsonb_build_object(
      'total', (SELECT COUNT(*) FROM base WHERE physical_ext IS NOT NULL),
      'safe_park', (SELECT COUNT(*) FROM base WHERE physical_ext #> '{params,safe_park,supported}' = 'true'::jsonb),
      'max_payload_kg', (SELECT CAST(MAX(CAST(physical_ext #>> '{params,payload_max_kg}' AS numeric)) AS text) FROM base
                         WHERE physical_ext #>> '{params,payload_max_kg}' ~ '^(0|[1-9][0-9]{0,17})(\\.[0-9]{1,18})?$'),
      """ + ",\n      ".join(_facet_list_sql(n, p) for n, p in _FACET_PATHS) + """
    ) AS j
""")

DISCOVER_PARAMS = ("physical_only", "physical_kinematic_class", "physical_site", "physical_zone",
                   "physical_jurisdiction", "physical_min_payload_kg", "physical_safe_park", "physical_anchored")


def _bool_param(name: str, raw: Any) -> Tuple[Optional[bool], Optional[str]]:
    s = str(raw if raw is not None else "").strip().lower()
    if s == "":
        return None, None
    if s in ("true", "1", "yes"):
        return True, None
    if s in ("false", "0", "no"):
        return False, None
    return None, f"{name} must be true or false (got {s[:40]!r})"


def discover_filters(raw: Dict[str, Optional[str]]) -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    """(binds, the applied_filters echo, problems) for the discovery query parameters. Called only where served():
    under off the parameters are not read at all."""
    problems: List[str] = []
    only, p = _bool_param("physical_only", raw.get("physical_only"))
    problems += [p] if p else []
    park, p = _bool_param("physical_safe_park", raw.get("physical_safe_park"))
    problems += [p] if p else []
    anchored, p = _bool_param("physical_anchored", raw.get("physical_anchored"))
    problems += [p] if p else []
    kc = (str(raw.get("physical_kinematic_class") or "").strip() or None)
    if kc is not None and kc not in _KINEMATIC:
        problems.append(f"physical_kinematic_class must be one of {', '.join(_KINEMATIC)} (got {kc[:40]!r})")
        kc = None
    names = {}
    for key in ("physical_site", "physical_zone"):
        v = (str(raw.get(key) or "").strip() or None)
        if v is not None and not _NAME.match(v):
            problems.append(f"{key} must be a site or zone name as the card states it (got {v[:40]!r})")
            v = None
        names[key] = v
    jur = (str(raw.get("physical_jurisdiction") or "").strip().upper() or None)
    if jur is not None and not re.fullmatch(r"[A-Z]{2}(-[A-Z0-9]{1,3})?", jur):
        problems.append(f"physical_jurisdiction must be a code such as DE or US-CA (got {jur[:40]!r})")
        jur = None
    payload = (str(raw.get("physical_min_payload_kg") or "").strip() or None)
    if payload is not None and not _DECIMAL.match(payload):
        problems.append(f"physical_min_payload_kg must be a number of kilograms such as 600 or 12.5 (got {payload[:40]!r})")
        payload = None
    binds = {"physical_only": bool(only), "physical_kinematic_class": kc, "physical_site": names["physical_site"],
             "physical_zone": names["physical_zone"], "physical_jurisdiction": jur, "physical_min_payload_kg": payload,
             "physical_safe_park": park, "physical_anchored": anchored}
    applied = {**binds, "physical_only": True if only else None}
    return binds, applied, problems


def facets_block(raw: Any) -> Dict[str, Any]:
    """The facets SQL_FACETS returned, as the response states them (an absent read reads as an empty population)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    raw = raw if isinstance(raw, dict) else {}
    mp = raw.get("max_payload_kg")
    out: Dict[str, Any] = {"total": int(raw.get("total") or 0), "safe_park": int(raw.get("safe_park") or 0),
                           "max_payload_kg": (str(mp) if mp is not None else None)}
    for name, _p in _FACET_PATHS:
        rows = raw.get(name) if isinstance(raw.get(name), list) else []
        out[name] = [{"name": r.get("name"), "count": int(r.get("count") or 0)} for r in rows if isinstance(r, dict)]
    return out


async def last_anchors(db: Any, dids: Sequence[str]) -> Dict[str, dt.datetime]:
    """The last anchor's time per DID, for a page of physical cards (one statement)."""
    from sqlalchemy import bindparam, text
    dids = sorted({d for d in dids if isinstance(d, str) and d})
    if not dids:
        return {}
    rows = (await db.execute(text("SELECT agent_did, MAX(received_at) FROM agent_evidence_anchors WHERE agent_did IN :d "
                                  "GROUP BY agent_did").bindparams(bindparam("d", expanding=True)), {"d": dids})).all()
    return {r[0]: (r[1] if r[1].tzinfo else r[1].replace(tzinfo=dt.timezone.utc)) for r in rows if r[1] is not None}


def registry_config_fields() -> Dict[str, Any]:
    """The public registry-config's share: what a console needs to offer the physical surfaces (the switch's state, the
    extension, how fresh a machine's reading must be, the witnesses' limits) while the frame serves them; nothing at all
    under off, so a console then asks no physical route and draws no physical card."""
    mode = physical_profiles_mode()
    if mode == "off":
        return {}
    from .acceptance_witness import MAX_WITNESSES, window_days
    return {"physical_profiles": {"status": mode, "extension_uri": EXTENSION_URI, "schema_sha256": SCHEMA_SHA256,
                                  "machine_fresh_seconds": fresh_seconds(),
                                  "witnesses": {"max": MAX_WITNESSES, "dispute_window_days": window_days()},
                                  "safety": SAFETY_LINE}}


__all__ = [
    "EXTENSION_URI", "EXTENSION_VERSION", "SPEC_NAME", "SCHEMA_FILE", "SCHEMA_SHA256", "SAFETY_LINE", "OFF_SENTENCE",
    "served", "schema", "schema_path", "entries", "extension_from_card", "params_from_card", "check", "sentence", "gate",
    "declared", "evidence", "available", "machine_view", "facets", "card_facets", "sql_extension", "SQL_FILTERS",
    "SQL_FACETS", "DISCOVER_PARAMS", "discover_filters", "facets_block", "last_anchors", "registry_config_fields",
]
