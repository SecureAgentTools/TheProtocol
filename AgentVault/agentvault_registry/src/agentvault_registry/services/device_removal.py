"""V0683 83-DW: a device removal that none of the account's own enrolled devices confirmed waits, and any of them stops it.

A removal confirmed on one of the account's enrolled devices (its fingerprint, `webauthn_uv`) happens at once, as it always
has. Any other removal of a live device credential waits WAIT_SECONDS: one confirmed by the account's authenticator code
alone, one asked by an account with no factor to give, and the maintainer's account recovery (routers.liability, the admin
route). While it waits:
  * the account hears of it at once on every channel (`security.device_removal`, a mandatory type: a push to each of its
    devices and the in-app feed, whatever the owner's notification settings; and a mail this module sends itself,
    whatever the registry's notice settings, carrying a link that cancels the removal without a session);
  * the devices keep confirming as before, and any enrolled one cancels it (POST
    /api/v1/liability/device-removals/{id}/cancel: its fingerprint, never a code, never an API key), and so does the
    mail's link (POST /api/v1/liability/device-removals/cancel-with-link: used once, for that removal only, until it is
    due; only its hash is kept);
  * no first device is enrolled on the account (routers.liability, the WebAuthn register route).
So the account hears of every removal before it takes effect, unless one of its own devices made it.

The waiting removal lives on the device row, `prefs.removal` (id, kind, via, by, requested_at, due_at, cancel_hash; one id
across the rows of one request); a client never writes it (services.device_key_link.client_prefs strips it from what a client
registers). Carrying it out is the worker's act (background_tasks.device_removal_due), never a side effect of a read.

V0683 83-DX: the notice mail's outcome is counted (`device_removal_mail_total`, by outcome) and, when it is not sent, logged
at warning. A mail that went out is recorded on the removal (`mailed_at`); while one did not (a failed send, or no verified
address yet), the worker sends it again with a fresh link once `mail_retry_at` has come (the old link's hash replaced, so
only the newest mail cancels), the wait between tries doubling. A registry that sends no mail at all (declared off, the
relay posture, which carries only the credential mails, or no mail server) tries nothing again: the push and the feed are
then the account's notice.

V0683 83-DY: each waiting removal's mail, the first one and each one sent again, reads its removal again right before it
goes (by its id, in a session of its own): a removal cancelled or carried out meanwhile is not mailed, nor one whose link a
newer mail replaced, and the mail names every device the removal still holds. The worker writes a new link on every
unmailed row of a removal it holds, or on none (it never waits for a row another act holds, a cancel of the same removal
say; such a removal waits for the next cycle), keeps the hashes it replaced (`replaced_hashes`, so an old link's page can
say its removal still waits), mails nothing again in the last RESEND_STOP_SECONDS before the due time, says that time in
the title, and leaves the mails it sends running (push_notify.spawn_notice) rather than waiting for them in its cycle. A
cancel takes only what still waits: a removal whose time has come is the worker's.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import re
import secrets
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.services.admin_audit import log_liability_action

logger = logging.getLogger(__name__)

WAIT_SECONDS = 24 * 3600
MAIL_RETRY_FIRST_SECONDS = 600               # a waiting removal's mail not sent by then is sent again, with a fresh link
MAIL_RETRY_MAX_SECONDS = 3 * 3600            # the wait between tries doubles up to this
RESEND_STOP_SECONDS = 15 * 60                # V0683 83-DY: no mail is sent again this close to the due time
CANCEL_ACTION = "device_removal.cancel"      # in stepup.DEVICE_ONLY_ACTIONS
RECOVERY_ACTION = "device_keys.recovery"     # in stepup.DEVICE_ONLY_ACTIONS
KINDS = ("revoke_key", "delete")             # what happens at the due time: the key is revoked, or the row goes
NOTICE_TYPE = "security.device_removal"      # services.notification_catalog (mandatory)
_PUBLIC = ("id", "kind", "via", "requested_at", "due_at")
LINK_KEY = "_link"                           # the mail link's token in schedule()'s answer: for the notice, never a reply
CANCEL_PATH = "/#/device-removal/cancel?token="   # the console's page that sends the token back (views/DeviceRemovalCancel)
_VIA_WORDS = {
    "totp": "with your authenticator code",
    "none": "without a second factor (this account has none)",
    "admin": "by support, as an account recovery",
}


try:
    from prometheus_client import Counter as _Counter

    MAIL_TOTAL = _Counter("device_removal_mail_total", "V0683 83-DX: the device removal notice's mails by outcome (sent, "
                          "failed, no_address; disabled, relay, no_server: the registry sends no such mail; ended, "
                          "replaced: the removal no longer waits under the mail's link, so it is not sent)",
                          labelnames=["outcome"])
except Exception:  # pragma: no cover - prometheus_client is a requirement; a re-import registers the name twice
    MAIL_TOTAL = None

_MAIL_WORDS = {
    "failed": "could not be sent",
    "no_address": "has no verified address to go to",
    "disabled": "is not sent: this registry declares it sends no mail (MAIL_DISABLED)",
    "relay": "is not sent: this registry relays only the credential mails through its parent (relay posture)",
    "no_server": "is not sent: this registry has no mail server (MAIL_SERVER)",
    "ended": "is not sent: its removal was cancelled or carried out before it went",
    "replaced": "is not sent: a newer mail's link replaced its link",
}
_NOT_SENT_ON_PURPOSE = ("ended", "replaced")   # said at info: nothing failed


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _iso(t: _dt.datetime) -> str:
    return t.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def as_removal(value: Any) -> Optional[Dict[str, Any]]:
    """A removal value (the `removal` member of a row's prefs, a dict or its JSON text), or None when it is not one."""
    r = _json(value)
    return r if isinstance(r, dict) and r.get("id") and r.get("due_at") else None


def waiting(prefs: Any) -> Optional[Dict[str, Any]]:
    """The removal waiting on a row, given the row's whole prefs (a dict or its JSON text), or None."""
    p = _json(prefs)
    return as_removal(p.get("removal")) if isinstance(p, dict) else None


def link_hash(token: str) -> str:
    """What the registry keeps of a removal's mail link (the token itself is only in the mail)."""
    return hashlib.sha256(str(token).encode()).hexdigest()


def public(removal: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What a screen is told about a removal (not who asked it)."""
    return {k: (removal or {}).get(k) for k in _PUBLIC}


async def schedule(db: AsyncSession, developer_id: int, device_ids: Sequence[int], *, kind: str, via: str,
                   actor_id: int, reason: Optional[str] = None) -> Dict[str, Any]:
    """Marks the removal of each of these rows of the account; it waits WAIT_SECONDS. A row already waiting keeps its
    removal: asking again neither moves its time nor announces it again. Returns the removal's public fields plus
    `devices` (the rows marked now; empty when every row already waited, the fields then being the waiting removal's)
    and `waiting_already`. No commit."""
    if kind not in KINDS:
        raise ValueError(f"unknown removal kind {kind!r}")
    ids = sorted({int(i) for i in device_ids})
    now = _now()
    link = secrets.token_urlsafe(32)        # the notice mail's cancel link: the mail carries it, the rows its hash
    removal: Dict[str, Any] = {"id": f"drm_{secrets.token_hex(8)}", "kind": kind, "via": via, "by": int(actor_id),
                               "requested_at": _iso(now), "due_at": _iso(now + _dt.timedelta(seconds=WAIT_SECONDS)),
                               "cancel_hash": link_hash(link), "mail_tries": 1,
                               "mail_retry_at": _iso(now + _dt.timedelta(seconds=MAIL_RETRY_FIRST_SECONDS))}
    if reason:
        removal["reason"] = str(reason)[:500]
    marked = [int(r[0]) for r in (await db.execute(text(
        "UPDATE device_push_registrations SET prefs = jsonb_set(COALESCE(prefs, '{}'::jsonb), '{removal}', "
        "CAST(:r AS JSONB)) WHERE developer_id = :d AND id = ANY(:ids) AND (prefs -> 'removal') IS NULL RETURNING id"),
        {"r": json.dumps(removal), "d": int(developer_id), "ids": ids})).fetchall()]
    # the prompt each enrolled device was shown for removing one of these rows has nothing left to decide: the removal
    # waits now, and only a cancel stops it, so the prompt leaves every queue (a denial there would stop nothing)
    from agentvault_registry.services.device_enrollment import REMOVE_ACTION
    await db.execute(text(
        "UPDATE liability_challenges SET status = 'expired', resolved_at = now() WHERE developer_id = :d "
        "AND action_type = :a AND action_ref = ANY(:refs) AND status = 'pending'"),
        {"d": int(developer_id), "a": REMOVE_ACTION, "refs": [f"device:{i}" for i in ids]})
    already = [i for i in ids if i not in marked]
    if not marked:
        rows = await waiting_for(db, developer_id)
        first = next((r for r in rows if r["device_id"] in already), None)
        return {**public(first), "devices": [], "waiting_already": already}
    await log_liability_action(db, action="device_removal_waiting", actor_type="dev", actor_id=str(actor_id),
                               target_type="developer", target_id=str(developer_id), severity="warning",
                               details={"removal": public(removal), "devices": marked, "reason": removal.get("reason")})
    return {**public(removal), "devices": marked, "waiting_already": already, LINK_KEY: link}


async def waiting_for(db: AsyncSession, developer_id: int) -> List[Dict[str, Any]]:
    """The account's waiting removals, one entry per row: device_id, label and the removal's public fields."""
    rows = (await db.execute(text(
        "SELECT id, label, prefs FROM device_push_registrations WHERE developer_id = :d "
        "AND (prefs -> 'removal') IS NOT NULL ORDER BY id"), {"d": int(developer_id)})).fetchall()
    out = []
    for r in rows:
        rem = waiting(r[2])
        if rem is not None:
            out.append({"device_id": int(r[0]), "label": r[1], **public(rem)})
    return out


async def cancel(db: AsyncSession, developer_id: int, removal_id: str) -> List[Dict[str, Any]]:
    """Ends a waiting removal on every row of the account it marks while it is not yet due (V0683 83-DY: a removal whose
    time has come is the worker's, as the mail's link has it); returns those rows (device_id, label). No commit."""
    rows = (await db.execute(text(
        "UPDATE device_push_registrations SET prefs = prefs - 'removal' WHERE developer_id = :d "
        "AND prefs -> 'removal' ->> 'id' = :r AND " + _time_test("due_at", ">") + " RETURNING id, label"),
        {"d": int(developer_id), "r": str(removal_id)})).fetchall()
    return [{"device_id": int(r[0]), "label": r[1]} for r in rows]


async def cancel_with_link(db: AsyncSession, token: str) -> List[Dict[str, Any]]:
    """Ends the waiting removal whose mail link this is, on every row it marks, while it is not yet due: the rows'
    developer_id, device_id, label and removal_id; empty for a link that is unknown, used, or past its removal's time.
    Single use by construction: the hash goes with the removal it is kept in. No commit."""
    rows = (await db.execute(text(
        "WITH hit AS (SELECT id, prefs -> 'removal' ->> 'id' AS rid FROM device_push_registrations "
        "WHERE prefs -> 'removal' ->> 'cancel_hash' = :h "
        "AND CASE WHEN (prefs -> 'removal' ->> 'due_at') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' "
        "THEN CAST(prefs -> 'removal' ->> 'due_at' AS timestamptz) > now() ELSE FALSE END FOR UPDATE) "
        "UPDATE device_push_registrations d SET prefs = d.prefs - 'removal' FROM hit WHERE d.id = hit.id "
        "RETURNING d.id, d.developer_id, d.label, hit.rid"), {"h": link_hash(token)})).fetchall()
    return [{"device_id": int(r[0]), "developer_id": int(r[1]), "label": r[2], "removal_id": r[3]} for r in rows]


async def link_replaced(db: AsyncSession, token: str) -> bool:
    """V0683 83-DY: whether a newer mail replaced this link while its removal still waits (the worker keeps the hashes it
    replaced, `replaced_hashes`), so the link's page can say the removal still waits and where its newest link is."""
    row = (await db.execute(text(
        "SELECT 1 FROM device_push_registrations WHERE prefs -> 'removal' -> 'replaced_hashes' @> "
        "jsonb_build_array(CAST(:h AS text)) AND " + _time_test("due_at", ">") + " LIMIT 1"),
        {"h": link_hash(token)})).first()
    return row is not None


async def carry_out_due(db: AsyncSession, limit: int = 200) -> List[Dict[str, Any]]:
    """The worker's act: every removal whose time has come is carried out (a revoked key, or the row deleted and the key
    it was paired with revoked, as DELETE /devices/{id} does). Returns what was done, for the notices. No commit."""
    from agentvault_registry.services.device_key_link import paired_key_id, revoke_paired_key
    rows = (await db.execute(text(
        "SELECT id, developer_id, label, prefs FROM device_push_registrations WHERE (prefs -> 'removal') IS NOT NULL "
        # only this module writes the time, in this one shape; the guard keeps one row that is not from stalling them all
        "AND CASE WHEN (prefs -> 'removal' ->> 'due_at') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' "
        "THEN CAST(prefs -> 'removal' ->> 'due_at' AS timestamptz) <= now() ELSE FALSE END ORDER BY id LIMIT :n "
        "FOR UPDATE SKIP LOCKED"), {"n": int(limit)})).fetchall()
    done = []
    for r in rows:
        row_id, dev_id, label, rem = int(r[0]), int(r[1]), r[2], waiting(r[3])
        if rem is None:
            continue
        if rem.get("kind") == "delete":
            gone = (await db.execute(text("DELETE FROM device_push_registrations WHERE id = :i RETURNING prefs"),
                                     {"i": row_id})).first()
            if gone is not None:
                await revoke_paired_key(db, dev_id, paired_key_id(gone[0]))
        else:
            await db.execute(text(
                "UPDATE device_push_registrations SET key_revoked_at = COALESCE(key_revoked_at, now()), "
                "prefs = prefs - 'removal' WHERE id = :i"), {"i": row_id})
        await log_liability_action(db, action="device_removal_done", actor_type="system", actor_id="device_removal_due",
                                   target_type="device", target_id=str(row_id), severity="warning",
                                   details={"removal": public(rem), "developer_id": dev_id})
        done.append({"developer_id": dev_id, "device_id": row_id, "label": label, **public(rem)})
    return done


_TIME_SHAPE = "'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'"
_TIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


def _time_test(key: str, op: str, ahead_seconds: int = 0) -> str:
    """SQL: the removal's time `key` compared with now (`op`), or with now plus `ahead_seconds`; FALSE for a missing or
    malformed one (only this module writes these times, in this one shape)."""
    when = f"now() + interval '{int(ahead_seconds)} seconds'" if ahead_seconds else "now()"
    return (f"CASE WHEN (prefs -> 'removal' ->> '{key}') ~ {_TIME_SHAPE} "
            f"THEN CAST(prefs -> 'removal' ->> '{key}' AS timestamptz) {op} {when} ELSE FALSE END")


def still_waits(removal: Optional[Dict[str, Any]]) -> bool:
    """V0683 83-DY: whether a removal's time has not come yet (the SQL's due test, read here): False for a missing or
    malformed time."""
    due = str((removal or {}).get("due_at") or "")
    return bool(_TIME_RE.match(due)) and due > _iso(_now())


def _retry_wait(tries: int) -> int:
    """Seconds before the next try of a mail tried `tries` times: doubling from MAIL_RETRY_FIRST_SECONDS, capped."""
    return int(min(MAIL_RETRY_FIRST_SECONDS * (2 ** max(0, int(tries) - 1)), MAIL_RETRY_MAX_SECONDS))


async def resend_unmailed(db: AsyncSession, limit: int = 20) -> List[Dict[str, Any]]:
    """V0683 83-DX, the worker's second act: a waiting removal whose mail has not gone out (a failed send, or no verified
    address yet) is mailed again once its `mail_retry_at` has come, with a fresh link: the rows take the new link's hash
    first (committed before the mail goes, so the old link cancels nothing and the new one already does), and a mail
    that goes out is recorded. The wait between tries doubles. A registry that sends no mail at all tries nothing.
    Returns one entry per removal tried: developer_id, removal_id, outcome. A removal that carries no retry time (one
    asked before the mail was recorded) is never mailed again: whether its mail went out is not known.

    V0683 83-DY: the new link is written on the rows of the removal this call holds, and only when it holds every
    unmailed row of it (locked without waiting: a row another act holds, a cancel of the same removal say, leaves the
    whole removal to the next cycle). The hash it replaces is kept (`replaced_hashes`). Nothing is mailed again in the
    last RESEND_STOP_SECONDS before the due time. Each mail is left running (outcome "queued"; its own outcome is
    counted when it ends) and reads its removal again right before it goes (_mail_waiting)."""
    if mail_posture() is not None:
        return []
    rows = (await db.execute(text(
        "SELECT id, developer_id, label, prefs FROM device_push_registrations WHERE (prefs -> 'removal') IS NOT NULL "
        "AND (prefs -> 'removal' ->> 'mailed_at') IS NULL AND " + _time_test("due_at", ">", RESEND_STOP_SECONDS)
        + " AND " + _time_test("mail_retry_at", "<=") + " ORDER BY id LIMIT :n FOR UPDATE SKIP LOCKED"),
        {"n": int(limit)})).fetchall()
    groups: Dict[Any, Dict[str, Any]] = {}
    for r in rows:
        rem = waiting(r[3])
        if rem is None:
            continue
        groups.setdefault((int(r[1]), str(rem["id"])), {"removal": rem})
    plans = []
    for (dev_id, rid), g in groups.items():
        key = {"d": dev_id, "r": rid}
        held = [int(x[0]) for x in (await db.execute(text(
            "SELECT id FROM device_push_registrations WHERE developer_id = :d AND prefs -> 'removal' ->> 'id' = :r "
            "AND (prefs -> 'removal' ->> 'mailed_at') IS NULL ORDER BY id FOR UPDATE SKIP LOCKED"), key)).fetchall()]
        every = (await db.execute(text(
            "SELECT count(*) FROM device_push_registrations WHERE developer_id = :d AND prefs -> 'removal' ->> 'id' = :r "
            "AND (prefs -> 'removal' ->> 'mailed_at') IS NULL"), key)).scalar()
        if not held or int(every or 0) != len(held):
            continue        # a row of it is held elsewhere: the next cycle tries the whole removal again
        tries = int(g["removal"].get("mail_tries") or 1) + 1
        retry_at = _iso(_now() + _dt.timedelta(seconds=_retry_wait(tries)))
        address = await _account_address(dev_id)
        link = secrets.token_urlsafe(32) if address else None
        # the new link's hash (when there is an address to send it to), the one it replaces kept beside it, the next
        # try's time and the count, on every row of this removal whose mail has not gone out (all held here)
        await db.execute(text(
            "UPDATE device_push_registrations SET prefs = jsonb_set(jsonb_set(jsonb_set(jsonb_set(prefs, "
            "'{removal,replaced_hashes}', COALESCE(prefs -> 'removal' -> 'replaced_hashes', '[]'::jsonb) || CASE "
            "WHEN CAST(:h AS text) IS NULL OR (prefs -> 'removal' ->> 'cancel_hash') IS NULL THEN '[]'::jsonb "
            "ELSE jsonb_build_array(prefs -> 'removal' ->> 'cancel_hash') END), "
            "'{removal,cancel_hash}', to_jsonb(CAST(COALESCE(CAST(:h AS text), prefs -> 'removal' ->> 'cancel_hash') "
            "AS text))), '{removal,mail_retry_at}', to_jsonb(CAST(:t AS text))), '{removal,mail_tries}', "
            "to_jsonb(CAST(:k AS int))) WHERE id = ANY(:ids)"),
            {"h": link_hash(link) if link else None, "t": retry_at, "k": tries, "ids": held})
        plans.append((dev_id, rid, g, link))
    await db.commit()
    out = []
    spawn = _notice_spawner()
    for dev_id, rid, g, link in plans:
        if not link:
            _count_mail("no_address", dev_id, rid)
            out.append({"developer_id": dev_id, "removal_id": rid, "outcome": "no_address"})
            continue
        send = _mail_waiting(dev_id, g["removal"], link, title=_resend_title(g["removal"]))
        if spawn is not None:
            spawn(send)
            outcome = "queued"
        else:       # no task rail: the mail goes in this cycle
            outcome = await send
        out.append({"developer_id": dev_id, "removal_id": rid, "outcome": outcome})
    return out


def _resend_title(removal: Dict[str, Any]) -> str:
    """V0683 83-DY: a mail sent again says when its removal takes effect (the first one says how long it waits)."""
    return f"A device removal takes effect at {_when(removal.get('due_at'))}"


def _notice_spawner() -> Optional[Callable[[Any], None]]:
    try:
        from agentvault_registry.background_tasks.push_notify import spawn_notice
        return spawn_notice
    except Exception:  # noqa: BLE001
        logger.warning("[DEVICE-REMOVAL] no notice task rail: the mails go in the worker's cycle", exc_info=True)
        return None


UNNAMED = "a device with no name"   # the console's words for a device without a label (deviceRemoval.unnamed)


def _names(labels: Sequence[Optional[str]], *, start: bool = False) -> str:
    """V0683 83-DY: every device of a notice, counted: the first three by their labels, the ones without a label named
    as the console names them, and "and N more" for every device not named. `start`: the words begin a sentence."""
    named = [str(x) for x in labels if x]
    blank = len(labels) - len(named)
    shown, rest = named[:3], len(named) - min(len(named), 3)
    if rest:
        tail = f"{rest + blank} more"
    elif blank:
        tail = UNNAMED if blank == 1 else f"{blank} devices with no name"
    else:
        tail = ""
    if not shown:
        out = tail or "a device"
        return out[:1].upper() + out[1:] if start else out
    return ", ".join(shown) + (f" and {tail}" if tail else "")


def _verb(labels: Sequence[Optional[str]], one: str, many: str) -> str:
    """V0683 83-DY: a notice's verb agrees with the number of devices it names."""
    return many if len(labels) > 1 else one


def _when(due_at: Optional[str]) -> str:
    return (due_at or "").replace("T", " ").replace("Z", " UTC")


def announce(developer_id: int, *, title: str, message: str, status: str, removal_id: Optional[str],
             mail: Optional[Dict[str, Any]] = None,
             mail_send: Optional[Callable[[], Awaitable[Any]]] = None) -> None:
    """Post-commit, best effort, each part a held task (push_notify.spawn_notice): the account hears it on every channel
    (the type is mandatory: a push to each device and the in-app feed, where the registry's notices run); a mail sent
    here directly, whatever the registry's notice settings (the rail leaves this type's mail to this module, which alone
    holds the cancel link), or by `mail_send` when the notice brings its own (a waiting removal's: _mail_waiting); and
    its open screens read their devices again (the cockpit cue)."""
    try:
        from agentvault_registry.background_tasks.push_notify import notify, spawn_notice
    except Exception:  # noqa: BLE001 — a notice never undoes the change it reports
        logger.warning("[DEVICE-REMOVAL] no notice rail for dev %s", developer_id, exc_info=True)
        return
    try:
        spawn_notice(notify(NOTICE_TYPE, [int(developer_id)], title=title, message=message, tags="warning",
                            priority="high", click="/ui/#/pocket/approvals"))
    except Exception:  # noqa: BLE001 — V0683 83-DX: a push and feed notice that did not go is said, like the mail's
        logger.warning("[DEVICE-REMOVAL] push and feed notice failed for dev %s", developer_id, exc_info=True)
    try:
        if mail_send is not None:
            spawn_notice(mail_send())
        else:
            # the mail may say its own sentence
            part = dict(mail or {})
            part.setdefault("removal_id", removal_id)
            spawn_notice(_mail(int(developer_id), title=title, message=part.pop("message", None) or message, **part))
    except Exception:  # noqa: BLE001
        logger.warning("[DEVICE-REMOVAL] mail skipped for dev %s", developer_id, exc_info=True)
    try:
        from agentvault_registry.routers.websocket import manager as _ws
        spawn_notice(_ws.broadcast({"type": "liability.cue", "kind": "device.removal", "status": status,
                                    "removal_id": removal_id}, audience=f"user_{int(developer_id)}"))
    except Exception:  # noqa: BLE001
        logger.debug("[DEVICE-REMOVAL] cue skipped for dev %s", developer_id, exc_info=True)


async def _account_address(developer_id: int) -> Optional[str]:
    """The account's verified mail address (the rail's rule: an unverified address is no delivery target), or None."""
    from agentvault_registry.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        row = (await db.execute(text(
            "SELECT email FROM developers WHERE id = :d AND is_verified = TRUE AND email IS NOT NULL"),
            {"d": int(developer_id)})).first()
    return str(row[0]) if row else None


def mail_posture() -> Optional[str]:
    """Why this registry sends no notice mail at all (disabled, relay, no_server), or None when it sends mail."""
    from agentvault_registry.config import settings
    from agentvault_registry.email_utils import relay_configured
    if getattr(settings, "MAIL_DISABLED", False):
        return "disabled"
    if not getattr(settings, "MAIL_SERVER", None):
        return "relay" if relay_configured() else "no_server"
    return None


def _count_mail(outcome: str, developer_id: int, removal_id: Optional[str]) -> None:
    """V0683 83-DX: every notice mail's outcome is counted; one that was not sent is said at warning (V0683 83-DY: at
    info when its removal no longer waits under its link: nothing failed)."""
    if MAIL_TOTAL is not None:
        try:
            MAIL_TOTAL.labels(outcome=outcome).inc()
        except Exception:  # noqa: BLE001 — a metric never stops a notice
            pass
    if outcome in _NOT_SENT_ON_PURPOSE:
        logger.info("[DEVICE-REMOVAL] the notice mail for dev %s (removal %s) %s", developer_id, removal_id or "-",
                    _MAIL_WORDS[outcome])
    elif outcome != "sent":
        logger.warning("[DEVICE-REMOVAL] the notice mail for dev %s (removal %s) %s", developer_id, removal_id or "-",
                       _MAIL_WORDS.get(outcome, outcome))


async def _mail(developer_id: int, *, title: str, message: str, rows: Sequence[Sequence[str]] = (),
                link: Optional[str] = None, until: Optional[str] = None, removal_id: Optional[str] = None) -> str:
    """The notice's mail, sent directly (security theme). A waiting removal's carries its cancel link. Returns its
    outcome (sent, failed, no_address, or why the registry sends no mail), counted; a waiting removal's mail that went
    out is recorded on the removal, so the worker does not send it again."""
    outcome = "failed"
    try:
        address = await _account_address(developer_id)
        if not address:
            outcome = "no_address"
        else:
            from agentvault_registry.email_utils import deployment_identity, send_themed_email
            cta = f"{deployment_identity()['registry_ui_url']}{CANCEL_PATH}{link}" if link else None
            sent = await send_themed_email(
                subject=f"[TheProtocol] {title}", recipients=[address], template="device_removal_notice",
                context={"headline_text": title, "body_text": message, "rows": [tuple(r) for r in rows],
                         "cta_url": cta, "cta_label": "CANCEL THIS REMOVAL" if cta else None,
                         "link_until": _when(until) if cta else None},
                theme="sovereign")
            outcome = "sent" if sent else (mail_posture() or "failed")
    except Exception:  # noqa: BLE001 — a notice never undoes the change it reports
        logger.warning("[DEVICE-REMOVAL] mail failed for dev %s", developer_id, exc_info=True)
        outcome = "failed"
    _count_mail(outcome, developer_id, removal_id)
    if outcome == "sent" and link and removal_id:
        await _record_mailed(developer_id, removal_id, link)
    return outcome


async def _record_mailed(developer_id: int, removal_id: str, link: str, db: Optional[AsyncSession] = None) -> None:
    """Marks a waiting removal's mail as sent (`mailed_at`), on the rows that still carry this link's hash: a mail sent
    with a link the worker has replaced meanwhile marks nothing."""
    sql = text("UPDATE device_push_registrations SET prefs = jsonb_set(prefs, '{removal,mailed_at}', "
               "to_jsonb(CAST(:t AS text))) WHERE developer_id = :d AND prefs -> 'removal' ->> 'id' = :r "
               "AND prefs -> 'removal' ->> 'cancel_hash' = :h")
    params = {"t": _iso(_now()), "d": int(developer_id), "r": str(removal_id), "h": link_hash(link)}
    try:
        if db is not None:
            await db.execute(sql, params)
            await db.commit()
            return
        from agentvault_registry.database import AsyncSessionLocal
        async with AsyncSessionLocal() as own:
            await own.execute(sql, params)
            await own.commit()
    except Exception:  # noqa: BLE001 — unrecorded, the worker mails it again with a fresh link
        logger.warning("[DEVICE-REMOVAL] the sent mail of removal %s was not recorded", removal_id, exc_info=True)


WAITING_TITLE = "A device removal waits 24 hours"


def _waiting_mail(removal: Dict[str, Any], labels: Sequence[Optional[str]], link: Optional[str]) -> Dict[str, Any]:
    """The waiting notice's mail fields (its own sentence, rows, link and time), for the notice and the worker's resend."""
    by = _VIA_WORDS.get(str(removal.get("via") or ""), "without an enrolled device's confirmation")
    due = removal.get("due_at")
    lead = (f"{_names(labels, start=True)} {_verb(labels, 'stops', 'stop')} confirming actions for you at "
            f"{_when(due)}. It was asked {by}. Not you? ")
    return {"rows": [("Devices", _names(labels)), ("Takes effect", _when(due)), ("Asked", by)],
            "link": link, "until": due, "removal_id": removal.get("id"),
            "message": (lead + ("Cancel it below, or on one of your enrolled devices: Pocket, Approvals." if link
                                else "Cancel it on one of your enrolled devices: Pocket, Approvals.")),
            "lead": lead}


async def _still_waiting(developer_id: int, removal_id: str, link: Optional[str]) -> Optional[List[Dict[str, Any]]]:
    """V0683 83-DY: the rows a waiting removal still marks, read again in a session of its own: device_id, label, and
    `current`, whether the row still carries this link's hash (every row, for a mail without a link). Empty once the
    removal was cancelled, carried out or came due; None when it could not be read."""
    from agentvault_registry.database import AsyncSessionLocal
    try:
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(text(
                "SELECT id, label, (CAST(:h AS text) IS NULL OR prefs -> 'removal' ->> 'cancel_hash' = CAST(:h AS text)) "
                "FROM device_push_registrations WHERE developer_id = :d AND prefs -> 'removal' ->> 'id' = :r AND "
                + _time_test("due_at", ">") + " ORDER BY id"),
                {"h": link_hash(link) if link else None, "d": int(developer_id), "r": str(removal_id)})).fetchall()
    except Exception:  # noqa: BLE001 — unread, the mail is not sent; the worker tries it again
        logger.warning("[DEVICE-REMOVAL] removal %s could not be read before its mail", removal_id, exc_info=True)
        return None
    return [{"device_id": int(r[0]), "label": r[1], "current": bool(r[2])} for r in rows]


async def _mail_waiting(developer_id: int, removal: Dict[str, Any], link: Optional[str], *, title: str) -> str:
    """V0683 83-DY: a waiting removal's mail (its first, or one the worker sends again), its removal read again right
    before it goes: not sent once the removal was cancelled or carried out ("ended") or a newer mail's link replaced this
    one ("replaced"), else naming every device the removal still holds under this link. Returns the outcome, counted."""
    rid = removal.get("id")
    rows = await _still_waiting(developer_id, str(rid), link)
    if rows is None:
        _count_mail("failed", developer_id, rid)
        return "failed"
    mine = [r for r in rows if r["current"]]
    if not mine:
        outcome = "replaced" if rows else "ended"
        _count_mail(outcome, developer_id, rid)
        return outcome
    mail = _waiting_mail(removal, [r["label"] for r in mine], link)
    mail.pop("lead")
    return await _mail(developer_id, title=title, message=mail.pop("message"), **mail)


def announce_waiting(developer_id: int, removal: Dict[str, Any], labels: Sequence[Optional[str]]) -> None:
    link = removal.get(LINK_KEY)
    lead = _waiting_mail(removal, labels, link)["lead"]
    announce(developer_id, status="waiting", removal_id=removal.get("id"),
             title=WAITING_TITLE,
             message=(lead + "Cancel it on one of your enrolled devices: Pocket, Approvals"
                      + (", or with the button in this notice's mail." if link else ".")),
             mail_send=lambda: _mail_waiting(int(developer_id), removal, link, title=WAITING_TITLE))


_CANCELLED_HOW = {
    "device": "on one of your enrolled devices",
    "link": "with the link in its notice mail",
}


def label_of(row: Dict[str, Any]) -> str:
    """A device's name in an answer: its label, else its number."""
    return str(row.get("label") or f"device {row.get('device_id')}")


def announce_cancelled(developer_id: int, removal_id: str, labels: Sequence[Optional[str]], *, how: str = "device",
                       gone: Optional[Sequence[Optional[str]]] = None) -> None:
    announce(developer_id, status="cancelled", removal_id=removal_id,
             title="A device removal was cancelled",
             message=(f"The removal of {_names(labels)} was cancelled {_CANCELLED_HOW.get(how, _CANCELLED_HOW['device'])}."
                      + (f" It had already taken effect for {_names(gone)}." if gone else "")))


def announce_done(developer_id: int, removal_id: Optional[str], labels: Sequence[Optional[str]]) -> None:
    announce(developer_id, status="done", removal_id=removal_id,
             title="A device was removed",
             message=f"{_names(labels, start=True)} no longer {_verb(labels, 'confirms', 'confirm')} actions for you.")


async def first_device_refusal(db: AsyncSession, developer_id: int) -> Optional[Dict[str, Any]]:
    """While a removal of the account waits, no first device is enrolled on it (the 409 body), else None. A removal made
    by a code or by account recovery could otherwise be followed, inside its wait, by a first device of the remover's."""
    rows = await waiting_for(db, developer_id)
    if not rows:
        return None
    last = max(str(r.get("due_at") or "") for r in rows)
    when = ("is due and completes within a few minutes" if last <= _iso(_now()) else f"waits until {_when(last)}")
    return {"error": "device_removal_waiting", "due_at": last, "removals": sorted({str(r["id"]) for r in rows}),
            "message": f"A device removal on this account {when}. A first device can be added once it is complete; "
                       "until then any of the account's enrolled devices can cancel it."}
