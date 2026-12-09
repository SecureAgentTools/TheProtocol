"""V0683 83-PH (M4): the compute workload extension on agent cards, version 1.0.

The extension is one entry of a card's TOP-LEVEL extensions[] (as the quantum workload extension, which stays as it
is), URI EXTENSION_URI: the roles an agent holds for specialized compute (provider, verifier, router, meter), the
backends it runs on by hardware class, the model it serves (its weights hash as declared), the number format, its
energy per unit and its p99 latency as CLAIMS with their basis, the unit its use is metered in (the metering circuit
of the quantum receipts, unchanged), how it is priced (the amount lives in the A2A payment extension) and the
acceptance tests it offers (numeric-tolerance/v1.0, services/numeric_tolerance).

- the schema: static_schemas/compute_workload_v1.0.schema.json, closed, its bytes pinned by SCHEMA_SHA256 here and in
  a test; numbers that are fractions are decimal strings, never floating-point numbers;
- check(): placement, then the schema, then the rules it cannot state, as sentences a writer can act on;
- gate(): the frame switch on a card write (core/compute_mode.py): off checks nothing and changes nothing, shadow logs
  and counts what on would refuse and writes the card anyway, on refuses with the sentences;
- claims(): energy and latency as a reader shows them: every value with its basis, and `claim` true unless a meter or
  a measuring party (named by its DID) stands behind it. The registry never shows a self-reported value as a fact.

What this module never does: refuse a card for a value judgement (an analog backend is as legal as a GPU here), read
or run a model, or move anything.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import logging
import pathlib
from typing import Any, Dict, List, Optional

from ..core.compute_mode import compute_workloads_mode

logger = logging.getLogger(__name__)

EXTENSION_URI = "https://theprotocol.cloud/extensions/v1/compute/workload"
EXTENSION_VERSION = "1.0"
PAYMENT_EXTENSION_URI = "https://theprotocol.cloud/extensions/v1/auth/a2a-payment"
SCHEMA_FILE = "compute_workload_v1.0.schema.json"
SCHEMA_SHA256 = "a1b95597512f183b3338fe422230b644a59898c8e91f683ce0b4027be562921f"
TOLERANCE_TEMPLATE = "numeric-tolerance/v1.0"
CLOCK_SKEW_SECONDS = 300
MAX_PROBLEMS = 10

try:  # metrics are best-effort; observability never breaks a card write
    from prometheus_client import Counter as _Counter
    _CHECKS = _Counter("compute_workload_card_checks_total",
                       "Compute workload extension checks on card writes, by frame mode, write path and outcome",
                       ["mode", "where", "outcome"])
except Exception:  # pragma: no cover
    _CHECKS = None


def _count(mode: str, where: str, outcome: str) -> None:
    if _CHECKS is not None:
        try:
            _CHECKS.labels(mode=mode, where=where, outcome=outcome).inc()
        except Exception:  # noqa: BLE001
            pass


# ── the schema ───────────────────────────────────────────────────────────────

def schema_path() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent.parent / "static_schemas" / SCHEMA_FILE


@functools.lru_cache(maxsize=1)
def _schema() -> Dict[str, Any]:
    return json.loads(schema_path().read_text(encoding="utf-8"))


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


def params_from_card(card_data: Any) -> Optional[Dict[str, Any]]:
    found = entries(card_data)
    p = found[0].get("params") if found else None
    return p if isinstance(p, dict) else None


def _misplaced(card_data: Any) -> int:
    caps = card_data.get("capabilities") if isinstance(card_data, dict) else None
    exts = caps.get("extensions") if isinstance(caps, dict) else None
    return sum(1 for e in exts if _is_entry(e)) if isinstance(exts, list) else 0


def _has_payment_extension(card_data: Dict[str, Any]) -> bool:
    """Either legal placement of the payment extension counts (the one price rule reads both)."""
    caps = card_data.get("capabilities") if isinstance(card_data.get("capabilities"), dict) else {}
    for seq in (card_data.get("extensions"), caps.get("extensions")):
        if isinstance(seq, list) and any(isinstance(e, dict) and e.get("uri") == PAYMENT_EXTENSION_URI for e in seq):
            return True
    return False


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


def _semantic(card_data: Dict[str, Any], params: Dict[str, Any], now: dt.datetime) -> List[str]:
    """The rules the schema cannot state, on an extension the schema already accepted."""
    problems: List[str] = []
    roles = set(params.get("roles") or [])
    backends = [b for b in (params.get("backends") or []) if isinstance(b, dict)]
    ids = [b.get("id") for b in backends]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f"params.backends: the backend id {dup!r} is used more than once; each backend needs its own id")
    stamps = [(f"params.backends.{i}.as_of", b.get("as_of")) for i, b in enumerate(backends)]
    for name, c in sorted((params.get("claims") or {}).items()):
        if isinstance(c, dict) and "as_of" in c:
            stamps.append((f"params.claims.{name}.as_of", c["as_of"]))
    limit = now + dt.timedelta(seconds=CLOCK_SKEW_SECONDS)
    for where, value in stamps:
        t = _parse_ts(value)
        if t is None:
            problems.append(f"{where}: not a timestamp with an offset ({str(value)[:40]!r})")
        elif t > limit:
            problems.append(f"{where}: {value} is later than this registry's clock; a fact names when it was read, never "
                            "a time to come")
    if isinstance(params.get("pricing"), dict) and not _has_payment_extension(card_data):
        problems.append("params.pricing: points at the A2A payment extension, and the card does not carry it; the amount "
                        f"and the unit of account live there ({PAYMENT_EXTENSION_URI})")
    if "verifier" in roles and TOLERANCE_TEMPLATE not in (params.get("evidence") or {}).get("acceptance_tests", []):
        problems.append(f"params.evidence.acceptance_tests: a verifier names the tests it runs ({TOLERANCE_TEMPLATE})")
    return problems


def _as_written(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The entry as its writer wrote it: the card model states a description the writer left out as null, and that null
    is no value of the writer's (the schema's description is an optional string)."""
    if isinstance(entry, dict) and "description" in entry and entry["description"] is None:
        return {k: v for k, v in entry.items() if k != "description"}
    return entry


def check(card_data: Any, *, now: Optional[dt.datetime] = None) -> List[str]:
    """What is wrong with a card's compute workload extension, as sentences; [] when the card carries none or a valid one.
    Placement first (a misplaced or doubled entry is not read at all), then the schema, then the rules the schema cannot
    state (only on an entry the schema accepted)."""
    if not isinstance(card_data, dict):
        return []
    found = entries(card_data)
    problems: List[str] = []
    if _misplaced(card_data):
        problems.append("capabilities.extensions: the compute workload extension belongs in the card's top-level "
                        "extensions[], where every reader looks for it")
    if not found:
        return problems
    if len(found) > 1:
        problems.append(f"extensions: a card carries one compute workload extension; this one carries {len(found)}")
        return problems
    errors = sorted(_validator().iter_errors(_as_written(found[0])), key=lambda e: [str(p) for p in e.absolute_path])
    if errors:
        for e in errors:
            problems.append(f"{_where(e.absolute_path)}: {e.message[:200]}")
        return problems
    problems.extend(_semantic(card_data, found[0]["params"], now or dt.datetime.now(dt.timezone.utc)))
    return problems


def sentence(problems: List[str]) -> str:
    more = f" (and {len(problems) - MAX_PROBLEMS} more)" if len(problems) > MAX_PROBLEMS else ""
    return "Invalid compute workload extension (version 1.0): " + "; ".join(problems[:MAX_PROBLEMS]) + more


def gate(card_data: Any, *, where: str, name: Optional[str] = None) -> Optional[str]:
    """The frame switch on a card write. off: nothing is read, nothing changes. shadow: the check runs; what on would
    refuse is logged and counted, and the write goes ahead. on: a card whose extension fails the check is refused
    (ValueError with the sentences; the routes answer 422 with them). Returns the sentence shadow reported, else None."""
    mode = compute_workloads_mode()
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
        logger.warning("[COMPUTE-SHADOW] %s: card %r would be refused under COMPUTE_WORKLOADS_MODE=on: %s", where, who, said)
        return said
    _count(mode, where, "refused")
    logger.info("[COMPUTE] %s: card %r refused: %s", where, who, said)
    raise ValueError(said)


# ── how a reader shows the claims ────────────────────────────────────────────

def claims(params: Any) -> Dict[str, Dict[str, Any]]:
    """Energy and latency as a reader shows them: each value with its basis, `claim` true unless a meter or a measuring
    party stands behind it (and then `by`, its DID). Values of another shape are left out, never guessed."""
    out: Dict[str, Dict[str, Any]] = {}
    block = params.get("claims") if isinstance(params, dict) else None
    for name in ("energy_per_unit_j", "p99_latency_ms"):
        c = (block or {}).get(name)
        if not isinstance(c, dict) or "value" not in c:
            continue
        basis = c.get("basis") if c.get("basis") in ("metered", "measured") and isinstance(c.get("by"), str) else "self_reported"
        shown: Dict[str, Any] = {"value": c["value"], "basis": basis, "claim": basis == "self_reported"}
        if basis != "self_reported":
            shown["by"] = c["by"]
        out[name] = shown
    return out


def declared(params: Any, *, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """V0683 83-PB: the card's values as a reader shows them, each with its source and, for a backend, its stated time
    and age. Everything here is the owner's declaration except a claim a meter or a measuring party stands behind
    (claims()); this registry checked the extension's form, never a value."""
    now = now or dt.datetime.now(dt.timezone.utc)
    params = params if isinstance(params, dict) else {}
    backends = []
    for b in (params.get("backends") if isinstance(params.get("backends"), list) else []):
        if not isinstance(b, dict):
            continue
        t = _parse_ts(b.get("as_of"))
        backends.append({"id": b.get("id"), "name": b.get("name"), "hardware_class": b.get("hardware_class"),
                         "as_of": b.get("as_of") if isinstance(b.get("as_of"), str) else None,
                         "age_seconds": max(0, int((now - t).total_seconds())) if t is not None else None,
                         "source": "declared"})
    rows = []
    for name in ("model", "numeric", "metering", "pricing"):
        if isinstance(params.get(name), dict):
            rows.append({"field": name, "value": params[name], "source": "declared"})
    ev = params.get("evidence") if isinstance(params.get("evidence"), dict) else {}
    return {"source": "declared", "roles": [r for r in (params.get("roles") or []) if isinstance(r, str)]
            if isinstance(params.get("roles"), list) else [],
            "backends": backends, "rows": rows, "claims": claims(params),
            "rungs": sorted({r for r in (ev.get("verification_rungs") or []) if isinstance(r, int) and not isinstance(r, bool)})
            if isinstance(ev.get("verification_rungs"), list) else [],
            "acceptance_tests": [t for t in (ev.get("acceptance_tests") or []) if isinstance(t, (str, dict))]
            if isinstance(ev.get("acceptance_tests"), list) else []}


# ── V0683 83-PB: the index and discovery (one filter group, as the quantum and physical ones) ──────────────

_ROLES = ("provider", "verifier", "router", "meter")
_HARDWARE = ("gpu", "npu", "photonic", "analog", "fpga", "cpu", "qpu")
_FORMATS = ("fp64", "fp32", "tf32", "bf16", "fp16", "fp8", "int8", "int4", "fixed", "analog")
OFF_SENTENCE = ("compute_workloads_off: this registry does not serve the compute workload extension "
                "(COMPUTE_WORKLOADS_MODE is off); a card may carry it, and it is neither checked nor indexed here.")


def served() -> bool:
    """Does this registry check, index and serve the extension? shadow and on."""
    return compute_workloads_mode() != "off"


def extension_from_card(card_data: Any) -> Optional[Dict[str, Any]]:
    found = entries(card_data)
    return found[0] if found else None


def facets(params: Any) -> Optional[Dict[str, Any]]:
    """The index one extension contributes, read defensively: a value of the wrong type is left out, never guessed."""
    if not isinstance(params, dict):
        return None
    backends = [b for b in (params.get("backends") or []) if isinstance(b, dict)] \
        if isinstance(params.get("backends"), list) else []
    numeric = params.get("numeric") if isinstance(params.get("numeric"), dict) else {}
    model = params.get("model") if isinstance(params.get("model"), dict) else {}
    return {
        "version": params.get("version") if isinstance(params.get("version"), str) else None,
        "roles": sorted({r for r in (params.get("roles") or []) if r in _ROLES}) if isinstance(params.get("roles"), list) else [],
        "hardware_classes": sorted({b.get("hardware_class") for b in backends if b.get("hardware_class") in _HARDWARE}),
        "backends": len(backends),
        "format": numeric.get("format") if numeric.get("format") in _FORMATS else None,
        "model": model.get("name") if isinstance(model.get("name"), str) else None,
        "claims": claims(params),
    }


def sql_extension(alias: str = "c") -> str:
    """The card's compute workload extension as jsonb (NULL when it carries none): top level only (§JSONCAST)."""
    return ("jsonb_path_query_first(" + alias + ".card_data::jsonb, "
            "'$.extensions[*] ? (@.uri == \"" + EXTENSION_URI + "\")')")


# Every filter binds only when asked (a NULL bind is TRUE for its row); each reads s.compute_ext.
SQL_FILTERS = """
      AND (CAST(:compute_only AS boolean) = FALSE OR s.compute_ext IS NOT NULL)
      AND (CAST(:compute_role AS text) IS NULL
           OR jsonb_path_exists(s.compute_ext, '$.params.roles[*] ? (@ == $v)',
                                jsonb_build_object('v', CAST(:compute_role AS text))))
      AND (CAST(:compute_hardware_class AS text) IS NULL
           OR jsonb_path_exists(s.compute_ext, '$.params.backends[*].hardware_class ? (@ == $v)',
                                jsonb_build_object('v', CAST(:compute_hardware_class AS text))))
      AND (CAST(:compute_format AS text) IS NULL
           OR s.compute_ext #>> '{params,numeric,format}' = CAST(:compute_format AS text))"""

_FACET_PATHS = (
    ("roles", "$.params.roles[*]"),
    ("hardware_classes", "$.params.backends[*].hardware_class"),
    ("formats", "$.params.numeric.format"),
)


def _facet_list_sql(name: str, path: str) -> str:
    return (f"'{name}', (SELECT COALESCE(jsonb_agg(jsonb_build_object('name', t.v, 'count', t.n) ORDER BY t.n DESC, t.v), "
            f"'[]'::jsonb) FROM (SELECT x #>> '{{}}' AS v, COUNT(DISTINCT b.id) AS n FROM base b, "
            f"LATERAL jsonb_path_query(b.compute_ext, '{path}') x "
            f"WHERE b.compute_ext IS NOT NULL AND jsonb_typeof(x) = 'string' GROUP BY 1) t)")


SQL_FACETS = ("""
    SELECT jsonb_build_object(
      'total', (SELECT COUNT(*) FROM base WHERE compute_ext IS NOT NULL),
      """ + ",\n      ".join(_facet_list_sql(n, p) for n, p in _FACET_PATHS) + """
    ) AS j
""")

DISCOVER_PARAMS = ("compute_only", "compute_role", "compute_hardware_class", "compute_format")


def discover_filters(raw: Dict[str, Optional[str]]):
    """(binds, the applied_filters echo, problems) for the discovery query parameters. Called only where served()."""
    problems: List[str] = []
    only_raw = str(raw.get("compute_only") or "").strip().lower()
    if only_raw not in ("", "true", "false", "1", "0", "yes", "no"):
        problems.append(f"compute_only must be true or false (got {only_raw[:40]!r})")
    only = only_raw in ("true", "1", "yes")
    picked: Dict[str, Optional[str]] = {}
    for key, allowed in (("compute_role", _ROLES), ("compute_hardware_class", _HARDWARE), ("compute_format", _FORMATS)):
        v = (str(raw.get(key) or "").strip() or None)
        if v is not None and v not in allowed:
            problems.append(f"{key} must be one of {', '.join(allowed)} (got {v[:40]!r})")
            v = None
        picked[key] = v
    binds = {"compute_only": only, **picked}
    applied = {"compute_only": only or None, **picked}
    return binds, applied, problems


def facets_block(raw: Any) -> Dict[str, Any]:
    """The facets SQL_FACETS returned, as the response states them (an absent read reads as an empty population)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    raw = raw if isinstance(raw, dict) else {}
    out: Dict[str, Any] = {"total": int(raw.get("total") or 0)}
    for name, _p in _FACET_PATHS:
        rows = raw.get(name) if isinstance(raw.get(name), list) else []
        out[name] = [{"name": r.get("name"), "count": int(r.get("count") or 0)} for r in rows if isinstance(r, dict)]
    return out


def registry_config_fields() -> Dict[str, Any]:
    """V0683 83-PB: the public registry-config's share while the frame serves compute workloads (the switch's state and
    the extension), so a console offers the compute card and its discovery filters; nothing at all under off."""
    mode = compute_workloads_mode()
    if mode == "off":
        return {}
    return {"compute_workloads": {"status": mode, "extension_uri": EXTENSION_URI, "schema_sha256": SCHEMA_SHA256}}
