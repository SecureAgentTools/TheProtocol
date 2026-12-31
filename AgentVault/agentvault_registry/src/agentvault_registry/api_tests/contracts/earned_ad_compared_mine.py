"""Every tool whose name says "my", held against the rows by one engine from one table (order 89-MT10).

Two people of the run's own, A and B, and an agent for each. For a row of the table both are given one thing of its kind;
then A asks and B asks. Each gets all of their own, as the rows have it, nothing of the other's, and the rows' number. A
tool that takes an id is asked once with the other one's id, and once with the wrong kind of sign-in.

The rows are read before and after the call: a thing or a value that changed in between is not judged. Evidence keeps the
shape of an answer and names fields, never a value.

A new tool with "My" in its name turns a test red until it has a row here, or a line in ELSEWHERE or ACTS.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_compared_access import _generated
from agentvault_registry.api_tests.contracts.earned_ad_compared_market import _rows
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import events_of
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import _settled, ephemeral_target
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop, _rest, sandbox_stated
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import
from agentvault_registry.api_tests.contracts.earned_fixtures import (DONE, UNKNOWN, Throwaways, call_verdict, effect_name,
                                                                    lc, said)
from agentvault_registry.api_tests.contracts.earned_template_library import KIT
from agentvault_registry.api_tests.contracts.unit_moves import TRANSFER
from agentvault_registry.api_tests.contracts.zk_v2_attestations import FAIR_MARKUP, submission


def _tool_named(name: str) -> str:
    return "theprotocol_" + name


@dataclass(frozen=True)
class Mine:
    name: str                                            # the tool, without theprotocol_
    who: str = "person"                                  # whose sign-in it takes: "person" or "agent"
    things: Tuple[str, ...] = ()                         # what each of the two is given first (see MAKERS)
    rows: Any = None                                     # SQL answering one JSON array, or async (env, side) -> list|None
    items: Any = ""                                      # "" the answer is the thing; key(s) of the list; or (answer) -> list
    ident: Tuple[str, ...] = ("id",)                     # what names one thing among all of the registry's; () a single thing
    args: Callable[[dict], dict] = lambda side: {}
    other: Optional[Callable[[dict], dict]] = None       # the arguments with the other one's id
    total: str = ""                                      # the answer's field that counts the list
    sums: Mapping[str, str] = field(default_factory=dict)   # answer field -> the row field it adds up
    page: Tuple[str, ...] = ()                           # (size argument, offset argument): the list is read to its end
    cursor: bool = False                                 # pages follow next_cursor
    shared: bool = False                                 # the list also holds what is everybody's
    window: bool = False                                 # a window of the newest: not all of one's own must be in it
    quiet: bool = False                                  # the other one's id is answered empty, not refused
    both: bool = False                                   # a person's and an agent's sign-in are both right
    standing: str = ""                                   # what it leaves behind for good
    brief: bool = False                                  # what it made is taken back right after the row: it would stand in another's way
    word: str = ""                                       # why it is not measured, in one word
    says: str = ""                                       # what the route does where it is not what the name says


def _agent_did(side: dict) -> dict:
    return {"agent_did": side["did"]}


def _pairs(answer: Any) -> list:
    """The notification matrix as (type, channel) entries that come from a row of the developer's."""
    out = []
    for t in (answer or {}).get("types") or []:
        eff = t.get("effective") or t.get("channels") or {}
        for channel, got in (eff.items() if isinstance(eff, dict) else []):
            if isinstance(got, dict) and got.get("source") == "row":
                out.append({"type_key": t.get("key") or t.get("type_key"), "channel": channel, "enabled": got.get("enabled")})
    return out


def _vote(answer: Any) -> list:
    return [answer["vote"]] if isinstance(answer, dict) and isinstance(answer.get("vote"), dict) else []


def _org_rooms(answer: Any) -> list:
    """Every organization of the person stands in one of the two lists: with its room, or as one that may have one."""
    return list((answer or {}).get("rooms") or []) + list((answer or {}).get("enableable") or [])


def _one_key(answer: Any) -> list:
    return [answer] if isinstance(answer, dict) and answer.get("id") is not None else []


async def _ledger_balance(env: "Env", side: dict) -> Optional[list]:
    _registry, ledger = await _settled(env.rpc, env.parse, env.bag, side["did"], side["owner_jwt"])
    return None if ledger is None else [{"agent_did": side["did"], "balance": str(ledger)}]


async def _spendable(env: "Env", side: dict) -> Optional[list]:
    _registry, ledger = await _settled(env.rpc, env.parse, env.bag, side["did"], side["owner_jwt"])
    read, held = await _rows(env.run, _tool_named("getMyBalance"), "SELECT coalesce(sum(amount), 0)::text FROM stakes "
                             "WHERE agent_did = :did AND is_active", did=side["did"])
    if ledger is None or not read:
        return None
    return [{"agent_did": side["did"], "liquid_balance": str(ledger), "staked_balance": str(held or 0)}]


async def _income(env: "Env", side: dict) -> Optional[list]:
    """The transfers the money events name. The ledger's history may list more (not every kind of move has an event)."""
    events = await events_of(env.run, [side["did"]])
    if events is None:
        return None
    return [{"transaction_id": e["transaction"], "amount": str(e["amount"])} for e in events.values()
            if e["event"] == TRANSFER and e["transaction"]]


async def _tegdisputes(env: "Env", side: dict) -> Optional[list]:
    """The dispute this side logged, read by its id (the ledger keeps it, not the registry)."""
    log_id = side["made"].get("tegdispute")
    took, one = await env.call(side, "getTegDisputeDetail", {"dispute_log_id": log_id}, who="agent")
    if not took or str(one.get("dispute_log_id")) != str(log_id):
        return None
    return [{k: one.get(k) for k in ("dispute_log_id", "claimant_agent_did", "defendant_agent_did", "reason_code", "status")}]


def _powered(answer: Any) -> list:
    """What an answer about voting power rests on: the member's agents, or the locked positions."""
    if (answer or {}).get("mode") == "member":
        return [{"held": a.get("did")} for a in (answer.get("membership") or {}).get("agents") or []]
    return [{"held": p.get("stake_id"), "amount": p.get("amount")} for p in (answer or {}).get("positions") or []]


async def _voting(env: "Env", side: dict) -> Optional[list]:
    """The mode is the registry's: it is asked once, then the rows are read for that mode."""
    verdict, answer, _code = await env.ask("getMyVotingPower", {"agent_jwt": side["agent_jwt"]}, side["owner_jwt"])
    if verdict != DONE or not isinstance(answer, dict):
        return None
    if answer.get("mode") == "member":
        return [{"held": side["did"]}]
    read, value = await _rows(env.run, _tool_named("getMyVotingPower"), _list(
        "SELECT id::text AS held, amount FROM stakes WHERE agent_did = :did AND is_active"), did=side["did"])
    return (value or []) if read else None


def _list(sql: str) -> str:
    return f"SELECT json_agg(x)::text FROM ({sql}) x"


_DEV_AGENTS = "SELECT did FROM agents WHERE creator_developer_id = :dev"
_DISPUTES = _list("SELECT id, status, complainant_did, defendant_did FROM disputes "
                  "WHERE complainant_did = :did OR defendant_did = :did")


TABLE: Tuple[Mine, ...] = (
    # first: the two own no organization yet
    Mine("getMyDeletionStatus", things=("deletion",), ident=(), brief=True, rows=_list(
        "SELECT deletion_status, deletion_requested_at FROM developers WHERE id = :dev")),
    # ── a person: the account ─────────────────────────────────────────────────�
    Mine("getMyApiKeys", things=("key",), items=("api_keys",), rows=_list(
        "SELECT id, key_prefix, description, is_active FROM developer_api_keys WHERE developer_id = :dev AND is_active")),
    Mine("getMyApiKeyDetail", things=("key",), items=_one_key, args=lambda s: {"key_id": s["made"]["key"]},
         other=lambda s: {"key_id": s["made"]["key"]}, rows=_list(
             "SELECT id, key_prefix, description, is_active FROM developer_api_keys "
             "WHERE developer_id = :dev AND id::text = :key")),
    Mine("getMyWebhooks", things=("webhook",), items=("webhooks",), rows=_list(
        "SELECT id::text AS id, url, events, is_active FROM developer_webhooks WHERE developer_id = :dev")),
    Mine("getMyOrganizations", things=("org",), items=("organizations",), rows=_list(
        "SELECT o.id::text AS id, o.name, o.slug, o.owner_id FROM organizations o "
        "JOIN organization_members m ON m.organization_id = o.id WHERE m.developer_id = :dev AND m.is_active AND o.is_active")),
    Mine("listMyOrgRooms", things=("org",), items=_org_rooms, ident=("org_id",), rows=_list(
        "SELECT o.id::text AS org_id FROM organizations o JOIN organization_members m ON m.organization_id = o.id "
        "WHERE m.developer_id = :dev AND m.is_active AND o.is_active")),
    Mine("getMySupportTickets", things=("ticket",), items=("tickets",), page=("limit", "offset"),
         standing="a support ticket stays", rows=_list(
             "SELECT id::text AS id, subject, category, status, priority FROM support_tickets WHERE developer_id = :dev")),
    Mine("getMyDeveloperProfile", things=("profile",), ident=(), rows=_list(
        "SELECT id, name, email, display_name, bio FROM developers WHERE id = :dev")),
    Mine("getMy2FAStatus", things=("second",), ident=(), rows=_list(
        "SELECT two_fa_enabled AS enabled, two_fa_verified_at AS verified_at FROM developers WHERE id = :dev")),
    Mine("getMySigningKeys", things=("signing",), items=("keys", "signing_keys"), total="total", rows=_list(
        "SELECT id::text AS id, fingerprint, rotation_seq FROM developer_signing_keys WHERE developer_id = :dev")),
    Mine("getMyDeveloperJwks", things=("signing",), items=("keys",), ident=("kid",),
         args=lambda s: {"developer_id": s["dev"]}, says="a developer's public keys, for anybody by their number", rows=_list(
             "SELECT fingerprint AS kid FROM developer_signing_keys WHERE developer_id = :dev AND revoked_at IS NULL")),
    Mine("getMyAchievements", things=("achievement",), items=("achievements",), ident=("type", "awarded_at"), rows=_list(
        "SELECT achievement_type AS type, achievement_name AS name, awarded_at, payout_status "
        "FROM developer_achievements WHERE developer_id = :dev")),
    Mine("getMyNotificationMatrix", things=("prefs",), items=_pairs, ident=("type_key", "channel"), shared=True, rows=_list(
        "SELECT type_key, channel, enabled FROM developer_notification_prefs WHERE developer_id = :dev AND type_key <> '*'")),
    Mine("getMyNotificationPrefs", things=("legacy",), ident=(), rows=_list(
        "SELECT CAST(notification_prefs ->> 'delivery_email' AS boolean) AS delivery_email, "
        "CAST(notification_prefs ->> 'delivery_in_app' AS boolean) AS delivery_in_app FROM developers WHERE id = :dev")),
    Mine("getMyUnreadNotifications", things=("notice",), items=("unread",), shared=True, rows=_list(
        "SELECT id, title, broadcast_type FROM admin_broadcasts WHERE target_developer_id = :dev AND is_active")),
    Mine("getMyMcpAuditLog", things=("trace",), items=("rows",), cursor=True, rows=_list(
        "SELECT id, lower(event_type::text) AS event_type, actor_id FROM security_audit_logs WHERE actor_id = :devtext "
        "AND lower(event_type::text) IN ('mcp_tool_invoked', 'mcp_tool_failed')")),
    Mine("getMyMembership", things=("bond",), items=("agents",), ident=("did",), rows=_list(_DEV_AGENTS)),
    # ── a person: their agents ────────────────────────────────────────────────�
    Mine("getMyAgents", items=("agents",), ident=("did",), total="total", rows=_list(
        "SELECT did, client_id, status FROM agents "
        "WHERE creator_developer_id = :dev AND status = 'active'")),
    Mine("getMyAgentBalance", things=("funds",), ident=(), args=_agent_did, other=_agent_did, rows=_ledger_balance),
    Mine("getMyAgentCicdStats", things=("deployment",), ident=(), args=_agent_did, other=_agent_did, rows=_list(
        "SELECT cicd_enabled, total_deployments, (SELECT count(*) FROM agent_deployments WHERE agent_did = :did) "
        "AS \"statistics.total\" FROM agents WHERE did = :did")),
    Mine("getMyCicdPipelines", things=("pipeline",), items=("pipelines",), args=_agent_did, other=_agent_did,
         rows=_list("SELECT id::text AS id, pipeline_name, trigger_type, is_active FROM agent_pipelines "
                    "WHERE agent_did = :did AND is_active")),
    Mine("getMyCicdVersions", things=("version",), items=("versions",), args=_agent_did, other=_agent_did, total="total",
         rows=_list("SELECT id::text AS id, version, is_stable FROM agent_versions WHERE agent_did = :did")),
    Mine("getMyCicdDeployments", things=("deployment",), items=("deployments",), args=_agent_did, other=_agent_did,
         total="total", rows=_list("SELECT id::text AS id, environment, status FROM agent_deployments WHERE agent_did = :did")),
    Mine("getMyAgentLogs", things=("log",), items=("logs",), args=_agent_did, other=_agent_did, page=("limit", "offset"),
         quiet=True, says="another's agent reads empty, it is not refused", rows=_list(
             "SELECT id, agent_did, level, message, source FROM agent_logs WHERE agent_did = :did")),
    Mine("getMyAgentBundles", things=("bundle",), items=("bundles",), shared=True, page=("limit", "offset"),
         says="one's own, and everybody's public and official ones", rows=_list(
             "SELECT id::text AS id, name, visibility, source_dev_id FROM agent_bundles "
             "WHERE source_dev_id = :dev AND NOT is_hidden")),
    Mine("getMyDeveloperActivityEventstore", items=("events",), window=True,
         says="a window of the registry's newest events, those of one's own agents", rows=None),
    Mine("getMyDisputes", things=("dispute",), items=("disputes",), standing="a dispute stays", rows=_DISPUTES),
    Mine("getMyAgentDisputes", who="person", things=("dispute",), items=("disputes",), args=_agent_did, other=_agent_did,
         both=True, standing="a dispute stays", rows=_DISPUTES),
    Mine("listMyAttestations", things=("attestation",), items=("items",), args=_agent_did, standing="an attestation stays",
         says="every agent's attestations are public; asked for one's own agent", rows=_list(
             "SELECT id::text AS id, agent_did, circuit_id, verified FROM attestations WHERE agent_did = :did")),
    # ── an agent ──────────────────────────────────────────────────────────�
    Mine("getMyAgentHealth", "agent", ident=(), rows=_list("SELECT did FROM agents WHERE did = :did")),
    Mine("getMyAgentInfo", "agent", ident=(), rows=_list(
        "SELECT did, client_id, status, creator_developer_id FROM agents WHERE did = :did")),
    Mine("getMyBalance", "agent", things=("funds", "lock"), ident=(), rows=_spendable),
    Mine("getMyIncome", "agent", things=("funds",), items=("transactions",), ident=("transaction_id",), shared=True,
         page=("limit", "offset"), says="the agent's own transfers, sent and received", rows=_income),
    Mine("getMyLockStatus", "agent", things=("lock",), items=("active_stakes_detail",), ident=("stake_id",), rows=_list(
        "SELECT id::text AS stake_id, amount FROM stakes WHERE agent_did = :did AND is_active")),
    Mine("getMyLockStats", "agent", things=("lock",), items=("stakingPositions",), sums={"totalStaked": "amount"}, rows=_list(
        "SELECT id::text AS id, amount, lock_period_days AS \"lockPeriod\" FROM stakes WHERE agent_did = :did AND is_active")),
    Mine("getMyLockHistory", "agent", things=("lock",), items=("transactions",), total="total",
         page=("limit", "offset"), rows=_list(
        "SELECT t.id::text AS id, t.transaction_type AS type, t.amount, t.status, t.stake_id::text AS position_id "
        "FROM stake_transactions t JOIN agents a ON a.id = t.agent_id WHERE a.did = :did")),
    Mine("getMyVotingPower", "agent", things=("bond", "lock"), items=_powered, ident=("held",), rows=_voting,
         says="where a vote weighs membership it names the member's agents, elsewhere the locked positions"),
    Mine("getMyVoteOnProposal", "agent", things=("lock", "vote"), items=_vote, standing="a proposal and its votes stay",
         args=lambda s: {"proposal_id": s["proposal"]}, rows=_list(
             "SELECT id, CASE WHEN vote THEN 'for' ELSE 'against' END AS choice, voting_power FROM votes "
             "WHERE voter_did = :did AND proposal_id::text = :proposal")),
    Mine("getMyEnforcementStatus", "agent", things=("bond",), ident=(), rows=_list(
        "SELECT a.did, a.enforcement_status, a.offense_count, b.status AS \"reputation_bond.status\", "
        "b.amount AS \"reputation_bond.amount\" FROM agents a "
        "JOIN reputation_bonds b ON b.agent_did = a.did WHERE a.did = :did")),
    Mine("getMyPayoutHistory", "agent", items=("history",), rows=_list(
        "SELECT id::text AS id, agent_did, reward_amount, status FROM staking_reward_records WHERE agent_did = :did")),
    Mine("getMyPayoutRelock", "agent", things=("relock",), ident=(), rows=_list(
        "SELECT auto_compound_enabled AS enabled FROM agents WHERE did = :did")),
    Mine("getMyTegDisputes", "agent", things=("tegdispute",), items=("disputes",), ident=("dispute_log_id",),
         standing="a dispute stays on the ledger", rows=_tegdisputes),
    Mine("guildMyWork", "agent", things=("order",), items=("orders",), total="total", rows=_list(
        "SELECT id, poster_did, title, status, currency FROM guild_work_orders WHERE poster_did = :did OR worker_did = :did")),
    Mine("getMyAgoraOrders", "agent", things=("exchange",), items=("orders",), rows=_list(
        "SELECT id::text AS id, side, qty, remaining, status FROM exchange_orders WHERE agent_did = :did")),
    Mine("listMyWorkflows", "agent", things=("workflow",), items=("workflows",), rows=_list(
        "SELECT id::text AS id, title, status, currency FROM agent_workflows WHERE owner_did = :did")),
    Mine("listMyWorkflowTemplates", "agent", things=("template",), items=("items",), both=True,
         standing="a library template stays", rows=_list(
             "SELECT id::text AS id, slug, title, visibility, owner_agent_did FROM workflow_templates "
             "WHERE owner_agent_did = :did")),
    Mine("listMyAttestationSchedules", "agent", things=("schedule",), items=("items",), total="count", rows=_list(
        "SELECT id::text AS id, agent_did, circuit_id, interval_hours, enabled FROM attestation_schedules "
        "WHERE agent_did = :did")),
    # ── last, because it ends the account's standing ──────────────────────────────�
    # ── not measured ───────────────────────────────────────────────────────�
    Mine("estimateMyLockPayouts", word="switched", says="staking payouts are switched off"),
    Mine("getMyCommonsSeason", word="season"),
    Mine("getMyContributorTrack", word="backlog"),
    Mine("getMyDeveloperActivity", word="placeholder", says="it answers 0 calls and says it is not yet implemented"),
    Mine("getMyFederationRegistrations", word="peer"),
    Mine("getMyFiatPurchases", word="payment"),
    Mine("getMyFlareStatus", word="payment"),
    Mine("getMyMtlsStatus", word="certificate"),
    Mine("getMyTreasuryBalance", word="registry", says="the registry's treasury, the same for everybody"),
    Mine("getMyPaymentClaims", word="payment"),     # V0691 91-PC: a claim stands only once another side says it delivered
    Mine("getOperatorMyBundle", word="operator"),
    Mine("getOperatorMyLifecycle", word="operator"),
    Mine("getOperatorMyStatus", word="operator"),
)

# held against a second source by an earlier batch
ELSEWHERE = ("getMyAgoraHoldings", "getMyContracts", "getMyDeveloperTegSummary", "getMyFundingRequests",
             "getMyLocks", "getMyPaymentAuthorizations", "getMyReputationBondStatus", "getMyTegBalance",
             "getMyTegTransactions")
# they act: their effect is read by the batch that calls them
ACTS = ("deleteMyAgent", "deleteMyAgentByDev", "deleteMyApiKey", "disableMyAttestationSchedule", "disableMyMtls",
        "rotateMySigningKey", "setMyAgentStatus", "updateMyDeveloperLocation", "updateMyDeveloperProfile")

MINE_TOOLS = tuple(_tool_named(row.name) for row in TABLE)

_WHY = {"switched": "switched off", "season": "no season the run can make", "backlog": "needs a delivered backlog item",
        "placeholder": "a placeholder answer", "peer": "needs a second registry", "payment": "needs a payment from outside",
        "certificate": "a certificate cannot be taken back by the run", "registry": "not one person's: the registry's",
        "operator": "needs an operator of the run's own"}


# ── comparing ──────────────────────────────────────────────────────────�

_PARAM = re.compile(r"(?<![:\w]):([a-z_]+)")
_DATE = re.compile(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?([Ee][-+]?\d+)?$")


def _when(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not _DATE.match(value):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _number(value: Any) -> Optional[Decimal]:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    if isinstance(value, str) and not _NUMBER.match(value):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def same(want: Any, got: Any) -> bool:
    """Whether an answer's value says what the row's does: numbers as numbers, times to the second."""
    if want is None:
        return got in (None, "")
    if isinstance(want, bool):
        return got is want
    if isinstance(want, (int, float, Decimal)):
        have = _number(got)
        return have is not None and have == Decimal(str(want))
    if isinstance(want, list):
        return isinstance(got, list) and sorted(map(str, want)) == sorted(map(str, got))
    if isinstance(want, str):
        when = _when(want)
        if when is not None:
            then = _when(got)
            return then is not None and abs((when - then).total_seconds()) < 1
        a, b = _number(want), _number(got)
        return a == b if a is not None and b is not None else want == ("" if got is None else str(got))
    return want == got


def _at(thing: Any, path: str) -> Any:
    for key in path.split("."):
        thing = thing.get(key) if isinstance(thing, dict) else None
    return thing


def _canon(value: Any) -> str:
    when = _when(value)
    if when is not None:
        return str(int(when.timestamp()))
    number = _number(value)
    return format(number.normalize(), "f") if number is not None else str(value)


def _name(thing: Any, ident: Sequence[str]) -> Tuple[str, ...]:
    return tuple(_canon(thing.get(f) if isinstance(thing, dict) else None) for f in ident)


def pick(row: Mine, answer: Any) -> Optional[list]:
    """The things an answer holds, or None when it is not of the shape the row names."""
    if callable(row.items):
        return row.items(answer)
    if not row.items:
        return [answer] if isinstance(answer, dict) else None
    if isinstance(answer, list):
        return answer
    for key in row.items:
        if isinstance(answer, dict) and isinstance(answer.get(key), list):
            return answer[key]
    return None


def judge(row: Mine, answer: Any, items: list, before: list, after: list, others: list, marks: Sequence[str]) -> List[str]:
    """What is wrong with one person's answer: missing, the other's, not the rows', a field, a count, a sum, the other's name.
    Sentences name fields and numbers of things, never a value."""
    wrong: List[str] = []
    if row.ident:
        own, later = {_name(r, row.ident): r for r in before}, {_name(r, row.ident): r for r in after}
        got = {_name(i, row.ident): i for i in items if isinstance(i, dict)}
        theirs = {_name(r, row.ident) for r in others} - set(own) - set(later)
        missing = [k for k in own if k in later and k not in got]
        if missing and not row.window:
            wrong.append(f"{len(missing)} of the asker's own is not in the answer")
        if set(got) & theirs:
            wrong.append(f"the answer holds {len(set(got) & theirs)} thing(s) of the other one's")
        extra = set(got) - set(own) - set(later) - theirs
        if extra and not row.shared and row.items:
            wrong.append(f"the answer holds {len(extra)} thing(s) the rows do not give the asker")
        pairs = [(got[k], own.get(k), later.get(k)) for k in got if k in own or k in later]
    else:
        pairs = [(items[0] if items else {}, before[0] if before else None, after[0] if after else None)]
    bad = set()
    for item, first, then in pairs:
        for f in (first or then or {}):
            if f in row.ident or f.startswith("_"):
                continue
            if first is not None and then is not None and first.get(f) != then.get(f):
                continue                                        # it moved while the call ran
            if not same((first or then).get(f), _at(item, f)):
                bad.add(f)
    if bad:
        wrong.append(f"not what the rows have: {', '.join(sorted(bad))}")
    if row.total and isinstance(answer, dict) and len(before) == len(after):
        if _number(answer.get(row.total)) != len(before):
            wrong.append(f"{row.total} is not the rows' number, {len(before)}")
    for said_as, part in row.sums.items():
        if before == after and isinstance(answer, dict):
            if _number(answer.get(said_as)) != sum((_number(r.get(part)) or Decimal(0) for r in before), Decimal(0)):
                wrong.append(f"{said_as} is not the sum of the rows' {part}")
    text = json.dumps(answer, default=str)
    named = [m for m in marks if m and m in text]
    if named:
        wrong.append("the answer names the other one")
    return wrong


# ── the engine ──────────────────────────────────────────────────────────�


class Env:
    def __init__(self, rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]):
        self.rpc, self.parse, self.bag, self.outcomes = rpc, parse, bag, outcomes
        self.run = _Run(rpc, parse, bag, outcomes)
        self.own = Throwaways(rpc, parse, bag, "mine")
        self.undo: List[Callable[[], Any]] = []
        self.third: Optional[dict] = None
        self.proposal: Any = None

    async def side(self, label: str) -> dict:
        dev = await self.own.developer(f"mine-{label}")
        if dev.get("why"):
            return {"why": dev["why"]}
        agent = await self.own.agent(dev, label)
        if agent.get("why"):
            return {"why": agent["why"]}
        return {"label": label.upper(), "dev": dev["developer_id"], "devtext": str(dev["developer_id"]),
                "email": dev.get("email"), "password": dev.get("password"), "owner_jwt": dev["access_token"],
                "did": agent["did"], "agent_jwt": agent["agent_jwt"], "mark": f"mt10-{self.run.tag}-{label}",
                "made": {}, "failed": {}}

    async def call(self, side: dict, tool: str, args: Dict[str, Any], who: str = "person") -> Tuple[bool, dict]:
        """A step of the setup: nothing is recorded."""
        self.run.jwt = side["owner_jwt"]
        return await self.run.call(tool, {**args, "agent_jwt": side["agent_jwt"]} if who == "agent" else args)

    async def ask(self, tool: str, args: Dict[str, Any], jwt: str) -> Tuple[str, Any, str]:
        """(verdict, the answer whatever its shape, the status) of a call that records no row."""
        ok, body, code = await self.rpc(_tool_named(tool), args, jwt=jwt, timeout=40)
        answer = self.parse(body) if isinstance(body, dict) else None
        return call_verdict(bool(ok), body, answer if isinstance(answer, dict) else {}, code), answer, str(code)

    async def record(self, tool: str, args: Dict[str, Any], jwt: str) -> Tuple[bool, Any]:
        """The call that is the tool's row. The row keeps the answer's shape, never a value."""
        seen: Dict[str, Any] = {}

        def keep(body: Any) -> Any:
            seen["answer"] = self.parse(body)
            return seen["answer"]

        ok, _ = await lc()._admin_effect(self.rpc, keep, _tool_named(tool), args, jwt, self.outcomes)
        row = self.outcomes.get(effect_name(_tool_named(tool)))
        answer = seen.get("answer")
        if row is not None:
            row["result_excerpt"] = lc().result_excerpt(answer if isinstance(answer, dict) else {"items": answer},
                                                        shape_only=True)
            row["read_at"] = datetime.now(timezone.utc).isoformat()
        return ok, answer


def _arguments(row: Mine, side: dict, extra: Optional[dict] = None, as_jwt: Optional[str] = None) -> Tuple[dict, str]:
    args = {**row.args(side), **(extra or {})}
    if row.who == "agent":
        args["agent_jwt"] = as_jwt or side["agent_jwt"]
        return args, side["owner_jwt"]
    return args, as_jwt or side["owner_jwt"]


async def read_rows(env: Env, row: Mine, side: dict) -> Optional[list]:
    if callable(row.rows):
        return await row.rows(env, side)
    values = {**side, "key": side["made"].get("key"), "proposal": side.get("proposal")}
    params = {name: values[name] for name in set(_PARAM.findall(row.rows))}
    read, value = await _rows(env.run, _tool_named(row.name), row.rows, **params)
    return (value or []) if read else None


async def answered(env: Env, row: Mine, side: dict, record: bool) -> Tuple[bool, Any, list, str]:
    """(it answered, the first page's answer, every thing of every page, why not)."""
    args, jwt = _arguments(row, side)
    if row.page:
        args = {**args, row.page[0]: 50, row.page[1]: 0}
    if row.cursor:
        args = {**args, "limit": 100}
    if record:
        ok, first = await env.record(row.name, args, jwt)
        if not ok:
            return False, first, [], "refused"
    else:
        verdict, first, code = await env.ask(row.name, args, jwt)
        if verdict != DONE:
            return False, first, [], f"{verdict} (HTTP {code or 'none'})"
    items = pick(row, first)
    if items is None:
        return False, first, [], "shape"
    every, seen, answer = list(items), {_name(i, row.ident) for i in items}, first
    for _page in range(60):
        if row.page and len(pick(row, answer) or []) >= args[row.page[0]]:
            args = {**args, row.page[1]: args[row.page[1]] + args[row.page[0]]}
        elif row.cursor and isinstance(answer, dict) and answer.get("next_cursor"):
            args = {**args, "cursor": answer["next_cursor"]}
        else:
            break
        verdict, answer, code = await env.ask(row.name, args, jwt)
        more = pick(row, answer) if verdict == DONE else None
        if more is None:
            return False, first, every, f"a later page did not answer (HTTP {code or 'none'})"
        fresh = [i for i in more if _name(i, row.ident) not in seen]
        if not fresh:
            break
        every += fresh
        seen |= {_name(i, row.ident) for i in fresh}
    return True, first, every, ""


def _marks(other: dict, asked: Sequence[str]) -> List[str]:
    return [m for m in (other["did"], other["email"], other["mark"]) if m and m not in asked]


async def hold(env: Env, row: Mine, a: dict, b: dict) -> None:
    """One row of the table, for both of the two."""
    tool = _tool_named(row.name)
    rows = {}
    for side in (a, b):
        rows[side["label"]] = await read_rows(env, row, side) if row.rows is not None else []
        if rows[side["label"]] is None:
            return env.run.skip((tool,), "source: the second source could not be read")
        if not rows[side["label"]] and row.rows is not None:
            return env.run.skip((tool,), f"empty: {side['label']} has nothing of this kind in the rows")
    for side, other in ((a, b), (b, a)):
        ok, answer, every, why = await answered(env, row, side, record=side is a)
        if not ok:
            if why == "shape":
                env.run.fault(tool, f"the answer to {side['label']} is not of the shape the table names")
            elif side is b and not why.startswith(UNKNOWN):
                env.run.fault(tool, f"B was not answered for their own: {why}")
            elif side is b:
                env.run.unsaid(tool, "B's own answer", why)
            return
        after = await read_rows(env, row, side) if row.rows is not None else []
        if after is None:
            return env.run.skip((tool,), "source: the second source could not be read a second time")
        if row.name == "getMyDeveloperActivityEventstore":
            wrong = _window(every, side, other)
            if wrong is None:
                return env.run.skip((tool,), "window: the registry's newest events hold none of the asker's")
        else:
            wrong = judge(row, answer, every, rows[side["label"]], after, rows[other["label"]],
                          _marks(other, [str(v) for v in row.args(side).values()]))
        for sentence in wrong:
            env.run.fault(tool, f"asked by {side['label']}: {sentence}")
    if row.other:
        await _others_id(env, row, a, b, rows)
    if not row.both:
        await _wrong_sign_in(env, row, a)


def _window(every: list, side: dict, other: dict) -> Optional[List[str]]:
    """A window of events: each must be of the asker's agent, none may name the other one."""
    if not every:
        return None
    wrong = []
    strange = [e for e in every if side["did"] not in json.dumps(e, default=str)]
    if strange:
        wrong.append(f"{len(strange)} event(s) do not name an agent of the asker's")
    if other["did"] in json.dumps(every, default=str):
        wrong.append("the answer names the other one")
    return wrong


def _not_found(answer: Any) -> bool:
    """A tool's own word for an id it does not hold among the asker's things."""
    return isinstance(answer, dict) and str(answer.get("error") or "").endswith(" not found")


async def _others_id(env: Env, row: Mine, a: dict, b: dict, rows: Dict[str, list]) -> None:
    tool = _tool_named(row.name)
    args, jwt = _arguments(row, a, extra=row.other(b))
    verdict, answer, code = await env.ask(row.name, args, jwt)
    if verdict == UNKNOWN and not _not_found(answer):
        return env.run.unsaid(tool, "the ask with the other one's id", code)
    if verdict != DONE:
        return
    theirs = rows[b["label"]]
    if row.ident:
        items = pick(row, answer) or []
        held = {_name(i, row.ident) for i in items} & {_name(r, row.ident) for r in theirs}
    else:
        held = [f for f in theirs[0] if not f.startswith("_") and theirs[0][f] not in (None, False, 0, "0")
                and theirs[0][f] != rows[a["label"]][0].get(f) and same(theirs[0][f], _at(answer, f))]
    named = [m for m in _marks(b, [str(v) for v in args.values()]) if m in json.dumps(answer, default=str)]
    if held or named:
        env.run.fault(tool, "asked by A with B's id it answers with what is B's")
    elif not row.quiet:
        env.run.fault(tool, "asked by A with B's id it is answered, not refused and not 'not found'")


async def _wrong_sign_in(env: Env, row: Mine, a: dict) -> None:
    tool = _tool_named(row.name)
    other_kind = a["agent_jwt"] if row.who == "person" else a["owner_jwt"]
    args, jwt = _arguments(row, a, as_jwt=other_kind)
    verdict, answer, code = await env.ask(row.name, args, jwt)
    whose = "an agent's sign-in on a person's tool" if row.who == "person" else "a person's sign-in on an agent's tool"
    env.run.must_refuse(tool, verdict, code, f"it answered {whose}", f"the ask with {whose}", MAY_NOT, answer)


# ── what each of the two is given ──────────────────────────────────────────────�


def _id(answer: dict, *keys: str) -> Optional[str]:
    for key in keys or ("id",):
        value = _at(answer, key)
        if value not in (None, ""):
            return str(value)
    return None


async def _made_by(env: Env, side: dict, thing: str, tool: str, args: dict, who: str = "person", keys: Tuple[str, ...] = (),
                   undo: Optional[Tuple[str, str]] = None) -> Optional[str]:
    """Make one thing by a tool. None, or why it was not made."""
    took, answer = await env.call(side, tool, args, who)
    got = _id(answer, *keys)
    if not took or got is None:
        return f"{tool} did not make it ({said(answer)})"
    side["made"][thing] = got
    if undo:
        env.undo.append(lambda: env.call(side, undo[0], {undo[1]: got}, who))
    return None


async def _key(env: Env, side: dict) -> Optional[str]:
    took, answer = await env.call(side, "createApiKey", {"key_name": side["mark"]})
    read, key = await env.run.db(_tool_named("getMyApiKeys"), "SELECT id::text FROM developer_api_keys WHERE developer_id = :dev "
                                 "AND description = :mark AND is_active", dev=side["dev"], mark=side["mark"])
    if not took or not read or not key:
        return f"createApiKey did not make a key ({said(answer) if not took else 'no row'})"
    side["made"]["key"] = str(key)
    env.undo.append(lambda: env.call(side, "revokeApiKey", {"key_id": int(key)}))
    return None


async def _third(env: Env) -> dict:
    """Somebody who is neither of the two, to be the other party of a dispute."""
    if env.third is None:
        env.third = await env.side("c")
    return env.third


async def _dispute(env: Env, side: dict) -> Optional[str]:
    third = await _third(env)
    if third.get("why"):
        return third["why"]
    return await _made_by(env, side, "dispute", "submitDispute",
                          {"defendant_did": third["did"], "description": side["mark"]}, "agent", ("id", "dispute_id"))


async def _tegdispute(env: Env, side: dict) -> Optional[str]:
    third = await _third(env)
    if third.get("why"):
        return third["why"]
    return await _made_by(env, side, "tegdispute", "logTegDispute",
                          {"defendant_agent_did": third["did"], "reason_code": "test_dispute",
                           "brief_description": side["mark"]}, "agent", ("dispute_log_id",))


async def _vote_thing(env: Env, side: dict) -> Optional[str]:
    """One proposal of A's; A votes for it and B against."""
    if env.proposal is None:
        took, answer = await env.call(side, "createProposal", {"title": f"MCP tester {side['mark']}",
                                                               "description": "made by the MCP tester"}, "agent")
        env.proposal = _id(answer, "id", "proposal_id")
        if not took or env.proposal is None:
            return f"createProposal did not make one ({said(answer)})"
    side["proposal"] = env.proposal
    took, answer = await env.call(side, "castVote", {"proposal_id": int(env.proposal),
                                                     "vote_in_favor": side["label"] == "A"}, "agent")
    return None if took else f"castVote was not taken ({said(answer)})"


async def _funds(env: Env, side: dict) -> Optional[str]:
    st, answer = await _rest(env.bag, env.parse, "POST", "/api/v1/teg/treasury/fund-agent", {
        "target_agent_did": side["did"], "amount": "20" if side["label"] == "A" else "23", "reason": "admin_grant",
        "reference_id": f"mcp-mt10-{side['mark']}"})
    return None if st == 200 else f"the treasury did not fund the agent (HTTP {st}: {said(answer)})"


async def _lock(env: Env, side: dict) -> Optional[str]:
    # A lock without a period (the tool's own default is 30 days) is the only one the run can release again.
    took, answer = await env.call(side, "lockUnits", {"amount": "10" if side["label"] == "A" else "11", "lock_period_days": 0},
                                  "agent")
    read, stake = await env.run.db(_tool_named("getMyLockStatus"), "SELECT id::text FROM stakes WHERE agent_did = :did AND is_active "
                                   "ORDER BY staked_at DESC LIMIT 1", did=side["did"])
    if not took or not read or not stake:
        return f"lockUnits did not lock ({said(answer) if not took else 'no row'})"
    side["made"]["lock"] = str(stake)
    env.undo.append(lambda: env.call(side, "unlockUnits", {"stake_id": str(stake)}, "agent"))
    return None


async def _bond(env: Env, side: dict) -> Optional[str]:
    return await _backstop(env.bag, env.parse, side["did"], side["owner_jwt"])


async def _log(env: Env, side: dict) -> Optional[str]:
    http = getattr(env.bag, "http_in_target", None)
    if http is None:
        return "the runner injected no lane to post a log line"
    code, _text = await http("POST", f"/api/v1/agents/{side['did']}/logs", bearer=side["agent_jwt"],
                             body=json.dumps({"level": "INFO", "message": side["mark"], "source": "mcp-tester"}).encode())
    return None if str(code).startswith("2") else f"the log line was not taken (HTTP {code})"


async def _deployment(env: Env, side: dict) -> Optional[str]:
    why = await _ensure(env, side, "pipeline") or await _ensure(env, side, "version")
    if why:
        return why
    return await _made_by(env, side, "deployment", "triggerDeployment",
                          {"agent_did": side["did"], "environment": "staging", "pipeline_id": side["made"]["pipeline"],
                           "version_id": side["made"]["version"]}, keys=("id", "deployment_id", "deployment.id"))


async def _achievement(env: Env, side: dict) -> Optional[str]:
    took, catalog = await env.call(side, "getAchievementCatalog", {})
    kinds = [a.get("type") for a in catalog.get("achievements") or [] if isinstance(a, dict)]
    if not took or len(kinds) < 2:
        return "the catalogue names fewer than two achievements"
    took, answer = await env.call(side, "recordAchievement", {"achievement_type": kinds[0 if side["label"] == "A" else 1]})
    return None if took else f"recordAchievement was not taken ({said(answer)})"


async def _profile(env: Env, side: dict) -> Optional[str]:
    took, answer = await env.call(side, "updateMyDeveloperProfile",
                                  {"profile_updates": {"display_name": side["mark"], "bio": f"MCP tester {side['mark']}"}})
    return None if took else f"the profile was not changed ({said(answer)})"


async def _second(env: Env, side: dict) -> Optional[str]:
    """A second factor, enabled with a real code. Neither the secret nor a code is kept."""
    took, answer = await env.call(side, "setup2FA", {"password": side["password"]})
    secret = str(answer.get("secret_raw") or answer.get("secret") or "")
    if not took or not secret:
        return "setup2FA gave no secret"
    took, answer = await env.call(side, "verify2FA", {"code": lc().totp_code(secret)})
    if not took:
        return f"verify2FA was not taken ({said(answer)})"
    env.undo.append(lambda: env.call(side, "disable2FASelf",
                                     {"password": side["password"], "code": lc().totp_code(secret)}))
    return None


async def _prefs(env: Env, side: dict) -> Optional[str]:
    took, catalog = await env.call(side, "getNotificationCatalog", {})
    kinds = [t.get("key") or t.get("type_key") for t in catalog.get("types") or []
             if isinstance(t, dict) and not t.get("mandatory") and not t.get("legacy_managed")
             and t.get("audience") not in ("operator", "admin")]
    if not took or not kinds:
        return "the catalogue names no preference that can be set"
    took, answer = await env.call(side, "updateNotificationPrefs", {"rows": [
        {"type_key": kinds[0], "channel": "email" if side["label"] == "A" else "inapp", "enabled": False}]})
    return None if took else f"the preference was not set ({said(answer)})"


async def _legacy(env: Env, side: dict) -> Optional[str]:
    http = getattr(env.bag, "http_in_target", None)
    if http is None:
        return "the runner injected no lane for the older preferences"
    code, _text = await http("PATCH", "/api/v1/developers/me/notification-prefs", bearer=side["owner_jwt"], body=json.dumps(
        {"delivery_email": side["label"] != "A", "delivery_in_app": side["label"] == "A"}).encode())
    return None if str(code).startswith("2") else f"the preference was not set (HTTP {code})"


async def _notice(env: Env, side: dict) -> Optional[str]:
    admin = getattr(env.bag, "rpc_admin", None)
    if admin is None:
        return "the runner injected no admin bridge to send a notice"
    ok, body, code = await admin(_tool_named("composeBroadcast"), {"title": side["mark"], "body": "made by the MCP tester",
                                                           "target_developer_id": side["dev"], "send_email": False},
                                 jwt=env.bag.developer_jwt, timeout=40)
    made = env.parse(body) if ok and isinstance(body, dict) else {}
    sent = _id(made if isinstance(made, dict) else {}, "id", "broadcast_id", "broadcast.id")
    if sent is None:
        return f"no notice was sent (HTTP {code})"
    env.undo.append(lambda: admin(_tool_named("retractBroadcast"), {"broadcast_id": int(sent)}, jwt=env.bag.developer_jwt, timeout=40))
    return None


async def _trace(env: Env, side: dict) -> Optional[str]:
    took, _answer = await env.call(side, "getAuthProfile", {})
    return None if took else "no call of the side's own could be made"


async def _relock(env: Env, side: dict) -> Optional[str]:
    http = getattr(env.bag, "http_in_target", None)
    if http is None:
        return "the runner injected no lane to set it"
    code, _text = await http("PUT", f"/api/v1/staking/rewards/agents/{side['did']}/auto-compound", bearer=side["owner_jwt"],
                             body=json.dumps({"enabled": True}).encode())
    return None if str(code).startswith("2") else f"switched: the setting is not taken (HTTP {code})"


async def _exchange(env: Env, side: dict) -> Optional[str]:
    symbol = (getattr(env.bag, "flow_values", None) or {}).get("scratch_listing")
    if not symbol:
        return "listing: the run made none"
    return await _made_by(env, side, "exchange", "placeAgoraOrder",
                          {"listing": symbol, "side": "buy", "qty": 1, "order_type": "limit",
                           "price": "0.01" if side["label"] == "A" else "0.02"}, "agent", ("order.id", "id", "order_id"),
                          undo=("cancelAgoraOrder", "order_id"))


async def _schedule(env: Env, side: dict) -> Optional[str]:
    took, circuits = await env.call(side, "getCircuits", {})
    named = [c.get("circuit_id") or c.get("id") for c in circuits.get("circuits") or circuits.get("items") or []
             if isinstance(c, dict)]
    circuit = FAIR_MARKUP if FAIR_MARKUP in named or not named else named[0]
    return await _made_by(env, side, "schedule", "createAttestationSchedule",
                          {"circuit_id": circuit, "interval_hours": 24}, "agent", ("id", "schedule_id", "schedule.id"),
                          undo=("disableMyAttestationSchedule", "schedule_id"))


async def _attestation(env: Env, side: dict) -> Optional[str]:
    proof, why = await _generated(env.run, side)
    if proof is None:
        return why
    return await _made_by(env, side, "attestation", "submitAttestation",
                          submission(FAIR_MARKUP, proof["proof_bytes_base64"], dict(proof["public_inputs"])), "agent",
                          ("id", "attestation_id", "attestation.id"))


async def _deletion(env: Env, side: dict) -> Optional[str]:
    took, answer = await env.call(side, "requestAccountDeletion",
                                  {"password": side["password"], "confirmation": "DELETE MY ACCOUNT"})
    if not took:
        return f"the deletion could not be asked for ({said(answer)})"
    env.undo.append(lambda: env.call(side, "cancelAccountDeletion", {}))
    return None


MAKERS: Dict[str, Callable[[Env, dict], Any]] = {
    "key": _key,
    "webhook": lambda e, s: _made_by(e, s, "webhook", "createWebhook", {
        "url": f"https://example.com/{s['mark']}", "events": ["agent.updated"]}, keys=("id", "webhook.id"),
        undo=("deleteWebhook", "webhook_id")),
    "org": lambda e, s: _made_by(e, s, "org", "createOrganization", {"name": f"mcp {s['mark']}"},
                                 undo=("deleteOrganization", "org_id")),
    "ticket": lambda e, s: _made_by(e, s, "ticket", "submitSupportTicket", {
        "subject": s["mark"], "message": "made by the MCP tester", "category": "general", "priority": "low"},
        keys=("id", "ticket_id", "ticket.id")),
    "profile": _profile,
    "second": _second,
    "signing": lambda e, s: _made_by(e, s, "signing", "rotateMySigningKey", {},
                                     keys=("id", "key_id", "key.id", "new_key_id", "fingerprint", "new_key.id")),
    "achievement": _achievement,
    "prefs": _prefs,
    "legacy": _legacy,
    "notice": _notice,
    "trace": _trace,
    "bond": _bond,
    "funds": _funds,
    "lock": _lock,
    "pipeline": lambda e, s: _made_by(e, s, "pipeline", "createPipeline", {
        "agent_did": s["did"], "pipeline_name": s["mark"], "pipeline_config": {"stages": [{"name": "noop"}]}},
        keys=("id", "pipeline_id", "pipeline.id")),
    "version": lambda e, s: _made_by(e, s, "version", "createVersion", {
        "agent_did": s["did"], "version": s["mark"], "release_notes": s["mark"]},
        keys=("id", "version_id", "version.id")),
    "deployment": _deployment,
    "log": _log,
    "bundle": lambda e, s: _made_by(e, s, "bundle", "createBundle", {"bundle_data": {
        "agent_dids": [s["did"]], "kind": "snapshot", "name": s["mark"], "visibility": "private", "sign": False}},
        keys=("id", "bundle_id", "bundle.id"), undo=("deleteBundle", "bundle_id")),
    "dispute": _dispute,
    "attestation": _attestation,
    "tegdispute": _tegdispute,
    "vote": _vote_thing,
    "relock": _relock,
    "order": lambda e, s: _made_by(e, s, "order", "guildPostOrder", {
        "title": s["mark"], "bounty": "1", "required_skills": _FIXTURE_TAGS}, "agent", ("order_id", "id"),
        undo=("guildCancelOrder", "order_id")),
    "exchange": _exchange,
    "workflow": lambda e, s: _made_by(e, s, "workflow", "createWorkflow", {
        "title": s["mark"], "total_budget": 1, "steps": [{"key": "one", "role": "tester", "budget": 1}]}, "agent",
        ("id", "workflow_id", "workflow.id"), undo=("cancelWorkflow", "workflow_id")),
    "template": lambda e, s: _made_by(e, s, "template", "createWorkflowTemplate", {
        "slug": s["mark"].lower(), "title": s["mark"], "files": KIT, "visibility": "private"}, "agent",
        ("template_id", "id")),
    "schedule": _schedule,
    "deletion": _deletion,
}


async def _ensure(env: Env, side: dict, thing: str) -> Optional[str]:
    """The thing is made once for a side; why it was not is kept too."""
    if thing in side["made"]:
        return None
    if thing not in side["failed"]:
        why = await MAKERS[thing](env, side)
        if why is None:
            side["made"].setdefault(thing, True)
            return None
        side["failed"][thing] = why
    return side["failed"][thing]


async def walk(env: Env, table: Sequence[Mine]) -> None:
    """Every row of the table, in its order."""
    tools = [_tool_named(r.name) for r in table]
    for row in table:
        if row.word:
            env.run.skip((_tool_named(row.name),), f"{row.word}: {_WHY.get(row.word, row.word)}")
    live = [r for r in table if not r.word]
    a, b = await env.side("a"), await env.side("b")
    if a.get("why") or b.get("why"):
        return env.run.skip([_tool_named(r.name) for r in live], f"subjects: the two could not be made: {a.get('why') or b.get('why')}")
    for row in live:
        tool = _tool_named(row.name)
        if row.standing and not ephemeral_target():
            env.run.skip((tool,), f"standing: {row.standing}, so the run makes it only on a target that is torn down")
            continue
        before = len(env.undo)
        try:
            why = None
            for side in (a, b):
                for thing in row.things:
                    why = why or await _ensure(env, side, thing)
            if why:
                env.run.skip((tool,), why if why.split(" ")[0].endswith(":") else f"maker: {why}")
                continue
            try:
                await hold(env, row, a, b)
            except Exception as e:  # noqa: BLE001 — one row's failure is that row's: the others are still measured
                env.run.skip((tool,), f"error: the check itself failed ({type(e).__name__})")
        finally:
            if row.brief:
                await _take_back(env, before)


async def _take_back(env: Env, since: int) -> None:
    """What was made after the first `since` things, the last first. Clearing away never costs a verdict."""
    while len(env.undo) > since:
        try:
            await env.undo.pop()()
        except Exception:  # noqa: BLE001
            pass


async def lifecycle_earn_compared_mine(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    if getattr(bag, "target_db", None) is None:
        for tool in MINE_TOOLS:
            _Run(rpc, parse, bag, outcomes).skip((tool,), "source: the runner injected no way to read the target's rows")
        return
    took, body, code = await rpc(_tool_named("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return _Run(rpc, parse, bag, outcomes).skip(MINE_TOOLS, f"accounts, units and things of the run's own are made only "
                                                                f"where the target itself states 'sandbox': {why}")
    env = Env(rpc, parse, bag, outcomes)
    try:
        await walk(env, TABLE)
    finally:
        await _take_back(env, 0)
        await env.own.close()


LIFECYCLES: List[Dict[str, Any]] = [{"name": "earn_compared_mine", "makes": True, "runner": lifecycle_earn_compared_mine,
                                     "needs": ("target_db",)}]
