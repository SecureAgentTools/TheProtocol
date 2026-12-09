"""V0683 83-PC: a device that waits for another device's approval can be told which enrolled devices can give it.

A signing key's row was named "This device" whatever held it, and the device list said neither when a key was enrolled
nor whether the device was a phone or a desk, so a phone whose own key waited for an approval could not say where to go.
The row is now named for the browser that holds the key ("Chrome on Android", a phone), in a fixed vocabulary (never the
header's own text); the device list says when each key was enrolled and the device's form; and a key that signs an
approval is marked as used (prefs.last_signed_at, apart from the push row's last_seen_at, which a push refresh moves), so
"last used" means a signature.

BASE (V0682 cut 2, a5ab1de62): the row is always "This device", the list has no enrolment time or form, and nothing
marks a key as used when it signs.
"""
import asyncio
import base64
import datetime as dt
import hashlib
import json
import types

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from agentvault_registry import models
from agentvault_registry.routers import device_push as DP
from agentvault_registry.routers import liability as L
from agentvault_registry.services import stepup

DEV = types.SimpleNamespace(id=42, email="pc83@example.test", name="D", two_fa_enabled=False, totp_secret=None,
                            is_admin=False)
PIXEL = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 "
         "Mobile Safari/537.36")
DESK = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def req(user_agent=None):
    return types.SimpleNamespace(url=types.SimpleNamespace(hostname="localhost"),
                                 headers={"user-agent": user_agent} if user_agent else {})


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def now():
    return dt.datetime.now(dt.timezone.utc)


class Result:
    def __init__(self, rows=None, rowcount=None):
        self.rows = list(rows or [])
        self.rowcount = len(self.rows) if rowcount is None else rowcount

    def first(self):
        return self.rows[0] if self.rows else None

    def scalar(self):
        r = self.first()
        return None if r is None else (r[0] if isinstance(r, (tuple, list)) else r)

    def scalars(self):
        return types.SimpleNamespace(first=self.first, all=lambda: list(self.rows))

    def mappings(self):
        return types.SimpleNamespace(first=self.first, all=lambda: list(self.rows))

    def fetchall(self):
        return list(self.rows)


class FakeDB:
    """Records every statement; `on(fragment, fn)` answers the first statement containing the fragment."""

    def __init__(self):
        self.sql, self.added, self.objects, self.rules = [], [], {}, []
        self.on("INSERT INTO device_push_registrations", lambda s, p: [(7,)])
        self.on("SET status = 'consumed'", self._spend_registration)
        self.on("FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND challenge_hash",
                self._find_issued)

    def on(self, fragment, fn):
        self.rules.insert(0, (fragment, fn))
        return self

    async def execute(self, stmt, params=None):
        s = " ".join(str(stmt).split())
        p = dict(params or {})
        self.sql.append((s, p))
        for frag, fn in self.rules:
            if frag in s:
                return Result(fn(s, p))
        return Result([])

    async def get(self, model, key):
        for o in self.added:
            if isinstance(o, model) and getattr(o, "id", None) == key:
                return o
        return self.objects.get((model.__name__, key))

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        return None

    async def commit(self):
        return None

    async def rollback(self):
        return None

    async def refresh(self, obj):
        return None

    def statements(self, fragment):
        return [(s, p) for s, p in self.sql if fragment in s]

    def _find_issued(self, s, p):
        return [o for o in self.added if isinstance(o, models.LiabilityChallenge) and o.status == "issued"
                and o.developer_id == p.get("d") and o.challenge_hash == p.get("h")]

    def _spend_registration(self, s, p):
        hit = [o for o in self.added if isinstance(o, models.LiabilityChallenge) and o.id == p.get("c")
               and o.status == "issued"]
        for o in hit:
            o.status = "consumed"
        return [(o.id,) for o in hit]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No audit DB, no phone, and an account without a factor (its first device enrols at once)."""
    async def _none(*a, **k):
        return None

    async def _factors(db, dev):
        return {"totp": False, "device": False, "any": False}

    monkeypatch.setattr(L, "log_liability_action", _none)
    monkeypatch.setattr(stepup, "available_factors", _factors)
    import agentvault_registry.services.governance_presence as gp
    monkeypatch.setattr(gp, "announce_challenge", _none)
    from agentvault_registry.services import device_enrollment as de
    monkeypatch.setattr(de, "tell_the_account", lambda *a, **k: None, raising=False)
    yield


def credential(challenge_b64u, *, rp="localhost", origin="http://localhost", cred=b"pc83-credential-01"):
    """A registration response a platform authenticator would send (attestation "none", user verified)."""
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_numbers()
    cose = (bytes([0xA5, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01, 0x21, 0x58, 0x20]) + pub.x.to_bytes(32, "big")
            + bytes([0x22, 0x58, 0x20]) + pub.y.to_bytes(32, "big"))
    auth = (hashlib.sha256(rp.encode()).digest() + bytes([0x45]) + (0).to_bytes(4, "big") + bytes(16)
            + len(cred).to_bytes(2, "big") + cred + cose)
    att = (b"\xa3" + b"\x63fmt" + b"\x64none" + b"\x67attStmt" + b"\xa0" + b"\x68authData" + b"\x59"
           + len(auth).to_bytes(2, "big") + auth)
    cdj = json.dumps({"type": "webauthn.create", "challenge": challenge_b64u, "origin": origin,
                      "crossOrigin": False}).encode()
    return {"attestation_object": b64u(att), "client_data_json": b64u(cdj)}


def enrol(db, user_agent):
    ch = run(L.webauthn_options_self(req(user_agent), dev=DEV, db=db))["challenge"]
    return run(L.webauthn_register_self(L.WebAuthnRegisterIn(**credential(ch)), req(user_agent), dev=DEV, db=db))


# ── the vocabulary ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("agent,label,form", [
    (PIXEL, "Chrome on Android", "phone"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 "
     "Mobile/15E148 Safari/604.1", "Safari on iPhone", "phone"),
    (DESK, "Chrome on Linux", "desk"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 "
     "Safari/537.36 Edg/131.0.0.0", "Edge on Windows", "desk"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14.5; rv:132.0) Gecko/20100101 Firefox/132.0", "Firefox on macOS", "desk"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 "
     "Safari/605.1.15", "Safari on macOS", "desk"),
    ("<img src=x onerror=alert(1)> Android", "A browser on Android", "phone"),
    ("curl/8.5.0", "This device", None),
    (None, "This device", None),
])
def test_a_browser_agent_names_the_device_in_a_fixed_vocabulary(agent, label, form):
    from agentvault_registry.services import device_enrollment as de
    assert de.describe_user_agent(agent) == (label, form)


# ── the row a key is written to ────────────────────────────────────────────────────────────────

def test_a_new_key_row_is_named_for_the_browser_that_holds_it():
    db = FakeDB()
    answer = enrol(db, PIXEL)
    assert getattr(answer, "status_code", 200) == 200
    (sql, params), = db.statements("INSERT INTO device_push_registrations")
    assert "'This device'" not in sql, "the name is no longer the same literal for every device"
    assert params.get("label") == "Chrome on Android"
    assert json.loads(params.get("prefs") or "{}") == {"form": "phone"}


def test_an_agent_the_vocabulary_does_not_know_keeps_the_unnamed_row():
    db = FakeDB()
    enrol(db, "curl/8.5.0")
    (sql, params), = db.statements("INSERT INTO device_push_registrations")
    assert params.get("label") == "This device"
    assert json.loads(params.get("prefs") or "{}") == {}


def test_a_key_on_an_existing_row_names_it_only_where_it_had_no_name():
    db = FakeDB().on("SELECT id FROM device_push_registrations WHERE developer_id=:d AND enabled", lambda s, p: [(5,)])
    enrol(db, DESK)
    (sql, params), = db.statements("UPDATE device_push_registrations SET webauthn_credential_id")
    assert "label=COALESCE(label, :label)" in sql, "a row that has a name keeps it"
    assert params.get("i") == 5 and params.get("label") == "Chrome on Linux" and params.get("form") == "desk"


# ── the device list ────────────────────────────────────────────────────────────────────────────

def test_the_device_list_says_when_each_key_was_enrolled_and_the_device_form():
    db = FakeDB().on("FROM device_push_registrations d", lambda s, p: [{"id": 5, "label": "Chrome on Linux"}])
    out = run(DP.list_my_devices(current=DEV, db=db))
    assert out["total"] == 1
    (sql, _), = db.statements("FROM device_push_registrations d")
    assert "d.webauthn_enrolled_at" in sql
    assert "(d.prefs ->> 'form') AS form" in sql
    assert "(d.prefs ->> 'last_signed_at') AS last_signed_at" in sql


# ── a key that signs is marked as used ─────────────────────────────────────────────────────────

def test_a_key_that_signs_an_approval_is_marked_as_used(monkeypatch):
    async def _none(*a, **k):
        return None

    async def _posture(db, ch):
        return "swift", {}, None

    from agentvault_registry.services import webauthn as wa
    monkeypatch.setattr(wa, "verify_assertion", lambda **k: (True, None, 0))
    monkeypatch.setattr(L, "_posture_for_challenge", _posture)
    monkeypatch.setattr(L, "_require_enabled_for_challenges", lambda: None)
    monkeypatch.setattr(L.liab, "append_evidence", _none)
    monkeypatch.setattr(L, "_cue", _none)
    db = FakeDB().on("UPDATE liability_challenges SET status='approved'", lambda s, p: [(p.get("c"),)])
    db.objects[("LiabilityChallenge", "lch_1")] = types.SimpleNamespace(
        id="lch_1", developer_id=DEV.id, status="pending", expires_at=now() + dt.timedelta(minutes=2),
        mandate_id=None, action_type="chat.approval", action_ref="apr_1", challenge_hash="ab" * 32, facts={})
    db.objects[("DevicePushRegistration", 9)] = types.SimpleNamespace(
        id=9, developer_id=DEV.id, webauthn_public_key="cose", key_revoked_at=None, webauthn_sign_count=0,
        pubkey_jwk=None)
    body = L.ChallengeApproveIn(device_id=9, credential_id="c", authenticator_data="a", client_data_json="j",
                                signature="s")
    out = run(L.approve_challenge("lch_1", body, req(DESK), dev=DEV, db=db))
    assert out["status"] == "approved" and out["method"] == "webauthn_uv"
    marks = db.statements("'{last_signed_at}'")
    assert [p.get("i") for _, p in marks] == [9], "the key that signed is marked as used, once"
    assert db.statements("last_seen_at") == [], "the push row's own clock is not moved by a signature"


def test_a_refused_signature_marks_nothing(monkeypatch):
    async def _none(*a, **k):
        return None

    async def _posture(db, ch):
        return "swift", {}, None

    from agentvault_registry.services import webauthn as wa
    monkeypatch.setattr(wa, "verify_assertion", lambda **k: (False, "signature_invalid", 0))
    monkeypatch.setattr(L, "_posture_for_challenge", _posture)
    monkeypatch.setattr(L, "_require_enabled_for_challenges", lambda: None)
    monkeypatch.setattr(L.liab, "append_evidence", _none)
    db = FakeDB()
    db.objects[("LiabilityChallenge", "lch_2")] = types.SimpleNamespace(
        id="lch_2", developer_id=DEV.id, status="pending", expires_at=now() + dt.timedelta(minutes=2),
        mandate_id=None, action_type="chat.approval", action_ref="apr_2", challenge_hash="cd" * 32, facts={})
    db.objects[("DevicePushRegistration", 9)] = types.SimpleNamespace(
        id=9, developer_id=DEV.id, webauthn_public_key="cose", key_revoked_at=None, webauthn_sign_count=0,
        pubkey_jwk=None)
    body = L.ChallengeApproveIn(device_id=9, credential_id="c", authenticator_data="a", client_data_json="j",
                                signature="s")
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        run(L.approve_challenge("lch_2", body, req(DESK), dev=DEV, db=db))
    assert e.value.status_code == 401
    assert db.statements("last_signed_at") == [], "a key that did not sign is not marked as used"
