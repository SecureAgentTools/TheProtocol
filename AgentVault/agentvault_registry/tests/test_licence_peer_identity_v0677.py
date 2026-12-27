"""V0677 77-XP (order gwo_f5cffb10ec1f3bb98d251a00): a peer that authenticates with its frame licence wears an identity
its contract mirror can resolve, and the identity decides nothing it did not decide before.

Found by session-release, read only on Sandbox Alpha (work room seq 2217): XFramePeerUnresolved fired, about 30 an hour,
while Sandbox Regulator's gate ran, and Alpha's log ([XFRAME] cannot resolve peer name) spelled the caller

    spiffe://theprotocol.cloud/service/registry-spiffe://sandbox-r.theprotocol.cloud

core/federation_auth._verify_license_key gave every licence spiffe://theprotocol.cloud/service/registry-<licensee DID>,
and a frame licence's DID is its trust domain's URI (frame_invitations._issue_frame_license), so the identity nested one
URI inside another. contract_xframe.resolve_peer_name mapped it to no peer row and counted it unmatched
(xframe_peer_unresolved_total, the counter the alert sums), so contracts-for-peer, contract-digest and every caller
check built on resolve_peer_name answered "nobody" for that frame, without an error.

The rule is core/licence_identity.py. The review's three findings are pinned here too: the mapping is exact (no other
licence row wears or resolves to the frame's identity, whatever its DID looks like), it keys on the licence's TYPE as the
frame's network-licence check does, and the licence namespace is reserved (no SVID and no internal-lane id may sit under
it). The peer table below is shaped the way a frame approve writes it (routers/frame_invitations: name = the
initiator's name, peer_type frame, trust_domain = the initiator's); it is not read from any frame, and nothing here
reaches one.
"""
import asyncio
import contextlib
import sqlite3
import types
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

NESTED = "spiffe://theprotocol.cloud/service/registry-spiffe://sandbox-r.theprotocol.cloud"   # the V0676 spelling
FRAME_DID = "spiffe://sandbox-r.theprotocol.cloud"
NEW = "spiffe://theprotocol.cloud/service/frame-registry/sandbox-r.theprotocol.cloud"         # the V0677 spelling
OPERATOR_DID = "did:theprotocol:cloud:amsterdam"
OPERATOR_ID = "spiffe://theprotocol.cloud/service/registry-did:theprotocol:cloud:amsterdam"   # unchanged by V0677
TD = "sandbox-r.theprotocol.cloud"
OP_PREFIX = "spiffe://theprotocol.cloud/service/registry-"

PEERS = [   # (name, status, peer_type, base_url, spiffe_id, trust_domain)
    ("Sandbox Regulator", "ACTIVE", "frame", "https://sandbox-r.theprotocol.cloud", None, TD),
    ("Sandbox Beta", "ACTIVE", "frame", "https://sandbox-b.theprotocol.cloud", None, "sandbox-b.theprotocol.cloud"),
    ("sbxalphaop", "ACTIVE", "cloud_operator", "https://sbxalphaop.op.theprotocol.cloud:8443",
     "spiffe://sandbox-a.theprotocol.cloud/operator/sbxalphaop/registry", "sandbox-a.theprotocol.cloud"),
    ("amsterdam", "ACTIVE", "discovered", "https://amsterdam.op.theprotocol.cloud:8443", None, "eu.theprotocol.cloud"),
]
LICENCES = [   # (operator_did, operator_name, status, licensee_type)
    (FRAME_DID, "Sandbox Regulator", "active", "frame"),
    (OPERATOR_DID, "amsterdam", "active", "operator"),
]
# DIDs that LOOK like the frame's and are not exactly its trust domain's URI (the review's probes P1 and P2, and more).
# operator_did is UNIQUE byte for byte, so each is a row of its own beside the frame's licence.
NEAR_FRAME_DIDS = [FRAME_DID + "\n", FRAME_DID + "/", FRAME_DID + " ", FRAME_DID + "\t", " " + FRAME_DID,
                   "SPIFFE://" + TD, "spiffe://Sandbox-R.theprotocol.cloud", FRAME_DID + "/registry",
                   "spiffe://" + TD + ".", FRAME_DID + "//", "spiffe://theprotocol.cloud"]


# ── a session that runs the real SQL (sqlite3 takes the :name placeholders SQLAlchemy's text() emits) ─────────────────

class _Mappings:
    def __init__(self, rows):
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _Result:
    def __init__(self, cols, rows):
        self._cols, self._rows = cols, rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)

    def scalar(self):
        return self._rows[0][0] if self._rows else None

    def scalar_one_or_none(self):
        return None

    def mappings(self):
        return _Mappings([dict(zip(self._cols, r)) for r in self._rows])


class _Session:
    def __init__(self, peers=PEERS, licences=LICENCES, contracts=()):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE peer_registries (name TEXT, status TEXT, peer_type TEXT, base_url TEXT, "
                          "spiffe_id TEXT, trust_domain TEXT)")
        self.conn.executemany("INSERT INTO peer_registries VALUES (?,?,?,?,?,?)", peers)
        self.conn.execute("CREATE TABLE federation_licenses (operator_did TEXT UNIQUE, operator_name TEXT, status TEXT, "
                          "licensee_type TEXT)")
        self.conn.executemany("INSERT INTO federation_licenses VALUES (?,?,?,?)", licences)
        self.conn.execute("CREATE TABLE contracts (id TEXT, status TEXT, client_did TEXT, provider_did TEXT, "
                          "currency TEXT, total_amount TEXT, title TEXT, counterparty_home_registry TEXT, updated_at TEXT)")
        self.conn.executemany("INSERT INTO contracts VALUES (?,?,?,?,?,?,?,?,?)", contracts)
        self.conn.execute("CREATE TABLE contract_events (contract_id TEXT, seq INTEGER, event_type TEXT, payload TEXT)")
        self.statements = []

    async def execute(self, clause, params=None):
        sql = str(clause)
        self.statements.append(sql)
        cur = self.conn.execute(sql, params or {})
        return _Result([d[0] for d in (cur.description or [])], cur.fetchall())

    async def commit(self):
        pass

    async def rollback(self):
        pass


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _resolve(value, **tables):
    """The contract mirror's resolution (licence_ok=True: the one place a frame licence binds as its frame, session-lead's ruling)."""
    from agentvault_registry.services import contract_xframe as xf
    return _run(xf.resolve_peer_name(_Session(**tables), value, licence_ok=True))


@contextlib.contextmanager
def _lane(ident):
    """A request the licence lane authenticated: get_federation_identity's Mode 3 sets this context variable to the
    identity _verify_license_key minted for the presented licence."""
    from agentvault_registry.core import federation_auth as fa
    token = fa._LICENSE_IDENTITY.set(ident)
    try:
        yield
    finally:
        fa._LICENSE_IDENTITY.reset(token)


@pytest.fixture()
def unresolved(monkeypatch):
    """Every increment of xframe_peer_unresolved_total, by reason (the series XFramePeerUnresolved sums)."""
    from agentvault_registry.services import contract_xframe as xf
    seen = []

    class _Counter:
        def labels(self, **kw):
            seen.append(kw.get("reason"))
            return self

        def inc(self):
            pass

    monkeypatch.setattr(xf, "XFRAME_PEER_UNRESOLVED", _Counter())
    return seen


# ── minting: what _verify_license_key hands get_federation_identity ────────────────────────────────────────────────

class _LicenceSession:
    def __init__(self, row):
        self.row = row

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _stmt):
        return types.SimpleNamespace(scalar_one_or_none=lambda: self.row)

    async def commit(self):
        pass


async def _mint(monkeypatch, licensee_type, did, mode="observe"):
    from agentvault_registry import database
    from agentvault_registry.core import federation_auth, mtls_auth

    async def _no_refresh(**_kw):
        return frozenset()

    monkeypatch.setattr(mtls_auth, "refresh_peer_trust_domains", _no_refresh)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", mode)
    row = types.SimpleNamespace(licensee_type=licensee_type, operator_did=did, operator_name="x", last_seen_at=None,
                                event_count=0)
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: _LicenceSession(row))
    return await federation_auth._verify_license_key("tp_fed_test", None)


# ── the finding ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_nested_identity_in_flight_resolves_to_its_frame_and_is_not_counted(unresolved):
    """Alpha's own spelling, stored before the roll (a card's source, a contract's home). On V0676 it resolved to nobody
    and counted `unmatched`, twice per contract call. It names the licence whose DID is exactly spiffe://<td>, and that
    row is the frame's licence, so it resolves to the frame."""
    assert _resolve(NESTED) == "Sandbox Regulator"
    assert unresolved == [], unresolved
    # one byte more is ANOTHER licence's identity (the row whose DID is spiffe://<td>/), never the frame's
    assert _resolve(NESTED + "/") is None
    assert unresolved == ["unmatched"], unresolved


@pytest.mark.asyncio
async def test_a_frame_licence_wears_its_trust_domain_never_a_nested_uri(monkeypatch):
    ident = await _mint(monkeypatch, "frame", FRAME_DID)
    assert ident == NEW, ident
    assert ident.count("://") == 1, ident


@pytest.mark.asyncio
async def test_the_minted_identity_passes_the_gate_and_resolves_to_its_peer_row(monkeypatch, unresolved):
    """End to end: the licence path mints, require_peer_registry_identity accepts it (and leaves S3 to the licence, as
    before), and the contract mirror's resolver finds the frame's row by its trust domain."""
    from agentvault_registry.core import federation_auth as fa
    from agentvault_registry.services import contract_xframe as xf
    ident = await _mint(monkeypatch, "frame", FRAME_DID)
    s3 = []

    async def _bind(spiffe_id):
        s3.append(spiffe_id)

    monkeypatch.setattr(fa, "_assert_peer_spiffe_binding", _bind)
    with _lane(ident):
        assert await fa.require_peer_registry_identity(spiffe_id=ident) == ident
        assert await xf.resolve_peer_name(_Session(), ident, licence_ok=True) == "Sandbox Regulator"
    assert s3 == []
    assert unresolved == [], unresolved


@pytest.mark.asyncio
async def test_an_operator_licence_keeps_its_identity_byte_for_byte(monkeypatch, unresolved):
    """CONTROL (passes on V0676 too): an operator licence's identity was never nested and is not changed; it still
    resolves by its name, as it did. V0687: at the frame that issued it, so among the peers of that frame's trust domain."""
    from agentvault_registry.services import contract_xframe as xf
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "eu.theprotocol.cloud")
    ident = await _mint(monkeypatch, "operator", OPERATOR_DID)
    assert ident == OPERATOR_ID
    with _lane(ident):
        assert await xf.resolve_peer_name(_Session(), OPERATOR_ID) == "amsterdam"
    assert unresolved == []


def test_two_licences_never_wear_one_identity():
    """A licence identity names exactly one licence row (operator_did is unique). An operator licence wears
    `registry-<its DID>` and the admin route takes any DID, so a frame spelling under `registry-` (`registry-<td>`)
    would also be what an operator licence with the bare DID `<td>` wears. Every assignment of the two types over
    distinct DIDs gives distinct identities, and only the frame licence of exactly spiffe://<td> leaves `registry-`."""
    from agentvault_registry.core.licence_identity import licence_identity
    dids = [FRAME_DID, TD, "frame-registry/" + TD, "spiffe://" + TD + "/", "SPIFFE://" + TD,
            "spiffe://" + TD + "/registry", "spiffe://Sandbox-R.theprotocol.cloud", OPERATOR_DID,
            "did:theprotocol:operator:x"] + NEAR_FRAME_DIDS
    dids = list(dict.fromkeys(dids))
    for assign in (lambda i: "frame", lambda i: "operator", lambda i: ("frame", "operator")[i % 2],
                   lambda i: ("operator", "frame")[i % 2]):
        ids = [licence_identity(d, assign(i)) for i, d in enumerate(dids)]
        assert len(set(ids)) == len(ids), list(zip(dids, ids))
    for d in dids:
        if d != FRAME_DID:
            assert licence_identity(d, "frame") == OP_PREFIX + d, d       # what it always wore, byte for byte
        assert licence_identity(d, "operator") == OP_PREFIX + d, d
    assert licence_identity(FRAME_DID, "frame") == NEW
    assert licence_identity(None, "operator") == OP_PREFIX + "None"        # what the f-string gave


# ── review finding 1: the mapping is exact, on the mint and on every reader ─────────────────────────────────────────

@pytest.mark.parametrize("did", NEAR_FRAME_DIDS)
@pytest.mark.asyncio
async def test_only_a_frame_licence_whose_did_is_exactly_its_trust_domain_wears_the_frame_identity(monkeypatch, did):
    """The review's P1: a FRAME-typed row whose DID is the frame's plus a newline wore the frame's identity byte for
    byte (`^...$` matches before a trailing newline). Every near spelling now wears what it always wore."""
    ident = await _mint(monkeypatch, "frame", did)
    assert ident != NEW, (did, ident)
    assert ident == OP_PREFIX + did, (did, ident)


@pytest.mark.parametrize("licensee_type", ["operator", "frame"])
@pytest.mark.parametrize("did", NEAR_FRAME_DIDS)
@pytest.mark.asyncio
async def test_no_other_licence_resolves_as_the_frame_whatever_its_did_looks_like(monkeypatch, unresolved, did,
                                                                                  licensee_type):
    """The review's P2. A licence row beside the frame's own, whose DID is a near spelling, authenticates and resolves
    its caller through the routes' own candidate loop (the identity, then its rstrip("/"), which turns
    `registry-spiffe://<td>/` into the frame's nested spelling): it binds as nobody, and no reader widens its identity
    to the frame's."""
    from agentvault_registry.core.licence_identity import licence_identity_forms
    from agentvault_registry.routers import agent_delegation_api, guild
    from agentvault_registry.routers import contract_federation as cf
    from agentvault_registry.services import chat_federation
    from agentvault_registry.services import contract_xframe as xf
    ident = await _mint(monkeypatch, licensee_type, did)
    db = _Session(licences=LICENCES + [(did, "Mallory", "active", licensee_type)])
    monkeypatch.setattr(xf, "enabled", lambda: True)
    with _lane(ident):
        assert await guild._caller_peer_name(db, ident) is None, (did, ident)
        assert await agent_delegation_api._caller_peer(db, ident) is None, (did, ident)
        assert not await chat_federation.caller_is(db, ident, "https://sandbox-r.theprotocol.cloud"), (did, ident)
        assert (await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=ident, db=db))["caller"] is None
    assert NEW not in licence_identity_forms(ident) and NESTED not in licence_identity_forms(ident), ident


def test_a_reader_reads_back_only_the_spellings_minted():
    """The canonical form (the card feed's echo check, the flare origin, the card GC) and the forms the push and the
    mail relay accept: a spelling one byte off the minted one is not the frame licence's."""
    from agentvault_registry.core.licence_identity import licence_identity_forms
    from agentvault_registry.services import spiffe_canonical as sc
    assert sc.canonical_equals(NEW, NESTED)
    for near in (NEW + "/", NEW + "\n", " " + NEW, NEW.replace("frame-registry", "FRAME-REGISTRY"),
                 NEW.replace(TD, TD.upper()), "SPIFFE" + NEW[len("spiffe"):]):
        assert not sc.canonical_equals(near, NEW), near
        assert licence_identity_forms(near) == frozenset({near}), near
    assert licence_identity_forms(NEW) == frozenset({NEW, NESTED})
    # one-way: since V0677 the nested spelling is an operator-typed licence's, never widened to the frame's
    assert licence_identity_forms(NESTED) == frozenset({NESTED})


# ── review finding 2: the rule keys on the licence's type, as the frame's network-licence check does ────────────────

@pytest.mark.asyncio
async def test_an_operator_typed_licence_with_a_frames_did_never_binds_as_the_frame(monkeypatch, unresolved):
    """The review's P3. The FEDLICENCE refusal in _verify_license_key runs for a FRAME-typed licence only, so a frame
    spelling minted for an operator-typed row would bind as the frame without the frame's network-licence verdict.
    Under enforce with that verdict refused: the frame-typed row is refused (the control); an operator-typed row of the
    same DID (operator_did is unique, so it is the ONLY row of that DID) authenticates as the operator licence it
    always was and binds as nobody, in the request (the lane decides, whatever the licence table says) and outside it
    (the licence row decides)."""
    from agentvault_registry.core import mtls_auth
    from agentvault_registry.routers import guild
    from agentvault_registry.routers import contract_federation as cf
    from agentvault_registry.services import contract_xframe as xf
    monkeypatch.setattr(mtls_auth, "licence_allows", lambda _sid: False)      # the frame's network licence: refused
    with pytest.raises(HTTPException) as exc:
        await _mint(monkeypatch, "frame", FRAME_DID, mode="enforce")
    assert exc.value.status_code == 403
    ident = await _mint(monkeypatch, "operator", FRAME_DID, mode="enforce")
    assert ident == OP_PREFIX + FRAME_DID == NESTED, ident                  # what it always wore, byte for byte
    monkeypatch.setattr(xf, "enabled", lambda: True)
    operator_typed = [(FRAME_DID, "Mallory", "active", "operator")]
    for licences in (operator_typed, LICENCES):
        db = _Session(licences=licences)
        with _lane(ident):
            assert await guild._caller_peer_name(db, ident) is None, licences
            assert (await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=ident, db=db))["caller"] is None
    assert await xf.resolve_peer_name(_Session(licences=operator_typed), NESTED, licence_ok=True) is None   # a stored value, no lane
    assert await xf.resolve_peer_name(_Session(licences=[]), NESTED, licence_ok=True) is None               # no licence row at all


# ── how a licence identity resolves: by trust domain, then by name and case ─────────────────────────────────────────

def test_only_an_active_frame_row_of_its_trust_domain_answers(unresolved):
    inactive = [("Sandbox Regulator", "INACTIVE", "frame", "https://sandbox-r.theprotocol.cloud", None, TD)]
    operator_only = [("sbxr-op", "ACTIVE", "cloud_operator", "https://sbxr-op.example", None, TD)]
    # the licence's own name on an ACTIVE row of ANOTHER trust domain adds nothing (the review's mutant MX2)
    elsewhere = [("Sandbox Regulator", "ACTIVE", "discovered", "https://elsewhere.example", None, "other.example")]
    assert _resolve(NEW, peers=inactive) is None
    assert _resolve(NEW, peers=operator_only) is None
    assert _resolve(NEW, peers=elsewhere) is None
    assert _resolve("spiffe://theprotocol.cloud/service/frame-registry/stranger.example") is None
    assert unresolved == ["unmatched"] * 4, unresolved


def test_two_frame_rows_of_one_trust_domain_are_told_apart_by_the_licence_name_and_case(unresolved):
    """§XFRAMETD refuses an SVID two ACTIVE frame rows claim (it carries no name). A licence carries its holder's name
    (the licence row), so it picks among exactly those rows, matched as written or with its spaces as hyphens, any
    case, and never adds a row the trust domain did not already name."""
    two = [("sandbox-regulator", "ACTIVE", "frame", "https://sandbox-r.theprotocol.cloud", None, TD),
           ("SBXR", "ACTIVE", "direct_peer", "https://sbxr.example", None, TD),
           ("Sandbox Regulator", "ACTIVE", "discovered", "https://elsewhere.example", None, "other.example")]
    assert _resolve(NEW, peers=two) == "sandbox-regulator"
    assert _resolve(NESTED, peers=two) == "sandbox-regulator"
    assert unresolved == []
    # no licence row: the identity names no frame licence at all
    assert _resolve(NEW, peers=two, licences=[]) is None
    assert unresolved == ["unmatched"], unresolved
    # a name neither row carries, a revoked licence, or another licence's name (the review's mutant MX1): ambiguous
    assert _resolve(NEW, peers=two, licences=[(FRAME_DID, "Somebody Else", "active", "frame")]) is None
    assert _resolve(NEW, peers=two, licences=[(FRAME_DID, "Sandbox Regulator", "revoked", "frame")]) is None
    assert _resolve(NEW, peers=two, licences=[(FRAME_DID, "Somebody Else", "active", "frame"),
                                              (OPERATOR_DID, "SBXR", "active", "operator")]) is None
    assert unresolved == ["unmatched"] + ["ambiguous_trust_domain"] * 3, unresolved


def test_the_licence_namespace_is_never_read_as_a_trust_domain(unresolved):
    """`theprotocol.cloud` is the licence namespace's host, not anyone's trust domain. On V0676 the §XFRAMETD branch read
    it as one, so a licence identity nobody resolved would have bound to a frame row claiming that domain."""
    from agentvault_registry.services.contract_xframe import service_svid_trust_domain
    apex = [("apex", "ACTIVE", "frame", "https://apex.example", None, "theprotocol.cloud")]
    assert _resolve("spiffe://theprotocol.cloud/service/registry-spiffe://nobody.example", peers=apex) is None
    assert _resolve("spiffe://theprotocol.cloud/service/registry-did:theprotocol:cloud:nobody", peers=apex) is None
    assert _resolve("spiffe://theprotocol.cloud/service/frame-registry/nobody.example", peers=apex) is None
    for v in (NEW, NESTED, OPERATOR_ID):
        assert service_svid_trust_domain(v) is None, v
    # control: a frame's own service SVID still answers by its trust domain
    assert service_svid_trust_domain("spiffe://sandbox-r.theprotocol.cloud/service/registry") == TD


# ── review finding 3: the anchor is pinned, and the licence namespace is reserved ───────────────────────────────────

def test_an_svid_of_another_trust_domain_in_either_licence_shape_is_its_own_frame_never_the_one_it_names(unresolved):
    """The V0677 spelling is a legal SPIFFE id, so Sandbox Beta's own SPIRE can mint
    spiffe://sandbox-b.theprotocol.cloud/service/frame-registry/sandbox-r.theprotocol.cloud. Only the licence namespace's
    host makes a licence identity: that SVID is Sandbox Beta's (§XFRAMETD), and an unknown domain's is nobody's."""
    assert _resolve("spiffe://sandbox-b.theprotocol.cloud/service/frame-registry/" + TD) == "Sandbox Beta"
    assert _resolve("spiffe://sandbox-b.theprotocol.cloud/service/registry-spiffe://" + TD) == "Sandbox Beta"
    assert _resolve("spiffe://evil.example/service/frame-registry/" + TD) is None
    assert _resolve("spiffe://evil.example/service/registry-spiffe://" + TD) is None
    assert _resolve("spiffe://THEPROTOCOL.CLOUD/service/frame-registry/" + TD) is None
    assert unresolved == ["unmatched"] * 3, unresolved


def test_the_licence_namespace_is_never_a_trusted_trust_domain(monkeypatch):
    """No client certificate and no internal-lane id may sit under the licence namespace, whatever the env list or a
    peer row says: so an identity there is the licence lane's, and only its."""
    from agentvault_registry.core import mtls_auth
    monkeypatch.setattr(mtls_auth, "TRUSTED_SPIFFE_DOMAINS", ["sandbox-a.theprotocol.cloud", "theprotocol.cloud"])
    monkeypatch.setattr(mtls_auth, "_PEER_TRUST_DOMAINS", frozenset({"theprotocol.cloud", TD}))
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    for v in (NEW, NESTED, OPERATOR_ID, "spiffe://theprotocol.cloud/service/registry",
              "spiffe://theprotocol.cloud/operator/x/registry", "spiffe://THEPROTOCOL.CLOUD/service/registry"):
        assert not mtls_auth.is_trusted_spiffe_id(v), v
    # controls: the listed and the peer-row trust domains still answer
    assert mtls_auth.is_trusted_spiffe_id("spiffe://sandbox-a.theprotocol.cloud/service/registry")
    assert mtls_auth.is_trusted_spiffe_id("spiffe://sandbox-r.theprotocol.cloud/service/registry")


@pytest.mark.asyncio
async def test_neither_the_internal_lane_nor_the_sync_trigger_takes_an_id_in_the_licence_namespace(monkeypatch):
    """Mode 2 (an internal caller, the right secret) declares its own SPIFFE id: under the licence namespace it is
    refused 403 even where that host is listed; the sync trigger's own internal lane likewise. Controls pass."""
    from starlette.requests import Request
    from agentvault_registry.core import federation_auth as fa
    from agentvault_registry.core import mtls_auth
    from agentvault_registry.routers import federation_sync as fs

    async def _no_cert(_request):
        raise HTTPException(status_code=401, detail="no client certificate")

    async def _no_refresh(**_kw):
        return frozenset()

    async def _noop(*_a, **_k):
        return None

    def _req(declared):
        headers = {"X-Federation-Secret": "s3cret-for-the-test", "X-Federation-SPIFFE-ID": declared}
        return Request({"type": "http", "method": "POST", "path": "/api/v1/federation/x", "query_string": b"",
                        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                        "client": ("172.16.0.9", 1)})

    monkeypatch.setattr(fa, "get_client_spiffe_id", _no_cert)
    monkeypatch.setattr(fs, "get_client_spiffe_id", _no_cert)
    monkeypatch.setattr(mtls_auth, "refresh_peer_trust_domains", _no_refresh)
    monkeypatch.setattr(fa, "FEDERATION_INTERNAL_SECRET", "s3cret-for-the-test")
    monkeypatch.setattr(fs, "FEDERATION_INTERNAL_SECRET", "s3cret-for-the-test")
    monkeypatch.setattr(fa, "_assert_peer_spiffe_binding", _noop)
    monkeypatch.setattr(fa, "_assert_operator_license_not_revoked", _noop)
    monkeypatch.setattr(mtls_auth, "TRUSTED_SPIFFE_DOMAINS", ["sandbox-a.theprotocol.cloud", "theprotocol.cloud"])
    monkeypatch.setattr(fs, "TRUSTED_SPIFFE_DOMAINS", ["sandbox-a.theprotocol.cloud", "theprotocol.cloud"])
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    for declared in (NEW, NESTED, "spiffe://theprotocol.cloud/service/registry"):
        with pytest.raises(HTTPException) as exc:
            await fa.get_federation_identity(_req(declared), None, None)
        assert exc.value.status_code == 403, declared
        with pytest.raises(HTTPException) as exc:
            await fs.require_sync_trigger_identity(_req(declared), db=None, authorization=None)
        assert exc.value.status_code == 403, declared
    control = "spiffe://sandbox-a.theprotocol.cloud/service/registry"
    assert await fa.get_federation_identity(_req(control), None, None) == control
    assert await fs.require_sync_trigger_identity(_req(control), db=None, authorization=None) == control


def test_no_frame_federates_under_the_licence_namespace(monkeypatch):
    """The invitation rail's namespace guard (approve and finalize) refuses the licence namespace's host as a trust
    domain, so no frame row is ever admitted under it. A valid partner still passes."""
    from agentvault_registry.routers.frame_invitations import _refuse_bad_namespace
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "sandbox-a.theprotocol.cloud")
    _refuse_bad_namespace(TD, site="approve")
    for site in ("approve", "finalize"):
        with pytest.raises(HTTPException) as exc:
            _refuse_bad_namespace("theprotocol.cloud", site=site)
        assert exc.value.status_code == 409 and str(exc.value.detail).startswith("did_namespace_reserved"), exc.value


# ── the authorization reads, both spellings: the same answer ────────────────────────────────────────────────────────

def test_every_reader_that_parses_the_identity_answers_the_same_for_both_spellings(monkeypatch):
    """One line per reader that takes the identity apart. Each must answer for the V0677 spelling exactly what it
    answered for the nested one (the hand-in names the route behind each)."""
    from agentvault_registry.background_tasks.federation_card_gc import _is_card_source_live
    from agentvault_registry.core import federation_auth as fa
    from agentvault_registry.routers.federation_operator_purge import caller_trust_domain
    from agentvault_registry.services import spiffe_canonical as sc
    from agentvault_registry.services.agent_spire import _extract_trust_domain
    from agentvault_registry.services.code_passport import trust_domain_of
    from agentvault_registry.services.pack_rules import _trust_domain as pack_trust_domain

    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "sandbox-a.theprotocol.cloud")
    frame_row = types.SimpleNamespace(name="Sandbox Regulator", trust_domain=TD, peer_type="frame", spiffe_id=None)
    gc_state = ({(TD, "sandbox-regulator"), ("sandbox-b.theprotocol.cloud", "sandbox-beta")},
                {"sandbox-regulator", "sandbox-beta"}, {TD, "sandbox-b.theprotocol.cloud"}, "sandbox-a.theprotocol.cloud")

    def readers(x):
        with _lane(x):
            in_request = (fa.identity_is_peer_row(x, frame_row), fa.is_own_frame_identity(x))
        return {
            "require_peer_registry_identity: registry class": fa._is_peer_registry_identity(x),
            "require_peer_registry_identity: S4 operator bite": "/operator/" in x,
            "S3 / quarantined_presenter / requester_source_forms: canonical": fa._s3_canonical(x),
            "slash binding: identity_is_peer_row, is_own_frame_identity (licence request)": in_request,
            "slash binding: identity_is_peer_row (any request)": fa.identity_is_peer_row(x, frame_row),
            "code and audit passport, regulatory certificates: trust_domain_of": trust_domain_of(x),
            "operator purge: caller_trust_domain": caller_trust_domain(x),
            "IRONHAND proxies: _extract_trust_domain": _extract_trust_domain(x),
            "pack residency log basis: _trust_domain": pack_trust_domain(x),
            "exchange passport order id, card ingest label: last segment": x.split("/")[-1],
            "card ingest foreign-namespace label: rsplit": x.rsplit("/", 1)[-1],
            "fx self-heal router bind: trust domain in the identity": TD in x,
            "card feed echo, flare origin, home frame: extract_canonical": sc.extract_canonical(x),
            "home frame without a database": sc.resolve_frame_from_spiffe_only(x),
            "card GC: a card recorded under it is live": _is_card_source_live(x, *gc_state),
            "push presenter by legacy name": x.split("/registry-")[-1].replace("-", " ").title() == "Sandbox Regulator",
        }

    old, new = readers(NESTED), readers(NEW)
    differ = {k: (old[k], new[k]) for k in old if old[k] != new[k]}
    assert differ == {}, differ
    # and a comparison across the roll finds the same registry
    assert sc.canonical_equals(NESTED, NEW) and sc.canonical_equals(NEW, NESTED)
    assert not sc.canonical_equals(NEW, "spiffe://theprotocol.cloud/service/frame-registry/sandbox-b.theprotocol.cloud")


def test_the_mail_relay_finds_the_same_caller_under_either_spelling(monkeypatch):
    from agentvault_registry.routers import mail_relay
    for key in (TD, NESTED):
        monkeypatch.setenv("MAIL_RELAY_CALLERS", '{"%s": {"base_url": "https://sandbox-r.theprotocol.cloud"}}' % key)
        assert mail_relay._resolve_caller(NESTED) is not None, key
        assert mail_relay._resolve_caller(NEW) is not None, key
    # one-way: an entry written for the V0677 spelling is the frame licence's, and the nested spelling (an
    # operator-typed licence's since V0677) does not reach it
    monkeypatch.setenv("MAIL_RELAY_CALLERS", '{"%s": {"base_url": "https://sandbox-r.theprotocol.cloud"}}' % NEW)
    assert mail_relay._resolve_caller(NEW) is not None
    assert mail_relay._resolve_caller(NESTED) is None
    monkeypatch.setenv("MAIL_RELAY_CALLERS", '{"sandbox-b.theprotocol.cloud": {"base_url": "https://b.example"}}')
    assert mail_relay._resolve_caller(NEW) is None and mail_relay._resolve_caller(NESTED) is None
    # entries for several spellings of one caller: the exact identity's entry wins, then the other spelling's, then the tail's, in that
    # order on every worker (the second review: a set's iteration order chose, per process)
    entries = {NEW: {"base_url": "https://exact.example"}, NESTED: {"base_url": "https://nested.example"},
               TD: {"base_url": "https://tail.example"}}
    import json as _json
    for present, want in (((NEW, NESTED, TD), NEW), ((NESTED, TD), NESTED), ((TD,), TD)):
        monkeypatch.setenv("MAIL_RELAY_CALLERS", _json.dumps({k: entries[k] for k in present}))
        assert mail_relay._resolve_caller(NEW)["key"] == want, (present, want)


@pytest.mark.asyncio
async def test_ballots_still_refuse_a_licence_caller_in_either_spelling():
    from agentvault_registry.routers import federation_ballots
    for ident in (NEW, NESTED):
        with _lane(ident):
            r = await federation_ballots.federation_receive_ballot(
                federation_ballots.BallotDelivery(envelope={}), caller=ident, db=None)
        assert r.status_code == 403 and b"mtls_required" in r.body, (ident, r.status_code, r.body)


@pytest.mark.asyncio
async def test_a_push_may_still_name_its_licence_identity_in_the_nested_spelling(monkeypatch):
    """The push's anti-spoofing check compares the claimed source with the authenticated identity. A frame licence's
    client that learned its identity before the roll still sends the nested spelling: it is the same licence. Another
    licence's identity is refused as before, and so is the frame spelling claimed by the licence that wears the nested
    one since V0677 (an operator-typed licence whose DID is the frame's)."""
    from agentvault_registry.crud import crud_peer_registry
    from agentvault_registry.routers import federation_sync

    class _PushDb:
        """The push reads one peer row by its legacy name (an ORM select) and commits; with no cards that is all."""

        async def execute(self, _stmt):
            return types.SimpleNamespace(scalar_one_or_none=lambda: None)

        async def commit(self):
            pass

        async def rollback(self):
            pass

    async def _no_peers(*_a, **_k):
        return []

    async def _push(claimed, authenticated):
        req = federation_sync.FederationSyncRequest(source_registry=claimed, agent_cards=[], sync_timestamp=now)
        with _lane(authenticated):
            return await federation_sync.receive_sync_request(req, db=_PushDb(), spiffe_id=authenticated)

    monkeypatch.setattr(crud_peer_registry, "list_active_peer_registries_all", _no_peers)
    now = datetime.now(timezone.utc)
    for claimed in (NEW, NESTED):
        assert (await _push(claimed, NEW)).status == "success", claimed
    for claimed in ("spiffe://theprotocol.cloud/service/frame-registry/sandbox-b.theprotocol.cloud",
                    "spiffe://theprotocol.cloud/service/registry-spiffe://sandbox-b.theprotocol.cloud", OPERATOR_ID,
                    NEW + "/", NESTED + "/"):
        with pytest.raises(HTTPException) as exc:
            await _push(claimed, NEW)
        assert exc.value.status_code == 403, claimed
    # control: an operator licence's push is compared exactly as it always was
    assert (await _push(OPERATOR_ID, OPERATOR_ID)).status == "success"
    with pytest.raises(HTTPException):
        await _push(NEW, OPERATOR_ID)
    # one-way: authenticated in the nested spelling, the frame spelling is someone else's
    assert (await _push(NESTED, NESTED)).status == "success"
    with pytest.raises(HTTPException) as exc:
        await _push(NEW, NESTED)
    assert exc.value.status_code == 403


# ── the routes that resolve a caller: the frame's own row, never another ────────────────────────────────────────────

REGULATOR_CONTRACT = ("ctr_r", "agreed", "did:theprotocol:a", "did:theprotocol:r", "SBXA", "5", "mirror me",
                      "Sandbox Regulator", "2026-11-25T10:00:00")
BETA_CONTRACT = ("ctr_b", "agreed", "did:theprotocol:a", "did:theprotocol:b", "SBXA", "7", "not yours",
                 "Sandbox Beta", "2026-11-25T11:00:00")
# a contract recorded before the roll with its home in the nested spelling (a card's source carried into the offer)
STORED_NESTED_CONTRACT = ("ctr_n", "agreed", "did:theprotocol:a", "did:theprotocol:r2", "SBXA", "3", "stored nested",
                          NESTED, "2026-11-25T09:00:00")


@pytest.fixture()
def mirror(monkeypatch):
    from agentvault_registry.services import contract_xframe as xf

    async def _envelope(_db, row, seq, *, agreed=False):
        return {"cid": row["id"], "seq": seq, "digest": "digest-of-" + row["id"], "payload": {"cid": row["id"]}}

    monkeypatch.setattr(xf, "enabled", lambda: True)
    monkeypatch.setattr(xf, "signed_envelope_for", _envelope)
    return xf


@pytest.mark.asyncio
async def test_contracts_for_peer_addresses_a_licence_peer_its_own_mirrors_only(mirror, unresolved):
    """The bootstrap pull, the order's point: on V0676 it answered {"caller": null, "contracts": []} to this frame. Its
    own contracts include one recorded under the nested spelling before the roll."""
    from agentvault_registry.routers import contract_federation as cf
    with _lane(NEW):
        out = await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=NEW, db=_Session(
            contracts=[REGULATOR_CONTRACT, BETA_CONTRACT, STORED_NESTED_CONTRACT]))
    assert out["caller"] == "Sandbox Regulator", out
    assert [e["cid"] for e in out["contracts"]] == ["ctr_r", "ctr_n"], out
    assert unresolved == [], unresolved


@pytest.mark.asyncio
async def test_contract_digest_serves_its_counterparty_and_refuses_another_frames(mirror):
    from agentvault_registry.routers import contract_federation as cf
    db = _Session(contracts=[REGULATOR_CONTRACT, BETA_CONTRACT])
    with _lane(NEW):
        assert (await cf.contract_digest(cid="ctr_r", peer_spiffe=NEW, db=db))["cid"] == "ctr_r"
        with pytest.raises(HTTPException) as exc:
            await cf.contract_digest(cid="ctr_b", peer_spiffe=NEW, db=db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_every_caller_check_but_the_contract_mirror_binds_a_frame_licence_to_nobody(unresolved):
    """session-lead's ruling on the reviews' grant finding (work room, 2026-11-28): XP binds a frame licence's identity for the CONTRACT
    MIRROR only. Every other caller check answers it as on V0676, nobody: guild._caller_is and _caller_peer_name (the Guild's federated
    stake, bid and submit), chat_federation.caller_is, the delegation routes' _caller_peer, and resolve_peer_name's default. Not counted
    unresolved: a refusal by rule, not a value this registry cannot map. The mirror's own resolution (licence_ok) binds it, and the
    frame's own SVID binds everywhere, as before."""
    from agentvault_registry.routers import agent_delegation_api, guild
    from agentvault_registry.services import chat_federation
    from agentvault_registry.services import contract_xframe as xf
    db = _Session()
    with _lane(NEW):
        for ident in (NEW, NESTED):
            assert not await guild._caller_is(db, ident, "https://sandbox-r.theprotocol.cloud"), ident
            assert not await chat_federation.caller_is(db, ident, "https://sandbox-r.theprotocol.cloud"), ident
            assert await agent_delegation_api._caller_peer(db, ident) is None, ident
            assert await guild._caller_peer_name(db, ident) is None, ident
            assert await xf.resolve_peer_name(db, ident) is None, ident
        assert await xf.resolve_peer_name(db, NEW, licence_ok=True) == "Sandbox Regulator"          # the contract mirror
    assert unresolved == [], unresolved
    svid = "spiffe://sandbox-r.theprotocol.cloud/service/registry"                                  # the control: its own SVID
    assert await guild._caller_peer_name(db, svid) == "Sandbox Regulator"
    assert await guild._caller_is(db, svid, "https://sandbox-r.theprotocol.cloud")


# ── 77-OI's regulator write observer (the first review's cross-part finding) ─────────────────────────────────────────

async def test_a_frame_licences_write_is_observed_as_its_frame_and_an_operator_licences_is_not(monkeypatch):
    """77-OI's O2 observed the licence lane never, because its identity "names no frame's trust domain". Since V0677 a frame licence's
    identity names its frame exactly, so a regulator writing through its licence would go unobserved. Now the
    licence lane observes a frame licence's request, and the input reads the frame's trust domain from the identity, never the licence
    namespace's host. An operator licence's identity names no frame and is not observed."""
    from starlette.requests import Request
    from agentvault_registry import opa_invariants as oi
    from agentvault_registry.core import federation_auth as fa
    from agentvault_registry.core.licence_identity import FRAME_LICENCE_PREFIX, OPERATOR_LICENCE_PREFIX
    frame_id = FRAME_LICENCE_PREFIX + "sandbox-r.theprotocol.cloud"
    operator_id = OPERATOR_LICENCE_PREFIX + "did:theprotocol:op-1"
    asked = []

    async def _is_reg(_db, td):
        asked.append(td)
        return td == "sandbox-r.theprotocol.cloud"

    class _Sessions:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            return False
    monkeypatch.setattr(oi, "caller_is_regulator", _is_reg)
    monkeypatch.setattr(oi, "_sessions", lambda: _Sessions)
    monkeypatch.setattr(oi, "_REGULATOR_TD", {})
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "sandbox-a.theprotocol.cloud")
    got = await oi.regulator_write_input(spiffe_id=frame_id, method="post", route="/api/v1/federation/chat/deliver")()
    assert got == {"caller_is_regulator": True, "method": "POST", "route": "/api/v1/federation/chat/deliver"}
    assert asked == ["sandbox-r.theprotocol.cloud"], "the frame's trust domain, never theprotocol.cloud"
    own = FRAME_LICENCE_PREFIX + "sandbox-a.theprotocol.cloud"
    assert await oi.regulator_write_input(spiffe_id=own, method="POST", route="/x")() is None      # this registry's own frame

    async def _no_cert(_request):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="no client certificate")
    seen = []
    monkeypatch.setattr(fa, "get_client_spiffe_id", _no_cert)
    monkeypatch.setattr(fa, "_observe_regulator_write", lambda request, spiffe_id: seen.append(spiffe_id))
    for minted in (frame_id, operator_id):
        async def _verify(_key, _request, minted=minted):
            return minted
        monkeypatch.setattr(fa, "_verify_license_key", _verify)
        req = Request({"type": "http", "method": "POST", "path": "/api/v1/federation/x", "query_string": b"",
                       "headers": [(b"x-federation-license", b"tp_fed_test")], "client": ("203.0.113.9", 1)})
        assert await fa.get_federation_identity(req, None, None) == minted
    assert seen == [frame_id], seen
