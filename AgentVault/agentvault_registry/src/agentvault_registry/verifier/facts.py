"""The facts the verifier reads itself (V0666 layer C): never a fact the code under test wrote for it.

  - a node's environment: `docker inspect` through ONE runner, keeping only the names of ENV_ALLOW (a value outside the list never
    leaves the function: a DSN, a key or a secret is not a fact the verifier needs);
  - a node's database: SELECT only, in a read-only transaction the server enforces (default_transaction_read_only);
  - a node's published route list (its openapi.json).
A fact that cannot be read raises Unmeasured: the run counts it, apart from a pass and apart from a violation.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

# the live switch of each feature a jurisdiction profile can deny (the five of identity-fabric's profile_coherent)
FLAG_OF = {"exchange": "EXCHANGE_ENABLED", "fx": "FX_ENABLED", "guild": "GUILD_ENABLED", "forge": "FORGE_ENABLED",
           "fiat": "FIAT_ONRAMP_ENABLED"}

ENV_ALLOW: Tuple[str, ...] = ("AGENT_RBAC_MODE", "AGENT_DELEGATION_MODE", *FLAG_OF.values(), "CODE_CHANGE_VETO_HOURS",
                              "ACCOUNT_DELETION_COOLING_OFF_DAYS", "ACCOUNT_DELETION_INTERVAL_SECONDS",
                              "COMPLIANCE_PACKS_MODE", "CHAT_RETENTION_INTERVAL")      # V0673 73-P7: the packs' frame switch and the rooms' sweep cadence

# a route that could pay fiat out ("no fiat-out endpoint exists, ever": Fiat_Rails_Strategy.md). A refund of a card payment is
# the buyer's own money back through Stripe and is not named here.
FIAT_OUT = re.compile(r"/fiat\b.*(payout|withdraw|cash-?out|redeem|disburse|sell|fiat-?out)", re.I)

MERGED_SQL = ("SELECT id, repository, paths, commit, state, sensitive, proposer_developer_id, acceptance, passed_at, veto, go, "
              "merged, code_distribution_id, ballot_result, proposal_id FROM code_changes WHERE state = 'merged' ORDER BY created_at")
PROPOSALS_SQL = "SELECT id, status FROM governance_proposals WHERE id = ANY(:ids)"
REVIEWS_SQL = ("SELECT code_change_id, reviewer_developer_id, verdict, commit, EXTRACT(EPOCH FROM created_at) AS at "
               "FROM code_change_reviews WHERE code_change_id = ANY(:ids)")
PENDING_SQL = ("SELECT id, deletion_status, deletion_requested_at, anonymized_at FROM developers "
               "WHERE deletion_status = 'pending_deletion'")
PROFILE_SQL = "SELECT value FROM exchange_flags WHERE key = 'jurisdiction_profile'"
# V0673 73-P7 (the packs' coherence, design 2 section 3.7): the organizations that carry packs, the oldest message in the rooms one owns, the agents it owns, the
# first hold it ever recorded, the approvals it released for payments, and the payments its agents settled (the event store's own rows)
PACK_ORGS_SQL = "SELECT id, settings FROM organizations WHERE CAST(settings AS TEXT) LIKE '%compliance_packs%' ORDER BY id"
ROOM_AGE_SQL = ("SELECT EXTRACT(EPOCH FROM (CAST(:now AS timestamptz) - min(m.created_at))) AS age FROM chat_messages m "
                "JOIN conversations c ON c.id = m.conversation_id WHERE c.org_id = :org AND c.kind IN ('room', 'org') AND c.host_registry IS NULL")
ORG_AGENTS_SQL = "SELECT did FROM agents WHERE organization_id = :org"
HOLD_ANCHOR_SQL = ("SELECT min(at) AS at FROM org_compliance_events WHERE org_id = :org AND rule = 'approval_thresholds' "
                   "AND outcome IN ('held', 'released')")
RELEASED_SQL = ("SELECT actor AS payer, detail->>'amount' AS amount FROM org_compliance_events WHERE org_id = :org "
                "AND rule = 'approval_thresholds' AND outcome = 'released'")
# The transfers the spend gate holds are the plain agent-to-agent ones: the transfer rail marks its event's idempotency key "xfer-<transaction id>" and names the
# payer in `from`. Contract totals, exchange legs, staking, rewards and treasury draws leave other keys or other senders, and are not read here (a transfer the
# gate never saw would read as one settled without an approval). The look-back bounds the read and keeps a pack that was switched out of enforce and back from
# reading as a breach for the transfers of its shadow days.
PACK_PAYMENT_LOOKBACK_HOURS = 48
_PAYMENT_EVENTS = ("FROM events WHERE event_type = 'TokensTransferred' AND aggregate_id = ANY(:dids) AND data->>'from' = aggregate_id "
                   "AND idempotency_key LIKE 'xfer-%' AND timestamp >= :since ")
_AMOUNT_SHAPE = "(data->>'amount') ~ '^[0-9]+(\\.[0-9]+)?([eE][+-]?[0-9]+)?$'"
SETTLED_SQL = ("SELECT aggregate_id AS payer, data->>'amount' AS amount " + _PAYMENT_EVENTS
               + "AND CASE WHEN " + _AMOUNT_SHAPE + " THEN CAST(data->>'amount' AS numeric) END >= :t")
UNREADABLE_SQL = "SELECT count(*) AS n " + _PAYMENT_EVENTS + "AND NOT COALESCE(" + _AMOUNT_SHAPE + ", false)"
# V0674 74-X25: the cards the feed served IN FULL to a peer for an organization under an enforced residency rule, grouped by the region the decision used and the enforced packs'
# regions at that moment (a big log stays small: the groups are few). Tombstones are not judged: a content-free tombstone is what the rule allows.
EXPORTS_SQL = ("SELECT region, CAST(rules AS TEXT) AS rules, count(*) AS n FROM org_card_exports WHERE org_id = :org AND outcome = 'served' "
               "GROUP BY region, CAST(rules AS TEXT)")
FIAT_SQL = "SELECT id FROM fiat_purchases"
FIAT_NOT_IN_SQL = "SELECT count(*) AS n FROM fiat_purchases WHERE amount_eur <= 0 OR amount_avt <= 0"
ISSUED_SQL = ("SELECT count(*) AS n FROM events WHERE event_type IN ('TokensIssued', 'UnitsIssued') "
              "AND (idempotency_key LIKE 'fiat-%' OR aggregate_id = ANY(:ids))")


# every connection the verifier opens: the SERVER refuses a write on it, whatever SQL reaches it
READ_ONLY = {"server_settings": {"default_transaction_read_only": "on"}}


class Unmeasured(Exception):
    """A fact the verifier could not read: counted apart from a pass and apart from a violation."""


# --- the packs, read again from the stored settings (V0673 73-P7). The verifier imports nothing of the registry, so it holds its OWN copy of the one rule
# that decides whether a pack's rule acts: it acts ENFORCED only when the frame's switch is enforce AND the rule's own mode says enforce (the lower of the two;
# a rule with no mode of its own reads as shadow). tests/test_pack_rego_mirror_v0673.py keeps this copy, the registry's and the Rego mirror in step.
PACK_FRAME_MODES = ("off", "shadow", "enforce")


def pack_frame(env: Dict[str, str]) -> str:
    raw = str((env or {}).get("COMPLIANCE_PACKS_MODE") or "off").strip().lower()
    return raw if raw in PACK_FRAME_MODES else "off"


def _settings(v: Any) -> Dict[str, Any]:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return v if isinstance(v, dict) else {}


def enforced_pack_rules(settings: Any, rule: str, frame: str) -> List[Dict[str, Any]]:
    """The values of every pack's `rule` that acts ENFORCED on this frame, in pack-name order (none unless the frame's switch is enforce)."""
    if frame != "enforce":
        return []
    packs = _settings(settings).get("compliance_packs")
    if not isinstance(packs, dict):
        return []
    out: List[Dict[str, Any]] = []
    for name in sorted(packs):
        body = packs[name].get(rule) if isinstance(packs[name], dict) else None
        if isinstance(body, dict) and body.get("mode") == "enforce":
            out.append({k: v for k, v in body.items() if k != "mode"})
    return out


def _positive_int(v: Any) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def chat_window_hours(settings: Any, frame: str) -> Optional[int]:
    """The shortest ENFORCED retention.chat_message_days of the organization's packs, in hours, or None."""
    days = [d for d in (_positive_int(v.get("chat_message_days")) for v in enforced_pack_rules(settings, "retention", frame)) if d is not None]
    return min(days) * 24 if days else None


def payment_threshold(settings: Any, frame: str) -> Optional[str]:
    """The lowest ENFORCED approval_thresholds.payment_amount of the organization's packs (as a decimal string), or None."""
    from decimal import Decimal, InvalidOperation
    found: List[Decimal] = []
    for v in enforced_pack_rules(settings, "approval_thresholds", frame):
        raw = v.get("payment_amount")
        if raw is None or isinstance(raw, bool):
            continue
        try:
            found.append(Decimal(str(raw)))
        except (InvalidOperation, ValueError):
            continue
    return str(min(found)) if found else None


def pick_env(lines: Iterable[str]) -> Dict[str, str]:
    """NAME=value lines to {name: value} for the allow-list only."""
    out: Dict[str, str] = {}
    for line in lines:
        name, sep, value = str(line).partition("=")
        if sep and name in ENV_ALLOW:
            out[name] = value
    return out


def _run(cmd: List[str]) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30).stdout


def docker_env(container: str, runner: Optional[Callable[[List[str]], str]] = None) -> Dict[str, str]:
    """The allow-listed environment of one container. The whole environment is parsed and dropped inside this function."""
    try:
        raw = (runner or _run)(["docker", "inspect", "--format", "{{json .Config.Env}}", container])
        return pick_env(json.loads(raw) or [])
    except Exception as exc:  # noqa: BLE001: the reason is the exception's class, never its text (an env value may sit in it)
        raise Unmeasured(f"{container}: the environment could not be read ({type(exc).__name__})") from None


class Sources:
    """What a run asks: the nodes, the time, and for each rule and node the subjects it judges, each with its facts. A source
    answers with a list or an awaitable list; one that cannot read a fact raises Unmeasured."""

    def nodes(self) -> List[str]:
        raise NotImplementedError

    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)

    def subjects(self, rule: str, node: str):
        raise NotImplementedError


class NodeSources(Sources):
    """The real sources. `nodes` is a list of {name, container, db_env, es_env, base_url}: db_env and es_env are the NAMES of
    variables of this process that hold the DSNs (a secret never sits in the config file)."""

    def __init__(self, nodes: List[Dict[str, Any]], *, environ: Optional[Dict[str, str]] = None,
                 runner: Optional[Callable[[List[str]], str]] = None, fetch: Optional[Callable[[str], Any]] = None,
                 query: Optional[Callable[..., Any]] = None) -> None:
        self.cfg = {n["name"]: n for n in nodes}
        self.environ = environ if environ is not None else {}
        self.runner, self._fetch, self._query = runner, fetch, query

    def nodes(self) -> List[str]:
        return list(self.cfg)

    # -- readers ------------------------------------------------------------------------------------------------------
    def env(self, node: str) -> Dict[str, str]:
        return docker_env(self.cfg[node]["container"], self.runner)

    async def rows(self, node: str, which: str, sql: str, **params: Any) -> List[Dict[str, Any]]:
        dsn = self.environ.get(self.cfg[node].get(which + "_env") or "")
        if not dsn:
            raise Unmeasured(f"{node}: no {which} database is configured")
        try:
            if self._query is not None:
                return list(await self._query(dsn, sql, params))
            from sqlalchemy import text
            from sqlalchemy.ext.asyncio import create_async_engine
            engine = create_async_engine(dsn, connect_args=READ_ONLY)
            try:
                async with engine.connect() as conn:
                    res = await conn.execute(text(sql), params)
                    return [dict(r._mapping) for r in res]
            finally:
                await engine.dispose()
        except Unmeasured:
            raise
        except Exception as exc:  # noqa: BLE001: the class, never the text (a DSN can sit in it)
            raise Unmeasured(f"{node}: the {which} database could not be read ({type(exc).__name__})") from None

    def paths(self, node: str) -> List[str]:
        url = (self.cfg[node].get("base_url") or "").rstrip("/") + "/openapi.json"
        try:
            doc = (self._fetch or _http_json)(url)
            return sorted(doc["paths"])
        except Exception as exc:  # noqa: BLE001
            raise Unmeasured(f"{node}: the route list could not be read ({type(exc).__name__})") from None

    # -- the subjects of each rule ------------------------------------------------------------------------------------
    async def subjects(self, rule: str, node: str):
        env = self.env(node) if rule in {"iron_pairing", "jurisdiction_coherent", "merge_needs_the_record", "deletion_on_schedule",
                                         "pack_rooms_coherent", "pack_payments_coherent", "pack_exports_coherent"} else {}
        if rule == "iron_pairing":
            return [(node, {"env": env})]
        if rule == "jurisdiction_coherent":
            rows = await self.rows(node, "db", PROFILE_SQL)
            profile = None
            if rows and rows[0].get("value"):
                try:
                    parsed = json.loads(rows[0]["value"])
                    profile = parsed if isinstance(parsed, dict) else None
                except (TypeError, ValueError):
                    raise Unmeasured(f"{node}: the stored profile is not JSON") from None
            return [(node, {"profile": profile, "env": env})]
        if rule == "fiat_buy_only":
            ids = [r["id"] for r in await self.rows(node, "db", FIAT_SQL)]
            not_in = (await self.rows(node, "db", FIAT_NOT_IN_SQL))[0]["n"]
            issued = (await self.rows(node, "es", ISSUED_SQL, ids=ids))[0]["n"]
            return [(node, {"paths": self.paths(node), "purchases_not_in": int(not_in), "purchases_issued": int(issued)})]
        if rule == "merge_needs_the_record":
            changes = await self.rows(node, "db", MERGED_SQL)
            if not changes:
                return []
            ids = [c["id"] for c in changes]
            pids = [c["proposal_id"] for c in changes if c.get("proposal_id") is not None]
            status = {p["id"]: p["status"] for p in (await self.rows(node, "db", PROPOSALS_SQL, ids=pids) if pids else [])}
            reviews = await self.rows(node, "db", REVIEWS_SQL, ids=ids)
            out = []
            for c in changes:
                c = {**c, "proposal_status": status.get(c.get("proposal_id"))}
                out.append((c["id"], {"change": c, "reviews": [r for r in reviews if r["code_change_id"] == c["id"]], "env": env}))
            return out
        if rule == "deletion_on_schedule":
            now = self.now()
            return [(f"developer:{a['id']}", {"account": a, "env": env, "now": now})
                    for a in await self.rows(node, "db", PENDING_SQL)]
        if rule in ("pack_rooms_coherent", "pack_payments_coherent", "pack_exports_coherent"):
            return await self._pack_subjects(rule, node, env)
        raise Unmeasured(f"{rule}: no reader")

    async def _pack_subjects(self, rule: str, node: str, env: Dict[str, str]):
        """One subject per organization whose pack rule acts ENFORCED here (V0673 73-P7). The frame's switch not enforce: no subject, nothing acts."""
        frame = pack_frame(env)
        if frame != "enforce":
            return []
        now = self.now()
        out = []
        for org in await self.rows(node, "db", PACK_ORGS_SQL):
            org_id = str(org["id"])
            if rule == "pack_rooms_coherent":
                hours = chat_window_hours(org["settings"], frame)
                if hours is None:
                    continue
                age = (await self.rows(node, "db", ROOM_AGE_SQL, org=org_id, now=now))[0]["age"]
                out.append((f"org:{org_id}", {"window_hours": hours, "oldest_message_age_seconds": None if age is None else float(age), "env": env}))
                continue
            if rule == "pack_exports_coherent":
                if not [v for v in enforced_pack_rules(org["settings"], "data_residency", frame) if isinstance(v.get("regions"), list)]:
                    continue
                groups = []
                for g in await self.rows(node, "db", EXPORTS_SQL, org=org_id):
                    try:
                        rules_ = json.loads(g["rules"])
                    except (TypeError, ValueError):
                        rules_ = None
                    if not (isinstance(rules_, list) and all(isinstance(r, dict) and isinstance(r.get("regions"), list) for r in rules_)):
                        raise Unmeasured("pack_exports_coherent: a served-log row's rules could not be read")      # never skipped into a clean answer
                    groups.append({"region": g["region"], "rules": rules_, "n": int(g["n"])})
                out.append((f"org:{org_id}", {"groups": groups}))
                continue
            threshold = payment_threshold(org["settings"], frame)
            if threshold is None:
                continue
            # an enforced rule records a hold or a release the first time it acts: before that the enforcement's start is unknown, and nothing is judged
            anchor = (await self.rows(node, "db", HOLD_ANCHOR_SQL, org=org_id))[0]["at"]
            dids = [r["did"] for r in await self.rows(node, "db", ORG_AGENTS_SQL, org=org_id)]
            if anchor is None or not dids:
                continue
            from decimal import Decimal
            since = max(anchor, now - dt.timedelta(hours=PACK_PAYMENT_LOOKBACK_HOURS))
            unreadable = (await self.rows(node, "es", UNREADABLE_SQL, dids=dids, since=since))[0]["n"]
            if unreadable:        # an amount that is no number cannot be compared: say so, never skip it into a clean answer
                raise Unmeasured(f"pack_payments_coherent: {unreadable} transfer amount(s) of an organization's agents could not be read as a number")
            settled = await self.rows(node, "es", SETTLED_SQL, dids=dids, since=since, t=Decimal(threshold))
            released = await self.rows(node, "db", RELEASED_SQL, org=org_id)
            out.append((f"org:{org_id}", {"threshold": threshold,
                                          "settled": [{"payer": r["payer"], "amount": r["amount"]} for r in settled],
                                          "released": [{"payer": r["payer"], "amount": r["amount"]} for r in released]}))
        return out


def _http_json(url: str) -> Any:
    import urllib.request
    with urllib.request.urlopen(url, timeout=20) as r:    # a GET: the verifier never writes
        return json.loads(r.read().decode("utf-8"))
