"""V0685 85-B2 / 85-B2X: what the registry tells its TEG about the frames of partner roots, and which client certificates
it accepts while it holds one.

85-B2: the partner list in the TEG's copy of the licence verdicts (licence_verdicts_snapshot()["partner"]) names a frame
only while its verdict reads `partner` and the licence cycle checked it recently (licence_checked_at, at most three sync
intervals old by default, never less than two). The check times come in with the peer rows; a refresh that fails keeps
the old times, so they age and the frame drops out on its own. A listed partner stays in `refused` as well.

85-B2X: while the registry holds a partner (a row typed partner, or one with the partner verdict, in any status), a
client certificate counts only when it names exactly one SPIFFE trust domain and a CA of that same trust domain in the
trust bundle signed it directly, whichever way the certificate arrived and whatever the chain mode. A registry that holds
no partner checks nothing more than before.

These tests build their own CAs, like tests/test_cert_chain_verification.py. RED on 1ab4754e6: none of these functions
or fields exist there."""
from __future__ import annotations

import asyncio
import datetime as dt
import time
import urllib.parse

import pytest
from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import HTTPException

from agentvault_registry.core import mtls_auth as ma

OWN_TD = "eu.example.org"
PEER_TD = "asia.example.org"          # a frame of this network's own root
PARTNER_TD = "pframe.example.net"     # a frame of a partner root
UTC = dt.timezone.utc


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── 85-B2: the partner list and how recent its checks are ──────────────────────────────────────────────────────────

@pytest.fixture
def sync_600(monkeypatch):
    """The licence cycle at its default interval (600 s): a check counts for 1800 s."""
    monkeypatch.delenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", raising=False)
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", "600")


def test_the_check_time_is_the_oldest_among_a_partner_frames_active_rows():
    t1 = dt.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    t2 = t1 + dt.timedelta(minutes=5)
    rows = [
        ("partner", "ACTIVE", PARTNER_TD, "partner", t2),
        ("frame", "active", "SPIFFE://" + PARTNER_TD.upper() + "/", "partner", t1),   # normalized like every reader
        ("partner", "INACTIVE", PARTNER_TD, "partner", None),                           # an inactive row says nothing
        ("frame", "ACTIVE", PEER_TD, "licensed", t1),                                   # not a partner verdict
        ("partner", "ACTIVE", "q.example.net", "partner", None),                        # a check with no time
        ("partner", "ACTIVE", "r.example.net", "partner"),                              # a row without the column
        ("partner", "ACTIVE", "s.example.net", "partner", dt.datetime(2026, 12, 12, 9, 0)),   # naive: read as UTC
    ]
    out = ma.partner_checked_at_from_peer_rows(rows)
    assert out == {PARTNER_TD: t1, "q.example.net": None, "r.example.net": None,
                   "s.example.net": dt.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)}, out


def test_one_row_without_a_time_makes_the_whole_frame_unchecked():
    t1 = dt.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    for order in ([("partner", "ACTIVE", PARTNER_TD, "partner", t1), ("frame", "ACTIVE", PARTNER_TD, "partner", None)],
                  [("frame", "ACTIVE", PARTNER_TD, "partner", None), ("partner", "ACTIVE", PARTNER_TD, "partner", t1)]):
        assert ma.partner_checked_at_from_peer_rows(order) == {PARTNER_TD: None}, order


def test_the_max_age_is_three_sync_intervals_by_default_and_never_under_two(monkeypatch):
    monkeypatch.delenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", raising=False)
    monkeypatch.delenv("FEDERATION_SYNC_INTERVAL_SECONDS", raising=False)
    assert ma.partner_verdict_max_age_seconds() == 1800
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", "100")
    assert ma.partner_verdict_max_age_seconds() == 300
    monkeypatch.setenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", "50")
    assert ma.partner_verdict_max_age_seconds() == 200, "never under two intervals"
    monkeypatch.setenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", "5000")
    assert ma.partner_verdict_max_age_seconds() == 5000
    monkeypatch.setenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", "soon")
    assert ma.partner_verdict_max_age_seconds() == 300, "an unreadable value falls back to three intervals"
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", "often")
    monkeypatch.delenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS")
    assert ma.partner_verdict_max_age_seconds() == 1800, "an unreadable interval falls back to 600 s"


def test_a_partner_is_active_only_with_the_partner_verdict_and_a_recent_check(sync_600):
    now = dt.datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
    states = {"fresh.example.net": "partner", "stale.example.net": "partner", "revoked.example.net": "revoked",
              OWN_TD: "partner", "ahead.example.net": "partner", "far-ahead.example.net": "partner",
              "unchecked.example.net": "partner", "edge.example.net": "partner"}
    checked = {"fresh.example.net": now - dt.timedelta(seconds=60),
               "stale.example.net": now - dt.timedelta(seconds=1801),
               "edge.example.net": now - dt.timedelta(seconds=1800),
               "revoked.example.net": now,
               OWN_TD: now,
               "ahead.example.net": now + dt.timedelta(seconds=1700),
               "far-ahead.example.net": now + dt.timedelta(seconds=1900),
               "unchecked.example.net": None,
               "no-verdict.example.net": now}
    got = ma.active_partners_from(states, checked, now=now, local=OWN_TD)
    assert got == frozenset({"fresh.example.net", "edge.example.net", "ahead.example.net"}), got


def test_the_snapshot_lists_the_active_partners_and_keeps_every_partner_refused(monkeypatch, sync_600):
    now = dt.datetime.now(UTC)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.setattr(ma, "_LICENCE_STATE_BY_TD", {PARTNER_TD: "partner", "old.example.net": "partner",
                                                     PEER_TD: "licensed"})
    monkeypatch.setattr(ma, "_PARTNER_CHECKED_AT", {PARTNER_TD: now - dt.timedelta(seconds=30),
                                                    "old.example.net": now - dt.timedelta(hours=2)})
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset({PARTNER_TD, "old.example.net"}))
    snap = ma.licence_verdicts_snapshot()
    assert snap["partner"] == [PARTNER_TD], snap
    assert {PARTNER_TD, "old.example.net"} <= set(snap["refused"]), snap
    assert PEER_TD not in snap["refused"]


def _fresh_globals(monkeypatch):
    """Every module-level copy refresh_peer_trust_domains writes, put back after the test."""
    monkeypatch.setattr(ma, "_PEER_TRUST_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_PEER_TRUST_READ_AT", 0.0)
    monkeypatch.setattr(ma, "_PEER_TRUST_LAST_ERROR", "")
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_LICENCE_STATE_BY_TD", {})
    monkeypatch.setattr(ma, "_PARTNER_CHECKED_AT", {})
    if hasattr(ma, "_DRAINING_CHECKED_AT"):   # V0685 85-B3
        monkeypatch.setattr(ma, "_DRAINING_CHECKED_AT", {})


def test_a_refresh_loads_the_check_times_and_a_failed_one_lets_them_age(monkeypatch, sync_600, caplog):
    _fresh_globals(monkeypatch)
    at = dt.datetime.now(UTC) - dt.timedelta(seconds=10)

    async def good():
        return [("partner", "ACTIVE", PARTNER_TD, "partner", at), ("frame", "ACTIVE", PEER_TD, "licensed", at)]

    async def broken():
        raise RuntimeError("database unreachable")

    _run(ma.refresh_peer_trust_domains(fetch=good, force=True))
    assert ma.active_partner_domains() == frozenset({PARTNER_TD})
    assert ma.partner_binding_active()
    _run(ma.refresh_peer_trust_domains(fetch=broken, force=True))
    # V0688 87-FU: the public verdicts route shows this, so it is the error's type; the words are in the log
    assert ma._PEER_TRUST_LAST_ERROR == "RuntimeError" and "database unreachable" not in ma._PEER_TRUST_LAST_ERROR
    assert any("database unreachable" in r.getMessage() for r in caplog.records), "the words went to the log"
    assert ma._PARTNER_CHECKED_AT == {PARTNER_TD: at}, "a failed read keeps the last check times"
    assert ma._PARTNER_BINDING_DOMAINS == frozenset({PARTNER_TD}), "and the partners it held"
    assert ma.active_partner_domains(now=at + dt.timedelta(seconds=60)) == frozenset({PARTNER_TD})
    assert ma.active_partner_domains(now=at + dt.timedelta(seconds=1801)) == frozenset(), "and they age out"
    assert ma.partner_binding_active(), "the binding stays on while the rows cannot be read"


def test_a_refresh_that_reads_no_check_time_drops_the_partner(monkeypatch, sync_600):
    _fresh_globals(monkeypatch)
    at = dt.datetime.now(UTC)

    async def first():
        return [("partner", "ACTIVE", PARTNER_TD, "partner", at)]

    async def without_column():   # a database without the column: rows of four
        return [("partner", "ACTIVE", PARTNER_TD, "partner")]

    _run(ma.refresh_peer_trust_domains(fetch=first, force=True))
    assert ma.active_partner_domains() == frozenset({PARTNER_TD})
    _run(ma.refresh_peer_trust_domains(fetch=without_column, force=True))
    assert ma.active_partner_domains() == frozenset()


class _Res:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _Db:
    def __init__(self, fail_first_with=None):
        self.sql, self.fail, self.rolled_back = [], fail_first_with, False

    async def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        if self.fail is not None and len(self.sql) == 1:
            raise self.fail
        if "licence_checked_at" in str(stmt):
            return _Res([("partner", "ACTIVE", PARTNER_TD, "partner", dt.datetime(2026, 12, 12, tzinfo=UTC))])
        return _Res([("frame", "ACTIVE", PEER_TD)])

    async def rollback(self):
        self.rolled_back = True


def _with_db(monkeypatch, db):
    from contextlib import asynccontextmanager
    from agentvault_registry import database

    @asynccontextmanager
    async def ctx():
        yield db
    monkeypatch.setattr(database, "get_db_context", ctx)


def test_the_peer_rows_are_read_with_their_check_time(monkeypatch):
    monkeypatch.setattr(ma, "_LICENCE_VERDICTS_AVAILABLE", None)
    db = _Db()
    _with_db(monkeypatch, db)
    rows = _run(ma._fetch_peer_rows())
    assert "licence_checked_at" in db.sql[0] and "licence_state" in db.sql[0]
    assert rows == [("partner", "ACTIVE", PARTNER_TD, "partner", dt.datetime(2026, 12, 12, tzinfo=UTC))]
    assert ma._LICENCE_VERDICTS_AVAILABLE is True


def test_a_database_without_the_check_time_column_still_refreshes_the_trust_set(monkeypatch):
    monkeypatch.setattr(ma, "_LICENCE_VERDICTS_AVAILABLE", None)
    db = _Db(fail_first_with=RuntimeError('column peer_registries.licence_checked_at does not exist'))
    _with_db(monkeypatch, db)
    rows = _run(ma._fetch_peer_rows())
    assert db.rolled_back and rows == [("frame", "ACTIVE", PEER_TD)]
    assert ma._LICENCE_VERDICTS_AVAILABLE is False


def test_any_other_read_failure_still_propagates(monkeypatch):
    db = _Db(fail_first_with=RuntimeError("connection reset"))
    _with_db(monkeypatch, db)
    with pytest.raises(RuntimeError):
        _run(ma._fetch_peer_rows())


# ── 85-B2X: a certificate counts only under a CA of its own trust domain ───────────────────────────────────────────

def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SPIFFE"), x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca(name, td=None, *, is_ca=True, not_before=-1, not_after=3650, uris=None):
    k = ec.generate_private_key(ec.SECP256R1(), default_backend())
    now = dt.datetime.now(UTC)
    b = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number())
         .not_valid_before(now + dt.timedelta(days=not_before)).not_valid_after(now + dt.timedelta(days=not_after))
         .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True))
    names = uris if uris is not None else ([f"spiffe://{td}"] if td else [])
    if names:
        b = b.add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(u) for u in names]),
                            critical=False)
    return k, b.sign(k, hashes.SHA256(), default_backend())


def _leaf(ca_key, ca_cert, uris):
    k = ec.generate_private_key(ec.SECP256R1(), default_backend())
    now = dt.datetime.now(UTC)
    b = (x509.CertificateBuilder().subject_name(_name("workload")).issuer_name(ca_cert.subject)
         .public_key(k.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True))
    if uris:
        b = b.add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(u) for u in uris]),
                            critical=False)
    return b.sign(ca_key, hashes.SHA256(), default_backend())


def _der(cert):
    return cert.public_bytes(serialization.Encoding.DER)


OWN_ID = f"spiffe://{OWN_TD}/service/registry"
PARTNER_ID = f"spiffe://{PARTNER_TD}/service/registry"


@pytest.fixture
def cas():
    own = _ca(_name("own-root"), OWN_TD)
    peer = _ca(_name("peer-root"), PEER_TD)
    partner = _ca(_name("partner-root"), PARTNER_TD)
    return {"own": own, "peer": peer, "partner": partner}


@pytest.fixture
def bundle(tmp_path, monkeypatch, cas):
    """The flat trust bundle a cert-writer keeps: this frame's CA and every federated root, the partner's among them."""
    def write(*certs):
        p = tmp_path / f"bundle-{len(list(tmp_path.iterdir()))}.pem"
        p.write_bytes(b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs))
        monkeypatch.setattr(ma, "_bundle_path", lambda: str(p))
        monkeypatch.setitem(ma._BUNDLE_CACHE, "key", None)
        # V0685 85-B3X: SPIRE files each of these CAs under the trust domain it names (this frame and its peers as
        # they federate); tests/test_federation_partner_ca_domain_v0685.py files them elsewhere
        view = {}
        for c in certs:
            for td in ma._spiffe_trust_domains(c):
                view.setdefault(td, []).append(c)
        monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: {td: tuple(v) for td, v in view.items()},
                            raising=False)
        return p
    write(cas["own"][1], cas["peer"][1], cas["partner"][1])
    return write


@pytest.fixture
def held(monkeypatch):
    """This frame holds a partner (as its peer rows were last read)."""
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset({PARTNER_TD}), raising=False)
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())


def test_without_a_partner_nothing_more_is_checked(monkeypatch, bundle, cas):
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())
    cross_signed = _leaf(*cas["partner"], [OWN_ID])
    assert not ma.partner_binding_active()
    assert ma.issuer_binding_refusal(_der(cross_signed)) is None
    assert ma.issuer_binding_refusal(b"not a certificate") is None


def test_a_partner_held_by_its_verdict_alone_turns_the_binding_on(monkeypatch):
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset({PARTNER_TD}))
    assert ma.partner_binding_active()


def test_a_partner_row_in_any_status_keeps_the_binding_on():
    rows = [("partner", "INACTIVE", PARTNER_TD, None),
            ("frame", "INACTIVE", "SPIFFE://Other.Example.Net", "partner"),
            ("frame", "ACTIVE", PEER_TD, "licensed"),
            ("frame", "ACTIVE", "", "partner"),
            ("partner", "ACTIVE", "short.example.net")]
    assert ma.partner_binding_domains_from_peer_rows(rows) == frozenset({PARTNER_TD, "other.example.net",
                                                                         "short.example.net"})


def test_own_peer_and_partner_certificates_under_their_own_cas_count(held, bundle, cas):
    for ca, uri in ((cas["own"], OWN_ID), (cas["peer"], f"spiffe://{PEER_TD}/service/registry"),
                    (cas["partner"], PARTNER_ID)):
        assert ma.issuer_binding_refusal(_der(_leaf(*ca, [uri]))) is None, uri


def test_a_partner_ca_cannot_sign_for_this_frame_or_a_same_root_frame(held, bundle, cas):
    for uri, td in ((OWN_ID, OWN_TD), (f"spiffe://{PEER_TD}/service/teg-layer", PEER_TD)):
        cross_signed = _leaf(*cas["partner"], [uri])
        ok, why = ma.verify_cert_against_bundle(_der(cross_signed))
        assert ok, f"the flat bundle's chain check accepts it: {why}"
        assert ma.issuer_binding_refusal(_der(cross_signed)) == f"no CA of {td} in the trust bundle signed it directly"


def test_a_partner_ca_wearing_this_frames_ca_subject_is_refused(held, bundle, cas):
    """The candidate is chosen by subject: a partner root that copies this frame's CA subject is found, and refused on
    its trust domain (its own) and on the signature (not this frame's key)."""
    twin_key, twin = _ca(cas["own"][1].subject, PARTNER_TD)
    bundle(cas["own"][1], twin)
    assert ma.issuer_binding_refusal(_der(_leaf(twin_key, twin, [OWN_ID]))) is not None
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["own"], [OWN_ID]))) is None, "the real CA still binds"


def test_a_certificate_naming_this_frames_ca_as_issuer_counts_only_when_that_ca_signed_it(held, bundle, cas):
    stranger = ec.generate_private_key(ec.SECP256R1(), default_backend())
    leaf = _leaf(stranger, cas["own"][1], [OWN_ID])
    assert ma.issuer_binding_refusal(_der(leaf)) == f"no CA of {OWN_TD} in the trust bundle signed it directly"


def test_a_ca_that_names_two_trust_domains_binds_neither(held, bundle, cas):
    k, wide = _ca(_name("wide-root"), uris=[f"spiffe://{OWN_TD}", f"spiffe://{PARTNER_TD}"])
    bundle(wide)
    assert ma.issuer_binding_refusal(_der(_leaf(k, wide, [OWN_ID]))) is not None


def test_a_certificate_must_name_exactly_one_trust_domain(held, bundle, cas):
    two = _leaf(*cas["own"], [OWN_ID, f"spiffe://{PEER_TD}/service/x"])
    assert ma.issuer_binding_refusal(_der(two)) == "it names 2 SPIFFE trust domains, not one"
    none = _leaf(*cas["own"], [])
    assert ma.issuer_binding_refusal(_der(none)) == "it names 0 SPIFFE trust domains, not one"
    web = _leaf(*cas["own"], ["https://eu.example.org/registry"])
    assert ma.issuer_binding_refusal(_der(web)) == "it names 0 SPIFFE trust domains, not one"


def test_only_an_in_date_ca_that_is_a_ca_and_names_the_domain_binds(held, bundle, cas):
    cases = {
        "no name": _ca(_name("anon-root")),
        "not a CA": _ca(_name("leafy-root"), OWN_TD, is_ca=False),
        "expired": _ca(_name("old-root"), OWN_TD, not_before=-30, not_after=-1),
        "not yet valid": _ca(_name("early-root"), OWN_TD, not_before=2, not_after=30),
    }
    for label, (k, ca) in cases.items():
        bundle(ca)
        assert ma.issuer_binding_refusal(_der(_leaf(k, ca, [OWN_ID]))) is not None, label


def test_a_certificate_behind_an_intermediate_is_refused(held, bundle, cas):
    root_key, root = cas["own"]
    ik = ec.generate_private_key(ec.SECP256R1(), default_backend())
    now = dt.datetime.now(UTC)
    inter = (x509.CertificateBuilder().subject_name(_name("intermediate")).issuer_name(root.subject)
             .public_key(ik.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
             .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
             .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(f"spiffe://{OWN_TD}")]),
                            critical=False)
             .sign(root_key, hashes.SHA256(), default_backend()))
    assert ma.issuer_binding_refusal(_der(_leaf(ik, inter, [OWN_ID]))) is not None


def test_no_bundle_and_no_certificate_bind_nothing(held, monkeypatch, cas):
    monkeypatch.setattr(ma, "_bundle_path", lambda: None)
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["own"], [OWN_ID]))) == "no trust bundle available to verify against"
    assert ma.issuer_binding_refusal(b"not a certificate").startswith("unparseable certificate")


# ── the binding in the dependency every federation lane uses ──────────────────────────────────────────────────────

class _Hdrs(dict):
    def __init__(self, m):
        super().__init__({k.lower(): v for k, v in m.items()})

    def get(self, k, d=None):
        return super().get(str(k).lower(), d)

    def __contains__(self, k):
        return super().__contains__(str(k).lower())


class _Req:
    def __init__(self, cert):
        pem = cert.public_bytes(serialization.Encoding.PEM).decode()
        self.headers = _Hdrs({"X-SSL-Client-Cert": urllib.parse.quote(pem, safe=""), "X-SSL-Client-Verify": "SUCCESS",
                              "X-Registry-Proxy-Auth": _MARKER})
        self.scope = {}
        self.client = None


_MARKER = "test-only-marker-0123456789-abcdefghijkl"


@pytest.fixture
def lane(monkeypatch):
    """The header lane behind this frame's terminator, the peer rows read a moment ago (no database is asked)."""
    monkeypatch.setenv("REGISTRY_PROXY_TRUST_SECRET", _MARKER)
    monkeypatch.setattr(ma, "TRUSTED_SPIFFE_DOMAINS", [OWN_TD, PEER_TD, PARTNER_TD])
    monkeypatch.setattr(ma, "_PEER_TRUST_READ_AT", time.monotonic())
    monkeypatch.setattr(ma, "PEER_TRUST_TTL_SECONDS", 3600.0)


@pytest.mark.parametrize("mode", ["enforce", "shadow", "off"])
def test_the_dependency_refuses_a_partner_signed_certificate_in_every_chain_mode(mode, lane, held, bundle, cas,
                                                                                 monkeypatch):
    monkeypatch.setattr(ma, "CERT_CHAIN_MODE", mode)
    with pytest.raises(HTTPException) as e:
        _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["partner"], [OWN_ID]))))
    assert e.value.status_code == 401
    assert e.value.detail == "Client certificate is not signed by a CA of its own trust domain"
    assert _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["own"], [OWN_ID])))) == OWN_ID
    assert _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["partner"], [PARTNER_ID])))) == PARTNER_ID


def test_control_without_a_partner_the_dependency_accepts_what_the_chain_accepts(lane, bundle, cas, monkeypatch):
    monkeypatch.setattr(ma, "CERT_CHAIN_MODE", "enforce")
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())
    assert _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["partner"], [OWN_ID])))) == OWN_ID


def test_the_dependency_reads_the_peer_rows_before_it_judges_the_certificate(lane, bundle, cas, monkeypatch):
    """The first request after the rows name a partner is judged with the partner held, not one request later."""
    monkeypatch.setattr(ma, "CERT_CHAIN_MODE", "enforce")
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())
    reads = []

    async def refresh(*_a, **_k):
        reads.append(1)
        ma._PARTNER_BINDING_DOMAINS = frozenset({PARTNER_TD})
        return ma._PEER_TRUST_DOMAINS
    monkeypatch.setattr(ma, "refresh_peer_trust_domains", refresh)
    with pytest.raises(HTTPException) as e:
        _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["partner"], [OWN_ID]))))
    assert e.value.status_code == 401 and reads, reads


# ── the binding outlives the row's status, and the TEG copy carries it ──────────────────────────────────────────────

def _refresh_with(monkeypatch, rows):
    async def fetch():
        return rows
    return _run(ma.refresh_peer_trust_domains(fetch=fetch, force=True))


def test_a_partner_row_that_leaves_active_stays_in_the_binding_list_the_teg_copies(monkeypatch, sync_600):
    _fresh_globals(monkeypatch)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    now = dt.datetime.now(UTC)
    _refresh_with(monkeypatch, [("partner", "SUSPENDED", PARTNER_TD, "partner", now),
                                ("frame", "INACTIVE", "SPIFFE://Old.Example.Net", "partner", now),
                                ("frame", "ACTIVE", PEER_TD, "licensed", now)])
    snap = ma.licence_verdicts_snapshot()
    assert snap["binding"] == ["old.example.net", PARTNER_TD], snap
    # every one of them stays refused for moving, and none of them may move
    assert set(snap["binding"]) <= set(snap["refused"]) and snap["partner"] == [], snap
    assert PEER_TD not in snap["refused"]


def test_the_binding_list_never_names_this_frame(monkeypatch, sync_600):
    _fresh_globals(monkeypatch)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    now = dt.datetime.now(UTC)
    _refresh_with(monkeypatch, [("partner", "INACTIVE", OWN_TD, "partner", now)])
    snap = ma.licence_verdicts_snapshot()
    assert snap["binding"] == [] and OWN_TD not in snap["refused"], snap


def test_control_a_frame_without_a_partner_reports_what_it_reported_before(monkeypatch, sync_600):
    _fresh_globals(monkeypatch)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    now = dt.datetime.now(UTC)
    _refresh_with(monkeypatch, [("frame", "ACTIVE", PEER_TD, "licensed", now),
                                ("frame", "ACTIVE", "revoked.example.org", "revoked", now),
                                ("frame", "INACTIVE", "gone.example.org", "revoked", now)])
    snap = ma.licence_verdicts_snapshot()
    assert snap["binding"] == [] and snap["partner"] == [] and snap.get("draining", []) == []
    assert snap["refused"] == ["revoked.example.org"], snap


def test_the_snapshot_lists_a_draining_partner_apart_and_keeps_it_refused(monkeypatch, sync_600):
    """V0685 85-B3: a frame whose verdict reads `draining`, checked recently, is in the draining list (and in refused),
    never in the partner list; one checked too long ago drops out of the draining list and stays refused."""
    _fresh_globals(monkeypatch)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    now = dt.datetime.now(UTC)
    _refresh_with(monkeypatch, [("partner", "ACTIVE", PARTNER_TD, "draining", now),
                                ("frame", "ACTIVE", "old.example.net", "draining", now - dt.timedelta(hours=2)),
                                ("frame", "ACTIVE", PEER_TD, "licensed", now)])
    snap = ma.licence_verdicts_snapshot()
    assert snap["draining"] == [PARTNER_TD] and snap["partner"] == [], snap
    assert {PARTNER_TD, "old.example.net"} <= set(snap["refused"]) and PEER_TD not in snap["refused"], snap
    assert set(snap["binding"]) == {PARTNER_TD, "old.example.net"}, snap


# ── a certificate refused before the peer rows matter never reads them ──────────────────────────────────────────────

def test_a_certificate_the_chain_or_the_spiffe_check_refuses_reads_no_peer_rows(lane, bundle, cas, monkeypatch):
    monkeypatch.setattr(ma, "CERT_CHAIN_MODE", "enforce")
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset())
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())
    reads = []

    async def refresh(*_a, **_k):
        reads.append(1)
        return ma._PEER_TRUST_DOMAINS
    monkeypatch.setattr(ma, "refresh_peer_trust_domains", refresh)
    stranger = _ca(_name("stranger-root"), "stranger.example.org")
    with pytest.raises(HTTPException) as e:
        _run(ma.get_client_spiffe_id(_Req(_leaf(*stranger, [OWN_ID]))))
    assert e.value.status_code == 401 and e.value.detail == "Client certificate does not chain to a trusted SPIFFE root"
    with pytest.raises(HTTPException) as e:
        _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["own"], []))))
    assert e.value.status_code == 401 and e.value.detail == "Valid SPIFFE ID required in client certificate"
    assert reads == []
    assert _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["own"], [OWN_ID])))) == OWN_ID
    assert reads == [1]
