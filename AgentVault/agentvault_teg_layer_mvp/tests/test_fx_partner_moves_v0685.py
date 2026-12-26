"""V0685 85-B2: a frame of a partner root moves value here only out of the FX reserve, within its cap, while it is active.

TEG_FX_PARTNERS names the trust domains of a partner root's frames (core/partner_fence). With the real admin check, the
real FX mover and real sessions:
  - a named partner reads the reserve and is paid out of it, to an agent or the fee collector, within its TEG_FX_PEERS cap,
    in every TEG_ADMIN_SCOPE_MODE (off included: a same-root peer stays unscoped there, as before);
  - it moves nothing into the reserve and nothing to the treasury, in every scope mode;
  - it reads and moves nothing while this TEG's live copy of its registry's partner list is missing, stale or does not
    name it, nor when TEG_FX_PARTNERS does not name it; a move it already made is still answered under its key;
  - under the licence copy's enforce, the registry's refused list holds it except while the live list holds it active;
  - a certificate a partner root's CA signed for this frame's own registry or a same-root peer moves nothing, and a
    request carrying a partner's certificate never rides the shared admin key;
  - off the two FX routes it is answered 403 before any route runs (the middleware);
  - it pays only an account this TEG holds (the fee collector aside): a receiver with no account is refused (404) before
    anything is recorded or moved, so the paying frame refunds; it is answered about a key only when the move under it is
    its own (fx_peer_moves), and nothing when that record cannot be read.
Every scenario ends with the sum of all balances it started with: no unit is created or lost. Without a partner named
nothing changes (the controls, with the self-signed certificates the older suites mint).

Through FastAPI with this frame's terminator marker and certificates minted here (a CA per trust domain, a trust bundle
in a temporary SVID_CERT_DIR), against a THROWAWAY Postgres (DATABASE_URL), never a production schema. Runner style
(python tests/test_fx_partner_moves_v0685.py) for the CI job's "<passed>/<total> passed".

RED on 1ab4754e6: with the scope off a partner moves into the reserve, past its cap and to the treasury; a stale or
missing partner list stops nothing; a partner CA's certificate moves as this frame's own registry, uncapped; the shared
key passes beside a partner's certificate; the other admin routes run for a partner.
RED on 0d919f283: a partner pays an account this TEG did not hold (opened for it from the reserve), and is answered about
a move another frame made under the same key.
V0685 85-B3: a frame whose treaty drains starts no move and reads nothing, and is still answered a move it made, while
the live list naming it draining is fresh and TEG_FX_PARTNERS names it; the stop this frame's registry places after a
withdrawal holds every new move and read of the partner (not its replays, not a same-root peer) until it ends; the FX
peers read says each named frame's cap and what it took. RED on c0c9e1d3c: a draining frame is refused its replays
under the licence's enforce, and there is no stop and no peers read. A peer whose use cannot be read is named with its
error, and the peers after it are still read.
"""
import asyncio
import datetime
import itertools
import os
import signal
import sys
import tempfile
import time
import urllib.parse
import uuid
from decimal import Decimal

sys.path.insert(0, "/app")

OWN, PEER, PARTNER, OTHER_PARTNER = ("sandbox-a.theprotocol.cloud", "sandbox-b.theprotocol.cloud",
                                     "partner-x.example", "partner-y.example")
SECRET = "test-only-marker-0123456789-abcdefghijkl"   # a made-up value of the right shape, never a real secret
KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718"   # a made-up admin key of a real key's shape
CERT_DIR = tempfile.mkdtemp(prefix="teg-partner-certs-")
os.environ.update({
    "SPIRE_TRUST_DOMAIN": OWN, "TRUSTED_SPIFFE_DOMAINS": ",".join((OWN, PEER, PARTNER, OTHER_PARTNER)),
    "TEG_PROXY_TRUST_SECRET": SECRET, "TEG_MTLS_REQUIRED": "true", "TEG_OWN_SPIFFE_ID": f"spiffe://{OWN}/service/teg-layer",
    "TEG_HOME_FRAME_GUARD_ENABLED": "false", "AUDITED_BALANCE_ENABLED": "true", "SVID_CERT_DIR": CERT_DIR,
})
for _name in ("TEG_ADMIN_SCOPE_MODE", "TEG_PEER_ADMIN_ROUTES", "TEG_FX_PEERS", "TEG_FX_PARTNERS",
              "TEG_FEDERATION_LICENCE_MODE", "TEG_PARTNER_LIST_MAX_AGE_SECONDS", "TEG_LICENCE_REFRESH_SECONDS"):
    os.environ.pop(_name, None)
for _k, _v in (("AVTP_SYSTEM_API_KEY", "x" * 40), ("TEG_TOKEN_SIGNING_KEY", "y" * 64)):
    os.environ.setdefault(_k, _v)   # the two secrets Settings refuses to start without (dummies, as CI's)

from cryptography import x509                                                     # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization                  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec                          # noqa: E402
from cryptography.x509.oid import NameOID                                         # noqa: E402
from fastapi import FastAPI                                                       # noqa: E402
from fastapi.testclient import TestClient                                         # noqa: E402
from sqlalchemy import create_engine, func, text                                  # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402

from src.teg_core_service.database.models import (                                # noqa: E402
    Base, AgentTEGProfile, SystemConfig, TEGTransaction,
)
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
import src.teg_core_service.api.v1.endpoints_treasury as tr                       # noqa: E402
import src.teg_core_service.core.internal_auth as ia                              # noqa: E402
import src.teg_core_service.core.licence_gate as lg                               # noqa: E402

try:
    import src.teg_core_service.api.v1.endpoints_licence as el                   # noqa: E402
except ImportError:   # RED on the tip before 85-B3: there is no such module
    el = None

try:
    import src.teg_core_service.core.partner_fence as pf                          # noqa: E402
except ImportError:   # RED on the tip before this change: there is no such module
    pf = None

OWN_REG = f"spiffe://{OWN}/service/sbx-alpha-registry"
PEER_REG = f"spiffe://{PEER}/service/sbx-beta-registry"
PARTNER_REG = f"spiffe://{PARTNER}/service/registry"
OTHER_PARTNER_REG = f"spiffe://{OTHER_PARTNER}/service/registry"
RESERVE = tr._FX_RESERVE_DID
AGENT = f"did:theprotocol:{OWN}:agent-one"
AGENT2 = f"did:theprotocol:{OWN}:agent-two"
FEECOLL = "teg:system:fee_collector"
TREASURY = "did:theprotocol:teg_system_treasury"
MOVE, READ, INFO = "/api/v1/admin/fx/move", "/api/v1/admin/fx/reserve", "/api/v1/admin/treasury/info"
FXREF_LIVE = ("CREATE UNIQUE INDEX IF NOT EXISTS uq_teg_tx_fxref_live ON teg_transactions (attached_message) "
              "WHERE attached_message LIKE 'fxref:%' AND status IN ('pending', 'completed') "
              "AND timestamp > '2026-06-13T00:00:00+00:00'")

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw), pool_size=10, max_overflow=10)
SessionLocal = sessionmaker(bind=engine)


async def _ledger_ok(*a, **k):
    return None

tr.require_ledger = _ledger_ok


def _db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


APP = FastAPI()
APP.include_router(tr.router, prefix="/api/v1/admin")
if el is not None:
    APP.include_router(el.router, prefix="/api/v1/admin")
APP.dependency_overrides[tr.get_db] = _db
if pf is not None:
    APP.add_middleware(pf.PartnerFence)
CLIENT = TestClient(APP, raise_server_exceptions=False)
_SEQ = itertools.count(1)


# ------------------------------------------------------------------------------------------------ certificates
def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca(td):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(_name(f"ca {td}")).issuer_name(_name(f"ca {td}"))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(f"spiffe://{td}")]),
                           critical=False)
            .sign(key, hashes.SHA256()))
    return cert, key


CAS = {td: _ca(td) for td in (OWN, PEER, PARTNER, OTHER_PARTNER)}
# V0685 85-B3X: the registry's view of the trust bundles, each CA under the trust domain it names (as SPIRE files them)
VIEW = {td: [c.fingerprint(hashes.SHA256()).hex()] for td, (c, _) in CAS.items()}
with open(os.path.join(CERT_DIR, "bundle.0.pem"), "wb") as _fh:
    _fh.write(b"".join(c.public_bytes(serialization.Encoding.PEM) for c, _ in CAS.values()))
_CERTS = {}


def _cert_pem(uri, signer=None):
    """A leaf naming `uri`, signed by the CA of `signer` (a trust domain; default the uri's own), or self-signed when
    signer is "self" (what the older suites mint)."""
    td = uri[len("spiffe://"):].split("/", 1)[0]
    signer = signer or td
    if (uri, signer) not in _CERTS:
        key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.datetime.now(datetime.timezone.utc)
        issuer_cert, issuer_key = (None, key) if signer == "self" else CAS[signer]
        cert = (x509.CertificateBuilder().subject_name(_name("workload"))
                .issuer_name(_name("workload") if issuer_cert is None else issuer_cert.subject)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(hours=2))
                .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), critical=False)
                .sign(issuer_key, hashes.SHA256()))
        _CERTS[(uri, signer)] = urllib.parse.quote(cert.public_bytes(serialization.Encoding.PEM).decode())
    return _CERTS[(uri, signer)]


def _headers(caller, signer=None, token=None):
    h = {"X-SSL-Client-Cert": _cert_pem(caller, signer), "X-SSL-Client-Verify": "SUCCESS", "X-TEG-Proxy-Auth": SECRET}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def move(caller, frm, to, amount, key=None, signer=None, token=None):
    body = {"from_did": frm, "to_did": to, "amount": str(amount), "reason": "fx_swap_credit",
            "idempotency_key": key or f"fxpartner-test-{next(_SEQ)}-{uuid.uuid4().hex[:8]}"}
    return CLIENT.post(MOVE, headers=_headers(caller, signer, token), json=body)


def read(caller, signer=None):
    return CLIENT.get(READ, headers=_headers(caller, signer))


# ------------------------------------------------------------------------------------------------ state
def live_list(partner=(PARTNER,), refused=(), mode="off", age=0.0, draining=()):
    """One live read of the registry's verdicts, `age` seconds ago."""
    async def fetch():
        verdicts = {td: "partner" for td in set(partner) | set(refused)}
        verdicts.update({td: "draining" for td in draining})
        return {"mode": mode, "local_trust_domain": OWN, "refused": list(refused), "partner": list(partner),
                "draining": list(draining), "verdicts": verdicts, "bundle_domains": VIEW}
    t = time.monotonic() - age
    assert asyncio.run(lg.refresh_once(fetch=fetch, now=lambda: t)), lg._STATE.get("last_error")


def seed(peers=f"{PEER}=100,{PARTNER}=50", partners=PARTNER, mode=None):
    os.environ["TEG_FX_PEERS"] = peers
    for name, value in (("TEG_FX_PARTNERS", partners), ("TEG_ADMIN_SCOPE_MODE", mode)):
        if value:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)
    os.environ.pop("TEG_FEDERATION_LICENCE_MODE", None)
    lg._STATE.update(mode="off", local="", refused=frozenset(), verdicts={}, loaded_at=0.0, last_error="",
                     partner=frozenset(), partner_read_at=0.0, draining=frozenset(),
                     bundle_view={td: frozenset(v) for td, v in VIEW.items()})
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text(FXREF_LIVE))
    db = SessionLocal()
    try:
        for aid, bal in ((AGENT, 100), (AGENT2, 0), (RESERVE, 1000), (FEECOLL, 0), (TREASURY, 500)):
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(bal), audited_balance=Decimal(bal),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=50,
                                   account_status="active"))
        db.add(SystemConfig(key="fee_collection_address", value=FEECOLL))
        db.add(SystemConfig(key="treasury_did", value=TREASURY))
        db.commit()
    finally:
        db.close()


def balances():
    db = SessionLocal()
    try:
        return {p.agent_id: p.token_balance for p in db.query(AgentTEGProfile).all()}
    finally:
        db.close()


def total():
    return sum(balances().values(), Decimal("0"))


def transactions():
    db = SessionLocal()
    try:
        return db.query(func.count(TEGTransaction.transaction_id)).scalar()
    finally:
        db.close()


def attributed():
    with engine.connect() as c:
        return dict(c.execute(text("SELECT idempotency_key, peer_trust_domain FROM fx_peer_moves")).all())


def _ok(r, what):
    assert r.status_code == 200, f"{what}: {r.status_code} {r.text[:300]}"


def _refused(r, code, what, says=None):
    assert r.status_code == code, f"{what}: expected {code}, got {r.status_code} {r.text[:300]}"
    if says:
        assert says in r.text, f"{what}: {r.text[:300]}"


# ------------------------------------------------------------------------------------------------ the scenarios
def test_a_partner_is_paid_out_of_the_reserve_within_its_cap_with_the_scope_off():
    seed(mode="off")
    live_list()
    t0 = total()
    _ok(read(PARTNER_REG), "a partner's reserve read")
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 40, key="partner-credit-1"), "a partner's credit leg")
    _ok(move(PARTNER_REG, "@fx_reserve", "@fee_collector", 1, key="partner-fee-1"), "a partner's fee leg")
    _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 10), 429, "a move past a partner's cap", says="cap")
    b = balances()
    assert b[AGENT2] == Decimal("40") and b[FEECOLL] == Decimal("1") and b[RESERVE] == Decimal("959"), b
    assert attributed() == {"partner-credit-1": PARTNER, "partner-fee-1": PARTNER}, attributed()
    # the control: with the scope off a same-root peer stays unscoped, its moves neither capped nor counted, as before
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 150), "a same-root peer with the scope off")
    assert set(attributed()) == {"partner-credit-1", "partner-fee-1"}, attributed()
    assert total() == t0


def test_a_partner_moves_only_out_of_the_reserve_in_every_scope_mode():
    for mode in ("off", "shadow", "enforce"):   # unset is enforce
        seed(mode=mode)
        live_list()
        before, n = balances(), transactions()
        for frm, to, what in ((AGENT, "@fx_reserve", "an agent's units into the reserve"),
                              ("@fx_reserve", "@treasury", "the reserve to the treasury"),
                              ("@fx_reserve", TREASURY, "the reserve to the treasury by its id")):
            _refused(move(PARTNER_REG, frm, to, 5), 403, f"{mode}: a partner moved {what}")
        assert balances() == before and transactions() == n, f"{mode}: a refused partner moved something"


def test_a_partner_reads_and_moves_nothing_without_a_fresh_live_list():
    for setup, says in (
            (lambda: None, "not read"),                                                   # never read
            (lambda: live_list(age=10_000), "s old"),                                     # stale
            (lambda: live_list(partner=(OTHER_PARTNER,)), "no active partner"),           # not on the list
            (lambda: (lg.apply_payload({"mode": "off", "local_trust_domain": OWN, "verdicts": {}, "refused": [],
                                         "partner": [PARTNER]}, now=time.monotonic())), "not read"),   # no live read
    ):
        seed()
        setup()
        before, n = balances(), transactions()
        _refused(read(PARTNER_REG), 403, f"a partner read the reserve ({says})", says=says)
        _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 5), 403, f"a partner moved ({says})", says=says)
        assert balances() == before and transactions() == n, f"{says}: a refused partner moved something"
    # a partner the registry lists but TEG_FX_PARTNERS does not name: fenced, and moves nothing
    seed(peers=f"{PEER}=100,{PARTNER}=50,{OTHER_PARTNER}=50")
    live_list(partner=(PARTNER, OTHER_PARTNER))
    before = balances()
    _refused(move(OTHER_PARTNER_REG, "@fx_reserve", AGENT2, 5), 403, "a partner the env does not name moved",
             says="TEG_FX_PARTNERS")
    _refused(CLIENT.get(INFO, headers=_headers(OTHER_PARTNER_REG)), 403, "a reported partner off the FX routes")
    assert balances() == before


def test_a_move_a_partner_made_is_answered_after_its_list_goes_stale():
    seed()
    live_list()
    t0 = total()
    first = move(PARTNER_REG, "@fx_reserve", AGENT2, 7, key="partner-settle-1")
    _ok(first, "a partner's move")
    live_list(age=10_000)
    again = move(PARTNER_REG, "@fx_reserve", AGENT2, 7, key="partner-settle-1")
    _ok(again, "the replay of a move a partner made")
    assert again.json().get("idempotent_replay") is True and again.json()["transaction_id"] == first.json()["transaction_id"]
    _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 7), 403, "a new move on a stale list")
    assert balances()[AGENT2] == Decimal("7") and total() == t0


def test_under_licence_enforce_only_an_active_named_partner_crosses():
    seed()
    os.environ["TEG_FEDERATION_LICENCE_MODE"] = "enforce"
    try:
        live_list(refused=(PARTNER,), mode="enforce")
        t0 = total()
        _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 3), "an active named partner under the licence's enforce")
        live_list(partner=(), refused=(PARTNER,), mode="enforce")
        before = balances()
        _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 3), 403, "a partner the live list no longer holds")
        assert balances() == before and total() == t0
    finally:
        os.environ.pop("TEG_FEDERATION_LICENCE_MODE", None)


def test_a_partner_root_cannot_sign_for_this_frame_or_a_same_root_peer():
    seed()
    live_list()
    before, n = balances(), transactions()
    for caller in (OWN_REG, PEER_REG):
        _refused(move(caller, "@fx_reserve", AGENT2, 500, signer=PARTNER), 403,
                 f"a partner CA's certificate moved as {caller}")
        _refused(move(caller, AGENT, "@fx_reserve", 5, signer=PARTNER), 403,
                 f"a partner CA's certificate moved an agent's units as {caller}")
    assert balances() == before and transactions() == n, "a certificate a partner root signed moved something"
    # the controls: each domain's own CA
    _ok(move(OWN_REG, "@fx_reserve", AGENT2, 500), "this frame's own registry")
    _ok(read(PEER_REG), "a same-root peer's reserve read")


def test_a_partner_certificate_never_rides_the_shared_key():
    seed()
    live_list()
    os.environ["TEG_MTLS_REQUIRED"] = "false"
    saved = ia._admin_key
    ia._admin_key = lambda: KEY
    try:
        t0, before, n = total(), balances(), transactions()
        # a certificate refused for its root, or one of a partner root that is no internal identity: the key does not help
        # V0688 87-TC: the first is refused at the fence now, for this route as for every other (no CA of the trust domain it names signed it), before
        # the route's own rule is asked: the same 403, nothing moved, and the fence's words
        for caller, signer, what, says in ((OWN_REG, PARTNER, "a partner-signed certificate for this frame beside the key", "signed this certificate directly"),
                                           (f"spiffe://{PARTNER}/workload/x", None, "a partner workload beside the key", "partner rule")):
            _refused(move(caller, "@fx_reserve", AGENT2, 5, signer=signer, token=KEY), 403, what, says=says)
            _refused(move(caller, AGENT, "@fx_reserve", 5, signer=signer, token=KEY), 403, what + " (into the reserve)")
        assert balances() == before and transactions() == n, "the key moved something beside a partner's certificate"
        # a partner's own certificate beside the key is still the partner: capped, counted, and held to its live list
        _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 5, key="partner-keyed-1", token=KEY), "a partner beside the key")
        assert attributed() == {"partner-keyed-1": PARTNER}, attributed()
        _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 60, token=KEY), 429, "the key lifted a partner's cap")
        _refused(move(PARTNER_REG, AGENT, "@fx_reserve", 5, token=KEY), 403, "the key let a partner fill the reserve")
        live_list(age=10_000)
        _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 5, token=KEY), 403, "the key stood in for a stale list")
        # the control: the key alone moves, as before, and is no peer
        r = CLIENT.post(MOVE, headers={"Authorization": f"Bearer {KEY}"},
                        json={"from_did": "@fx_reserve", "to_did": AGENT2, "amount": "5", "reason": "fx_swap_credit",
                              "idempotency_key": "partner-test-keyonly-1"})
        _ok(r, "the shared key alone")
        assert set(attributed()) == {"partner-keyed-1"}, attributed()
        assert balances()[AGENT2] == Decimal("10") and total() == t0
    finally:
        ia._admin_key = saved
        os.environ["TEG_MTLS_REQUIRED"] = "true"


def test_off_the_fx_routes_a_partner_is_answered_before_any_route_runs():
    seed()
    live_list()
    r = CLIENT.get(INFO, headers=_headers(PARTNER_REG))
    _refused(r, 403, "a partner read the treasury", says="nothing was run")
    r = CLIENT.post("/api/v1/cross-teg/prepare", headers=_headers(PARTNER_REG), json={})
    _refused(r, 403, "a partner reached a two-phase route", says="partner root")
    _ok(read(PARTNER_REG), "the FX read stays open")


def test_without_a_partner_named_nothing_changes():
    seed(peers=f"{PEER}=100", partners=None, mode="enforce")
    t0 = total()
    # the older suites' self-signed certificates still read: no certificate is bound to its root
    _ok(move(OWN_REG, "@fx_reserve", AGENT2, 300, signer="self"), "this frame's registry, self-signed")
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 50, signer="self"), "a same-root peer, self-signed")
    _refused(move(PEER_REG, AGENT, "@fx_reserve", 5, signer="self"), 403, "a same-root peer into the reserve")
    _ok(CLIENT.get(INFO, headers=_headers(OWN_REG, "self")), "the treasury read")
    assert total() == t0


def test_a_partner_pays_no_account_this_teg_does_not_hold():
    seed()
    live_list()
    t0, n = total(), transactions()
    typo = f"did:theprotocol:{OWN}:agent-0ne"   # a DID with no account on this TEG
    _refused(move(PARTNER_REG, "@fx_reserve", typo, 5, key="partner-typo-1"), 404, "a partner paid an unknown account",
             says="holds no account")
    assert typo not in balances(), "an account was opened for a DID this TEG did not hold"
    assert transactions() == n and attributed() == {} and total() == t0, (transactions(), attributed())
    # the receiver's account opened by its registry: the same move now pays it
    db = SessionLocal()
    try:
        db.add(AgentTEGProfile(agent_id=typo, token_balance=Decimal("0"), audited_balance=Decimal("0"),
                               locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=0,
                               account_status="active"))
        db.commit()
    finally:
        db.close()
    _ok(move(PARTNER_REG, "@fx_reserve", typo, 5, key="partner-typo-2"), "a partner paying an account this TEG holds")
    # the fee leg pays the fee collector even before it holds a row here
    with engine.begin() as c:
        c.execute(text("DELETE FROM agent_teg_profiles WHERE agent_id = :a"), {"a": FEECOLL})
    _ok(move(PARTNER_REG, "@fx_reserve", "@fee_collector", 1, key="partner-fee-new-1"), "a partner's fee leg")
    b = balances()
    assert b[typo] == Decimal("5") and b[FEECOLL] == Decimal("1"), b
    # the controls: this frame's own registry and a same-root peer open the account on first payment, as before
    for caller, did in ((OWN_REG, f"did:theprotocol:{OWN}:agent-new-own"), (PEER_REG, f"did:theprotocol:{OWN}:agent-new-peer")):
        _ok(move(caller, "@fx_reserve", did, 2), f"{caller} paying an account it opens")
        assert balances().get(did) == Decimal("2"), (caller, balances().get(did))


def test_a_partner_is_answered_only_about_its_own_moves():
    seed()
    live_list()
    t0 = total()
    _ok(move(OWN_REG, "@fx_reserve", AGENT2, 5, key="own-move-1"), "this frame's own registry's move")
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 6, key="peer-move-1"), "a same-root peer's move")
    first = move(PARTNER_REG, "@fx_reserve", AGENT2, 7, key="partner-own-1")
    _ok(first, "a partner's move")
    before, n = balances(), transactions()
    for key, amount, what in (("own-move-1", 5, "this frame's own move"), ("peer-move-1", 6, "a same-root peer's move")):
        r = move(PARTNER_REG, "@fx_reserve", AGENT2, amount, key=key)
        _refused(r, 403, f"a partner was answered about {what}", says="not this frame's")
        assert "from_balance" not in r.text and "to_balance" not in r.text, r.text[:300]
    again = move(PARTNER_REG, "@fx_reserve", AGENT2, 7, key="partner-own-1")
    _ok(again, "the replay of a partner's own move")
    assert again.json().get("idempotent_replay") is True and again.json()["transaction_id"] == first.json()["transaction_id"]
    live_list(age=10_000)   # its list gone stale: its own move is still answered, another frame's still is not
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 7, key="partner-own-1"), "a partner's own move on a stale list")
    _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 5, key="own-move-1"), 403, "a stale partner asked about this frame's move")
    assert balances() == before and transactions() == n, "a refused partner moved something"
    # the record of the moves cannot be read: nothing is answered to a partner, nothing moves
    with engine.begin() as c:
        c.execute(text("ALTER TABLE fx_peer_moves RENAME TO fx_peer_moves_away"))
    try:
        _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 7, key="partner-own-1"), 503, "an unreadable record", says="could not be read")
    finally:
        with engine.begin() as c:
            c.execute(text("ALTER TABLE fx_peer_moves_away RENAME TO fx_peer_moves"))
    # the controls: a same-root peer is answered a replay of the same move, of its own, and this frame's registry a
    # replay of the peer's move, as before
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 5, key="own-move-1"), "a same-root peer's replay")
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 6, key="peer-move-1"), "a same-root peer's replay of its own move")
    _ok(move(OWN_REG, "@fx_reserve", AGENT2, 6, key="peer-move-1"), "this frame's registry asking about a peer's move")
    assert balances() == before and total() == t0


def test_a_draining_partner_starts_nothing_and_is_answered_its_own_moves():
    seed()
    os.environ["TEG_FEDERATION_LICENCE_MODE"] = "enforce"
    try:
        live_list(refused=(PARTNER,), mode="enforce")
        t0 = total()
        first = move(PARTNER_REG, "@fx_reserve", AGENT2, 4, key="partner-drain-1")
        _ok(first, "an active partner's move")
        # the treaty drains: the registry lists the frame as draining, no longer as active
        live_list(partner=(), refused=(PARTNER,), mode="enforce", draining=(PARTNER,))
        before, n = balances(), transactions()
        again = move(PARTNER_REG, "@fx_reserve", AGENT2, 4, key="partner-drain-1")
        _ok(again, "the replay of a move a draining partner made")
        assert again.json().get("idempotent_replay") is True and again.json()["transaction_id"] == first.json()["transaction_id"]
        _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 4), 403, "a draining partner's new move", says="draining")
        _refused(read(PARTNER_REG), 403, "a draining partner's reserve read", says="draining")
        assert balances() == before and transactions() == n
        # its draining list gone stale: under enforce it no longer even reaches the FX move
        live_list(partner=(), refused=(PARTNER,), mode="enforce", draining=(PARTNER,), age=10_000)
        _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 4, key="partner-drain-1"), 403, "a stale draining partner's replay")
        assert total() == t0
        # a draining frame TEG_FX_PARTNERS does not name crosses nothing
        seed(peers=f"{PEER}=100,{PARTNER}=50,{OTHER_PARTNER}=50")
        os.environ["TEG_FEDERATION_LICENCE_MODE"] = "enforce"
        live_list(partner=(), refused=(PARTNER, OTHER_PARTNER), mode="enforce", draining=(PARTNER, OTHER_PARTNER))
        _refused(move(OTHER_PARTNER_REG, "@fx_reserve", AGENT2, 1), 403, "a draining partner the env does not name")
    finally:
        os.environ.pop("TEG_FEDERATION_LICENCE_MODE", None)


def _stop(caller, domains, seconds=None):
    body = {"trust_domains": list(domains)}
    if seconds is not None:
        body["seconds"] = seconds
    return CLIENT.post("/api/v1/admin/licence/partner-stop", headers=_headers(caller), json=body)


def test_a_stopped_partner_starts_nothing_until_the_stop_ends():
    seed()
    live_list()
    registry_url = os.environ.get("REGISTRY_URL")
    os.environ["REGISTRY_URL"] = "http://127.0.0.1:9"   # the stop's own read of the registry fails at once here
    try:
        _stopped_partner_scenario()
    finally:
        if registry_url is None:
            os.environ.pop("REGISTRY_URL", None)
        else:
            os.environ["REGISTRY_URL"] = registry_url


def _stopped_partner_scenario():
    t0 = total()
    first = move(PARTNER_REG, "@fx_reserve", AGENT2, 5, key="partner-stop-1")
    _ok(first, "a partner's move before the stop")
    for caller, what in ((PARTNER_REG, "a partner"), (PEER_REG, "a same-root peer")):
        _refused(_stop(caller, [PARTNER]), 403, f"{what} placed a stop")
    _refused(_stop(OWN_REG, ["not a domain!"]), 422, "a stop of no trust domain")
    _refused(_stop(OWN_REG, []), 422, "a stop of nothing")
    _refused(_stop(OWN_REG, [PARTNER], seconds=59), 422, "a stop shorter than a minute")
    r = _stop(OWN_REG, [PARTNER.upper()], seconds=60)
    _ok(r, "this frame's registry places a stop")
    end = r.json()["stopped"][PARTNER]
    from src.teg_core_service.core import partner_stop as ps
    assert ps.floor_seconds() > 60 and end - time.time() >= ps.floor_seconds() - 5, (end, ps.floor_seconds())
    # the live list it held is kept when the registry cannot be read right after the stop
    assert r.json()["refreshed"] is False and r.json()["partner"] == [PARTNER], r.json()
    before, n = balances(), transactions()
    _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 5), 403, "a stopped partner's new move", says="stopped")
    _refused(read(PARTNER_REG), 403, "a stopped partner's reserve read", says="stopped")
    again = move(PARTNER_REG, "@fx_reserve", AGENT2, 5, key="partner-stop-1")
    _ok(again, "the replay of a move a stopped partner made")
    assert again.json().get("idempotent_replay") is True
    assert balances() == before and transactions() == n
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 6), "a same-root peer while a partner is stopped")
    # the stop ends: the partner moves again
    with engine.begin() as c:
        c.execute(text("UPDATE system_config SET value = :v WHERE key = 'partner_moves_stopped'"),
                  {"v": '{"%s": %d}' % (PARTNER, int(time.time()) - 1)})
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 5), "a partner's move once the stop ended")
    # a stop list that cannot be read stops the partner (it is read only for a partner root's frame)
    with engine.begin() as c:
        c.execute(text("UPDATE system_config SET value = 'not json' WHERE key = 'partner_moves_stopped'"))
    _refused(move(PARTNER_REG, "@fx_reserve", AGENT2, 1), 403, "a partner with an unreadable stop list", says="could not be read")
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 1), "a same-root peer with an unreadable stop list")
    assert total() == t0


def test_the_fx_peers_read_says_each_named_frames_cap_and_use():
    seed()
    live_list()
    _ok(move(PARTNER_REG, "@fx_reserve", AGENT2, 12, key="partner-use-1"), "a partner's move")
    _ok(move(PARTNER_REG, "@fx_reserve", "@fee_collector", 1, key="partner-use-2"), "a partner's fee leg")
    r = CLIENT.get("/api/v1/admin/fx/peers", headers=_headers(OWN_REG))
    _ok(r, "this frame's registry reads the FX peers")
    got = {e["trust_domain"]: (e["cap"], e["used"]) for e in r.json()["peers"]}
    assert got == {PEER: ("100", "0"), PARTNER: ("50", "13")}, got
    assert r.json()["window_hours"] == 24
    for caller, what in ((PARTNER_REG, "a partner"), (PEER_REG, "a same-root peer")):
        _refused(CLIENT.get("/api/v1/admin/fx/peers", headers=_headers(caller)), 403, f"{what} read the FX peers")


def test_a_peer_whose_use_cannot_be_read_is_named_and_the_next_is_still_read():
    seed()
    live_list()
    real = tr.fx_peers.used_in_window

    def unreadable_for_the_partner(db, domain, **kw):
        if domain == PARTNER:   # a real database error, so the session's transaction is aborted
            db.execute(text("SELECT no_such_column FROM fx_peer_moves"))
        return real(db, domain, **kw)

    tr.fx_peers.used_in_window = unreadable_for_the_partner
    try:
        r = CLIENT.get("/api/v1/admin/fx/peers", headers=_headers(OWN_REG))
    finally:
        tr.fx_peers.used_in_window = real
    _ok(r, "the FX peers read with one peer's use unreadable")
    got = {e["trust_domain"]: (e["used"], e.get("error")) for e in r.json()["peers"]}
    assert got == {PARTNER: (None, "ProgrammingError"), PEER: ("0", None)}, got


TESTS = [
    test_a_partner_is_paid_out_of_the_reserve_within_its_cap_with_the_scope_off,
    test_a_partner_moves_only_out_of_the_reserve_in_every_scope_mode,
    test_a_partner_reads_and_moves_nothing_without_a_fresh_live_list,
    test_a_move_a_partner_made_is_answered_after_its_list_goes_stale,
    test_under_licence_enforce_only_an_active_named_partner_crosses,
    test_a_partner_root_cannot_sign_for_this_frame_or_a_same_root_peer,
    test_a_partner_certificate_never_rides_the_shared_key,
    test_off_the_fx_routes_a_partner_is_answered_before_any_route_runs,
    test_without_a_partner_named_nothing_changes,
    test_a_partner_pays_no_account_this_teg_does_not_hold,
    test_a_partner_is_answered_only_about_its_own_moves,
    test_a_draining_partner_starts_nothing_and_is_answered_its_own_moves,
    test_a_stopped_partner_starts_nothing_until_the_stop_ends,
    test_the_fx_peers_read_says_each_named_frames_cap_and_use,
    test_a_peer_whose_use_cannot_be_read_is_named_and_the_next_is_still_read,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 90 s (a hang is the failure)")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    for t in TESTS:
        signal.alarm(90)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {str(e)[:400]}")
            traceback.print_exc()
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
