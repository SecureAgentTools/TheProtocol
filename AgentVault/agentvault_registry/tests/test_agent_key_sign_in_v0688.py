"""V0688 87-KS: an agent's signed sign-in, as far as it needs no database (test_agent_key_sign_in_v0688_db.py has the rest).

- the address a statement has to be for comes from this registry's own settings, never from the request;
- one route, two ways to sign in: a form with client_assertion and no password is the signed one, every other request goes on to the
  client secret's way as it came;
- a statement is read strictly, before anything is looked up: one JWS with ES256, each part in its one spelling, no name twice;
- the proof an agent hands its key over with carries the public key it is signed by, and nothing else;
- an agent that never had a key released has the tokens it always had;
- an agent that stands here gets another secret from four acts, and from no other;
- SPIRE makes a key for an agent only where the agent's own key was asked about first.
"""
from __future__ import annotations

import ast
import asyncio
import hashlib
import hmac
import logging
import pathlib
import re
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from agentvault_registry import models, security
from agentvault_registry.core import public_url
from agentvault_registry.core.typed_refusal import TypedRefusal
from agentvault_registry.crud import agent as agent_crud
from agentvault_registry.database import get_db
from agentvault_registry.errors import register_error_handlers
from agentvault_registry.services import agent_sign_in as asi
from tests._own_key import DID, KEY, b64u, jwk, jws, part

SRC = pathlib.Path(models.__file__).resolve().parent
HERE = "https://registry.example.org"
FORM = "application/x-www-form-urlencoded"
TYPE = asi.ASSERTION_TYPE.replace(":", "%3A")


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    """asyncio.run() leaves the thread without a loop, and another file's get_event_loop() then raises."""
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


@pytest.fixture(autouse=True)
def _named(monkeypatch):
    monkeypatch.delenv("PUBLIC_UI_URL", raising=False)
    monkeypatch.setenv("PUBLIC_URL", HERE)


# ── the registry's own addresses ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ui,base,public,found", [
    ("https://eu.example.org/ui", "http://localhost:8000", "https://eu.example.org", ["https://eu.example.org"]),
    ("https://Console.Example.org/", "", "https://API.example.org:443/", ["https://console.example.org", "https://api.example.org"]),
    ("https://example.org/ui/", "https://example.org:8443/registry/", "", ["https://example.org", "https://example.org:8443/registry"]),
    ("", "http://localhost:8000", "", ["http://localhost:8000"]),
    ("", "http://127.0.0.1:8150", "http://[::1]:80/", ["http://127.0.0.1:8150", "http://[::1]"]),
    ("http://box.localhost/ui", "http://10.0.0.7:8350", "", ["http://10.0.0.7:8350"]),
    ("", "", "", []),
    ("ui", "ftp://files.example.org", "https://", []),
    ("", "https://example.org:notaport", "https://[broken", []),
])
def test_the_addresses_come_from_the_settings(monkeypatch, ui, base, public, found):
    monkeypatch.setenv("PUBLIC_UI_URL", ui)
    monkeypatch.setenv("PUBLIC_URL", public)
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "BASE_URL", base)
    assert public_url.own_addresses() == found
    assert public_url.own_addresses("/api/v1/x") == [a + "/api/v1/x" for a in found]


# ── which of the two ways a request takes ────────────────────────────────────────────────────────────────────────

def read_form(body, kind=FORM):
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}
    return asyncio.run(asi.form(Request({"type": "http", "method": "POST", "path": "/", "query_string": b"", "headers": [
        (b"content-type", kind.encode())] if kind else []}, receive)))


def test_a_form_with_a_signed_request_and_no_password_is_the_signed_way():
    for kind in (FORM, FORM.upper() + "; charset=utf-8"):
        assert read_form(b"client_assertion=a.b.c&client_assertion_type=" + TYPE.encode() + b"&client_id=x&scope=y&z=1", kind) == {
            "client_assertion": "a.b.c", "client_assertion_type": asi.ASSERTION_TYPE, "client_id": "x"}


OTHERS = {
    "the client secret": (b"username=c&password=s", FORM),
    "a secret that is this word": (b"username=c&password=client_assertion", FORM),
    "a secret beside a statement": (b"username=c&password=s&client_assertion=a.b.c&client_assertion_type=" + TYPE.encode(), FORM),
    "an empty secret beside it": (b"password=&client_assertion=a.b.c", FORM),
    "a field that holds the word": (b"username=c&note=client_assertion", FORM),
    "JSON": (b'{"client_assertion": "a.b.c"}', "application/json"),
    "a form in parts": (b'--x\r\nContent-Disposition: form-data; name="client_assertion"\r\n\r\na.b.c\r\n--x--\r\n', "multipart/form-data; boundary=x"),
    "no kind of content": (b"client_assertion=a.b.c", None),
    "no UTF-8": (b"\xff=1&client_assertion=a.b.c", FORM),
    "more fields than a form has": (b"client_assertion=a.b.c&" + b"&".join(b"f%d=1" % i for i in range(100)), FORM),
    "nothing": (b"", FORM),
}


@pytest.mark.parametrize("what", list(OTHERS))
def test_every_other_request_is_not(what):
    assert read_form(*OTHERS[what]) is None


@pytest.mark.parametrize("body", [
    b"client_assertion=a.b.c", b"client_assertion_type=" + TYPE.encode() + b"x&client_assertion=a.b.c",
    b"client_assertion=a.b.c&client_assertion_type=urn%3Aietf%3Aparams%3Aoauth%3Aclient-assertion-type%3Asaml2-bearer",
    b"client_assertion=a.b.c&grant_type=password&client_assertion_type=" + TYPE.encode(),
    b"client_assertion=a.b.c&client_assertion=d.e.f&client_assertion_type=" + TYPE.encode(),
    b"client_assertion=a.b.c&client_id=a&client_id=b&client_assertion_type=" + TYPE.encode(),
], ids=["no type", "another type", "SAML", "another grant", "two statements", "two names"])
def test_a_signed_form_that_is_not_one_is_a_400(body):
    with pytest.raises(TypedRefusal) as e:
        read_form(body)
    assert (e.value.status_code, e.value.error_type) == (400, "signed_request_form")


@pytest.fixture
def world(monkeypatch):
    """The token route behind its error handlers. The database answers nothing: both ways are recorded instead."""
    from agentvault_registry.routers import auth_secure
    w = SimpleNamespace(secrets=[], signed=[])
    agent = SimpleNamespace(id=7, did=DID, client_id="c-0", hashed_client_secret="x", creator_developer_id=1, status="active")

    async def with_secret(db, client_id, client_secret):
        w.secrets.append((client_id, client_secret))
        return agent, "ok"

    async def with_key(db, fields):
        w.signed.append((db, fields))
        return agent, "ok"
    monkeypatch.setattr(agent_crud, "agent_credentials_status", with_secret)
    monkeypatch.setattr(asi, "sign_in", with_key)

    async def session():
        yield w
        w.closed = True
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_secure.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = session
    w.client = TestClient(app, raise_server_exceptions=False)
    w.post = lambda body, kind=FORM: w.client.post(asi.SIGN_IN, content=body, headers={"content-type": kind} if kind else {})
    return w


def test_one_address_two_ways(world):
    for body in (b"username=c&password=s", b"username=c&password=client_assertion", b"grant_type=password&username=c&password=s&scope=x&client_id=y",
                 b"username=c&password=s&client_assertion=a.b.c&client_assertion_type=" + TYPE.encode()):
        r = world.post(body)
        assert r.status_code == 200 and r.json()["access_token"], r.text
    assert world.secrets == [("c", "s"), ("c", "client_assertion"), ("c", "s"), ("c", "s")] and world.signed == []
    r = world.post(b"client_assertion=a.b.c&client_assertion_type=" + TYPE.encode())
    assert r.status_code == 200 and set(r.json()) == set(world.post(b"username=c&password=s").json())
    (db, fields), = world.signed
    assert db is world and fields["client_assertion"] == "a.b.c" and world.closed and len(world.secrets) == 5


@pytest.mark.parametrize("works", [True, False])
def test_the_session_is_given_back_before_the_answer(world, monkeypatch, works):
    """It is a connection of the pool: a refusal is told to it too, and neither waits for the one who asked."""
    order, app = [], world.client.app

    async def session():
        try:
            yield world
            order.append("kept")
        except TypedRefusal:
            order.append("taken back")
            raise
        finally:
            order.append("given back")

    async def watched(scope, receive, send):
        async def sending(message):
            order.append(message["type"])
            await send(message)
        await app(scope, receive, sending)
    app.dependency_overrides[get_db] = session
    if not works:
        async def refuse(db, fields):
            raise asi._refused(401, "signed_request_used", "used")
        monkeypatch.setattr(asi, "sign_in", refuse)
    r = TestClient(watched).post(asi.SIGN_IN, content=b"client_assertion=a.b.c&client_assertion_type=" + TYPE.encode(), headers={"content-type": FORM})
    assert r.status_code == (200 if works else 401)
    assert order == ["kept" if works else "taken back", "given back", "http.response.start", "http.response.body"]


@pytest.mark.parametrize("what", ["JSON", "a form in parts", "no kind of content", "nothing", "a field that holds the word"])
def test_what_was_no_sign_in_is_none_now(world, what):
    r = world.post(*OTHERS[what])
    assert r.status_code == 422 and world.secrets == world.signed == []


def test_the_registry_serves_each_of_its_paths_once():
    from starlette.routing import Match

    from agentvault_registry import main
    for path, name in ((asi.SIGN_IN, "agent_token"), (asi.OWN_KEY, "hand_over_own_key"), (f"/api/v1/agents/{DID}/client-secret/off", "switch_client_secret_off"),
                       (f"/api/v1/agents/{DID}/own-key/release", "release_own_key")):
        scope = {"type": "http", "method": "POST", "path": path, "headers": [], "root_path": "", "query_string": b""}
        found = [m for m in (r.matches(dict(scope)) for r in main.app.routes) if m[0] == Match.FULL]
        assert len(found) == 1, path
        assert path in (asi.SIGN_IN, asi.OWN_KEY) or path.replace(DID, "{did}") in main.app.openapi()["paths"]
        assert main.app.openapi()["paths"][path.replace(DID, "{did}")]["post"]["operationId"].startswith(name)


# ── reading a statement ──────────────────────────────────────────────────────────────────────────────────────────

NOW = int(time.time())
SAYS = {"iss": DID, "sub": DID, "aud": HERE + asi.SIGN_IN, "iat": NOW, "exp": NOW + 60, "jti": "1"}
GOOD = jws(SAYS)
HEAD, BODY, TAIL = GOOD.split(".")
B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
ES256 = {"alg": "ES256"}
UNREADABLE = {
    "nothing": "", "no text": None, "two parts": f"{HEAD}.{BODY}", "four parts": GOOD + ".x", "an empty part": f"{HEAD}..{TAIL}",
    "a long one": jws({**SAYS, "more": "x" * asi.MAX_CHARS}), "padding": f"{HEAD}=.{BODY}.{TAIL}", "a space": GOOD + " ",
    "another alphabet": f"{HEAD}.{BODY}.{'+' + TAIL[1:]}", "a letter that is none": f"{HEAD}.{BODY}é.{TAIL}",
    "the same signature in another spelling": f"{HEAD}.{BODY}.{TAIL[:-1]}{B64[B64.index(TAIL[-1]) ^ 1]}",
    "no JSON": f"{HEAD}.{part(b'hello')}.{TAIL}", "a list": f"{HEAD}.{part([1])}.{TAIL}", "no UTF-8": f"{HEAD}.{part(bytes([255]))}.{TAIL}",
    "a name twice": jws(b'{"iss": "a", "iss": "b"}'), "a name twice in the header": jws(SAYS, header=b'{"alg": "none", "alg": "ES256"}'),
    "no number": jws(b'{"iat": NaN}'), "one inside the other": jws(b'{"a":' * 500 + b"1" + b"}" * 500), "deeper": jws(b"[" * 2500),
    "no algorithm": jws(SAYS, header={}), "none": jws(SAYS, header={"alg": "none"}), "HS256": jws(SAYS, header={"alg": "HS256"}),
    "a small letter": jws(SAYS, header={"alg": "es256"}), "ES384": jws(SAYS, header={"alg": "ES384"}), "crit": jws(SAYS, crit=["exp"]),
    "a short signature": f"{HEAD}.{BODY}.{b64u(bytes(63))}", "a long signature": f"{HEAD}.{BODY}.{b64u(bytes(96))}",
    "another type": jws(SAYS, typ="at+jwt"), "a type that is no text": jws(SAYS, typ=["jwt"]), "the proof's type": jws(SAYS, typ="own-key+jwt"),
}


@pytest.mark.parametrize("what", list(UNREADABLE))
def test_a_statement_that_cannot_be_read_is_a_400_and_nobody_is_asked_about_it(what):
    with pytest.raises(TypedRefusal) as e:
        asyncio.run(asi.sign_in(None, {"client_assertion": UNREADABLE[what]}))                   # no database: it would fail on it
    assert (e.value.status_code, e.value.error_type) == (400, "signed_request_form") and not hasattr(e.value, "context")


def test_deep_json_is_no_crash():
    assert UNREADABLE["one inside the other"].count(".") == 2 and len(UNREADABLE["deeper"]) < asi.MAX_CHARS


def test_the_signature_is_the_keys_over_these_very_bytes():
    s = asi._read(GOOD, ("", "jwt"))
    assert s.by(KEY.public_key()) and not s.by(ec.generate_private_key(ec.SECP256R1()).public_key())
    other = asi._read(f"{HEAD}.{part({**SAYS, 'jti': '2'})}.{TAIL}", ("", "jwt"))
    nothing = asi._read(f"{HEAD}.{BODY}.{b64u(bytes(64))}", ("", "jwt"))
    assert not other.by(KEY.public_key()) and not nothing.by(KEY.public_key())


def test_neither_the_statement_nor_why_it_failed_is_written_down_whole(world, monkeypatch, caplog):
    async def refuse(db, fields):
        raise asi._refused(401, "signed_request_used", "This signed request was used before.")
    monkeypatch.setattr(asi, "sign_in", refuse)
    with caplog.at_level(logging.DEBUG):
        r = world.post(b"client_assertion=" + GOOD.encode() + b"&client_assertion_type=" + TYPE.encode())
    assert r.status_code == 401 and "signed_request_used" in caplog.text
    assert GOOD not in caplog.text and TAIL not in caplog.text


# ── the proof ────────────────────────────────────────────────────────────────────────────────────────────────────

AGENT = SimpleNamespace(did=DID, client_id="c-0")
PROVES = {**SAYS, "aud": HERE + asi.OWN_KEY}


def proves(claims=None, key=KEY, typ="own-key+jwt", **header):
    return jws({**PROVES, "iat": int(time.time()), "exp": int(time.time()) + 60, **(claims or {})}, key, typ=typ, **{"jwk": jwk(), **header})


def test_a_proof_gives_the_key_it_is_signed_by():
    assert asi.proof(proves(), AGENT) == KEY.public_key()
    assert asi.proof(proves({"iss": "c-0", "sub": "c-0", "jti": None}, typ="application/OWN-KEY+JWT"), AGENT) == KEY.public_key()


P = 2 ** 256 - 2 ** 224 + 2 ** 192 + 2 ** 96 - 1
NO_KEY = {
    "none": None, "text": "x", "another curve": {**jwk(), "crv": "P-384"}, "another kind": {**jwk(), "kty": "RSA"}, "one half": {k: v for k, v in jwk().items() if k != "y"},
    "the private half too": {**jwk(), "d": b64u(bytes(32))}, "an id beside it": {**jwk(), "kid": "x"}, "a short half": {**jwk(), "x": b64u(bytes(31))},
    "no point of the curve": {**jwk(), "y": jwk()["x"]}, "past the field": {**jwk(), "x": b64u((P + 1).to_bytes(32, "big"))}, "a number": {**jwk(), "x": 5},
    "a list": {**jwk(), "kty": ["EC"]}, "the point at infinity": {**jwk(), "x": b64u(bytes(32)), "y": b64u(bytes(32))},
}


@pytest.mark.parametrize("what", list(NO_KEY))
def test_a_proof_without_a_public_key_of_the_curve_is_refused(what):
    with pytest.raises(TypedRefusal) as e:
        asi.proof(proves(jwk=NO_KEY[what]), AGENT)
    assert (e.value.status_code, e.value.error_type) == (400, "signed_request_form") and "P-256 public key" in e.value.detail


@pytest.mark.parametrize("claims,kind", [
    ({"iss": None}, "names"), ({"sub": "did:theprotocol:other"}, "names"), ({"aud": HERE + asi.SIGN_IN}, "address"), ({"aud": None}, "address"),
    ({"iat": NOW - 4000, "exp": NOW - 3900}, "time"), (lambda now: {"iat": now + 3600, "exp": now + 3700}, "time"), ({"exp": None}, "time"),
    ({"exp": NOW + 10 ** 6}, "time")])
def test_a_proof_is_for_this_agent_at_this_address_now(claims, kind):
    if callable(claims):   # 91-MT: a proof from the future is dated at its use; from NOW it would stop being one 59 minutes into a run
        claims = claims(int(time.time()))
    with pytest.raises(TypedRefusal) as e:
        asi.proof(proves(claims), AGENT)
    assert (e.value.status_code, e.value.error_type) == (400, f"signed_request_{kind}")


# ── tokens ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_tokens_of_an_agent_that_never_had_a_key_released_are_what_they_were():
    stored = "$2b$12$" + "x" * 53
    was = hmac.new(security.SECRET_KEY.encode(), b"agent-credential\x00" + stored.encode(), hashlib.sha256).hexdigest()[:32]
    version = security.agent_credential_version
    assert version(SimpleNamespace(hashed_client_secret=stored)) == version(SimpleNamespace(hashed_client_secret=stored, credential_epoch=None)) == was
    later = [version(SimpleNamespace(hashed_client_secret=stored, credential_epoch=n)) for n in (0, 1, 2)]
    assert len({was, *later}) == 4
    assert version(SimpleNamespace(hashed_client_secret="a", credential_epoch=12)) != version(SimpleNamespace(hashed_client_secret="a1", credential_epoch=2))
    assert version(SimpleNamespace(hashed_client_secret=None, credential_epoch=1)) is None


# ── who gives an agent another secret ──────────────────────────────────────────────────────

def test_the_secret_of_an_agent_that_stands_is_written_in_five_places():
    """Each of them is settled for an agent whose secret is off: the reset is the owner's and switches it on, an administrator's rotation is
    refused, switching off writes one nobody has, the end of an account leaves none, and an administrator's gift of the agent to another owner
    writes one nobody knows (the new owner resets it, which switches it on). Whoever else writes one makes a new row. Nobody takes a row out
    but the administrator's deletion."""
    written, taken_out, sql = set(), set(), []
    for p in sorted(SRC.rglob("*.py")):
        rel, source = p.relative_to(SRC).as_posix(), p.read_text(encoding="utf-8")
        if rel.startswith("api_tests/") or not ("hashed_client_secret" in source or "DELETE FROM agents" in source or "db.delete(agent)" in source):
            continue
        for fn in ast.walk(ast.parse(source)):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
                if any(getattr(x, "attr", None) == "hashed_client_secret" for t in targets for x in ast.walk(t)):
                    written.add((rel, fn.name))
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    said = " ".join(node.value.split())
                    if re.search(r"(UPDATE|ON CONFLICT)\b.*\bhashed_client_secret|DELETE FROM agents\b", said):
                        sql.append((rel, fn.name, said[:80]))
                if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "delete" and [getattr(a, "id", None) for a in node.args] == ["agent"]:
                    taken_out.add((rel, fn.name))
    assert written == {("routers/onboarding.py", "reset_agent_credentials"), ("routers/admin_agents.py", "rotate_credentials"),
                       ("routers/agent_key.py", "switch_client_secret_off"), ("routers/account_deletion.py", "anonymize_developer"),
                       ("services/owner_change.py", "end_what_the_old_owner_holds")}
    assert {rel for rel, _ in taken_out} == {"routers/admin_agents.py"} and sql == []


# ── who makes a key for an agent ─────────────────────────────────────────────────────────────────────────────────

def test_spire_makes_a_key_for_an_agent_only_where_its_own_was_asked_about():
    """An entry at SPIRE hands a key of SPIRE's making to the container that wears the agent's label, and a mint hands one out. While
    a registry holds the agent's own key neither may happen: every way goes through services/agent_own_key.identity, or through
    enable-mtls, which asks certificate_for. Two others are no agent's enrollment here: the registry's own drill with a victim of
    its own, and what an operator of this frame has asked for, for an agent of its own."""
    meant = {("routers/agent_mtls.py", "enable_mtls"), ("routers/agent_mtls.py", "_attach_delivery"), ("routers/agent_mtls.py", "register_agent_spire_proxy"),
             ("routers/agent_mtls.py", "mint_agent_svid_proxy"), ("background_tasks/revocation_drill.py", "_run_drill"),
             ("background_tasks/revocation_drill.py", "_ensure_victim_enrolled")}
    called, handed, loose = set(), set(), set()
    for p in sorted(SRC.rglob("*.py")):
        rel = p.relative_to(SRC).as_posix()
        text = p.read_text(encoding="utf-8")
        if rel == "services/agent_spire.py" or not ("register_agent_spire_entry" in text or "mint_agent_svid" in text):
            continue
        tree = ast.parse(text)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "attr", getattr(node.func, "id", None))
                if name in ("register_agent_spire_entry", "mint_agent_svid"):
                    called.add((rel, fn.name))
                for arg in node.args:
                    if getattr(arg, "id", None) == "register_agent_spire_entry":
                        (handed if name == "identity" else loose).add((rel, fn.name))
    assert loose == set() and called == meant, (called - meant, meant - called, loose)
    assert handed == {("routers/agent_mtls.py", "admin_enroll_agent"), ("routers/admin_agents.py", "force_mtls_enrol"),
                      ("services/coordinated_suspension.py", "_ironhand_enroll")}
