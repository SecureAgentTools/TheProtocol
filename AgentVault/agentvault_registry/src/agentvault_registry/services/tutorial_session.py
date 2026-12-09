"""V0681 80-LC: the API tutorials run on a sandbox account of each person's own, and no credential reaches the browser.

Before: every track signed in as one shared sandbox account (an admin there) with a password the person had to type; the
request preview showed the agent's client secret in clear; tokens and secrets were saved in the browser's local storage.

Now:
  * The console asks its own registry for a sandbox session (`POST /admin/tutorial/session`). The registry obtains it from the
    sandbox, over the tester proxy key both already share, for an account made for this person alone (non-admin, verified, its
    agents unlisted, a password nobody holds). The session's token stays in this registry's Redis; the browser is told only
    that it is ready.
  * Every credential the sandbox answers with (by key, or by the shape of the value, through nested objects and lists) is
    lifted out of the response before it leaves this registry, kept in the same Redis record under a random handle, and
    replaced by a placeholder: "held for you #<handle>". A later step that needs it sends the placeholder back; this registry
    puts the value in on the server. The browser, its preview, its local storage and its logs never hold a secret.

The record is never logged; it lives no longer than the session it carries.

V0682 82-TW: a track that needs a second developer (the Guild agreed-test track: the Guild pays for someone else's work, so
its worker must belong to another developer than its poster) asks for the person's ROLE account, "worker": a second sandbox
account of the same person, made and held the same way. Its session sits in the same record under "a:worker"; the page holds
the marker `session:a:worker`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Dict, Optional, Tuple

PLACEHOLDER_FMT = "‹held for you #{h}›"
PLACEHOLDER_RE = re.compile(r"‹held for you #([0-9a-f]{12})›")

# Keys whose value is a credential, whatever it looks like. Compared NORMALISED (lower-case, no _ or -), so clientSecret,
# client-secret and client_secret are one key (session-lead's review: camelCase passed through).
def norm_key(k: str) -> str:
    return re.sub(r"[_\-]", "", k.lower())


LIFT_KEYS = frozenset(norm_key(k) for k in {
    "access_token", "refresh_token", "id_token", "token", "auth_token", "bearer_token", "bootstrap_token", "temp_token",
    "client_secret", "secret", "plain_api_key", "api_key", "password", "new_password", "current_password",
    "recovery_keys", "recovery_codes", "backup_codes", "totp_secret", "otp_secret", "otpauth_url", "provisioning_uri",
    "private_key", "private_key_pem", "signing_key", "did_jwt_private_key", "payment_token", "capability_token",
    "authorization",
})
# Values that are credentials wherever they appear.
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")
PREFIX_RE = re.compile(r"\b(?:avreg|apt|att)_[A-Za-z0-9_-]{12,}")
PEM_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")
OTPAUTH_RE = re.compile(r"otpauth://[^\s\"']+")
VALUE_RES = (PEM_RE, JWT_RE, PREFIX_RE, OTPAUTH_RE)

MAX_VAULT = 500


def placeholder(handle: str) -> str:
    return PLACEHOLDER_FMT.format(h=handle)


def _new_handle(vault: Dict[str, Any]) -> str:
    while True:
        h = secrets.token_hex(6)
        if h not in vault:
            return h


def _hold(value: Any, vault: Dict[str, Any]) -> str:
    if len(vault) >= MAX_VAULT:
        vault.pop(next(iter(vault)))
    h = _new_handle(vault)
    vault[h] = value
    return placeholder(h)


def _lift_text(s: str, vault: Dict[str, Any]) -> str:
    for rx in VALUE_RES:
        s = rx.sub(lambda m: _hold(m.group(0), vault), s)
    return s


def lift(obj: Any, vault: Dict[str, Any]) -> Any:
    """A copy of `obj` with every credential replaced by a placeholder; the values go into `vault` (mutated)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and norm_key(k) in LIFT_KEYS and v not in (None, "", [], {}):
                if isinstance(v, str) and PLACEHOLDER_RE.fullmatch(v):
                    out[k] = v
                else:
                    out[k] = _hold(v, vault)
            else:
                out[k] = lift(v, vault)
        return out
    if isinstance(obj, list):
        return [lift(v, vault) for v in obj]
    if isinstance(obj, str):
        return _lift_text(obj, vault)
    return obj


class UnknownHandle(KeyError):
    """A placeholder whose value this session does not hold (expired, or never ours)."""


def resolve(obj: Any, vault: Dict[str, Any]) -> Any:
    """A copy of `obj` with every placeholder replaced by the held value. A string that IS a placeholder takes the value's
    own type (a list of recovery keys stays a list); a placeholder inside a longer string is replaced by its text."""
    if isinstance(obj, dict):
        return {k: resolve(v, vault) for k, v in obj.items()}
    if isinstance(obj, list):
        return [resolve(v, vault) for v in obj]
    if isinstance(obj, str):
        m = PLACEHOLDER_RE.fullmatch(obj)
        if m:
            if m.group(1) not in vault:
                raise UnknownHandle(m.group(1))
            return vault[m.group(1)]

        def sub(mm):
            if mm.group(1) not in vault:
                raise UnknownHandle(mm.group(1))
            return str(vault[mm.group(1)])
        return PLACEHOLDER_RE.sub(sub, obj)
    return obj


def holds_secret(obj: Any) -> bool:
    """True when `obj` still carries something lift() would take: the check every test and the response guard use."""
    probe: Dict[str, Any] = {}
    lift(obj, probe)
    return bool(probe)


# ── who the sandbox account belongs to ───────────────────────────────────────────────────────────────────────────────────

def person_ref(key: str, console: str, developer_id: int) -> str:
    """Opaque and stable: the same person on the same console always maps to the same sandbox account, and the sandbox
    learns neither the console's developer id nor anything it could reverse."""
    return hmac.new(key.encode(), f"{console}|{int(developer_id)}".encode(), hashlib.sha256).hexdigest()[:32]


# V0682 82-TW: the second accounts a person may hold, one per role; a closed list
ROLES = ("worker",)


def tutorial_email(person: str, role: Optional[str] = None) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", person or ""):
        raise ValueError("person must be the 32-hex reference person_ref() makes")
    if role is not None and role not in ROLES:
        raise ValueError(f"role is one of {', '.join(ROLES)}")
    return f"tutorial-{person[:16]}{'-' + role if role else ''}@tutorial.invalid"


# ── the Redis record (never logged) ───────────────────────────────────────────────────────────────────────────────────────

def record_key(developer_id: int) -> str:
    return f"tutorial:sess:{int(developer_id)}"


def new_record(sessions: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """sessions: {"a": {"token": ..., "exp": unix}, "b": {...}}"""
    return {"sessions": sessions, "vault": {}, "made": int(time.time())}


def role_key(registry: str, role: str) -> str:
    """Where a role account's session sits in the record (82-TW): "a:worker"."""
    return f"{registry}:{role}"


SESSION_MARKER_RE = re.compile(r"session:([ab])(?::(" + "|".join(ROLES) + r"))?")


def session_marker(value: Any) -> Optional[Tuple[str, Optional[str]]]:
    """(registry, role) for a marker the page holds ("session:a", "session:b", "session:a:worker"), else None."""
    m = SESSION_MARKER_RE.fullmatch(value) if isinstance(value, str) else None
    return (m.group(1), m.group(2)) if m else None


def record_ttl(rec: Dict[str, Any]) -> int:
    """The person's own sessions ("a", "b") set the record's life. A role session is good until its own exp (session_token)
    and lives no longer than the record; it never makes the record end sooner."""
    exps = [int(s.get("exp") or 0) for k, s in (rec.get("sessions") or {}).items() if ":" not in k]
    return max(0, (min(exps) if exps else 0) - int(time.time()) - 60)


async def load(redis, developer_id: int) -> Optional[Dict[str, Any]]:
    raw = await redis.get(record_key(developer_id))
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


async def save(redis, developer_id: int, rec: Dict[str, Any]) -> bool:
    ttl = record_ttl(rec)
    if ttl <= 0:
        await redis.delete(record_key(developer_id))
        return False
    await redis.set(record_key(developer_id), json.dumps(rec), ex=ttl)
    return True


def session_token(rec: Optional[Dict[str, Any]], registry: str) -> Tuple[Optional[str], int]:
    s = ((rec or {}).get("sessions") or {}).get(registry) or {}
    exp = int(s.get("exp") or 0)
    return (s.get("token") if exp > int(time.time()) + 30 else None), exp
