"""V0685 85-B3X: while the registry holds a partner, a client certificate binds only to a CA of its own trust domain's
bundle, as the SPIRE Workload API filed that bundle.

85-B2X binds a client certificate to a CA in the trust bundle that names the certificate's trust domain and signed it
directly. The trust domain a CA counts for is now also the one whose bundle holds it: SPIRE delivers this frame's own
bundle under its own trust domain and each federated bundle under the trust domain this frame's SPIRE server federated
it for (identity/svid_client.domain_authorities_of). The registry's TEG gets the same view, as SHA-256 fingerprints by
trust domain, in its copy of the licence verdicts. A registry that holds no partner checks nothing more than before.

RED on c0c9e1d3c: there is no view by trust domain, and the binding reads a CA's trust domain from the CA alone."""
from __future__ import annotations

import importlib
import types

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from agentvault_registry.core import mtls_auth as ma
from tests.test_federation_partner_binding_v0685 import (  # noqa: F401  (cas is a fixture)
    OWN_ID, OWN_TD, PARTNER_ID, PARTNER_TD, PEER_TD, _ca, _der, _leaf, _name, cas)

sc = importlib.import_module("agentvault_registry.identity.svid_client")   # the package's name is the client itself

PEER_ID = f"spiffe://{PEER_TD}/service/teg-layer"


def _fp(cert):
    return cert.fingerprint(hashes.SHA256()).hex()


@pytest.fixture
def frame(tmp_path, monkeypatch, cas):
    """This frame holds a partner. set_up([(CA, trust domain)]) writes every CA into the flat trust bundle and files each
    under the trust domain given for it in SPIRE's view (None: in the flat bundle only)."""
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset({PARTNER_TD}), raising=False)
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())

    def set_up(filed):
        p = tmp_path / f"bundle-{len(list(tmp_path.iterdir()))}.pem"
        p.write_bytes(b"".join(c.public_bytes(serialization.Encoding.PEM) for c, _ in filed))
        monkeypatch.setattr(ma, "_bundle_path", lambda: str(p))
        monkeypatch.setitem(ma._BUNDLE_CACHE, "key", None)
        view = {}
        for c, td in filed:
            if td:
                view.setdefault(td, []).append(c)
        view = {td: tuple(cs) for td, cs in view.items()}
        monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: view, raising=False)
        return view

    set_up([(cas["own"][1], OWN_TD), (cas["peer"][1], PEER_TD), (cas["partner"][1], PARTNER_TD)])
    return set_up


class _Bundle:
    """One bundle as py-spiffe's set holds it: its trust domain and its CA certificates."""

    def __init__(self, td, cas_):
        self.trust_domain = types.SimpleNamespace(name=td)
        self.x509_authorities = set(cas_)


# ── the view ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_view_files_each_ca_under_the_trust_domain_its_bundle_was_delivered_for(cas):
    named_own = _ca(_name("pframe-root-next"), OWN_TD)[1]
    bundle_set = types.SimpleNamespace(bundles={_Bundle(OWN_TD, [cas["own"][1]]),
                                                _Bundle("PFrame.Example.NET", [cas["partner"][1], named_own]),
                                                _Bundle("", [cas["peer"][1]])})
    view = sc.domain_authorities_of(bundle_set)
    assert set(view) == {OWN_TD, PARTNER_TD}
    assert set(view[OWN_TD]) == {cas["own"][1]}
    assert set(view[PARTNER_TD]) == {cas["partner"][1], named_own}
    # py-spiffe's own dict inside the set (keyed by trust domain name) reads the same
    keyed = types.SimpleNamespace(_bundles={OWN_TD: _Bundle(OWN_TD, [cas["own"][1]]),
                                            "spiffe://pframe.example.net/": _Bundle(PARTNER_TD, [named_own])})
    assert {td: set(c) for td, c in sc.domain_authorities_of(keyed).items()} == {OWN_TD: {cas["own"][1]},
                                                                                  PARTNER_TD: {named_own}}


def test_a_workload_api_fetch_keeps_the_view_and_a_mock_svid_holds_none(cas, monkeypatch, tmp_path):
    own_key, own_ca = cas["own"]
    svid = types.SimpleNamespace(spiffe_id=OWN_ID, leaf=_leaf(own_key, own_ca, [OWN_ID]),
                                 private_key=ec.generate_private_key(ec.SECP256R1()), intermediates=[])
    context = types.SimpleNamespace(default_svid=svid, x509_bundle_set=types.SimpleNamespace(
        bundles={_Bundle(OWN_TD, [own_ca]), _Bundle(PARTNER_TD, [cas["partner"][1]])}))

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def fetch_x509_context(self):
            return context

    monkeypatch.setattr(sc, "PYSPIFFE_AVAILABLE", True)
    monkeypatch.setattr(sc, "default_workload_api_client", _Client)
    monkeypatch.setattr(sc.tempfile, "tempdir", str(tmp_path))
    client = sc.SVIDClient()
    assert client.domain_authorities() is None, "a client that never fetched holds a view"
    assert client._fetch_and_store_svid() is True
    assert {td: set(c) for td, c in client.domain_authorities().items()} == {OWN_TD: {own_ca},
                                                                              PARTNER_TD: {cas["partner"][1]}}
    client._using_mock = True
    assert client.domain_authorities() is None, "a mock SVID holds a view"


# ── the binding ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("named", [OWN_TD, PEER_TD], ids=["this frame", "a same-root frame"])
def test_a_ca_of_the_partners_bundle_binds_nothing_for_another_trust_domain(frame, cas, named):
    k, ca = _ca(_name(f"pframe-root-{named}"), named)
    frame([(cas["own"][1], OWN_TD), (cas["peer"][1], PEER_TD), (cas["partner"][1], PARTNER_TD), (ca, PARTNER_TD)])
    leaf = _der(_leaf(k, ca, [f"spiffe://{named}/service/registry"]))
    ok, why = ma.verify_cert_against_bundle(leaf)
    assert ok, f"the flat bundle's chain check accepts it: {why}"
    assert ma.issuer_binding_refusal(leaf) == (
        f"the CA that signed it names {named} but is not in the trust bundle SPIRE holds for {named}")
    assert ma.issuer_binding_refusal(_der(_leaf(k, ca, [PARTNER_ID]))) is not None, "it binds for the partner"
    # the controls: each trust domain's own CA, in its own bundle
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["own"], [OWN_ID]))) is None
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["peer"], [PEER_ID]))) is None
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["partner"], [PARTNER_ID]))) is None


def test_a_new_ca_binds_once_spire_delivers_it_in_its_trust_domains_bundle(frame, cas):
    k, nxt = _ca(_name("own-root-next"), OWN_TD)
    frame([(cas["own"][1], OWN_TD), (nxt, None)])
    leaf = _der(_leaf(k, nxt, [OWN_ID]))
    assert ma.issuer_binding_refusal(leaf) is not None, "a CA SPIRE has not delivered for this trust domain binds"
    frame([(cas["own"][1], OWN_TD), (nxt, OWN_TD)])
    assert ma.issuer_binding_refusal(leaf) is None


def test_without_spires_view_no_certificate_binds_while_a_partner_is_held(frame, cas, monkeypatch):
    monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: None)
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["own"], [OWN_ID]))) == (
        "this registry holds no trust bundle by trust domain from SPIRE to bind it with")


def test_control_without_a_partner_the_view_is_never_read(frame, cas, monkeypatch):
    """Passes on c0c9e1d3c by construction (the control); the mutation that reads the view first makes it fail."""
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset())

    def read():
        raise AssertionError("the view was read without a partner")

    monkeypatch.setattr(ma, "_federated_cas_by_domain", read, raising=False)
    k, ca = _ca(_name("pframe-root-any"), OWN_TD)
    assert ma.issuer_binding_refusal(_der(_leaf(k, ca, [OWN_ID]))) is None


# ── the TEG's copy ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_tegs_copy_carries_spires_view_as_fingerprints_by_trust_domain(frame, cas, monkeypatch):
    k, ca = _ca(_name("pframe-root-own"), OWN_TD)
    frame([(cas["own"][1], OWN_TD), (cas["partner"][1], PARTNER_TD), (ca, PARTNER_TD)])
    assert ma.licence_verdicts_snapshot()["bundle_domains"] == {
        OWN_TD: [_fp(cas["own"][1])], PARTNER_TD: sorted([_fp(cas["partner"][1]), _fp(ca)])}
    monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: None)
    assert ma.licence_verdicts_snapshot()["bundle_domains"] is None
