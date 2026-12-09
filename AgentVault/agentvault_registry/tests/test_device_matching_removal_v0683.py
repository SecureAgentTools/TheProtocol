"""V0683 83-DW: two guards around the device keys that confirm approvals.

1. A new device is approved with the code it shows, typed on the approving device. The approving screen is never sent
   the code (the pending list leaves it out, and the code is not computable from the challenge's action_ref); a wrong
   code is recorded like a denied attempt, and the last of MATCH_CODE_TRIES refuses the new device.
2. A removal of a live device key that none of the account's enrolled devices confirmed (a code, an account with no
   factor, the maintainer's account recovery) waits 24 hours: announced at once on every channel (a mandatory notice
   type), cancellable by any enrolled device (its fingerprint, never a code, never an API key), carried out by a
   worker, and no first device is enrolled on the account meanwhile. The recovery route refuses an API key and takes
   the admin's own enrolled device. A removal an enrolled device confirmed stays immediate (the controls).

DB-free: the routes run against a recording fake session (tests/test_device_enrolment_d6850.py's shape); each assertion
reads what a route WROTE or refused. BASE (12c6a3c84, 83-PC's tip): approval without a code, the code in the list and in
the action_ref's hash, removals at once, the recovery route on any credential, no cancel route, no worker, no notice
type: every test here but the controls is red there.

3. (section 3, the second pass) A removal prompt is matched like a new device's: the asking screen shows a code and the
   approving device types it; asking again reuses the prompt, and the prompts an account receives are capped per hour. A
   code never approves a prompt only a device answers: it is refused before it is read, and the prompt keeps waiting (no
   code try is spent). A cancel's prompt cannot be denied. The notice mail is sent directly, whatever the notice settings, and carries a single-use link that
   cancels its removal without a session (stored hashed, bound to that removal, valid until it is due). A new credential
   never lands on a row whose removal waits. BASE for section 3: 5ef959c5a, where each of them is red.

4. (section 4) The waiting notice's mail points at its own cancel button, and its text part carries its words as they
   are (the HTML part still escapes). BASE for section 4: 0117e423e.

5. (section 5) No API key declines a prompt only a device answers, and no session declines a removal's prompt (left, it
   expires on its own, like a cancel's); the others keep a session's decline. An account recovery's prompt is matched
   like a removal's. A notice mail that did not go out is counted by outcome and said at warning; a waiting removal's
   mail that went out is recorded on it, and one that did not is sent again by the worker with a fresh link (the old
   link's hash replaced) while the removal waits, the wait between tries doubling; a registry that sends no mail at all
   tries nothing, and the relay posture's gap is named in the operator docs. The mail link's route is held per address
   and its audit row names the address. A push and feed notice that did not go is said at warning. A cancel that meets
   the removal's time names the devices it kept and the ones already taken. BASE for section 5: a089184e7.

6. (section 6) A waiting removal's mail, the first one and each one sent again, reads its removal again right before it
   goes: a removal cancelled or carried out meanwhile, or one whose link a newer mail replaced, is not mailed, and the
   mail names every device the removal holds. The worker writes a new link only on rows it holds, every unmailed row of
   the removal or none (it never waits for a row another act holds), sends nothing again in the last minutes before the
   due time, names that time in the title, and leaves the mails it sends running instead of waiting for them. A link a
   newer mail replaced says its removal still waits. An account recovery's prompts are capped per hour like a
   removal's, and the recovery records the reason its prompt was approved with. A cancel takes only what still waits,
   and one asked once the removal is due asks no device. BASE for section 6: f349fd167 (the order's base) and
   39efdda7c, where every test of it but the control is red.

7. (section 7) Every notice of a removal counts every device it names: a device without a label is named as the console
   names it ("a device with no name"), past three names "and N more" counts every device not named, and the sentence's
   verb follows the count. The mail link's answer names such a device the same way. BASE for section 7: 84012a011,
   where every test of it but the control is red.
"""
import asyncio
import base64
import datetime as dt
import hashlib
import json
import re
import types

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

from agentvault_registry import models, security
from agentvault_registry.routers import device_push as DP
from agentvault_registry.routers import liability as L
from agentvault_registry.services import device_enrollment as de
from agentvault_registry.services import stepup

from agentvault_registry.services import device_removal as _removal_module

REAL_ANNOUNCE = _removal_module.announce            # the module's own notices (the quiet fixture silences them)
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
DEV = types.SimpleNamespace(id=42, email="v0683dw@example.test", name="D", two_fa_enabled=True,
                            totp_secret="JBSWY3DPEHPK3PXP", is_admin=False)
ADMIN = types.SimpleNamespace(id=1, email="admin@example.test", name="A", two_fa_enabled=True,
                              totp_secret="JBSWY3DPEHPK3PXP", is_admin=True)
REQ = types.SimpleNamespace(url=types.SimpleNamespace(hostname="localhost"), headers={})
ENROL_WRITES = ("INSERT INTO device_push_registrations", "UPDATE device_push_registrations SET webauthn_credential_id")
REVOKE_NOW = "SET key_revoked_at = now()"
REMOVAL_MARK = "'{removal}'"


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def now():
    return dt.datetime.now(dt.timezone.utc)


def run(coro):
    return asyncio.run(coro)


def status_of(answer):
    return getattr(answer, "status_code", 200)


def body_of(answer):
    return json.loads(answer.body) if hasattr(answer, "body") else answer


class Result:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.rowcount = len(self.rows)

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
        self.on("SET status = 'consumed'", self._move("issued", "consumed"))
        self.on("SET status='spent'", self._move("approved", "spent"))
        self.on("SET status='approved'", self._move("pending", "approved", note=True))
        self.on("SET status='denied'", self._move("pending", "denied"))
        self.on("FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND challenge_hash",
                lambda s, p: [o for o in self.added if isinstance(o, models.LiabilityChallenge)
                              and o.status == "issued" and o.challenge_hash == p.get("h")])
        self.on("SELECT count(*) FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND created_at",
                lambda s, p: [(0,)])
        self.on("UPDATE liability_challenges SET status = 'expired', resolved_at = now() WHERE id = :c",
                self._move("issued", "expired"))

    def _move(self, frm, to, note=False):
        def fn(s, p):
            hit = [o for o in self.added if isinstance(o, models.LiabilityChallenge) and o.id == p.get("c")
                   and o.status == frm]
            for o in hit:
                o.status = to
                if note:
                    o.method, o.device_id = p.get("me"), p.get("dv")
            return [(o.id,) for o in hit]
        return fn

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

    def wrote(self, *fragments):
        return [s for s, _ in self.sql if any(f in s for f in fragments)]

    def params_of(self, fragment):
        return [p for s, p in self.sql if fragment in s]

    def challenges(self, action_type):
        return [o for o in self.added if isinstance(o, models.LiabilityChallenge) and o.action_type == action_type]


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No audit DB, no phone, no push; a code of 123456 is current; an account with a code and no device."""
    async def _nothing(*a, **k):
        return None

    async def _factors(db, dev):
        return {"totp": True, "device": False, "any": True}

    async def _verify(dev, code):
        return (code or "").strip() == "123456"

    async def _posture(db, ch):
        return "swift", {}, None

    monkeypatch.setattr(L, "log_liability_action", _nothing)
    monkeypatch.setattr(L, "_cue", _nothing)
    monkeypatch.setattr(L, "_posture_for_challenge", _posture)
    monkeypatch.setattr(L.liab, "verify_totp_for_dev", lambda dev, code: (code or "").strip() == "123456")
    monkeypatch.setattr(stepup, "available_factors", _factors)
    monkeypatch.setattr(stepup, "verify_totp", _verify)
    import agentvault_registry.services.governance_presence as gp
    monkeypatch.setattr(gp, "announce_challenge", _nothing)
    import agentvault_registry.services.admin_audit as aa
    monkeypatch.setattr(aa, "log_liability_action", _nothing)
    monkeypatch.setattr(de, "tell_the_account", lambda *a, **k: None, raising=False)
    try:
        from agentvault_registry.services import device_removal as dr
        monkeypatch.setattr(dr, "log_liability_action", _nothing)
        monkeypatch.setattr(dr, "announce", lambda *a, **k: None)
    except ImportError:   # the base has no such module
        pass
    yield


def with_device(monkeypatch, device=True, totp=True):
    async def _factors(db, dev):
        return {"totp": totp, "device": device, "any": device or totp}
    monkeypatch.setattr(stepup, "available_factors", _factors)


def announced(monkeypatch):
    """Records each notice the removal module sends (title, message, status); none on the base, which has no module."""
    sent = []
    try:
        from agentvault_registry.services import device_removal as dr
    except ImportError:
        return sent
    monkeypatch.setattr(dr, "announce", lambda dev_id, **k: sent.append({"dev": dev_id, **k}))
    return sent


def credential(challenge_b64u, *, cred=b"v0683-dw-credential-01"):
    """A registration response a platform authenticator would send (attestation "none", user verified)."""
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_numbers()
    cose = (bytes([0xA5, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01, 0x21, 0x58, 0x20]) + pub.x.to_bytes(32, "big")
            + bytes([0x22, 0x58, 0x20]) + pub.y.to_bytes(32, "big"))
    auth = (hashlib.sha256(b"localhost").digest() + bytes([0x45]) + (0).to_bytes(4, "big") + bytes(16)
            + len(cred).to_bytes(2, "big") + cred + cose)
    att = (b"\xa3" + b"\x63fmt" + b"\x64none" + b"\x67attStmt" + b"\xa0" + b"\x68authData" + b"\x59"
           + len(auth).to_bytes(2, "big") + auth)
    cdj = json.dumps({"type": "webauthn.create", "challenge": challenge_b64u, "origin": "http://localhost",
                      "crossOrigin": False}).encode()
    return {"attestation_object": b64u(att), "client_data_json": b64u(cdj)}


def register(db, body, *, confirm=None, dev=DEV, totp=None):
    extra = {**({"confirm_challenge_id": confirm} if confirm else {}), **({"totp_code": totp} if totp else {})}
    return run(L.webauthn_register_self(L.WebAuthnRegisterIn(**body, **extra), REQ, dev=dev, db=db))


def new_device_asks(monkeypatch, db, cred=b"v0683-dw-credential-01"):
    """A new device registers on an account that holds an enrolled one: the challenge it waits on, and its body."""
    with_device(monkeypatch)
    body = credential(run(L.webauthn_options_self(REQ, dev=DEV, db=db))["challenge"], cred=cred)
    answer = register(db, body)
    assert status_of(answer) == 428
    chid = body_of(answer)["step_up"]["challenge_id"]
    return next(o for o in db.challenges("device_add") if o.id == chid), body, body_of(answer)


def approve(db, chid, **body):
    return run(L.approve_challenge(chid, L.ChallengeApproveIn(**body), REQ, dev=DEV, db=db))


def signed(monkeypatch, db, row_id=5):
    """An enrolled device's fingerprint on the approval (the assertion is taken as verified: services.webauthn's own
    tests check it); returns the approval's body fields."""
    from agentvault_registry.services import webauthn as wa
    monkeypatch.setattr(wa, "verify_assertion", lambda **k: (True, None, 0))
    db.objects[("DevicePushRegistration", row_id)] = types.SimpleNamespace(
        id=row_id, developer_id=DEV.id, webauthn_public_key="cose", pubkey_jwk=None, key_revoked_at=None,
        label="Pixel", prefs=None, webauthn_sign_count=0)
    return {"device_id": row_id, "credential_id": "cred", "authenticator_data": "a", "client_data_json": "c",
            "signature": "s"}


@pytest.fixture
def api_key():
    t1 = security._PRESENTED_KEY_ID.set(77)
    t2 = security._PRESENTED_KEY_SCOPES.set(["*"])
    yield
    security._PRESENTED_KEY_ID.reset(t1)
    security._PRESENTED_KEY_SCOPES.reset(t2)


# ── 1. number matching ──────────────────────────────────────────────────────────────────────────

def test_the_code_is_one_vector_on_both_sides():
    """The console computes the new device's code itself (services/cockpit/deviceKey.ts, matchCode): one vector pins
    both (the console's test holds the same one)."""
    assert de.match_code("AQID") == "XZH-VS3"
    assert de.match_code("v0683-dw") == "98S-C8P"


def test_the_code_cannot_be_read_off_the_challenge_an_approving_device_is_sent():
    """The approving device is sent the challenge's action_ref, whose tail is a hash of the new device's credential id.
    Derived from the same hash, the code was the tail's first twelve hex characters, spelled in the code's alphabet."""
    cred = b64u(b"v0683-dw-credential-01")
    tail = de.confirm_action_ref("wreg_1", cred).rsplit(":", 1)[-1]
    raw = bytes.fromhex(tail[:12])
    from_tail = "".join(ALPHABET[b % len(ALPHABET)] for b in raw)
    assert de.match_code(cred).replace("-", "") != from_tail


def test_the_pending_list_never_carries_a_new_devices_code(monkeypatch):
    db = FakeDB()
    ch, _body, new_side = new_device_asks(monkeypatch, db)
    assert new_side["step_up"]["facts"]["code"] == de.match_code(b64u(b"v0683-dw-credential-01"))   # the new device's
    db.on("FROM liability_challenges WHERE developer_id=:d AND status='pending'", lambda s, p: [{
        "id": ch.id, "mandate_id": None, "action_type": ch.action_type, "action_ref": ch.action_ref,
        "facts": dict(ch.facts), "challenge_hash": ch.challenge_hash, "created_at": now(), "expires_at": ch.expires_at}])
    listed = run(L.pending_challenges(dev=DEV, db=db))["challenges"]
    assert len(listed) == 1
    assert "code" not in listed[0]["facts"], "the approving screen is sent the code"
    assert listed[0].get("match_code_required") is True


def test_an_approval_without_the_code_is_refused_and_spends_no_try(monkeypatch):
    db = FakeDB()
    ch, _b, _n = new_device_asks(monkeypatch, db)
    with pytest.raises(HTTPException) as e:
        approve(db, ch.id, **signed(monkeypatch, db))
    assert e.value.status_code == 403 and e.value.detail["error"] == "match_code_required"
    assert ch.status == "pending" and not db.wrote("SET status='approved'")


def test_a_wrong_code_is_refused_and_recorded_and_the_last_try_refuses_the_new_device(monkeypatch):
    misses = {}

    async def _count(chid):
        misses[chid] = misses.get(chid, 0) + 1
        return misses[chid]
    monkeypatch.setattr(de, "_code_misses", _count)
    import agentvault_registry.services.admin_audit as aa
    records = []

    async def _log(db, **k):
        records.append(k)
    monkeypatch.setattr(aa, "log_liability_action", _log)
    db = FakeDB()
    ch, body, _n = new_device_asks(monkeypatch, db)
    device = signed(monkeypatch, db)
    left = []
    for _ in range(de.MATCH_CODE_TRIES - 1):
        with pytest.raises(HTTPException) as e:
            approve(db, ch.id, **device, match_code="AAA-AAA")
        assert e.value.status_code == 403 and e.value.detail["error"] == "match_code_mismatch"
        left.append(e.value.detail["tries_left"])
        assert ch.status == "pending"
    assert left == list(range(de.MATCH_CODE_TRIES - 1, 0, -1))
    assert [r["details"]["reason"] for r in records] == ["code_mismatch"] * (de.MATCH_CODE_TRIES - 1)
    assert all(r["action"] == "challenge_denied" and r["outcome"] == "denied" for r in records)
    with pytest.raises(HTTPException) as e:
        approve(db, ch.id, **device, match_code="AAA-AAA")
    assert e.value.detail["error"] == "match_code_refused" and ch.status == "denied"
    assert not db.wrote("SET status='approved'")
    with pytest.raises(HTTPException) as refused:          # the new device's next try ends there
        register(db, body, confirm=ch.id)
    assert refused.value.status_code == 403
    assert not db.wrote(*ENROL_WRITES)


def test_a_wrong_code_that_cannot_be_counted_is_the_last_try(monkeypatch):
    async def _uncounted(chid):
        return None
    monkeypatch.setattr(de, "_code_misses", _uncounted)
    db = FakeDB()
    ch, _b, _n = new_device_asks(monkeypatch, db)
    with pytest.raises(HTTPException) as e:
        approve(db, ch.id, **signed(monkeypatch, db), match_code="AAA-AAA")
    assert e.value.detail["error"] == "match_code_refused" and ch.status == "denied"


def test_control_the_right_code_approves(monkeypatch):
    db = FakeDB()
    ch, _b, _n = new_device_asks(monkeypatch, db)
    typed = de.match_code(b64u(b"v0683-dw-credential-01")).lower().replace("-", " ")   # as a person might type it
    answer = approve(db, ch.id, **signed(monkeypatch, db), match_code=typed)
    assert answer["status"] == "approved" and ch.status == "approved" and ch.method == "webauthn_uv"


def test_control_other_decisions_take_no_code(monkeypatch):
    db = FakeDB()
    with_device(monkeypatch)
    ch = run(stepup.mint_challenge(db, DEV, action_type="agent_credential_reset", action_ref="agent:x",
                                   facts={"action": "Reset an agent's credentials"}))
    assert approve(db, ch.id, totp_code="123456")["status"] == "approved"


# ── 2. the removal wait ─────────────────────────────────────────────────────────────────────────

def phone(row_id=3, revoked=False, label="Chrome on Android"):
    return types.SimpleNamespace(id=row_id, developer_id=DEV.id, webauthn_public_key="cose", pubkey_jwk=None,
                                 key_revoked_at=now() if revoked else None, label=label, prefs=None)


def marks(db, ids=(3,)):
    """The fake session answers the removal's mark as the database would: these rows were marked."""
    db.on(REMOVAL_MARK, lambda s, p: [(i,) for i in ids])


def test_a_removal_confirmed_by_a_code_waits_and_is_announced(monkeypatch):
    sent = announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    marks(db)
    db.objects[("DevicePushRegistration", 3)] = phone()
    answer = run(L.revoke_device_key(device_id=3, body=L.KeyRevokeIn(totp_code="123456"), dev=DEV, db=db))
    assert status_of(answer) == 202 and body_of(answer)["scheduled"] is True
    assert not db.wrote(REVOKE_NOW), "the key went at once"
    removal = json.loads(db.params_of(REMOVAL_MARK)[0]["r"])
    assert removal["kind"] == "revoke_key" and removal["via"] == "totp"
    due = dt.datetime.strptime(removal["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    asked = dt.datetime.strptime(removal["requested_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    assert due - asked == dt.timedelta(hours=24)
    assert [m["status"] for m in sent] == ["waiting"] and "24 hours" in sent[0]["title"]
    assert "Chrome on Android" in sent[0]["message"] and "Cancel" in sent[0]["message"]


def test_removing_a_device_row_by_code_waits(monkeypatch):
    sent = announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    marks(db)
    db.on("SELECT id, developer_id, label, webauthn_public_key", lambda s, p: [phone()])
    answer = run(DP.unregister_device(device_id=3, proof=de.StepUpProofIn(totp_code="123456"), current=DEV, db=db))
    assert status_of(answer) == 202
    assert all("key_revoked_at IS NULL" in s for s in db.wrote("DELETE FROM device_push_registrations")), \
        "the live row was deleted at once"
    assert json.loads(db.params_of(REMOVAL_MARK)[0]["r"])["kind"] == "delete"
    assert [m["status"] for m in sent] == ["waiting"]


PROMPT_CLOSE = "UPDATE liability_challenges SET status = 'expired', resolved_at = now() WHERE developer_id = :d"


def test_a_removal_a_code_decided_takes_its_device_prompt_off_the_queues(monkeypatch):
    """The first ask (no code yet) puts a prompt on every enrolled device's queue; answered with a code instead, the
    removal waits, and that prompt leaves the queues: denying it there could otherwise read as stopping a removal that
    only a cancel stops."""
    announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    marks(db)
    db.objects[("DevicePushRegistration", 3)] = phone()

    def close(s, p):
        hit = [o for o in db.added if isinstance(o, models.LiabilityChallenge) and o.developer_id == p.get("d")
               and o.action_type == p.get("a") and o.action_ref in (p.get("refs") or []) and o.status == "pending"]
        for o in hit:
            o.status = "expired"
        return [(o.id,) for o in hit]
    db.on(PROMPT_CLOSE, close)
    first = run(L.revoke_device_key(device_id=3, body=L.KeyRevokeIn(), dev=DEV, db=db))
    assert status_of(first) == 428
    asked = db.challenges(de.REMOVE_ACTION)
    assert [(c.action_ref, c.status) for c in asked] == [("device:3", "pending")]
    done = run(L.revoke_device_key(device_id=3, body=L.KeyRevokeIn(totp_code="123456"), dev=DEV, db=db))
    assert status_of(done) == 202 and body_of(done)["scheduled"] is True
    assert asked[0].status == "expired", "the device prompt for a removal that now waits is still on the queues"


def test_a_removal_with_no_factor_to_give_waits(monkeypatch):
    announced(monkeypatch)
    with_device(monkeypatch, device=False, totp=False)
    db = FakeDB()
    marks(db)
    db.objects[("DevicePushRegistration", 3)] = phone()
    answer = run(L.revoke_device_key(device_id=3, dev=DEV, db=db))
    assert status_of(answer) == 202 and not db.wrote(REVOKE_NOW)
    assert json.loads(db.params_of(REMOVAL_MARK)[0]["r"])["via"] == "none"


def device_confirmed(monkeypatch, db, action_ref="device:3"):
    """The removal's first try answers 428; an enrolled device approves the challenge with its fingerprint."""
    ch = run(stepup.mint_challenge(db, DEV, action_type=de.REMOVE_ACTION, action_ref=action_ref, facts={"a": 1}))
    ch.status, ch.method = "approved", "webauthn_uv"
    return ch.id


def test_control_a_removal_an_enrolled_device_confirms_happens_at_once(monkeypatch):
    sent = announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    db.objects[("DevicePushRegistration", 3)] = phone()
    chid = device_confirmed(monkeypatch, db)
    answer = run(L.revoke_device_key(device_id=3, body=L.KeyRevokeIn(challenge_id=chid), dev=DEV, db=db))
    assert status_of(answer) == 200 and body_of(answer)["key_revoked"] is True
    assert db.wrote(REVOKE_NOW) and not db.wrote(REMOVAL_MARK) and not sent


def test_a_removal_confirmed_by_a_challenge_answered_with_a_code_waits(monkeypatch):
    announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    marks(db)
    db.objects[("DevicePushRegistration", 3)] = phone()
    ch = run(stepup.mint_challenge(db, DEV, action_type=de.REMOVE_ACTION, action_ref="device:3", facts={"a": 1}))
    ch.status, ch.method = "approved", "totp"
    answer = run(L.revoke_device_key(device_id=3, body=L.KeyRevokeIn(challenge_id=ch.id), dev=DEV, db=db))
    assert status_of(answer) == 202 and not db.wrote(REVOKE_NOW)


def test_control_removing_a_device_row_an_enrolled_device_confirms_happens_at_once(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    db.on("SELECT id, developer_id, label, webauthn_public_key", lambda s, p: [phone()])
    db.on("DELETE FROM device_push_registrations WHERE id = :i AND developer_id = :dev RETURNING id, prefs",
          lambda s, p: [types.SimpleNamespace(id=3, prefs=None)])
    chid = device_confirmed(monkeypatch, db)
    answer = run(DP.unregister_device(device_id=3, proof=de.StepUpProofIn(challenge_id=chid), current=DEV, db=db))
    assert status_of(answer) == 200 and not db.wrote(REMOVAL_MARK)


# ── cancelling ──────────────────────────────────────────────────────────────────────────────────

WAITING = {"id": "drm_0123456789abcdef", "kind": "revoke_key", "via": "totp", "by": 42,
           "requested_at": "2099-12-06T10:00:00Z", "due_at": "2099-12-07T10:00:00Z"}   # a removal still waiting


def waiting_rows(db, removal=WAITING):
    db.on("AND (prefs -> 'removal') IS NOT NULL ORDER BY id",
          lambda s, p: [(3, "Chrome on Android", json.dumps({"form": "phone", "removal": removal}))])


def cancel(db, rid=WAITING["id"], challenge_id=None):
    return run(L.cancel_device_removal(rid, L.RemovalCancelIn(challenge_id=challenge_id), dev=DEV, db=db))


def test_an_enrolled_device_cancels_a_waiting_removal(monkeypatch):
    sent = announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    waiting_rows(db)
    db.on("SET prefs = prefs - 'removal' WHERE developer_id = :d", lambda s, p: [(3, "Chrome on Android")])
    first = cancel(db)
    assert status_of(first) == 428 and body_of(first)["step_up"]["methods"] == ["device"]
    ch = db.challenges("device_removal.cancel")[0]
    ch.status, ch.method = "approved", "webauthn_uv"
    done = cancel(db, challenge_id=ch.id)
    assert status_of(done) == 200 and body_of(done)["cancelled"] is True
    assert db.params_of("SET prefs = prefs - 'removal' WHERE developer_id = :d")[0]["r"] == WAITING["id"]
    assert [m["status"] for m in sent] == ["cancelled"]


def test_a_code_does_not_cancel_a_removal(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    waiting_rows(db)
    cancel(db)
    ch = db.challenges("device_removal.cancel")[0]
    ch.status, ch.method = "approved", "totp"
    answer = cancel(db, challenge_id=ch.id)
    assert status_of(answer) == 428 and "fingerprint" in body_of(answer)["step_up"]["reason"]
    assert ch.status == "approved", "a refused answer is not spent"
    assert not db.wrote("SET prefs = prefs - 'removal'")


def test_cancelling_refuses_an_api_key(monkeypatch, api_key):
    with_device(monkeypatch)
    db = FakeDB()
    waiting_rows(db)
    with pytest.raises(HTTPException) as e:
        cancel(db)
    assert e.value.status_code == 403 and not db.wrote("SET prefs = prefs - 'removal'")


def test_an_account_without_an_enrolled_device_cannot_cancel(monkeypatch):
    with_device(monkeypatch, device=False)
    db = FakeDB()
    waiting_rows(db)
    with pytest.raises(HTTPException) as e:
        cancel(db)
    assert e.value.status_code == 403 and not db.challenges("device_removal.cancel")


# ── the maintainer's account recovery ───────────────────────────────────────────────────────────

def recover(db, challenge_id=None):
    return run(L.admin_revoke_device_keys(42, L.DeviceKeysRecoveryIn(reason="verified by phone call, ticket 99",
                                                                     challenge_id=challenge_id), admin=ADMIN, db=db))


def test_the_recovery_route_refuses_an_api_key(monkeypatch, api_key):
    with_device(monkeypatch)
    db = FakeDB()
    with pytest.raises(HTTPException) as e:
        recover(db)
    assert e.value.status_code == 403 and not db.wrote("UPDATE device_push_registrations")


def test_the_recovery_route_takes_the_admins_own_device(monkeypatch):
    with_device(monkeypatch, device=False, totp=True)       # the admin holds a code, and no enrolled device
    db = FakeDB()
    with pytest.raises(HTTPException) as e:
        recover(db)
    assert e.value.status_code == 403 and not db.wrote("UPDATE device_push_registrations")


def test_the_recovery_route_waits_and_tells_the_account(monkeypatch):
    sent = announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    marks(db, ids=(3, 5))
    db.on("SELECT id, label FROM device_push_registrations WHERE developer_id = :d",
          lambda s, p: [(3, "Chrome on Android"), (5, None)])
    first = recover(db)
    assert status_of(first) == 428 and not db.wrote(REMOVAL_MARK)
    ch = db.challenges("device_keys.recovery")[0]
    assert ch.developer_id == ADMIN.id, "the admin's own presence"
    ch.status, ch.method = "approved", "webauthn_uv"
    done = recover(db, challenge_id=ch.id)
    assert status_of(done) == 202 and body_of(done)["devices"] == [3, 5]
    assert not db.wrote(REVOKE_NOW)
    removal = json.loads(db.params_of(REMOVAL_MARK)[0]["r"])
    assert removal["via"] == "admin" and removal["by"] == ADMIN.id and removal["reason"].startswith("verified")
    assert [(m["dev"], m["status"]) for m in sent] == [(42, "waiting")]


def test_a_first_device_waits_for_a_removal_to_complete(monkeypatch):
    with_device(monkeypatch, device=False, totp=True)
    db = FakeDB()
    waiting_rows(db, {**WAITING, "via": "admin"})
    body = credential(run(L.webauthn_options_self(REQ, dev=DEV, db=db))["challenge"])
    with pytest.raises(HTTPException) as e:
        register(db, body, totp="123456")
    assert e.value.status_code == 409 and e.value.detail["error"] == "device_removal_waiting"
    assert e.value.detail["due_at"] == WAITING["due_at"]
    assert not db.wrote(*ENROL_WRITES)


def test_control_a_first_device_enrols_with_no_removal_waiting(monkeypatch):
    with_device(monkeypatch, device=False, totp=True)
    db = FakeDB()
    body = credential(run(L.webauthn_options_self(REQ, dev=DEV, db=db))["challenge"])
    assert status_of(register(db, body, totp="123456")) == 200


# ── the worker and the notice ───────────────────────────────────────────────────────────────────

def test_the_worker_carries_out_a_due_removal(monkeypatch):
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    due = [(3, 42, "Chrome on Android", json.dumps({"removal": {**WAITING, "due_at": "2026-12-01T00:00:00Z"}})),
           (5, 42, None, {"paired_api_key_id": 9,
                          "removal": {**WAITING, "id": "drm_ffff", "kind": "delete", "due_at": "2026-12-01T00:00:00Z"}})]
    db.on("FOR UPDATE SKIP LOCKED", lambda s, p: due)
    db.on("DELETE FROM device_push_registrations WHERE id = :i RETURNING prefs",
          lambda s, p: [('{"paired_api_key_id": 9}',)])
    db.on("UPDATE developer_api_keys SET is_active = FALSE", lambda s, p: [(9,)])
    done = run(dr.carry_out_due(db))
    assert [(d["device_id"], d["kind"]) for d in done] == [(3, "revoke_key"), (5, "delete")]
    revoked = db.wrote("SET key_revoked_at = COALESCE(key_revoked_at, now())")
    assert len(revoked) == 1 and "prefs - 'removal'" in revoked[0]
    assert db.params_of("DELETE FROM device_push_registrations WHERE id = :i")[0]["i"] == 5
    assert db.params_of("UPDATE developer_api_keys SET is_active = FALSE")[0]["k"] == 9


def test_the_worker_sweeps_only_what_is_due():
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    run(dr.carry_out_due(db))
    sweep = db.wrote("FOR UPDATE SKIP LOCKED")[0]
    assert "<= now()" in sweep and "'removal'" in sweep


def test_the_removal_notice_reaches_every_channel_whatever_the_settings():
    from agentvault_registry.services.notification_catalog import CATALOG, CHANNELS
    from agentvault_registry.services import notification_prefs as npf
    t = next((t for t in CATALOG if t.key == "security.device_removal"), None)
    assert t is not None and t.mandatory and t.severity == "critical"
    assert all(t.default_enabled.get(c) for c in CHANNELS)
    ctx = npf.DevCtx(dev_id=42, notification_prefs={"types": {"security.device_removal": {c: False for c in CHANNELS}},
                                                          "quiet_hours_start": 0, "quiet_hours_end": 23})
    assert all(npf.decide(t, c, ctx=ctx, device_prefs={"muted": True}, amount=None, now_hour=3)[0] for c in CHANNELS)



def test_every_language_names_the_removal_notice():
    """The settings row and the notification history name a type by notifCatalog.<key with underscores>; each bundle
    carries the new type's label and description (the console falls back to English, but the bundles stay complete)."""
    import pathlib
    locales = pathlib.Path(models.__file__).parent / "static/new_registry_frontend/src/i18n/locales"
    names = sorted(p.stem for p in locales.glob("*.json"))
    assert {"en", "de", "es", "fr", "pt", "ru", "ja", "ko", "zh"} <= set(names), names
    for loc in names:
        entry = json.loads((locales / f"{loc}.json").read_text(encoding="utf-8")).get("notifCatalog", {}).get(
            "security_device_removal") or {}
        assert entry.get("label") and entry.get("desc"), loc

# ── what a client cannot do, and a prompt asked twice ───────────────────────────────────────────

def test_a_client_cannot_write_a_removal_into_its_device_row(monkeypatch):
    """A push registration carries the client's prefs into a NEW row. A removal written there would be read as the
    server's (the list, the first-device guard, the worker), so the server's keys are stripped from what a client sends."""
    import agentvault_registry.background_tasks.push_notify as pn

    async def _nothing(*a, **k):
        return None
    monkeypatch.setattr(pn, "notify", _nothing, raising=False)
    db = FakeDB()
    db.on("INSERT INTO device_push_registrations (developer_id, platform, rail, target, label, enabled, prefs)",
          lambda s, p: [types.SimpleNamespace(id=9, created_at=now(), last_seen_at=now())])
    from agentvault_registry import schemas
    forged = {"form": "phone", "removal": {**WAITING, "due_at": "not a time"}}
    run(DP.register_device(schemas.DevicePushRegisterIn(platform="android", rail="ntfy", target="v0683-dw-topic",
                                                        prefs=forged), current=DEV, db=db))
    stored = json.loads(db.params_of("INSERT INTO device_push_registrations (developer_id, platform, rail")[0]["prefs"])
    assert "removal" not in stored and stored.get("form") == "phone"


def test_the_worker_sweep_cannot_be_stalled_by_one_malformed_time():
    """One row whose time is not in the server's shape must not make the sweep's cast fail for every row."""
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    run(dr.carry_out_due(db))
    sweep = db.wrote("FOR UPDATE SKIP LOCKED")[0]
    assert "CASE WHEN" in sweep and "~ '^[0-9]{4}" in sweep


def test_asking_again_before_an_answer_reuses_the_waiting_prompt(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    waiting_rows(db)
    db.on("FROM liability_challenges WHERE liability_challenges.developer_id",
          lambda s, p: [o for o in db.challenges("device_removal.cancel") if o.status == "pending"])
    first = body_of(cancel(db))["step_up"]["challenge_id"]
    again = body_of(cancel(db))["step_up"]["challenge_id"]
    assert again == first and len(db.challenges("device_removal.cancel")) == 1


# ── 3. removal prompts matched, codes kept off device prompts, the cancel prompt, the notice mail and its link ─────────

DEVICE_ONLY = ["chat.approval", "device_add", "device_key_remove", "device_keys.recovery", "device_removal.cancel",
               "funds_hold.escalate", "funds_hold.release"]


def counted(monkeypatch):
    """A wrong typed code is counted (Redis in the service) here in a dict; returns the per-challenge counts."""
    misses = {}

    async def _count(chid):
        misses[chid] = misses.get(chid, 0) + 1
        return misses[chid]
    monkeypatch.setattr(de, "_code_misses", _count)
    return misses


def asks_removal(monkeypatch, db, **proof):
    """This account's screen asks to revoke device 3's key (an enrolled device and a code on the account)."""
    with_device(monkeypatch)
    db.objects[("DevicePushRegistration", 3)] = phone()
    return run(L.revoke_device_key(device_id=3, body=L.KeyRevokeIn(**proof), dev=DEV, db=db))


def pending_rows(db, action_type):
    db.on("FROM liability_challenges WHERE liability_challenges.developer_id",
          lambda s, p: [o for o in db.challenges(action_type) if o.status == "pending"])


def listed(db, ch):
    db.on("FROM liability_challenges WHERE developer_id=:d AND status='pending'", lambda s, p: [{
        "id": ch.id, "mandate_id": None, "action_type": ch.action_type, "action_ref": ch.action_ref,
        "facts": dict(ch.facts), "challenge_hash": ch.challenge_hash, "created_at": now(), "expires_at": ch.expires_at}])
    return run(L.pending_challenges(dev=DEV, db=db))["challenges"]


def test_the_device_only_prompts_are_the_ones_this_section_names():
    assert sorted(stepup.DEVICE_ONLY_ACTIONS) == DEVICE_ONLY


@pytest.mark.parametrize("action_type", DEVICE_ONLY)
def test_a_code_never_approves_a_prompt_only_a_device_answers(monkeypatch, action_type):
    with_device(monkeypatch)
    misses = counted(monkeypatch)
    db = FakeDB()
    ch = run(stepup.mint_challenge(db, DEV, action_type=action_type, action_ref="x:1",
                                   facts={"action": "a", "code": "ABC-DEF"}))
    with pytest.raises(HTTPException) as e:
        approve(db, ch.id, totp_code="123456", match_code="ABC-DEF")
    assert e.value.status_code == 403 and isinstance(e.value.detail, dict), e.value.detail
    assert e.value.detail["error"] == "device_required"
    assert ch.status == "pending", "a code answered a prompt only a device answers"
    assert not db.wrote("SET status='approved'", "SET status='denied'") and not misses


def test_control_a_device_still_approves_a_device_only_prompt(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    ch = run(stepup.mint_challenge(db, DEV, action_type="chat.approval", action_ref="x:1", facts={"action": "a"}))
    assert approve(db, ch.id, **signed(monkeypatch, db))["method"] == "webauthn_uv"


def test_the_prompt_of_a_cancel_is_never_denied(monkeypatch):
    """A cancel's prompt is the devices' to approve or to let expire: no session of the account declines it."""
    with_device(monkeypatch)
    db = FakeDB()
    waiting_rows(db)
    cancel(db)
    ch = db.challenges("device_removal.cancel")[0]
    with pytest.raises(HTTPException) as e:
        run(L.deny_challenge(ch.id, None, dev=DEV, db=db))
    assert e.value.status_code == 409 and isinstance(e.value.detail, dict) and e.value.detail["error"] == "not_deniable"
    assert ch.status == "pending" and not db.wrote("SET status='denied'")


def test_control_any_other_prompt_is_denied_as_before(monkeypatch):
    """A session still declines a device-only prompt other than a cancel's or a removal's (section 5): an owner says no
    to a new device they are not adding."""
    with_device(monkeypatch)
    db = FakeDB()
    ch = run(stepup.mint_challenge(db, DEV, action_type=de.CONFIRM_ACTION, action_ref="device_add:1", facts={"a": 1}))
    assert run(L.deny_challenge(ch.id, None, dev=DEV, db=db))["status"] == "denied" and ch.status == "denied"


def test_a_removal_prompt_carries_a_code_for_the_asking_screen_only(monkeypatch):
    db = FakeDB()
    first = asks_removal(monkeypatch, db)
    assert status_of(first) == 428
    code = body_of(first)["step_up"]["facts"].get("code")
    assert code and re.fullmatch(r"[%s]{3}-[%s]{3}" % (ALPHABET, ALPHABET), code), code
    ch = db.challenges(de.REMOVE_ACTION)[0]
    rows = listed(db, ch)
    assert "code" not in rows[0]["facts"], "the approving screen is sent the removal's code"
    assert rows[0].get("match_code_required") is True and rows[0].get("methods") == ["device"]


def test_a_removal_prompt_is_approved_only_with_the_code_the_asking_screen_shows(monkeypatch):
    counted(monkeypatch)
    db = FakeDB()
    code = body_of(asks_removal(monkeypatch, db))["step_up"]["facts"]["code"]
    ch = db.challenges(de.REMOVE_ACTION)[0]
    device = signed(monkeypatch, db)
    with pytest.raises(HTTPException) as e:
        approve(db, ch.id, **device)
    assert e.value.detail["error"] == "match_code_required" and ch.status == "pending"
    with pytest.raises(HTTPException) as e:
        approve(db, ch.id, **device, match_code="AAA-AAA" if code != "AAA-AAA" else "BBB-BBB")
    assert e.value.detail["error"] == "match_code_mismatch" and ch.status == "pending"
    assert approve(db, ch.id, **device, match_code=code.lower())["status"] == "approved"
    done = asks_removal(monkeypatch, db, challenge_id=ch.id)
    assert status_of(done) == 200 and body_of(done)["key_revoked"] is True, "a device's approval removes at once"


def test_the_last_wrong_code_refuses_the_removal_prompt(monkeypatch):
    counted(monkeypatch)
    db = FakeDB()
    asks_removal(monkeypatch, db)
    ch = db.challenges(de.REMOVE_ACTION)[0]
    device = signed(monkeypatch, db)
    errors = []
    for _ in range(de.MATCH_CODE_TRIES):
        with pytest.raises(HTTPException) as e:
            approve(db, ch.id, **device, match_code="22222")
        errors.append(e.value.detail["error"])
    assert errors[-1] == "match_code_refused" and ch.status == "denied"
    assert "removal" in e.value.detail["message"]


def test_asking_a_removal_again_reuses_its_prompt_and_its_code(monkeypatch):
    db = FakeDB()
    pending_rows(db, de.REMOVE_ACTION)
    first = body_of(asks_removal(monkeypatch, db))["step_up"]
    again = body_of(asks_removal(monkeypatch, db))["step_up"]
    resent = body_of(asks_removal(monkeypatch, db, challenge_id=first["challenge_id"]))["step_up"]
    wrong = body_of(asks_removal(monkeypatch, db, totp_code="000000"))["step_up"]
    stale = body_of(asks_removal(monkeypatch, db, challenge_id="lch_gone"))["step_up"]
    assert {again["challenge_id"], resent["challenge_id"], wrong["challenge_id"], stale["challenge_id"]} == \
        {first["challenge_id"]}
    assert again["facts"]["code"] == first["facts"]["code"]
    assert len(db.challenges(de.REMOVE_ACTION)) == 1, "each ask lit the devices up anew"
    assert "not current" in wrong["reason"]


def test_a_new_removal_prompt_gets_a_new_code(monkeypatch):
    db = FakeDB()
    pending_rows(db, de.REMOVE_ACTION)
    first = body_of(asks_removal(monkeypatch, db))["step_up"]
    db.challenges(de.REMOVE_ACTION)[0].status = "denied"
    second = body_of(asks_removal(monkeypatch, db))["step_up"]
    assert second["challenge_id"] != first["challenge_id"] and second["facts"]["code"] != first["facts"]["code"]


def test_removal_prompts_are_capped_per_hour(monkeypatch):
    db = FakeDB()
    db.on("SELECT count(*) FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND created_at",
          lambda s, p: [(de.PROMPTS_PER_HOUR if p.get("a") == de.REMOVE_ACTION else 0,)])
    with pytest.raises(HTTPException) as e:
        asks_removal(monkeypatch, db)
    assert e.value.status_code == 429 and not db.challenges(de.REMOVE_ACTION)


def test_control_a_capped_account_still_removes_with_its_code(monkeypatch):
    announced(monkeypatch)
    db = FakeDB()
    marks(db)
    db.on("SELECT count(*) FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND created_at",
          lambda s, p: [(de.PROMPTS_PER_HOUR,)])
    assert status_of(asks_removal(monkeypatch, db, totp_code="123456")) == 202


def test_a_new_credential_never_lands_on_a_row_whose_removal_waits(monkeypatch):
    """While a removal waits on a row, a new credential gets a row of its own: the removal, when due, takes only the
    key it was asked to take."""
    db = FakeDB()
    db.on("SELECT id FROM device_push_registrations WHERE developer_id=:d AND enabled",
          lambda s, p: [] if "(prefs -> 'removal') IS NULL" in s else [(3,)])
    ch, body, _n = new_device_asks(monkeypatch, db)
    approve(db, ch.id, **signed(monkeypatch, db), match_code=de.match_code(b64u(b"v0683-dw-credential-01")))
    answer = register(db, body, confirm=ch.id)
    assert status_of(answer) == 200
    assert db.wrote("INSERT INTO device_push_registrations")
    assert not db.wrote("UPDATE device_push_registrations SET webauthn_credential_id"), "the waiting row took the key"


def test_control_a_row_with_no_removal_still_takes_a_new_credential(monkeypatch):
    db = FakeDB()
    db.on("SELECT id FROM device_push_registrations WHERE developer_id=:d AND enabled", lambda s, p: [(3,)])
    ch, body, _n = new_device_asks(monkeypatch, db)
    approve(db, ch.id, **signed(monkeypatch, db), match_code=de.match_code(b64u(b"v0683-dw-credential-01")))
    assert status_of(register(db, body, confirm=ch.id)) == 200
    assert db.wrote("UPDATE device_push_registrations SET webauthn_credential_id")


def test_a_waiting_removal_keeps_only_the_hash_of_its_mail_link():
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    marks(db)
    removal = run(dr.schedule(db, 42, [3], kind="revoke_key", via="totp", actor_id=42))
    stored = json.loads(db.params_of(REMOVAL_MARK)[0]["r"])
    token = removal.get("_link")
    assert token and len(token) >= 40 and token not in json.dumps(stored)
    assert stored.get("cancel_hash") == hashlib.sha256(token.encode()).hexdigest()
    assert not {"_link", "cancel_hash"} & set(dr.public(removal))


def test_no_answer_carries_the_link_or_its_hash(monkeypatch):
    announced(monkeypatch)
    db = FakeDB()
    marks(db)
    answer = asks_removal(monkeypatch, db, totp_code="123456")
    text_of = json.dumps(body_of(answer))
    assert status_of(answer) == 202 and "_link" not in text_of and "cancel_hash" not in text_of


LINK_CANCEL = "WITH hit AS"


def link_request(xff="203.0.113.77, 198.51.100.50"):
    """A request as nginx hands it on: the peer it saw is the LAST element of X-Forwarded-For."""
    from starlette.requests import Request

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    scope = {"type": "http", "method": "POST", "path": "/api/v1/liability/device-removals/cancel-with-link",
             "headers": [(b"x-forwarded-for", xff.encode())], "query_string": b"", "client": ("127.0.0.1", 1234),
             "server": ("localhost", 8000), "scheme": "http"}
    return Request(scope, receive)


def link_cancel(db, token, request=None):
    """The mail link's route, past the rate limiter's decoration (its own test, in section 5, reads the limit)."""
    import inspect
    from starlette.responses import Response
    fn = getattr(L.cancel_device_removal_with_link, "__wrapped__", L.cancel_device_removal_with_link)
    extra = {"request": request or link_request(), "response": Response()} \
        if "request" in inspect.signature(fn).parameters else {}
    return run(fn(body=L.RemovalLinkCancelIn(token=token), db=db, **extra))


def test_the_mail_link_cancels_its_removal_without_a_session(monkeypatch):
    sent = announced(monkeypatch)
    db = FakeDB()
    db.on(LINK_CANCEL, lambda s, p: [(3, 42, "Chrome on Android", "drm_0123456789abcdef")])
    token = "t" * 43
    answer = link_cancel(db, token)
    assert body_of(answer)["cancelled"] is True and body_of(answer)["devices"] == ["Chrome on Android"]
    (stmt, params), = [(s, p) for s, p in db.sql if LINK_CANCEL in s]
    assert params["h"] == hashlib.sha256(token.encode()).hexdigest() and token not in json.dumps(params)
    assert "cancel_hash" in stmt and "> now()" in stmt, "the link is bound to its removal and to the removal's time"
    assert [(m["dev"], m["status"]) for m in sent] == [(42, "cancelled")]


def test_a_spent_or_unknown_link_cancels_nothing(monkeypatch):
    sent = announced(monkeypatch)
    db = FakeDB()
    with pytest.raises(HTTPException) as e:
        link_cancel(db, "u" * 43)
    assert e.value.status_code == 404 and e.value.detail["error"] == "removal_link_spent" and not sent


def _real_notices(monkeypatch, mode, push_on):
    """The removal module's own notices (the fixture silences them), with the rail, the mail and the cue recorded."""
    from agentvault_registry.services import device_removal as real
    import agentvault_registry.background_tasks.push_notify as pn
    import agentvault_registry.email_utils as eu
    from agentvault_registry.config import settings
    monkeypatch.setattr(real, "announce", REAL_ANNOUNCE)
    mails, rail = [], []

    async def _mail(**k):
        mails.append(k)
        return True

    async def _address(dev_id):
        return "owner@example.test"

    async def _notify(type_key, ids, **k):
        rail.append((type_key, list(ids), k))
        return 0
    monkeypatch.setattr(eu, "send_themed_email", _mail)
    monkeypatch.setattr(pn, "notify", _notify)
    monkeypatch.setattr(real, "_account_address", _address, raising=False)
    monkeypatch.setattr(settings, "NOTIFY_V2_MODE", mode, raising=False)
    monkeypatch.setattr(settings, "PUSH_NOTIFY_ENABLED", push_on, raising=False)
    try:
        from agentvault_registry.routers import websocket as ws

        async def _cue(*a, **k):
            return None
        monkeypatch.setattr(ws.manager, "broadcast", _cue)
    except Exception:  # noqa: BLE001
        pass

    async def _still(dev_id, removal_id, link):
        # the removal read again before its mail: still waiting on its device, under the link the tests send
        return [{"device_id": 3, "label": "Chrome on Android", "current": True}]
    monkeypatch.setattr(real, "_still_waiting", _still, raising=False)
    return real, mails, rail


@pytest.mark.parametrize("mode,push_on", [("off", True), ("shadow", True), ("on", False), ("on", True)])
def test_the_waiting_notice_mails_its_cancel_link_whatever_the_notice_settings(monkeypatch, mode, push_on):
    dr, mails, rail = _real_notices(monkeypatch, mode, push_on)

    async def go():
        dr.announce_waiting(42, {"id": "drm_1", "kind": "revoke_key", "via": "totp", "_link": "TOKEN-v0683",
                                 "due_at": "2026-12-07T10:00:00Z"}, ["Chrome on Android"])
        for _ in range(20):
            await asyncio.sleep(0)
    run(go())
    assert len(mails) == 1, mails
    m = mails[0]
    assert m["recipients"] == ["owner@example.test"] and m.get("theme") == "sovereign"
    assert m["template"] == "device_removal_notice"
    link = m["context"].get("cta_url") or ""
    assert "#/device-removal/cancel?token=TOKEN-v0683" in link, link
    assert "Chrome on Android" in json.dumps(m["context"])
    assert [r[0] for r in rail] == ["security.device_removal"], "the push and the feed still go through the rail"



# 4. (section 4, the walk's mail) The waiting notice's mail says its own sentence: it points at the cancel button below
#    it, where the push and the feed name the mail. Its text part is plain text: a device label or a sentence goes as
#    it is (the mail environment escapes every .j2, so "notice's" read "notice&#39;s"), while the HTML part still
#    escapes. BASE for section 4: 0117e423e, where both are red.

def test_the_waiting_mail_points_at_its_own_cancel_button(monkeypatch):
    dr, mails, rail = _real_notices(monkeypatch, "on", True)

    async def go():
        dr.announce_waiting(42, {"id": "drm_1", "kind": "delete", "via": "totp", "_link": "TOKEN-v0683",
                                 "due_at": "2026-12-07T10:00:00Z"}, ["Chrome on Android"])
        for _ in range(20):
            await asyncio.sleep(0)
    run(go())
    body = mails[0]["context"]["body_text"]
    assert "Cancel it below, or on one of your enrolled devices" in body, body
    assert "this notice's mail" not in body, "the mail does not send its reader to itself"
    pushed = rail[0][2]["message"]
    assert "with the button in this notice's mail" in pushed, "the push and the feed name the mail"


def test_control_a_waiting_mail_without_a_link_points_at_the_devices_only(monkeypatch):
    dr, mails, _rail = _real_notices(monkeypatch, "on", True)

    async def go():
        dr.announce_waiting(42, {"id": "drm_1", "kind": "delete", "via": "totp", "due_at": "2026-12-07T10:00:00Z"},
                            ["Chrome on Android"])
        for _ in range(20):
            await asyncio.sleep(0)
    run(go())
    body = mails[0]["context"]["body_text"]
    assert "below" not in body and body.endswith("Cancel it on one of your enrolled devices: Pocket, Approvals."), body


def _notice_parts(label):
    import agentvault_registry.email_utils as eu
    ctx = {"headline_text": "A device removal waits 24 hours",
           "body_text": f"{label} stops confirming actions for you. Not you? Cancel it below, or in this notice's mail.",
           "rows": [("Devices", label)], "cta_url": "https://frame.example/ui/#/device-removal/cancel?token=T0K3N-x_y",
           "cta_label": "CANCEL THIS REMOVAL", "link_until": "2026-12-07 10:00:00 UTC"}
    full = eu.build_email_context(ctx, theme="sovereign", subject="[TheProtocol] A device removal waits 24 hours")
    return (eu._jinja_env.get_template("device_removal_notice.txt.j2").render(**full),
            eu._jinja_env.get_template("device_removal_notice.html.j2").render(**full))


def test_the_notice_text_part_carries_its_words_as_they_are():
    txt, _html = _notice_parts("R&D <lab> phone")
    assert "this notice's mail" in txt and "Devices: R&D <lab> phone" in txt, txt
    assert not re.search(r"&#39;|&amp;|&lt;|&gt;|&quot;|&#34;", txt), txt
    assert "https://frame.example/ui/#/device-removal/cancel?token=T0K3N-x_y" in txt


def test_control_the_notice_html_part_still_escapes_what_it_shows():
    _txt, html = _notice_parts("R&D <lab> phone")
    assert "R&amp;D &lt;lab&gt; phone" in html and "<lab>" not in html

def test_the_other_removal_notices_mail_without_a_link(monkeypatch):
    dr, mails, _rail = _real_notices(monkeypatch, "on", False)

    async def go():
        dr.announce_cancelled(42, "drm_1", ["Chrome on Android"])
        dr.announce_done(42, "drm_1", ["Chrome on Android"])
        for _ in range(20):
            await asyncio.sleep(0)
    run(go())
    assert len(mails) == 2 and not any(m["context"].get("cta_url") for m in mails)


def test_the_rail_leaves_the_removal_mail_to_its_emitter(monkeypatch):
    """The waiting notice's mail carries the link only the removal module holds; the rail mailing the same notice as
    well (a mandatory type reaches the mail channel in mode on) would send a second mail without it."""
    import agentvault_registry.background_tasks.push_notify as pn
    import agentvault_registry.email_utils as eu
    from agentvault_registry.services.notification_catalog import get_type
    mails = []

    async def _mail(**k):
        mails.append(k)
        return True
    monkeypatch.setattr(eu, "send_themed_email", _mail)

    class _S:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, stmt, params=None):
            return types.SimpleNamespace(all=lambda: [types.SimpleNamespace(id=42, email="owner@example.test")])

        async def commit(self):
            return None
    monkeypatch.setattr(pn, "AsyncSessionLocal", lambda: _S())

    def deliver(key):
        mails.clear()
        run(pn._deliver_non_device_channels(get_type(key), [42], {}, "on", "t", "m", None, None,
                                            lambda *a, **k: None))
        return len(mails)
    assert deliver("security.login_approval") == 1, "control: the rail mails a mandatory notice"
    assert deliver("security.device_removal") == 0


def test_the_removal_notice_reaches_devices_on_registries_without_the_v2_notices():
    import agentvault_registry.background_tasks.push_notify as pn
    assert pn._device_wants(None, "security.device_removal", None) is True
    assert pn._device_wants({"form": "phone"}, "security.device_removal", None) is True


def test_the_removal_notices_are_held_until_they_end(monkeypatch):
    """A notice task nobody holds may be collected before it ran (push_notify.spawn_notice holds each one)."""
    dr, _mails, _rail = _real_notices(monkeypatch, "on", True)
    import agentvault_registry.background_tasks.push_notify as pn
    held = []

    def _spawn(coro):
        held.append(coro)
        coro.close()
    monkeypatch.setattr(pn, "spawn_notice", _spawn)

    async def go():
        dr.announce_done(42, "drm_1", ["Chrome on Android"])
    run(go())
    assert len(held) >= 3, "the rail, the mail and the cue each run as a held task"


# ── 5. declines, the account recovery's code, the notice mail's outcome and resend, the link route, partial cancels ──

@pytest.mark.parametrize("action_type", DEVICE_ONLY)
def test_an_api_key_never_declines_a_prompt_only_a_device_answers(monkeypatch, api_key, action_type):
    with_device(monkeypatch)
    db = FakeDB()
    ch = run(stepup.mint_challenge(db, DEV, action_type=action_type, action_ref="x:1", facts={"action": "a"}))
    with pytest.raises(HTTPException) as e:
        run(L.deny_challenge(ch.id, None, dev=DEV, db=db))
    assert e.value.status_code == 403 and "API key" in str(e.value.detail), e.value.detail
    assert ch.status == "pending" and not db.wrote("SET status='denied'")


def test_control_an_api_key_still_declines_a_prompt_a_code_answers(monkeypatch, api_key):
    with_device(monkeypatch)
    db = FakeDB()
    ch = run(stepup.mint_challenge(db, DEV, action_type="contract.release", action_ref="x:1", facts={"action": "a"}))
    assert run(L.deny_challenge(ch.id, None, dev=DEV, db=db))["status"] == "denied" and ch.status == "denied"


def test_the_prompt_of_a_removal_is_never_declined(monkeypatch):
    """A removal's prompt is left to expire or approved with the asking screen's code: a session that declined it would
    stop the removal its owner asked from a lost or stolen device."""
    db = FakeDB()
    asks_removal(monkeypatch, db)
    ch = db.challenges(de.REMOVE_ACTION)[0]
    with pytest.raises(HTTPException) as e:
        run(L.deny_challenge(ch.id, None, dev=DEV, db=db))
    assert e.value.status_code == 409 and isinstance(e.value.detail, dict), e.value.detail
    assert e.value.detail["error"] == "not_deniable" and "expires on its own" in e.value.detail["message"]
    assert ch.status == "pending" and not db.wrote("SET status='denied'")


def test_the_matched_prompts_take_the_account_recovery_in():
    from agentvault_registry.services import device_removal as dr
    assert de.RECOVERY_ACTION == dr.RECOVERY_ACTION and de.RECOVERY_ACTION in de.MATCHED_ACTIONS


def signed_by(monkeypatch, db, dev, row_id=6):
    """An enrolled device of `dev` (signed() makes one of DEV's) signs the approval."""
    body = signed(monkeypatch, db, row_id=row_id)
    db.objects[("DevicePushRegistration", row_id)].developer_id = dev.id
    return body


def test_an_account_recovery_prompt_carries_a_code_for_the_asking_screen_only(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    first = recover(db)
    assert status_of(first) == 428
    code = body_of(first)["step_up"]["facts"].get("code")
    assert code and re.fullmatch(r"[%s]{3}-[%s]{3}" % (ALPHABET, ALPHABET), code), code
    assert code in body_of(first)["message"], "the asking screen is told which code to have typed"
    ch = db.challenges(de.RECOVERY_ACTION)[0]
    rows = listed(db, ch)
    assert "code" not in rows[0]["facts"], "the approving screen is sent the recovery's code"
    assert rows[0].get("match_code_required") is True


def test_an_account_recovery_prompt_is_approved_only_with_the_code_the_asking_screen_shows(monkeypatch):
    counted(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    code = body_of(recover(db))["step_up"]["facts"]["code"]
    ch = db.challenges(de.RECOVERY_ACTION)[0]
    device = signed_by(monkeypatch, db, ADMIN)

    def approve_admin(**body):
        return run(L.approve_challenge(ch.id, L.ChallengeApproveIn(**body), REQ, dev=ADMIN, db=db))
    with pytest.raises(HTTPException) as e:
        approve_admin(**device)
    assert e.value.detail["error"] == "match_code_required" and ch.status == "pending"
    with pytest.raises(HTTPException) as e:
        approve_admin(**device, match_code="AAA-AAA" if code != "AAA-AAA" else "BBB-BBB")
    assert e.value.detail["error"] == "match_code_mismatch" and "account recovery" in e.value.detail["message"]
    assert ch.status == "pending"
    assert approve_admin(**device, match_code=code.lower())["status"] == "approved"


class Counted:
    """Stands in for the mail counter: the outcomes it was told."""

    def __init__(self):
        self.seen = []

    def labels(self, **k):
        self.seen.append(k.get("outcome"))
        return self

    def inc(self, n=1):
        return None


STILL = [{"device_id": 3, "label": "Chrome on Android", "current": True}, {"device_id": 5, "label": None, "current": True}]


def mail_setup(monkeypatch, *, posture=None, sent=True, address="owner@example.test", still=STILL):
    """The removal module's real mail with the registry's mail posture set, the sender and the address stubbed, the
    counter and the record of a sent waiting mail captured. `still`: the rows the removal holds when it is read again
    right before its mail goes."""
    from agentvault_registry.services import device_removal as dr
    import agentvault_registry.email_utils as eu
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "MAIL_DISABLED", posture == "disabled", raising=False)
    monkeypatch.setattr(settings, "MAIL_SERVER", None if posture in ("relay", "no_server") else "smtp.example.test",
                        raising=False)
    monkeypatch.setattr(settings, "MAIL_RELAY_PARENT_URL", "https://parent.example.test" if posture == "relay" else None,
                        raising=False)
    monkeypatch.setattr(settings, "MAIL_RELAY_LICENSE", "lic" if posture == "relay" else None, raising=False)
    mails, records, counter = [], [], Counted()

    async def _send(**k):
        mails.append(k)
        return sent

    async def _address(dev_id):
        return address

    async def _record(dev_id, removal_id, link, db=None):
        records.append((dev_id, removal_id, link))

    async def _still(dev_id, removal_id, link):
        return [dict(r) for r in still]
    monkeypatch.setattr(eu, "send_themed_email", _send)
    monkeypatch.setattr(dr, "_still_waiting", _still, raising=False)
    monkeypatch.setattr(dr, "_account_address", _address, raising=False)
    monkeypatch.setattr(dr, "_record_mailed", _record, raising=False)
    monkeypatch.setattr(dr, "MAIL_TOTAL", counter, raising=False)
    return dr, mails, records, counter


@pytest.mark.parametrize("posture,sent,address,outcome", [
    (None, False, "owner@example.test", "failed"),
    (None, True, None, "no_address"),
    ("disabled", False, "owner@example.test", "disabled"),
    ("relay", False, "owner@example.test", "relay"),
    ("no_server", False, "owner@example.test", "no_server"),
])
def test_a_notice_mail_that_did_not_go_out_is_counted_and_said(monkeypatch, caplog, posture, sent, address, outcome):
    dr, _mails, records, counter = mail_setup(monkeypatch, posture=posture, sent=sent, address=address)
    with caplog.at_level("WARNING", logger=dr.logger.name):
        got = run(dr._mail(42, title="A device removal waits 24 hours", message="m", link="TOKEN", removal_id="drm_1"))
    assert got == outcome and counter.seen == [outcome]
    said = [r for r in caplog.records if r.levelname == "WARNING" and "drm_1" in r.getMessage()]
    assert said and dr._MAIL_WORDS[outcome] in said[0].getMessage(), [r.getMessage() for r in caplog.records]
    assert not records, "a mail that did not go out is not recorded as sent"


def test_a_sent_waiting_mail_is_counted_and_recorded(monkeypatch, caplog):
    dr, mails, records, counter = mail_setup(monkeypatch)
    with caplog.at_level("WARNING", logger=dr.logger.name):
        got = run(dr._mail(42, title="t", message="m", link="TOKEN", removal_id="drm_1"))
    assert got == "sent" and counter.seen == ["sent"] and len(mails) == 1
    assert records == [(42, "drm_1", "TOKEN")]
    assert not [r for r in caplog.records if r.levelname == "WARNING" and r.name == dr.logger.name]


def test_a_sent_mail_is_recorded_only_on_the_rows_that_carry_its_link():
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    run(dr._record_mailed(42, "drm_1", "TOKEN", db=db))
    (stmt, params), = [(s, p) for s, p in db.sql if "mailed_at" in s]
    assert "'{removal,mailed_at}'" in stmt and "cancel_hash' = :h" in stmt and "->> 'id' = :r" in stmt
    assert params["h"] == dr.link_hash("TOKEN") and params["r"] == "drm_1" and params["d"] == 42


def test_a_new_removal_carries_its_first_retry_time(monkeypatch):
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    marks(db)
    run(dr.schedule(db, 42, [3], kind="revoke_key", via="totp", actor_id=42))
    stored = json.loads(db.params_of(REMOVAL_MARK)[0]["r"])
    asked = dt.datetime.fromisoformat(stored["requested_at"].replace("Z", "+00:00"))
    retry = dt.datetime.fromisoformat(stored["mail_retry_at"].replace("Z", "+00:00"))
    assert retry - asked == dt.timedelta(seconds=dr.MAIL_RETRY_FIRST_SECONDS) and stored["mail_tries"] == 1
    assert "mailed_at" not in stored


UNMAILED = "AND (prefs -> 'removal' ->> 'mailed_at') IS NULL AND CASE"
RESEND_MARK = "'{removal,cancel_hash}'"
# V0683 83-DY: the rows of one removal the resend holds (locked without waiting), and how many of its rows wait unmailed
HELD = "SELECT id FROM device_push_registrations WHERE developer_id = :d AND prefs -> 'removal' ->> 'id' = :r"
COUNTED = "SELECT count(*) FROM device_push_registrations WHERE developer_id = :d AND prefs -> 'removal' ->> 'id' = :r"


def unmailed_rows(db, removal=None):
    rem = dict(removal or {**WAITING, "due_at": "2099-12-07T10:00:00Z", "cancel_hash": "old-hash", "mail_tries": 1,
                           "mail_retry_at": "2026-12-06T10:10:00Z"})
    db.on(UNMAILED, lambda s, p: [(3, 42, "Chrome on Android", json.dumps({"form": "phone", "removal": rem})),
                                  (5, 42, None, json.dumps({"removal": rem}))])
    db.on(HELD, lambda s, p: [(3,), (5,)])
    db.on(COUNTED, lambda s, p: [(2,)])
    return rem


async def _and_its_sends(coro):
    """The worker's call, then every notice it left running (push_notify.spawn_notice holds each one) to its end."""
    import agentvault_registry.background_tasks.push_notify as pn
    out = await coro
    while pn._NOTICE_TASKS:
        await asyncio.gather(*list(pn._NOTICE_TASKS), return_exceptions=True)
    return out


def test_the_worker_mails_a_waiting_removal_again_with_a_fresh_link(monkeypatch):
    dr, mails, records, counter = mail_setup(monkeypatch)
    db = FakeDB()
    unmailed_rows(db)
    order = []
    real_execute = db.execute

    async def _execute(stmt, params=None):
        if RESEND_MARK in " ".join(str(stmt).split()):
            order.append("new link kept")
        return await real_execute(stmt, params)

    async def _commit():
        order.append("commit")
    db.execute, db.commit = _execute, _commit
    import agentvault_registry.email_utils as eu
    send = eu.send_themed_email

    async def _send(**k):
        order.append("mail")
        return await send(**k)
    monkeypatch.setattr(eu, "send_themed_email", _send)
    # V0683 83-DY: the worker leaves each mail running and answers at once ("queued"); the mail's own outcome is
    # counted when it ends. The new link is written on the rows the worker holds, every row of the removal.
    out = run(_and_its_sends(dr.resend_unmailed(db)))
    assert out == [{"developer_id": 42, "removal_id": WAITING["id"], "outcome": "queued"}]
    assert order == ["new link kept", "commit", "mail"], "the new link cancels before its mail goes"
    (stmt, params), = [(s, p) for s, p in db.sql if RESEND_MARK in s]
    link = mails[0]["context"]["cta_url"].split("token=", 1)[1]
    assert params["h"] == dr.link_hash(link) and params["h"] != "old-hash", "the old link still cancels"
    assert params["k"] == 2 and params["ids"] == [3, 5]
    retry = dt.datetime.fromisoformat(params["t"].replace("Z", "+00:00"))
    assert abs((retry - now()).total_seconds() - 2 * dr.MAIL_RETRY_FIRST_SECONDS) < 60, "the wait doubles"
    assert "Chrome on Android" in json.dumps(mails[0]["context"]) and len(mails) == 1, "one mail per removal"
    assert records == [(42, WAITING["id"], link)] and counter.seen == ["sent"]


def test_the_worker_keeps_the_link_of_a_removal_whose_account_has_no_address_yet(monkeypatch):
    dr, mails, _records, counter = mail_setup(monkeypatch, address=None)
    db = FakeDB()
    unmailed_rows(db)
    out = run(dr.resend_unmailed(db))
    assert out == [{"developer_id": 42, "removal_id": WAITING["id"], "outcome": "no_address"}] and not mails
    (_stmt, params), = [(s, p) for s, p in db.sql if RESEND_MARK in s]
    assert params["h"] is None and params["k"] == 2, "the try is counted, the link kept"
    assert counter.seen == ["no_address"]


@pytest.mark.parametrize("posture", ["disabled", "relay", "no_server"])
def test_the_worker_tries_nothing_where_the_registry_sends_no_mail(monkeypatch, posture):
    dr, mails, _records, _counter = mail_setup(monkeypatch, posture=posture)
    db = FakeDB()
    unmailed_rows(db)
    assert run(dr.resend_unmailed(db)) == [] and not db.sql and not mails


def test_the_wait_between_mail_tries_doubles_up_to_its_cap():
    from agentvault_registry.services import device_removal as dr
    first = dr.MAIL_RETRY_FIRST_SECONDS
    assert [dr._retry_wait(k) for k in (1, 2, 3)] == [first, 2 * first, 4 * first]
    assert dr._retry_wait(30) == dr.MAIL_RETRY_MAX_SECONDS


def test_the_worker_selects_only_waiting_unmailed_removals_whose_retry_has_come(monkeypatch):
    dr, _mails, _records, _counter = mail_setup(monkeypatch)
    db = FakeDB()
    run(dr.resend_unmailed(db))
    (stmt, _p), = [(s, p) for s, p in db.sql if "SELECT id, developer_id, label, prefs" in s]
    assert "mailed_at') IS NULL" in stmt and "FOR UPDATE SKIP LOCKED" in stmt
    assert "->> 'due_at' AS timestamptz) > now()" in stmt, "a removal that is due is the carry-out's"
    assert "->> 'mail_retry_at' AS timestamptz) <= now()" in stmt and "ELSE FALSE END" in stmt


def test_each_worker_cycle_mails_the_waiting_removals_again(monkeypatch):
    from agentvault_registry.background_tasks import device_removal_due as w
    calls = []

    class _S:
        async def __aenter__(self):
            return FakeDB()

        async def __aexit__(self, *a):
            return False

    async def _due(db, limit=200):
        return []

    async def _resend(db, limit=20):
        calls.append(db)
        return [{"developer_id": 42, "removal_id": "drm_1", "outcome": "sent"}]
    monkeypatch.setattr(w, "async_session_factory", lambda: _S())
    monkeypatch.setattr(w.device_removal, "carry_out_due", _due)
    monkeypatch.setattr(w.device_removal, "resend_unmailed", _resend, raising=False)
    assert run(w.sweep_once()) == {"carried_out": 0, "mailed_again": 1} and len(calls) == 1


def test_the_operator_docs_name_the_relay_postures_removal_notice_gap():
    import pathlib
    doc = pathlib.Path(models.__file__).parent / "static/new_registry_frontend/src/assets/docs/operator/02_configuration.md"
    text = doc.read_text()
    relay = text[text.index("2. **relay**"):text.index("3. **none**")]
    assert "device removal" in relay and "cancel link" in relay, relay


def test_the_mail_link_route_is_held_per_address():
    held = L.limiter._route_limits.get(f"{L.__name__}.cancel_device_removal_with_link") or []
    assert [str(x.limit) for x in held] == ["5 per 1 minute"], [str(x.limit) for x in held]
    assert L.LINK_CANCEL_LIMIT == "5/minute"


def test_the_mail_link_audit_row_names_the_address_it_came_from(monkeypatch):
    announced(monkeypatch)
    rows = []

    async def _log(db, **k):
        rows.append(k)
    monkeypatch.setattr(L, "log_liability_action", _log)
    db = FakeDB()
    db.on(LINK_CANCEL, lambda s, p: [(3, 42, "Chrome on Android", "drm_0123456789abcdef")])
    link_cancel(db, "t" * 43, request=link_request("203.0.113.77, 198.51.100.50"))
    (row,) = [r for r in rows if r.get("action") == "device_removal_cancelled"]
    assert row["details"]["via"] == "mail_link" and row["details"]["client"] == "198.51.100.50"


def test_a_push_and_feed_notice_that_did_not_go_is_said_at_warning(monkeypatch, caplog):
    dr, _mails, _rail = _real_notices(monkeypatch, "on", True)
    import agentvault_registry.background_tasks.push_notify as pn

    def _spawn(coro):
        name = getattr(getattr(coro, "cr_code", None), "co_name", "")
        coro.close()
        if name == "notify" or "notify" in name:
            raise RuntimeError("no rail")
    monkeypatch.setattr(pn, "spawn_notice", _spawn)
    with caplog.at_level("WARNING", logger=dr.logger.name):
        dr.announce_done(42, "drm_1", ["Chrome on Android"])
    assert [r for r in caplog.records if r.levelname == "WARNING" and "push and feed" in r.getMessage()]


def test_a_cancel_that_meets_the_removal_at_its_time_names_what_it_kept(monkeypatch):
    sent = announced(monkeypatch)
    with_device(monkeypatch)
    rows = []

    async def _log(db, **k):
        rows.append(k)
    db = FakeDB()
    db.on("AND (prefs -> 'removal') IS NOT NULL ORDER BY id", lambda s, p: [
        (3, "Chrome on Android", json.dumps({"form": "phone", "removal": WAITING})),
        (5, "Pixel tablet", json.dumps({"form": "phone", "removal": WAITING}))])
    db.on("SET prefs = prefs - 'removal' WHERE developer_id = :d", lambda s, p: [(3, "Chrome on Android")])
    cancel(db)
    ch = db.challenges("device_removal.cancel")[0]
    ch.status, ch.method = "approved", "webauthn_uv"
    monkeypatch.setattr(L, "log_liability_action", _log)
    done = body_of(cancel(db, challenge_id=ch.id))
    assert done["cancelled"] is True and done["kept"] == ["Chrome on Android"]
    assert done["no_longer_waiting"] == ["Pixel tablet"]
    (row,) = [r for r in rows if r.get("action") == "device_removal_cancelled"]
    assert row["details"]["devices"] == [3] and row["details"]["no_longer_waiting"] == [5]
    (notice,) = [m for m in sent if m["status"] == "cancelled"]
    assert "already taken effect for Pixel tablet" in notice["message"], notice["message"]


# ── 6. the mail read again before it goes, the resend's rows and time, a replaced link, the recovery, a due cancel ─────

def test_a_mail_sent_again_for_a_removal_that_ended_meanwhile_does_not_go(monkeypatch):
    dr, mails, records, counter = mail_setup(monkeypatch, still=[])
    db = FakeDB()
    unmailed_rows(db)
    run(_and_its_sends(dr.resend_unmailed(db)))
    assert not mails and not records, "a mail for a removal cancelled or carried out after its new link was kept"
    assert counter.seen == ["ended"]


def test_a_mail_not_sent_because_its_removal_ended_is_said_at_info(monkeypatch, caplog):
    dr, _mails, _records, _counter = mail_setup(monkeypatch, still=[])
    db = FakeDB()
    unmailed_rows(db)
    with caplog.at_level("INFO", logger=dr.logger.name):
        run(_and_its_sends(dr.resend_unmailed(db)))
    said = [(r.levelname, r.getMessage()) for r in caplog.records if "notice mail" in r.getMessage()]
    assert said and all(level == "INFO" for level, _m in said), said
    assert "its removal was cancelled or carried out" in said[0][1]


def test_the_first_mail_of_a_removal_that_ended_before_it_went_does_not_go(monkeypatch):
    dr, mails, rail = _real_notices(monkeypatch, "on", True)

    async def _ended(dev_id, removal_id, link):
        return []
    monkeypatch.setattr(dr, "_still_waiting", _ended, raising=False)

    async def go():
        dr.announce_waiting(42, {"id": "drm_1", "kind": "revoke_key", "via": "totp", "_link": "TOKEN-v0683",
                                 "due_at": "2099-12-07T10:00:00Z"}, ["Chrome on Android"])
        for _ in range(20):
            await asyncio.sleep(0)
    run(go())
    assert not mails
    assert [r[0] for r in rail] == ["security.device_removal"], "the push and the feed still go"


def test_a_mail_whose_link_a_newer_mail_replaced_does_not_go(monkeypatch):
    dr, mails, _records, counter = mail_setup(monkeypatch, still=[{"device_id": 3, "label": "Chrome on Android",
                                                                   "current": False}])
    db = FakeDB()
    unmailed_rows(db)
    run(_and_its_sends(dr.resend_unmailed(db)))
    assert not mails and counter.seen == ["replaced"]


def test_the_mail_reads_its_removal_again_by_id_and_link_once_the_new_link_is_kept(monkeypatch):
    dr, mails, _records, _counter = mail_setup(monkeypatch)
    order, asked = [], []

    async def _still(dev_id, removal_id, link):
        order.append("read again")
        asked.append((dev_id, removal_id, link))
        return [dict(r) for r in STILL]
    monkeypatch.setattr(dr, "_still_waiting", _still, raising=False)
    db = FakeDB()
    unmailed_rows(db)

    async def _commit():
        order.append("commit")
    db.commit = _commit
    run(_and_its_sends(dr.resend_unmailed(db)))
    link = mails[0]["context"]["cta_url"].split("token=", 1)[1]
    assert order == ["commit", "read again"] and asked == [(42, WAITING["id"], link)], (order, asked)


def test_a_mail_sent_again_names_every_device_its_removal_holds(monkeypatch):
    """The worker's limit took one row of a removal of two: the mail names both devices."""
    dr, mails, _records, _counter = mail_setup(monkeypatch, still=[
        {"device_id": 3, "label": "Chrome on Android", "current": True},
        {"device_id": 5, "label": "Pixel tablet", "current": True}])
    db = FakeDB()
    rem = unmailed_rows(db)
    db.on(UNMAILED, lambda s, p: [(3, 42, "Chrome on Android", json.dumps({"form": "phone", "removal": rem}))])
    run(_and_its_sends(dr.resend_unmailed(db, limit=1)))
    assert len(mails) == 1
    said = json.dumps(mails[0]["context"])
    assert "Chrome on Android" in said and "Pixel tablet" in said, said


def test_the_resend_writes_only_the_rows_it_holds_and_never_waits_for_one(monkeypatch):
    dr, _mails, _records, _counter = mail_setup(monkeypatch)
    db = FakeDB()
    unmailed_rows(db)
    run(_and_its_sends(dr.resend_unmailed(db)))
    (stmt, params), = [(s, p) for s, p in db.sql if RESEND_MARK in s]
    assert stmt.endswith("WHERE id = ANY(:ids)") and params["ids"] == [3, 5], stmt
    (held, hp), = [(s, p) for s, p in db.sql if HELD in s]
    assert held.endswith("ORDER BY id FOR UPDATE SKIP LOCKED") and (hp["d"], hp["r"]) == (42, WAITING["id"])


def test_a_removal_with_a_row_another_act_holds_waits_for_the_next_cycle(monkeypatch):
    dr, mails, _records, counter = mail_setup(monkeypatch)
    db = FakeDB()
    unmailed_rows(db)
    db.on(HELD, lambda s, p: [(3,)])          # row 5 is held elsewhere (a cancel of the same removal, say)
    out = run(_and_its_sends(dr.resend_unmailed(db)))
    assert out == [] and not db.wrote(RESEND_MARK) and not mails and not counter.seen


def test_no_mail_is_sent_again_in_the_last_minutes_before_the_due_time(monkeypatch):
    dr, _mails, _records, _counter = mail_setup(monkeypatch)
    db = FakeDB()
    run(dr.resend_unmailed(db))
    (stmt, _p), = [(s, p) for s, p in db.sql if "SELECT id, developer_id, label, prefs" in s]
    assert "->> 'due_at' AS timestamptz) > now() + interval '" in stmt, stmt
    stop = dr.RESEND_STOP_SECONDS
    assert f"> now() + interval '{stop} seconds'" in stmt and 600 <= stop <= 3600, "some minutes before the due time"


def test_a_mail_sent_again_names_when_its_removal_takes_effect(monkeypatch):
    dr, mails, _records, _counter = mail_setup(monkeypatch)
    db = FakeDB()
    unmailed_rows(db)
    run(_and_its_sends(dr.resend_unmailed(db)))
    assert mails[0]["subject"] == "[TheProtocol] A device removal takes effect at 2099-12-07 10:00:00 UTC"
    assert mails[0]["context"]["headline_text"] == "A device removal takes effect at 2099-12-07 10:00:00 UTC"


def test_the_worker_does_not_wait_for_the_mails_it_sends_again(monkeypatch):
    dr, _mails, _records, _counter = mail_setup(monkeypatch)
    import agentvault_registry.email_utils as eu

    async def _stuck(**k):
        await asyncio.Event().wait()          # a mail server that never answers
    monkeypatch.setattr(eu, "send_themed_email", _stuck)
    db = FakeDB()
    unmailed_rows(db)

    async def go():
        return await asyncio.wait_for(dr.resend_unmailed(db), timeout=2)
    assert run(go()) == [{"developer_id": 42, "removal_id": WAITING["id"], "outcome": "queued"}]


REPLACED = "-> 'replaced_hashes' @>"


def test_a_link_a_newer_mail_replaced_says_its_removal_still_waits(monkeypatch):
    sent = announced(monkeypatch)
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    db.on(REPLACED, lambda s, p: [(1,)])
    with pytest.raises(HTTPException) as e:
        link_cancel(db, "r" * 43)
    assert e.value.status_code == 404 and e.value.detail["error"] == "removal_link_replaced", e.value.detail
    assert "still waits" in e.value.detail["message"] and "newest mail" in e.value.detail["message"]
    (stmt, params), = [(s, p) for s, p in db.sql if REPLACED in s]
    assert params["h"] == dr.link_hash("r" * 43) and "AS timestamptz) > now()" in stmt and not sent


def test_a_new_link_keeps_the_hash_it_replaced(monkeypatch):
    dr, _mails, _records, _counter = mail_setup(monkeypatch)
    db = FakeDB()
    unmailed_rows(db)
    run(_and_its_sends(dr.resend_unmailed(db)))
    (stmt, _p), = [(s, p) for s, p in db.sql if RESEND_MARK in s]
    assert "'{removal,replaced_hashes}'" in stmt, stmt


RECOVERY_COUNT = "SELECT count(*) FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND created_at"


def test_account_recovery_prompts_are_capped_per_hour(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    db.on(RECOVERY_COUNT, lambda s, p: [(de.PROMPTS_PER_HOUR if p.get("a") == "device_keys.recovery" else 0,)])
    with pytest.raises(HTTPException) as e:
        recover(db)
    assert e.value.status_code == 429 and not db.challenges("device_keys.recovery"), e.value.detail
    assert "account recoveries" in str(e.value.detail), e.value.detail
    assert [p["d"] for p in db.params_of(RECOVERY_COUNT)] == [ADMIN.id], "the admin's own prompts are counted"


def test_control_a_capped_admin_is_answered_with_the_prompt_already_waiting(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    db.on("FROM liability_challenges WHERE liability_challenges.developer_id",
          lambda s, p: [o for o in db.challenges("device_keys.recovery") if o.status == "pending"])
    first = body_of(recover(db))["step_up"]["challenge_id"]
    db.on(RECOVERY_COUNT, lambda s, p: [(de.PROMPTS_PER_HOUR,)])
    again = body_of(recover(db))["step_up"]["challenge_id"]
    assert again == first and len(db.challenges("device_keys.recovery")) == 1


def test_the_recovery_records_the_reason_its_prompt_was_approved_with(monkeypatch):
    announced(monkeypatch)
    with_device(monkeypatch)
    db = FakeDB()
    marks(db, ids=(3,))
    db.on("SELECT id, label FROM device_push_registrations WHERE developer_id = :d",
          lambda s, p: [(3, "Chrome on Android")])
    recover(db)
    ch = db.challenges("device_keys.recovery")[0]
    assert ch.facts["reason"] == "verified by phone call, ticket 99"
    ch.status, ch.method = "approved", "webauthn_uv"
    done = run(L.admin_revoke_device_keys(42, L.DeviceKeysRecoveryIn(reason="another story, sent after the approval",
                                                                     challenge_id=ch.id), admin=ADMIN, db=db))
    assert status_of(done) == 202
    removal = json.loads(db.params_of(REMOVAL_MARK)[0]["r"])
    assert removal["reason"] == "verified by phone call, ticket 99", removal


def test_a_device_cancel_takes_only_what_still_waits():
    from agentvault_registry.services import device_removal as dr
    db = FakeDB()
    run(dr.cancel(db, 42, WAITING["id"]))
    (stmt, _p), = [(s, p) for s, p in db.sql if "SET prefs = prefs - 'removal' WHERE developer_id = :d" in s]
    assert "->> 'due_at' AS timestamptz) > now()" in stmt, stmt


def test_a_cancel_asked_once_the_removal_is_due_asks_no_device(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    waiting_rows(db, {**WAITING, "due_at": "2020-01-01T00:00:00Z"})
    answer = cancel(db)
    assert status_of(answer) == 200, body_of(answer)
    body = body_of(answer)
    assert body["cancelled"] is False and body["kept"] == [] and body["no_longer_waiting"] == ["Chrome on Android"]
    assert not db.challenges("device_removal.cancel") and not db.wrote("SET prefs = prefs - 'removal'")


# 7. (section 7) every device of a removal, named and counted

def test_a_device_without_a_label_is_named_and_counted():
    from agentvault_registry.services import device_removal as dr
    assert dr._names(["Pixel 8", None, None]) == "Pixel 8 and 2 devices with no name"
    assert dr._names(["A", "B", "C", "D", None, None]) == "A, B, C and 3 more", "every device not named is counted"
    assert dr._names(["A", "B", "C", None]) == "A, B, C and a device with no name"
    assert dr._names(["Pixel 8", ""]) == "Pixel 8 and a device with no name"
    assert dr._names([None]) == "a device with no name" and dr._names([None], start=True) == "A device with no name"
    assert dr._names([None, None]) == "2 devices with no name"


def test_control_labelled_devices_read_as_before():
    from agentvault_registry.services import device_removal as dr
    assert dr._names(["Pixel 8"]) == "Pixel 8" and dr._names(["A", "B"]) == "A, B"
    assert dr._names(["A", "B", "C", "D"]) == "A, B, C and 1 more"


def test_every_notice_of_a_recovery_names_each_device_it_removes(monkeypatch):
    """The account recovery removes every device of the account at once: one with a label, two without."""
    dr, mails, rail = _real_notices(monkeypatch, "on", True)
    rows = [{"device_id": 3, "label": "Pixel 8", "current": True}, {"device_id": 4, "label": None, "current": True},
            {"device_id": 5, "label": None, "current": True}]

    async def _still(dev_id, removal_id, link):
        return rows
    monkeypatch.setattr(dr, "_still_waiting", _still)
    labels = [r["label"] for r in rows]
    six = ["A", "B", "C", "D", None, None]

    async def go():
        dr.announce_waiting(42, {"id": "drm_1", "kind": "revoke_key", "via": "totp", "_link": "TOKEN-v0683",
                                 "due_at": "2026-12-07T10:00:00Z"}, labels)
        dr.announce_cancelled(42, "drm_1", labels)
        dr.announce_done(42, "drm_1", labels)
        dr.announce_done(42, "drm_2", six)
        for _ in range(40):
            await asyncio.sleep(0)
    run(go())
    said = "Pixel 8 and 2 devices with no name"
    waiting, = [m for m in mails if m["context"]["headline_text"] == dr.WAITING_TITLE]
    assert waiting["context"]["body_text"].startswith(
        f"{said} stop confirming actions for you at 2026-12-07 10:00:00 UTC."), waiting["context"]["body_text"]
    assert ("Devices", said) in waiting["context"]["rows"], waiting["context"]["rows"]
    messages = [k["message"] for _key, _ids, k in rail]
    assert any(m.startswith(f"{said} stop confirming actions for you at ") for m in messages), messages
    assert any(m.startswith(f"The removal of {said} was cancelled ") for m in messages), messages
    assert f"{said} no longer confirm actions for you." in messages, messages
    assert "A, B, C and 3 more no longer confirm actions for you." in messages, messages


def test_the_mail_links_answer_names_a_device_without_a_label(monkeypatch):
    announced(monkeypatch)
    db = FakeDB()
    db.on(LINK_CANCEL, lambda s, p: [(3, 42, "Pixel 8", "drm_0123456789abcdef"), (4, 42, None, "drm_0123456789abcdef")])
    answer = link_cancel(db, "t" * 43)
    assert body_of(answer)["devices"] == ["Pixel 8", "a device with no name"], body_of(answer)

