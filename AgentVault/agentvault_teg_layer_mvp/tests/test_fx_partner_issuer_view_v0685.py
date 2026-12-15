"""V0685 85-B3X: while a partner is named, a forwarded certificate binds only to a CA that its registry's view lists under
the certificate's own trust domain.

85-B2X binds a forwarded certificate to a CA in this TEG's trust bundle that names the certificate's trust domain and
signed it directly. The trust domain a CA counts for is now also the one whose bundle holds it: the registry reads its
trust bundles by trust domain from the SPIRE Workload API and answers the SHA-256 of each CA under the trust domain SPIRE
filed its bundle under (`bundle_domains` in its licence verdicts; core/licence_gate.bundle_view). Only a live answer
carries the view: an answer without one keeps the last, and a view of the wrong shape is set aside while the rest of the
answer applies. With no partner named, the view is never read (the control).

The certificates, the trust bundle and the environment are test_fx_partner_fence_v0685's. RED on c0c9e1d3c: the licence
copy holds no view, and a CA that names a trust domain binds for it whichever bundle holds it."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest
from cryptography.hazmat.primitives import hashes

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from teg_core_service.core import internal_auth as ia                               # noqa: E402
from teg_core_service.core import licence_gate as lg                                # noqa: E402
from teg_core_service.core import partner_fence as pf                               # noqa: E402
from test_fx_partner_fence_v0685 import (  # noqa: E402,F401  (_env is the shared autouse fixture)
    CAS, MOVE, OWN, OWN_REG, PARTNER, PARTNER_REG, PEER, PEER_REG, VIEW, _ca, _env, _kept_db, _leaf, _payload, _pem,
    _request, _signed)

TREASURY = "/api/v1/admin/treasury/info"


def _fp(cert):
    return cert.fingerprint(hashes.SHA256()).hex()


def _bundle(env, *certs):
    """The trust bundle file as the cert writer leaves it: the CAs of every federated root in one file."""
    path = env / "bundle.0.pem"
    path.write_bytes(b"".join(_pem(c) for c in certs))
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def _answer(view):
    return {**_payload(), "bundle_domains": view}


# ------------------------------------------------------------------------------------------------ the binding
@pytest.mark.parametrize("named", [OWN, PEER], ids=["this frame", "a same-root frame"])
def test_a_ca_of_the_partners_bundle_binds_nothing_for_another_trust_domain(_env, named):
    published = _ca(named, cn=f"published by the partner for {named}")
    _bundle(_env, *(c for c, _ in CAS.values()), published[0])
    lg._STATE["bundle_view"] = {**VIEW, PARTNER: VIEW[PARTNER] | {_fp(published[0])}}
    uri = OWN_REG if named == OWN else PEER_REG
    req = _request(_leaf([uri], published), "GET", TREASURY)
    assert ia.extract_spiffe_from_request(req) is None, f"a CA of the partner's bundle spoke for {named}"
    why = f"the CA that signed this certificate names {named} but is not in the trust bundle SPIRE holds for {named}"
    assert pf.issuer_refusal(_leaf([uri], published)) == why
    assert getattr(req.state, "partner_refused", "") == why
    assert ia.extract_spiffe_from_request(_request(_leaf([PARTNER_REG], published), "POST", MOVE)) is None
    # the controls: each trust domain's own CA, in its own bundle
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) == OWN_REG
    assert ia.extract_spiffe_from_request(_request(_signed(PEER_REG), "GET", TREASURY)) == PEER_REG
    assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), "POST", MOVE)) == PARTNER_REG


def test_no_certificate_binds_until_a_live_answer_carries_the_view():
    """V0685 85-B3X: nor one of this frame's own trust domain, while this TEG holds no CA of its own trust domain that
    signed its own SVID and no view ever listed one (tests/test_partner_binding_hold_v0685 has the case with one)."""
    lg._STATE["bundle_view"] = None
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) is None
    assert pf.issuer_refusal(_signed(OWN_REG)) == (
        f"this TEG holds no view of its trust bundles by trust domain from its registry, and no CA of {OWN} that "
        f"signed its own SVID, so no certificate of {OWN} can be bound to its root")
    assert pf.issuer_refusal(_signed(PEER_REG)) == (
        f"this TEG holds no view of its trust bundles by trust domain from its registry, so no certificate of {PEER} "
        f"can be bound to its root")

    async def fetch():
        return _answer({td: sorted(v) for td, v in VIEW.items()})
    assert asyncio.run(lg.refresh_once(fetch=fetch, now=lambda: 5.0)), lg._STATE.get("last_error")
    assert lg.bundle_view() == VIEW
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) == OWN_REG


# ------------------------------------------------------------------------------------------------ the view
def test_the_view_follows_each_live_answer_that_carries_one():
    lg._STATE["bundle_view"] = None
    assert lg.apply_payload(_answer({td.upper(): [f.upper() for f in v] for td, v in VIEW.items()}), now=1.0)
    assert lg.bundle_view() == VIEW, "the view is not read case-blind"
    for absent in (_payload(), _answer(None)):
        assert lg.apply_payload(absent, now=2.0)
        assert lg.bundle_view() == VIEW, f"an answer without a view dropped it: {absent}"
    for bad in ("not a view", [OWN], {OWN: "a fingerprint"}):
        assert lg.apply_payload({**_answer(bad), "refused": [PEER]}, now=3.0), f"a bad view refused the answer: {bad}"
        assert lg.bundle_view() == VIEW and lg._STATE["refused"] == frozenset({PEER}), bad
    assert lg.apply_payload(_answer({OWN: [_fp(CAS[OWN][0])]}), now=4.0)
    assert lg.bundle_view() == {OWN: frozenset({_fp(CAS[OWN][0])})}, "the view is merged, not replaced"
    assert lg.status()["bundle_view"] == [OWN]
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) == OWN_REG
    assert ia.extract_spiffe_from_request(_request(_signed(PEER_REG), "GET", TREASURY)) is None


def test_a_kept_copy_never_carries_the_view(monkeypatch):
    lg._STATE["bundle_view"] = None
    kept = {**_answer({td: sorted(v) for td, v in VIEW.items()}), "saved_at": "2026-12-12T00:00:00+00:00"}
    monkeypatch.setattr(lg, "_session_factory", _kept_db(json.dumps(kept)))
    assert lg.load_stored_verdicts(now=lambda: 10.0) is True
    assert lg.bundle_view() is None, "a kept copy carried the view"
    assert "bundle_domains" not in lg._content()
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) is None


def test_control_without_a_partner_named_the_view_is_never_read(monkeypatch, _env):
    """Passes on c0c9e1d3c by construction (the control); the mutation that reads the view first makes it fail."""
    monkeypatch.delenv("TEG_FX_PARTNERS")

    def read():
        raise AssertionError("the view was read without a partner")
    monkeypatch.setattr(lg, "bundle_view", read, raising=False)
    published = _ca(OWN, cn="published elsewhere")
    _bundle(_env, *(c for c, _ in CAS.values()), published[0])
    assert pf.issuer_refusal(_leaf([OWN_REG], published)) is None
    assert ia.extract_spiffe_from_request(_request(_leaf([OWN_REG], published), "GET", TREASURY)) == OWN_REG
