"""The switch tree (V0682 82-ST): for each switch, what it reads on this registry and whether what it turns on works.

Read-only: nothing here changes a setting. The switches stay in the env files; the database rows that already act as
switches are read as they are (config/switches.json declares both, services/switch_manifest reads it).

resolve() answers ON | OFF | SHADOW | BLOCKED | UNKNOWN for one switch, with the layer that decided and what is missing:
  - the switch's own value, read the way its reader reads it (its parser or its mode words, its default, a network
    profile for a knob), gives ON, OFF or SHADOW;
  - while it is on, every need (config/switches.json depends_on) must hold: a need that does not hold makes it BLOCKED,
    naming the need; a need nobody here can read makes it UNKNOWN. UNKNOWN is never shown as ON.
The probes call the functions the routes themselves refuse on (services/speech_pack, opa_policy_check), cached for a
minute like services/teg_gates. A value is shown only when it is a switch word: a text or secret switch says only
whether it is set, and the config names are never read at all.

The view (GET /api/v1/admin/switches, admin only) is a map of which safety switches are off where, so it never reaches
the public card: the card keeps stating what is set (services/registry_card_posture, the one reader), and this view
shows that reader's value beside its own reading, never the other way round.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Tuple

from . import switch_manifest as sm

logger = logging.getLogger(__name__)

ON, OFF, SHADOW, BLOCKED, UNKNOWN = "ON", "OFF", "SHADOW", "BLOCKED", "UNKNOWN"
STATE_WORDS = {
    ON: "on, and everything it needs is in place",
    OFF: "off",
    SHADOW: "observing: it counts or logs what it would do, and refuses nothing",
    BLOCKED: "switched on, but something it needs is missing: it does not work",
    UNKNOWN: "this registry cannot tell",
}
TREES = (
    ("gateway_keeper", "The gateway float keeper"),
    ("voice", "Voice input"),
    ("audit_grants", "Audit grants"),
)
PROBE_TTL = 60.0
SAFE_WORDS = frozenset({"true", "false", "on", "off", "yes", "no", "0", "1", "t", "f", "y", "n", "shadow", "enforce",
                        "observe", "follow", "lock", "member", "worker", "agent", "disabled", "enabled", "production",
                        "sandbox", "all", "required", "conditional", "device", "device+frame"})
NUMBER = re.compile(r"^-?[0-9]{1,12}(\.[0-9]{1,18})?$")
NOT_READ = object()     # a database name this view did not read
NO_ROW = object()       # the row that holds a database switch does not exist


@dataclass(frozen=True)
class Probe:
    ok: Optional[bool]          # True: works; False: does not; None: cannot be told
    reason: str


@dataclass(frozen=True)
class PerRow:
    """A database switch kept per row (per listing, per peer): its summary, and whether any row has it on."""
    summary: str
    any_on: bool


@dataclass
class Context:
    env: Mapping[str, str]
    profile: Mapping[str, str] = field(default_factory=dict)
    db: Mapping[str, Any] = field(default_factory=dict)
    probes: Mapping[str, Probe] = field(default_factory=dict)
    teg: Mapping[str, Optional[str]] = field(default_factory=dict)   # TEG names as the TEG states them to this registry
    manifest: Optional[Dict[str, Any]] = None

    def m(self) -> Dict[str, Any]:
        return self.manifest if self.manifest is not None else sm.manifest()

    def by(self) -> Dict[str, Dict[str, Any]]:
        cached = getattr(self, "_by", None)
        if cached is None:
            cached = sm.by_name(self.m())
            object.__setattr__(self, "_by", cached)
        return cached


# ── reading one switch ───────────────────────────────────────────────────────────────────────────────────────────────

def read_raw(entry: Dict[str, Any], ctx: Context) -> Tuple[Optional[str], str]:
    """(the value as its reader sees it, where it came from). The source is set, empty, profile or default for the
    env; row, no_row, null, per_row or not_read for a database name; teg, not_stated or teg_only for the TEG's own
    names. An empty value (a compose file interpolating an unset ${VAR}) is "empty": every described reader takes it
    as unset (os.getenv(X) or the default, or a default that reads the same), a backfilled reader is not known."""
    name = entry["name"]
    if name.startswith("db:"):
        v = ctx.db.get(name, NOT_READ)
        if v is NOT_READ:
            return None, "not_read"
        if v is NO_ROW:
            return None, "no_row"
        if v is None:
            return None, "null"
        if isinstance(v, PerRow):
            return v.summary, "per_row"
        if isinstance(v, bool):
            return ("true" if v else "false"), "row"
        return str(v), "row"
    if entry.get("component") == "teg":
        if name in ctx.teg:
            v = ctx.teg[name]
            return (None, "not_stated") if v is None else (str(v), "teg")
        return None, "teg_only"
    v = ctx.env.get(name)
    if v is not None and str(v).strip() != "":
        return str(v), "set"
    if entry.get("read_via") == "knob":
        p = ctx.profile.get(name)
        if p is not None and str(p).strip() != "":
            return str(p), "profile"
    return None, ("empty" if v is not None else "default")


def _words(entry: Dict[str, Any], parsers: Optional[Mapping[str, Any]] = None) -> frozenset:
    """The switch words this view may quote: the common ones, the entry's own values and its parser's words."""
    p = (parsers or {}).get(entry.get("parser") or "") or {}
    return SAFE_WORDS | frozenset(str(w).lower() for w in (entry.get("values") or [])) | frozenset(
        str(w).lower() for w in (p.get("on") or []) + (p.get("off") or []))


def _say(word: Optional[str], entry: Dict[str, Any], parsers: Optional[Mapping[str, Any]] = None) -> str:
    """A value as a warning may quote it: a switch word or a short number, never anything else (a value that is no
    switch word may be an address or a secret pasted on the wrong line)."""
    w = "" if word is None else str(word)
    if w.lower() in _words(entry, parsers) or NUMBER.match(w):
        return repr(w)
    return "a value that is not a switch word (not shown here)"


def zero_words(entry: Dict[str, Any], value: Decimal) -> str:
    """What a number means in words: 0 is off or unlimited (zero_means), anything else is the number itself."""
    if value == 0:
        return {"off": "0: off", "unlimited": "0: unlimited"}.get(entry.get("zero_means") or "", "0")
    return format(value.normalize(), "f")


def interpret(entry: Dict[str, Any], raw: Optional[str], source: str,
              parsers: Mapping[str, Any]) -> Tuple[str, Optional[str], List[str]]:
    """(state, word, warnings) for one switch's own value, read the way its reader reads it."""
    t = entry.get("type")
    warnings: List[str] = []
    if source == "per_row":
        return (ON if entry.get("_any_on") else OFF), raw, warnings
    if source in ("not_read", "teg_only", "not_stated"):
        why = {"not_read": "not read by this view",
               "teg_only": "read by the TEG from its own environment, which it does not state to this registry",
               "not_stated": "the TEG has not answered this registry yet"}[source]
        return UNKNOWN, None, [why]
    if source in ("no_row", "null"):
        said = entry.get("null_means")
        if t == "number" and said:
            return ON, None, [said]
        return OFF, None, [said or ("no row holds it" if source == "no_row" else "not set in its row")]
    if t in ("text", "secret"):
        return (ON, "set", warnings) if raw is not None else (OFF, "unset", warnings)
    if entry.get("backfilled"):
        return _interpret_backfilled(entry, raw, source)
    use = raw if raw is not None else entry.get("default")
    if use is None:
        return UNKNOWN, None, ["unset, and the manifest states no default for it"]
    word = str(use).strip() if entry.get("case") == "exact" else str(use).strip().lower()
    if t == "bool":
        p = parsers[entry["parser"]]
        if word in p["on"]:
            return ON, "on", warnings
        if word in p["off"]:
            return OFF, "off", warnings
        if p["other"] == "boot_fails":
            return UNKNOWN, None, [f"{_say(word, entry, parsers)} is not a word this setting takes: it stops the registry at boot"]
        warnings.append(f"{_say(word, entry, parsers)} is not a word its reader takes: it reads {p['other']} ({p.get('about', '')})")
        return (ON if p["other"] == "on" else OFF), p["other"], warnings
    if t == "mode":
        values = entry.get("values") or []
        if word not in values:
            other = entry.get("other")
            if other is None:
                return UNKNOWN, None, [f"{_say(word, entry)} is not one of {', '.join(values)}, and how its reader takes it "
                                       "is not stated"]
            warnings.append(f"{_say(word, entry)} is not one of {', '.join(values)}: its reader takes it as {other}")
            word = other
        st = (entry.get("states") or {}).get(word)
        if st is None:
            st = OFF if word == "off" else SHADOW if word in ("shadow", "observe") else ON
        return st, word, warnings
    if t == "number":
        try:
            v = Decimal(word)
        except (InvalidOperation, ValueError):
            return UNKNOWN, None, [f"{_say(word, entry)} is not a number"]
        if v == 0 and entry.get("zero_means") == "off":
            return OFF, zero_words(entry, v), warnings
        return ON, zero_words(entry, v), warnings
    return UNKNOWN, None, [f"type {t!r} is not one the resolver reads"]


BOOL_ON_EVERYWHERE = ("true",)                      # each boolean reader shape here reads it on
BOOL_OFF_EVERYWHERE = ("false", "0", "no", "off")   # each boolean reader shape here reads it off


def _interpret_backfilled(entry: Dict[str, Any], raw: Optional[str], source: str) -> Tuple[str, Optional[str], List[str]]:
    """A switch the scan found and nobody has described yet: its reader's words are not known, so only what every
    boolean reader shape here agrees on is read (true is on; false, 0, no and off are off), and a mode only at its own
    default word off. Everything else, an empty value included, is UNKNOWN: never ON on a guess."""
    undescribed = "its reader is not described yet (a backfilled entry of config/switches.json)"
    if source == "empty":
        return UNKNOWN, None, [f"set to an empty value; {undescribed}, so whether it reads its default is not known"]
    use = raw if raw is not None else entry.get("default")
    if use is None:
        return UNKNOWN, None, [f"unset, and no single default was found in its code; {undescribed}"]
    word = str(use).strip().lower()
    is_mode = entry["name"].endswith("_MODE") or entry.get("type") == "mode"
    if word in (entry.get("values") or []):     # a word the env catalog writes for it: its reader takes it as itself
        st = OFF if word == "off" else SHADOW if word in ("shadow", "observe") else ON
        return st, word, [f"{undescribed}; {word!r} is one of the words the env catalog writes for it"]
    if is_mode:
        if word == "off" and str(entry.get("default") or "").lower() == "off":
            return OFF, "off", [f"{undescribed}; off is its own default word"]
        return UNKNOWN, None, [f"{undescribed}, so what {_say(word, entry)} means to it is not known here"]
    if word in BOOL_ON_EVERYWHERE:
        return ON, "on", [f"{undescribed}; every boolean reader here takes true as on"]
    if word in BOOL_OFF_EVERYWHERE:
        return OFF, "off", [f"{undescribed}; every boolean reader here takes {word!r} as off"]
    return UNKNOWN, None, [f"{undescribed}, so what {_say(word, entry)} means to it is not known here"]


def shown_value(entry: Dict[str, Any], raw: Optional[str], source: str,
                parsers: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """The value as the view may show it: a switch word or a number, never a text, a secret, an address or any other
    value (a value that is no switch word may be a secret pasted on the wrong line)."""
    if source == "per_row":
        return raw
    t = entry.get("type")
    value = raw if raw is not None else (entry.get("default") if source == "default" else None)
    if value is None or t in ("text", "secret"):
        return None
    v = str(value).strip()
    return v if (v.lower() in _words(entry, parsers) or NUMBER.match(v)) else None


def _need_check(need: str, ctx: Context, depth: int) -> Dict[str, Any]:
    kind, target, want = sm.parse_need(need)
    if kind == "probe":
        p = ctx.probes.get(target)
        if p is None:
            return {"need": need, "ok": None, "reason": f"the {target} probe was not read"}
        return {"need": need, "ok": p.ok, "reason": p.reason}
    entry = ctx.by().get(target)
    if entry is None:                       # a config name: only whether it is set (its value is never read)
        v = ctx.env.get(target)
        is_set = v is not None and str(v).strip() != ""
        if want != "set":
            return {"need": need, "ok": None, "reason": f"{target} is plain config: only whether it is set can be read"}
        return {"need": need, "ok": is_set, "reason": f"{target} is {'set' if is_set else 'not set'}"}
    node = resolve(entry, ctx, depth + 1)
    st = node["state"]
    if want == "set":
        ok = node["source"] in ("set", "profile", "row", "teg", "per_row")
        return {"need": need, "ok": ok, "reason": f"{target} is {'set' if ok else 'not set'}"}
    if st == UNKNOWN:
        return {"need": need, "ok": None, "reason": f"{target} cannot be read here: {'; '.join(node['warnings']) or 'unknown'}"}
    if want == "on":
        if st == BLOCKED:
            return {"need": need, "ok": False, "reason": f"{target} is on but cannot work: {'; '.join(node['missing'])}"}
        ok = st in (ON, SHADOW)
    elif want == "off":
        ok = st == OFF
    else:
        ok = node["word"] == want
    if node["word"] is None:
        return {"need": need, "ok": ok, "reason": f"{target}: {'; '.join(node['warnings']) or node['source']}"}
    extra = f" ({'; '.join(node['warnings'])})" if node["warnings"] and not ok else ""
    return {"need": need, "ok": ok, "reason": f"{target} reads {node['word']}{'' if ok else ', not ' + want}{extra}"}


def resolve(entry: Dict[str, Any], ctx: Context, depth: int = 0) -> Dict[str, Any]:
    """One switch: its value here, its state, what decided it and what is missing."""
    m = ctx.m()
    raw, source = read_raw(entry, ctx)
    if source == "per_row":
        v = ctx.db.get(entry["name"])
        entry = {**entry, "_any_on": bool(getattr(v, "any_on", False))}
    state, word, warnings = interpret(entry, raw, source, m.get("parsers") or {})
    node: Dict[str, Any] = {
        "name": entry["name"], "component": entry.get("component"), "type": entry.get("type"),
        "layer": "db" if entry["name"].startswith("db:") else ("teg" if entry.get("component") == "teg" else "env"),
        "source": source, "value": shown_value(entry, raw, source, m.get("parsers")), "word": word, "state": state,
        "decided_by": entry["name"], "missing": [], "warnings": list(warnings), "needs": [],
        "env_only": bool(entry.get("env_only")), "backfilled": bool(entry.get("backfilled")),
    }
    for k in ("env_only_reason", "note", "refusal", "posture_key", "catalog_key", "scope", "pair", "tree", "retired"):
        if entry.get(k) is not None:
            node[k] = entry[k]
    if entry.get("component") == "both":
        node["warnings"].append("the TEG reads its own copy from its own environment")
    if depth > 4:
        return node
    for need in sm.needs_of(entry, word):
        node["needs"].append(_need_check(need, ctx, depth))
    if state in (ON, SHADOW):
        failed = [n for n in node["needs"] if n["ok"] is False]
        unknown = [n for n in node["needs"] if n["ok"] is None]
        if failed:
            node["state"], node["missing"] = BLOCKED, [n["reason"] for n in failed]
            node["decided_by"] = sm.parse_need(failed[0]["need"])[1]
        elif unknown:
            node["state"], node["missing"] = UNKNOWN, [n["reason"] for n in unknown]
            node["decided_by"] = sm.parse_need(unknown[0]["need"])[1]
    pair = entry.get("pair")
    if pair and depth == 0:
        other = ctx.by().get(pair)
        if other is not None:
            o = resolve(other, ctx, depth + 1)
            if o["word"] != word:
                node["warnings"].append(f"moves together with {pair}, which reads {o['word']} here")
    return node


def tree(entry: Dict[str, Any], ctx: Context, title: str) -> Dict[str, Any]:
    """A worked example: the head switch, then every input it needs (and the ones it shows beside them).

    Each input says what it reads here and, where the head's present word needs it, whether it holds (`holds`: true,
    false, or null when it cannot be read), with the reason; `when` names the words of the head that need it (empty:
    every word, which is a depends_on), and `shown_beside` marks an input shown for context that nothing depends on."""
    head = resolve(entry, ctx)
    inputs: List[Dict[str, Any]] = []
    seen = set()
    by = ctx.by()
    checks = {sm.parse_need(c["need"])[1]: c for c in head["needs"]}
    always = list(entry.get("depends_on") or [])
    when: Dict[str, List[str]] = {}
    for w, ns in (entry.get("depends_on_when") or {}).items():
        for n in ns:
            when.setdefault(n, []).append(w)
    shows = list(entry.get("shows") or [])
    for n in always + [n for n in when if n not in always] + shows:
        kind, target, _ = sm.parse_need(n) if "=" in n or n.startswith("probe:") else ("name", n, "")
        if target in seen:
            continue
        seen.add(target)
        if kind == "probe":
            p = ctx.probes.get(target)
            ok = None if p is None else p.ok
            item: Dict[str, Any] = {"name": f"probe:{target}", "layer": "probe",
                                    "state": {True: ON, False: BLOCKED, None: UNKNOWN}[ok],
                                    "reason": p.reason if p else "not read"}
        elif target in by:
            item = resolve(by[target], ctx, 1)
        else:                                # a config name: only whether it is set, never its value
            v = ctx.env.get(target)
            is_set = v is not None and str(v).strip() != ""
            item = {"name": target, "layer": "env", "type": "config", "value": None, "word": None,
                    "state": ON if is_set else OFF, "source": "set" if is_set else "unset"}
        c = checks.get(target)
        item["need"] = n if n not in shows else None
        item["when"] = [] if n in always else when.get(n, [])
        item["applies"] = c is not None
        item["shown_beside"] = n in shows and c is None
        if c is not None:
            item["holds"], item["reason"] = c["ok"], c["reason"]
        inputs.append(item)
    return {"id": entry.get("tree"), "title": title, "switch": entry["name"], "state": head["state"],
            "missing": head["missing"], "warnings": head["warnings"], "head": head, "inputs": inputs}


# ── the probes (cached a minute; each calls the function its route refuses on) ──────────────────────────────────────

_CACHE: Dict[str, Tuple[float, Probe]] = {}


async def _cached(key: str, fn: Callable[[], Awaitable[Probe]]) -> Probe:
    hit = _CACHE.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < PROBE_TTL:
        return hit[1]
    try:
        p = await fn()
    except Exception as e:  # noqa: BLE001 - a probe that fails is a probe that cannot tell
        p = Probe(None, f"the probe failed ({type(e).__name__})")
    _CACHE[key] = (now, p)
    return p


def reset_cache() -> None:
    _CACHE.clear()


async def probe_speech_pack() -> Probe:
    """Whether the speech pack's runtime and at least one model are in place with their pinned checksums: what the
    console is offered (speech_pack.console_pack) and what the files route serves (speech_pack.state)."""
    from . import speech_pack as sp

    def run() -> Probe:
        cp = sp.console_pack()
        if cp.get("runtime") and cp.get("models"):
            return Probe(True, f"the runtime and {len(cp['models'])} model(s) are in place with their pinned checksums")
        states = [sp.state(f)[0] for f in sp.FILES]
        missing, changed = states.count("missing"), states.count("changed")
        what = "the runtime" if not cp.get("runtime") else "no model"
        return Probe(False, f"the speech pack is not usable here ({what}): {missing} of {len(states)} files missing, "
                            f"{changed} differ from their pinned checksums (VOICE_PACK_DIR; the frame kit's frame-speech-pack.py installs it)")

    return await asyncio.to_thread(run)


async def probe_speech_socket() -> Probe:
    from . import speech_pack as sp
    if sp.frame_service_present():
        return Probe(True, "the frame's speech service is running (its socket is there)")
    return Probe(False, "the frame's speech service is not running: its socket is not there (SPEECH_SERVICE_SOCKET)")


async def probe_opa_audit_policy(opa_on: bool, enforce: bool,
                                 held: Optional[Callable[[str], Awaitable[Dict[str, Any]]]] = None) -> Probe:
    """Whether a grant's read can pass the policy engine: the read's check is shadow_check("agentvault/audit/allow"),
    which under OPA_ENFORCE refuses with 503 while the sidecar answers without the policy, and falls back to the
    registry's own rules while the sidecar cannot be reached."""
    path = "agentvault/audit/allow"
    if not opa_on:
        return Probe(True, "the policy engine is off here: the registry's own rules decide every grant read")
    if not enforce:
        return Probe(True, "the policy engine observes (OPA_ENFORCE off): the registry's own rules decide every grant read")
    if held is None:
        from ..opa_policy_check import held_in_process as held
    r = await held(path)
    if r.get("status") == "held":
        return Probe(True, f"{path} is loaded on the policy sidecar")
    if r.get("status") == "missing":
        return Probe(False, f"{path} is not loaded on the policy sidecar: under OPA_ENFORCE every grant read answers 503")
    return Probe(None, f"the policy sidecar could not be read ({r.get('reason') or 'no answer'}); while it cannot be "
                       "reached, grant reads fall back to the registry's own rules")


# ── the database rows read by the view ───────────────────────────────────────────────────────────────────────────────

async def _db_values(db) -> Dict[str, Any]:
    from sqlalchemy import func, select
    from .. import models
    out: Dict[str, Any] = {}

    async def singleton(model, cols, prefix):
        # the row each keeper reads itself (its _load_config: id "singleton")
        try:
            async with db.begin_nested():
                row = (await db.execute(select(model).where(model.id == "singleton"))).scalar_one_or_none()
        except Exception as e:  # noqa: BLE001
            logger.warning("[switch-tree] %s not read: %s", prefix, type(e).__name__)
            return
        for c in cols:
            out[f"db:{prefix}.{c}"] = NO_ROW if row is None else getattr(row, c)

    await singleton(models.GatewayFloatKeeperConfig, ("enabled", "operator_mode", "max_move_per_cycle"),
                    "gateway_float_keeper_config")
    await singleton(models.FxRouterKeeperConfig, ("enabled",), "fx_router_keeper_config")
    await singleton(models.FxReserveKeeperConfig, ("enabled", "operator_mode"), "fx_reserve_keeper_config")
    try:
        async with db.begin_nested():
            halt = (await db.execute(select(models.ExchangeFlag).where(models.ExchangeFlag.key == "global_halt"))
                    ).scalar_one_or_none()
        # services/exchange_service reads the row's value with == "true"
        out["db:exchange_flags[global_halt]"] = NO_ROW if halt is None else ("true" if halt.value == "true" else "false")
    except Exception as e:  # noqa: BLE001
        logger.warning("[switch-tree] the market's halt row not read: %s", type(e).__name__)
    try:
        M = models.TreasuryMMConfig
        async with db.begin_nested():
            total = (await db.execute(select(func.count()).select_from(M))).scalar() or 0
            on = (await db.execute(select(func.count()).select_from(M).where(M.enabled.is_(True)))).scalar() or 0
        out["db:treasury_mm_config.enabled"] = PerRow(f"on for {on} of {total} listing(s)", on > 0)
    except Exception as e:  # noqa: BLE001
        logger.warning("[switch-tree] the market maker rows not read: %s", type(e).__name__)
    return out


def per_peer_values(auto_slash: Dict[str, Any]) -> Dict[str, Any]:
    """The per-peer automatic slash columns as the switch list shows them: how many peers have each one on."""
    if auto_slash.get("read") != "ok":
        return {}
    peers = auto_slash.get("peers") or []
    n = len(peers)
    enabled = sum(1 for p in peers if p["enabled"])
    capped = sum(1 for p in peers if p["max_per_request"] not in ("0", None))
    daily = sum(1 for p in peers if p["daily_cap"] not in ("0",))
    works = sum(1 for p in peers if p["works"])
    return {
        "db:peer_registries.auto_slash_enabled": PerRow(f"on for {enabled} of {n} peer(s); works for {works}", enabled > 0),
        "db:peer_registries.auto_slash_max_avt": PerRow(f"a ceiling above 0 for {capped} of {n} peer(s)", capped > 0),
        "db:peer_registries.auto_slash_daily_cap": PerRow(f"not 0 (unset or a cap) for {daily} of {n} peer(s)", daily > 0),
    }


async def auto_slash_rows(db) -> Dict[str, Any]:
    """Every peer's automatic slash settings: rows any one admin with the federation flag can change, with no proposal."""
    from sqlalchemy import or_, select
    from .. import models
    P = models.PeerRegistry
    try:
        async with db.begin_nested():
            peers = (await db.execute(select(P).where(or_(P.status == "ACTIVE", P.auto_slash_enabled.is_(True)))
                                      .order_by(P.name).limit(200))).scalars().all()
    except Exception as e:  # noqa: BLE001
        return {"read": f"not read ({type(e).__name__})", "peers": []}
    rows = []
    for p in peers:
        mx = Decimal(str(p.auto_slash_max_avt or 0))
        cap = p.auto_slash_daily_cap
        rows.append({
            "peer": p.name, "peer_type": getattr(p, "peer_type", None), "status": p.status,
            "enabled": bool(p.auto_slash_enabled),
            "max_per_request": format(mx.normalize(), "f"),
            "max_means": "0: off (nothing is approved automatically)" if mx == 0 else None,
            "daily_cap": None if cap is None else format(Decimal(str(cap)).normalize(), "f"),
            "daily_cap_means": ("unset: the per-request ceiling, one request at the ceiling a day" if cap is None
                                else "0: off (nothing is taken automatically)" if Decimal(str(cap)) == 0 else None),
            "works": bool(p.auto_slash_enabled) and mx > 0 and (cap is None or Decimal(str(cap)) > 0),
        })
    return {"read": "ok", "peers": rows,
            "who_changes": "any admin with the federation flag (PUT /api/v1/federation/disputes/peer-slash-config), with no proposal"}


async def enforcement_policy(db) -> Dict[str, Any]:
    """The enforcement policy this frame runs (services/frame_policy, the row merged onto the defaults): which offense
    levels wait for an admin's review. Any one admin with the enforcement flag can change it."""
    try:
        from .frame_policy import load
        async with db.begin_nested():
            pol = await load(db)
    except Exception as e:  # noqa: BLE001
        return {"read": f"not read ({type(e).__name__})"}
    doc = pol.doc or {}
    levels = (doc.get("dispute_escalation") or {}).get("levels") or {}
    out_levels = []
    for k in sorted(levels, key=lambda x: (len(str(x)), str(x))):
        lv = levels[k] or {}
        out_levels.append({"level": str(k), "slash_percent": lv.get("slash_percent"),
                           "action_types": lv.get("action_types") or [], "pause_days": lv.get("pause_days"),
                           "admin_review_required": bool(lv.get("admin_review_required"))})
    gov = doc.get("governance") or {}
    return {
        "read": "ok", "version": pol.version, "source": pol.source, "hash": pol.hash(),
        "modified_by": pol.modified_by, "modified_at": pol.modified_at.isoformat() if pol.modified_at else None,
        "levels": out_levels,
        "policy_change_requires_proposal": gov.get("policy_change_requires_proposal"),
        "policy_change_requires_proposal_read": "no code reads it: a change takes effect when an admin saves it",
        "who_changes": "any admin with the enforcement flag (PUT /api/v1/admin/enforcement/policy), with no proposal",
    }


# ── peers: what each peer states is set (its public registry configuration and env catalog) ─────────────────────────

PEER_TYPES = ("frame", "cloud_operator")
PEER_TIMEOUT = 8.0
MAX_PEERS = 24


def _stated(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def stated_values(config: Mapping[str, Any], catalog: Mapping[str, Any], m: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """{switch: {value, via}} from a registry's public answers: a posture key of /public/registry-config (via card) and
    the current option of an /public/env-catalog entry (via catalog, with how it was read)."""
    out: Dict[str, Dict[str, Any]] = {}
    for s in m["switches"]:
        k = s.get("posture_key")
        if k and k in config:
            v = config.get(k)
            if s.get("posture_invert") and isinstance(v, bool):
                v = not v
            out[s["name"]] = {"value": _stated(v), "via": "card"}
    for e in (catalog.get("entries") or []):
        env = e.get("env")
        if env and env not in out:
            out[env] = {"value": _stated(e.get("current")), "via": "catalog", "source": e.get("current_source")}
    return out


async def _peer_stated(peer, m: Dict[str, Any]) -> Tuple[Optional[Dict[str, Dict[str, Any]]], str]:
    from ..routers.agent_locations import _crawl_client, _crawl_get, _get_public_url
    pub = _get_public_url((peer.base_url or "").rstrip("/"))
    if not pub:
        return None, "no public address"
    try:
        async with _crawl_client(PEER_TIMEOUT) as client:
            rc = await _crawl_get(client, pub, "/api/v1/public/registry-config")
            ct = await _crawl_get(client, pub, "/api/v1/public/env-catalog")
        if rc.status_code != 200:
            return None, f"its registry configuration answered {rc.status_code} at {pub}"
        cfg = rc.json() or {}
        cat = (ct.json() or {}) if ct.status_code == 200 else {}
        return stated_values(cfg, cat, m), "ok" if ct.status_code == 200 else f"its env catalog answered {ct.status_code}"
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}"[:160]


async def _peers(db, m: Dict[str, Any]) -> List[Dict[str, Any]]:
    from sqlalchemy import select
    from .. import models
    res = await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE"))
    peers = [p for p in res.scalars().all() if (getattr(p, "peer_type", None) or "") in PEER_TYPES][:MAX_PEERS]

    async def one(p):
        values, why = await _peer_stated(p, m)
        return {"peer": p.name, "peer_type": getattr(p, "peer_type", None), "read": why, "values": values or {}}

    return list(await asyncio.gather(*(one(p) for p in peers)))


# ── the view ─────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _teg_names() -> Dict[str, Optional[str]]:
    """The TEG's own switches as the TEG states them to this registry (services/teg_gates; None before its answer)."""
    from .teg_gates import teg_gates, teg_settings
    g = await teg_gates()
    t = await teg_settings()
    inert = g.get("ledger_gate_inert")

    def word(v):     # a boolean the TEG states, as the word the manifest's parser reads
        return None if v is None else ("true" if v else "false")

    return {"TEG_LEDGER_GATE_MODE": g.get("ledger_gate_mode"), "CROSS_TEG_PARTNER_RULE_MODE": g.get("partner_rule_mode"),
            "TEG_BALANCE_OUTBOX_ENABLED": None if inert is None else ("false" if inert else "true"),
            # V0683 83-ST: the five the TEG decides with (core/gates.py), each as the function it decides with reads it
            "TEG_FEDERATION_LICENCE_MODE": t.get("federation_licence_mode"), "TEG_FUNDS_HOLD_MODE": t.get("funds_hold_mode"),
            "TEG_MTLS_REQUIRED": word(t.get("mtls_required")), "TEG_ONBOARDING_MINT_ENABLED": word(t.get("onboarding_mint_mounted")),
            "TEG_TESTING_FAUCET_ENABLED": word(t.get("test_faucet_enabled"))}


async def build_view(db, *, include_peers: bool = True) -> Dict[str, Any]:
    from datetime import datetime, timezone
    from ..core import network_profile
    from ..services.env_catalog import CATALOG, current_option
    from .registry_card_posture import POSTURE_KEYS, posture_fields, regulation_fields
    m = sm.manifest()
    by = sm.by_name(m)
    env = os.environ
    try:
        profile = network_profile.load()
    except Exception:  # noqa: BLE001
        profile = {}
    teg = await _teg_names()
    dbv = await _db_values(db)
    base = Context(env=env, profile=profile, db=dbv, teg=teg, manifest=m)
    # the probes a worked example needs while its switch reads a word that needs them
    probes: Dict[str, Probe] = {}
    voice = resolve(by["VOICE_INPUT_MODE"], base)
    if voice["word"] in ("device", "device+frame"):
        probes["speech_pack"] = await _cached("speech_pack", probe_speech_pack)
    if voice["word"] == "device+frame":
        probes["speech_socket"] = await _cached("speech_socket", probe_speech_socket)
    grants = resolve(by["AUDIT_GRANTS_MODE"], base)
    if grants["word"] == "on":
        opa_on = resolve(by["OPA_ENABLED"], base)["state"] == ON
        enforce = opa_on and resolve(by["OPA_ENFORCE"], base)["state"] == ON
        probes["opa_audit_policy"] = await _cached(
            f"opa_audit_policy:{opa_on}:{enforce}", lambda: probe_opa_audit_policy(opa_on, enforce))
    rows = {"auto_slash": await auto_slash_rows(db), "enforcement_policy": await enforcement_policy(db)}
    dbv.update(per_peer_values(rows["auto_slash"]))
    pol = rows["enforcement_policy"]
    if pol.get("read") == "ok":
        dbv["db:registry_enforcement_policies.policy_json"] = (
            NO_ROW if pol.get("source") == "factory_default" else f"version {pol.get('version')}")
    ctx = Context(env=env, profile=profile, db=dbv, probes=probes, teg=teg, manifest=m)
    # what /public/registry-config states, from the card's own reader (the card's posture block is the POSTURE_KEYS part)
    posture = {**(await posture_fields()), **regulation_fields()}
    nodes = []
    for s in m["switches"]:
        node = resolve(s, ctx)
        if s.get("posture_key") in posture:
            v = posture[s["posture_key"]]
            node["stated"] = _stated((not v) if s.get("posture_invert") and isinstance(v, bool) else v)
            node["stated_on_card"] = s["posture_key"] in POSTURE_KEYS
        if s.get("profiles"):
            node["profiles"] = s["profiles"]
        nodes.append(node)
    here_catalog = {"entries": [{"env": e.primary, "current": current_option(e, env)[0],
                                 "current_source": current_option(e, env)[1]} for e in CATALOG]}
    view: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "role": "operator" if env.get("MINTING_AUTHORITY") == "disabled" else "frame",
        "states": STATE_WORDS,
        "parsers": {k: v.get("about") for k, v in (m.get("parsers") or {}).items()},
        "trees": [tree(by[s["name"]], ctx, title) for tid, title in TREES
                  for s in m["switches"] if s.get("tree") == tid],
        "env_only": [n["name"] for n in nodes if n["env_only"]],
        "database": [n["name"] for n in nodes if n["layer"] == "db"],
        "rows": rows,
        "switches": nodes,
        "stated_here": stated_values(posture, here_catalog, m),
        "summary": {
            "switches": sum(1 for s in m["switches"] if not s["name"].startswith("db:")),
            "database": sum(1 for s in m["switches"] if s["name"].startswith("db:")),
            "config": len(m["config"]),
            "described": sum(1 for s in m["switches"] if not s.get("backfilled")),
            "states": {st: sum(1 for n in nodes if n["state"] == st) for st in (ON, OFF, SHADOW, BLOCKED, UNKNOWN)},
        },
    }
    if include_peers:
        try:
            view["peers"] = await _peers(db, m)
        except Exception as e:  # noqa: BLE001
            view["peers"] = [{"peer": None, "read": f"{type(e).__name__}"[:200], "values": {}}]
    return view


__all__ = ["ON", "OFF", "SHADOW", "BLOCKED", "UNKNOWN", "Probe", "PerRow", "Context", "NO_ROW", "NOT_READ",
           "read_raw", "interpret", "resolve", "tree", "zero_words", "shown_value", "stated_values", "build_view",
           "probe_opa_audit_policy", "probe_speech_pack", "probe_speech_socket", "reset_cache"]
