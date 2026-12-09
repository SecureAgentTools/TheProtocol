"""V0682 82-S1 (D32 B, F16): each TEG names the frames that may pay out of its FX reserve, and how much.

Every frame this TEG trusts counted as a peer on its FX routes (GET fx/reserve, POST fx/move), and the FX mover needs
the reserve on one side only: any trusted frame, a regulator frame included, could move a local agent's units into the
reserve and take reserve units to any local account. Now (core/fx_peers, TEG_FX_PEERS = "<trust domain>=<cap>,..."):
  - a frame this TEG does not name may call neither FX route;
  - a named frame may read the reserve, and may move units only out of the reserve, to an agent or the fee collector;
  - its moves out of the reserve in any 24 hours stay within its cap (a cap of 0: it may read and move nothing); a failed
    move frees its amount, a replayed one counts once, and concurrent moves cannot pass the cap together;
  - this frame's own registry is no peer: its moves are neither capped nor counted;
  - shadow (TEG_ADMIN_SCOPE_MODE) logs what enforce would refuse and lets it through; off is the old rule.
Every scenario ends with the sum of all balances it started with: no unit is created or lost.

Through FastAPI with the real admin check (TEG_MTLS_REQUIRED=true, a certificate minted here and this frame's
terminator marker, as tests/test_teg_admin_scope.py), the real FX mover and real sessions against a THROWAWAY Postgres
(DATABASE_URL), never a production schema. Runner style (python tests/test_fx_peers_named_v0682.py) for the CI job's
"<passed>/<total> passed".

RED on 1a4735afd: a frame this TEG does not name reads the reserve and moves; a named frame takes an agent's units into
the reserve and pays the treasury and the exchange escrow; nothing caps a frame. The controls (a named frame's credit
and fee legs, the own registry's moves) pass on both.
"""
import datetime
import itertools
import logging
import os
import signal
import sys
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

sys.path.insert(0, "/app")

OWN, PEER, OTHER, READER = ("sandbox-a.theprotocol.cloud", "sandbox-b.theprotocol.cloud",
                            "sandbox-r.theprotocol.cloud", "sandbox-g.theprotocol.cloud")
SECRET = "test-only-marker-0123456789-abcdefghijkl"   # a made-up value of the right shape, never a real secret
os.environ.update({
    "SPIRE_TRUST_DOMAIN": OWN, "TRUSTED_SPIFFE_DOMAINS": ",".join((OWN, PEER, OTHER, READER)),
    "TEG_PROXY_TRUST_SECRET": SECRET, "TEG_MTLS_REQUIRED": "true", "TEG_OWN_SPIFFE_ID": f"spiffe://{OWN}/service/teg-layer",
    "TEG_HOME_FRAME_GUARD_ENABLED": "false", "AUDITED_BALANCE_ENABLED": "true",
})
for _name in ("TEG_ADMIN_SCOPE_MODE", "TEG_PEER_ADMIN_ROUTES", "TEG_FX_PEERS", "TEG_FEDERATION_LICENCE_MODE"):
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
    Base, AgentTEGProfile, SystemConfig, TEGTransaction, TransactionStatus,
)
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
import src.teg_core_service.api.v1.endpoints_treasury as tr                       # noqa: E402
from src.teg_core_service.database.crud import TransferService                    # noqa: E402

try:
    import src.teg_core_service.core.fx_peers as fp                               # noqa: E402
except ImportError:   # RED on the tip before this change: there is no such module
    fp = None

OWN_REG = f"spiffe://{OWN}/service/sbx-alpha-registry"
PEER_REG = f"spiffe://{PEER}/service/sbx-beta-registry"
OTHER_REG = f"spiffe://{OTHER}/service/sandbox-r-registry"
READER_REG = f"spiffe://{READER}/service/sandbox-g-registry"
RESERVE = tr._FX_RESERVE_DID
AGENT = f"did:theprotocol:{OWN}:agent-one"
AGENT2 = f"did:theprotocol:{OWN}:agent-two"
FEECOLL = "teg:system:fee_collector"
TREASURY = "did:theprotocol:teg_system_treasury"
ESCROW = "teg:system:exchange_escrow"
SYSTEM_SHAPED = "did:theprotocol:teg_system_other"
MOVE, READ = "/api/v1/admin/fx/move", "/api/v1/admin/fx/reserve"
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
APP.dependency_overrides[tr.get_db] = _db
CLIENT = TestClient(APP, raise_server_exceptions=False)

_CERTS = {}
_SEQ = itertools.count(1)


def _cert_pem(uri):
    if uri not in _CERTS:
        key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.datetime.now(datetime.timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "workload")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(hours=2))
                .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), critical=False)
                .sign(key, hashes.SHA256()))
        _CERTS[uri] = urllib.parse.quote(cert.public_bytes(serialization.Encoding.PEM).decode())
    return _CERTS[uri]


def _headers(caller):
    return {"X-SSL-Client-Cert": _cert_pem(caller), "X-SSL-Client-Verify": "SUCCESS", "X-TEG-Proxy-Auth": SECRET}


def move(caller, frm, to, amount, key=None):
    body = {"from_did": frm, "to_did": to, "amount": str(amount), "reason": "fx_swap_credit",
            "idempotency_key": key or f"fxpeer-test-{next(_SEQ)}-{uuid.uuid4().hex[:8]}"}
    return CLIENT.post(MOVE, headers=_headers(caller), json=body)


def read(caller):
    return CLIENT.get(READ, headers=_headers(caller))


def seed(peers=f"{PEER}=100,{READER}=0", mode=None):
    os.environ["TEG_FX_PEERS"] = peers
    if mode:
        os.environ["TEG_ADMIN_SCOPE_MODE"] = mode
    else:
        os.environ.pop("TEG_ADMIN_SCOPE_MODE", None)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text(FXREF_LIVE))
    db = SessionLocal()
    try:
        for aid, bal in ((AGENT, 100), (AGENT2, 0), (RESERVE, 1000), (FEECOLL, 0), (TREASURY, 500), (ESCROW, 50)):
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
    """{key: frame} of the moves this TEG attributes to a peer frame (the cap's ledger)."""
    with engine.connect() as c:
        return dict(c.execute(text("SELECT idempotency_key, peer_trust_domain FROM fx_peer_moves")).all())


class Logged(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _ok(r, what):
    assert r.status_code == 200, f"{what}: {r.status_code} {r.text[:300]}"


def _refused(r, code, what):
    assert r.status_code == code, f"{what}: expected {code}, got {r.status_code} {r.text[:300]}"


# ------------------------------------------------------------------------------------------------ the scenarios
def test_a_frame_this_teg_does_not_name_reaches_no_fx_route():
    seed()
    before, n = balances(), transactions()
    r = read(OTHER_REG)
    _refused(r, 403, "an unnamed frame read the reserve")
    assert "FX peer" in r.text, r.text[:300]
    _refused(move(OTHER_REG, "@fx_reserve", AGENT, 5), 403, "an unnamed frame paid an agent out of the reserve")
    _refused(move(OTHER_REG, AGENT, "@fx_reserve", 5), 403, "an unnamed frame took an agent's units into the reserve")
    assert balances() == before and transactions() == n, "a refused frame moved something"


def test_control_a_named_frame_reads_the_reserve_and_pays_an_agent_and_the_fee_collector():
    seed()
    t0 = total()
    r = read(PEER_REG)
    _ok(r, "a named frame's reserve read")
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 10), "the receiver's credit")
    _ok(move(PEER_REG, "@fx_reserve", "@fee_collector", 1), "the fee leg")
    b = balances()
    assert b[AGENT2] == Decimal("10") and b[FEECOLL] == Decimal("1") and b[RESERVE] == Decimal("989"), b
    assert total() == t0


def test_a_named_frame_moves_only_out_of_the_reserve_to_an_agent_or_the_fee_collector():
    seed(peers=f"{PEER}=10000")
    before, n = balances(), transactions()
    for frm, to, what in ((AGENT, "@fx_reserve", "an agent's units into the reserve"),
                          ("@fx_reserve", "@treasury", "the reserve to the treasury"),
                          ("@fx_reserve", TREASURY, "the reserve to the treasury by its id"),
                          ("@fx_reserve", ESCROW, "the reserve to the exchange escrow"),
                          ("@fx_reserve", SYSTEM_SHAPED, "the reserve to a system-shaped account"),
                          ("@treasury", "@fx_reserve", "the treasury into the reserve")):
        r = move(PEER_REG, frm, to, 5)
        _refused(r, 403, f"a named frame moved {what}")
    assert balances() == before and transactions() == n, "a refused move moved something"


def test_the_cap_bounds_a_frames_moves_out_of_the_reserve_and_the_own_registry_is_no_peer():
    seed()
    t0 = total()
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 40), "40 of the cap of 100")
    _ok(move(PEER_REG, "@fx_reserve", "@fee_collector", 40), "80 of 100")
    before, n = balances(), transactions()
    r = move(PEER_REG, "@fx_reserve", AGENT2, 30)
    _refused(r, 429, "a move past the cap")
    assert "cap" in r.text, r.text[:300]
    assert balances() == before and transactions() == n, "a move past the cap moved something or left a row"
    _ok(move(OWN_REG, "@fx_reserve", AGENT, 300), "the own registry's refund-shaped move (not capped)")
    _ok(move(OWN_REG, AGENT, "@fx_reserve", 50), "the own registry's payer leg (not a peer's)")
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 20), "exactly up to the cap: the own moves did not count")
    _refused(move(PEER_REG, "@fx_reserve", AGENT2, "0.000001"), 429, "past the cap by the smallest unit")
    assert set(attributed().values()) == {PEER}, attributed()
    assert total() == t0


def test_a_failed_move_frees_its_amount_and_a_replay_counts_once():
    seed()
    t0 = total()
    db = SessionLocal()
    try:   # the receiver's integrity check fails inside the transfer, after its first commit
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == AGENT2).update({"audited_balance": Decimal("7")})
        db.commit()
    finally:
        db.close()
    _refused(move(PEER_REG, "@fx_reserve", AGENT2, 80, key="fxpeer-failed-k1"), 400, "the failing transfer")
    db = SessionLocal()
    try:
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == AGENT2).update({"audited_balance": Decimal("0")})
        db.commit()
    finally:
        db.close()
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 60, key="fxpeer-replay-k2"), "60: the failed 80 did not count")
    r = move(PEER_REG, "@fx_reserve", AGENT2, 60, key="fxpeer-replay-k2")
    _ok(r, "the replay")
    assert r.json().get("idempotent_replay") is True, r.json()
    _ok(move(PEER_REG, "@fx_reserve", AGENT2, 40, key="fxpeer-replay-k3"), "40 more: the replay counted once")
    _refused(move(PEER_REG, "@fx_reserve", AGENT2, 1), 429, "the cap of 100 reached")
    assert balances()[AGENT2] == Decimal("100") and total() == t0


def test_a_replay_racing_its_first_attempt_is_not_counted_against_itself():
    """The first attempt under a key is in flight (its row pending) when its replay reaches the cap step: the replay is
    measured against the frame's other moves, not against itself (it then meets the first attempt's row: 409)."""
    seed()
    t0 = total()
    db = SessionLocal()
    try:
        db.add(TEGTransaction(transaction_id=str(uuid.uuid4()), sender_agent_id=RESERVE, receiver_agent_id=AGENT2,
                              amount=Decimal("80"), fee_amount=Decimal("0"), status=TransactionStatus.PENDING,
                              attached_message="fxref:fxpeer-inflight-k1"))
        db.commit()
        db.execute(text("INSERT INTO fx_peer_moves (idempotency_key, peer_trust_domain) VALUES ('fxpeer-inflight-k1', :p)"),
                   {"p": PEER})
        db.commit()
        fp.take_within_cap(db, (PEER, Decimal("100")), "fxpeer-inflight-k1", Decimal("80"), reserve=RESERVE,
                           moving_out=True)   # 80 in flight under this key, 80 asked again: no refusal
        db.rollback()
        try:
            fp.take_within_cap(db, (PEER, Decimal("100")), "fxpeer-other-k2", Decimal("30"), reserve=RESERVE,
                               moving_out=True)
            raise AssertionError("another key past the cap was let through")
        except AssertionError:
            raise
        except Exception as e:  # noqa: BLE001
            assert getattr(e, "status_code", None) == 429, e
    finally:
        db.rollback()
        db.close()
    assert total() == t0


def test_concurrent_moves_of_one_frame_cannot_pass_the_cap_together():
    seed()
    t0 = total()
    original = TransferService.execute_transfer
    gate = threading.Barrier(6, timeout=30)

    def slow(*a, **k):   # every attempt that reached the transfer waits here, so unserialized checks would all pass
        time.sleep(0.4)
        return original(*a, **k)

    TransferService.execute_transfer = staticmethod(slow)
    try:
        def one(i):
            try:
                gate.wait()
            except threading.BrokenBarrierError:
                pass
            return move(PEER_REG, "@fx_reserve", AGENT2, 60).status_code
        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = sorted(pool.map(one, range(6)))
    finally:
        TransferService.execute_transfer = staticmethod(original)
    assert codes == [200, 429, 429, 429, 429, 429], codes
    b = balances()
    assert b[AGENT2] == Decimal("60") and b[RESERVE] == Decimal("940"), b
    assert total() == t0


def test_a_frame_named_with_a_cap_of_0_reads_the_reserve_and_moves_nothing():
    seed()
    before, n = balances(), transactions()
    _ok(read(READER_REG), "a reader's reserve read")
    _refused(move(READER_REG, "@fx_reserve", AGENT2, 1), 429, "a frame with a cap of 0 moved")
    assert balances() == before and transactions() == n


def test_shadow_logs_what_enforce_would_refuse_and_lets_it_through():
    seed(mode="shadow")
    t0 = total()
    log = Logged()
    logging.getLogger().addHandler(log)
    try:
        _ok(read(OTHER_REG), "shadow: an unnamed frame's read")
        _ok(move(OTHER_REG, "@fx_reserve", AGENT2, 5), "shadow: an unnamed frame's move")
        _ok(move(PEER_REG, AGENT, "@fx_reserve", 5), "shadow: a named frame's move into the reserve")
        _ok(move(PEER_REG, "@fx_reserve", AGENT2, 150), "shadow: a move past the cap")
    finally:
        logging.getLogger().removeHandler(log)
    would = [line for line in log.lines if "WOULD-DENY" in line]
    assert any(OTHER in line for line in would), log.lines
    assert any("cap" in line and PEER in line for line in would), log.lines
    assert any("into" in line or "out of" in line for line in would if PEER in line), log.lines
    assert set(attributed().values()) == {PEER, OTHER}, attributed()
    assert total() == t0


def test_off_is_the_old_rule():
    seed(mode="off")
    t0 = total()
    _ok(read(OTHER_REG), "off: an unnamed frame's read")
    _ok(move(OTHER_REG, "@fx_reserve", AGENT2, 5), "off: an unnamed frame's move")
    _ok(move(PEER_REG, AGENT, "@fx_reserve", 5), "off: a named frame's move into the reserve")
    assert attributed() == {}, "off records nothing"
    assert total() == t0


def test_the_peer_list_reads_names_and_caps():
    assert fp is not None, "there is no core/fx_peers"
    os.environ["TEG_FX_PEERS"] = (" a.example=100, b.example=abc, c.example=, =5, d.example=-1, E.example=0, f.example,"
                                  " g.example=1e2, h.example=NaN, i.example=Infinity, , j.example=0.5 ")
    try:
        assert fp.named() == {"a.example": Decimal("100"), "e.example": Decimal("0"), "g.example": Decimal("100"),
                              "j.example": Decimal("0.5")}, fp.named()
        os.environ["TEG_FX_PEERS"] = ""
        assert fp.named() == {}
        os.environ.pop("TEG_FX_PEERS")
        assert fp.named() == {}, "unset names no peer"
    finally:
        os.environ.pop("TEG_FX_PEERS", None)


def test_the_migration_makes_the_table_and_replays_cleanly():
    import importlib.util
    from pathlib import Path
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0010_fx_peer_moves.py"
    assert path.exists(), f"no migration at {path}"
    spec = importlib.util.spec_from_file_location("teg_migration_0010", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0010_fx_peer_moves" and len(mod.revision) <= 32, mod.revision
    assert mod.down_revision == "0009_dispute_withdrawn", mod.down_revision
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS fx_peer_moves"))
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
            mod.upgrade()   # every boot replays the migrations after 0001 (migration_bridge.py)
    with engine.connect() as c:
        cols = dict(c.execute(text("SELECT column_name, data_type FROM information_schema.columns "
                                   "WHERE table_name = 'fx_peer_moves'")).all())
        idx = set(c.execute(text("SELECT indexname FROM pg_indexes WHERE tablename = 'fx_peer_moves'")).scalars().all())
    assert cols == {"idempotency_key": "character varying", "peer_trust_domain": "character varying",
                    "moved_at": "timestamp with time zone"}, cols
    assert "ix_fx_peer_moves_peer_moved_at" in idx, idx


TESTS = [
    test_a_frame_this_teg_does_not_name_reaches_no_fx_route,
    test_control_a_named_frame_reads_the_reserve_and_pays_an_agent_and_the_fee_collector,
    test_a_named_frame_moves_only_out_of_the_reserve_to_an_agent_or_the_fee_collector,
    test_the_cap_bounds_a_frames_moves_out_of_the_reserve_and_the_own_registry_is_no_peer,
    test_a_failed_move_frees_its_amount_and_a_replay_counts_once,
    test_a_replay_racing_its_first_attempt_is_not_counted_against_itself,
    test_concurrent_moves_of_one_frame_cannot_pass_the_cap_together,
    test_a_frame_named_with_a_cap_of_0_reads_the_reserve_and_moves_nothing,
    test_shadow_logs_what_enforce_would_refuse_and_lets_it_through,
    test_off_is_the_old_rule,
    test_the_peer_list_reads_names_and_caps,
    test_the_migration_makes_the_table_and_replays_cleanly,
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
