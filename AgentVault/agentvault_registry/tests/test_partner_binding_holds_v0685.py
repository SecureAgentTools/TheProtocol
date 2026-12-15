"""V0685 85-B3X: the issuer binding is on here before a partner root's frame's bundle is imported, and a missing view
never refuses this frame's own services (the registry).

Before the invitation rail or the host script imports the bundle of a frame of a partner root into this frame's SPIRE
server, the registry keeps a hold for that frame's trust domain (federation_partner_binding_holds) and one on its TEG
(services/partner_binding.ensure), waits until every worker of both honours them and reads both back. Then:
  - a trust domain held (or a partner root opted in to) turns the binding on with no partner row, so a certificate that a
    CA filed under the partner's trust domain signed for this frame's own trust domain is refused while that CA sits in
    the trust bundle; the header lane reads the holds before it judges a certificate; the verdicts copy carries them;
  - once armed (the startup arms each worker), a worker binds before its first good read of the holds and whenever its
    last good read began more than binding_stale_seconds() ago; a failed read keeps the last copy; a process that was
    never armed reads them only when forced and binds as before (the control);
  - ensure() keeps the holds here, then on the TEG, waits the longer of both waits, reads both back with the binding on,
    and refuses (nothing may be imported) when any step fails or the wait is longer than the caller waits;
  - without the view, a certificate of this frame's own trust domain counts under the CA of that trust domain that signed
    this registry's own SVID; a certificate of any other trust domain does not count;
  - each worker re-reads the view between its SVID polls, and after a bundle change the rail re-reads it at once.

The certificates and the header lane are tests/test_federation_partner_binding_v0685's. RED on f27432be1: there are no
holds, the binding is on only while a partner row is held, without the view every certificate is refused, and the view
is read only at the 30-minute SVID poll."""
from __future__ import annotations

import importlib
import math
import types

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from fastapi import HTTPException

from agentvault_registry.core import mtls_auth as ma
from tests.test_federation_partner_binding_v0685 import (  # noqa: F401  (cas and lane are fixtures)
    OWN_ID, OWN_TD, PARTNER_ID, PARTNER_TD, PEER_TD, _Req, _ca, _der, _leaf, _name, _run, cas, lane)

try:
    from agentvault_registry.services import partner_binding as pb
except ImportError:   # RED on the tip before this change: there is no such module
    pb = None

sc = importlib.import_module("agentvault_registry.identity.svid_client")   # the package's name is the client itself

PEER_ID = f"spiffe://{PEER_TD}/service/registry"
FILED_ELSEWHERE = f"the CA that signed it names {OWN_TD} but is not in the trust bundle SPIRE holds for {OWN_TD}"


def _pb():
    assert pb is not None, "there is no services/partner_binding"
    return pb


def _fp(cert):
    return cert.fingerprint(hashes.SHA256()).hex()


@pytest.fixture(autouse=True)
def holds(monkeypatch):
    """No partner row, nothing held, never armed: each test arms and fills what it needs."""
    monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset(), raising=False)
    monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset())
    for name, value in (("_BINDING_HOLDS", frozenset()), ("_BINDING_READ_STARTED", 0.0), ("_BINDING_LAST_TRY", 0.0),
                        ("_BINDING_LAST_ERROR", ""), ("_BINDING_ARMED", False), ("_BINDING_WARNED", {})):
        monkeypatch.setattr(ma, name, value, raising=False)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.delenv("PARTNER_BINDING_READ_SECONDS", raising=False)
    monkeypatch.setattr(sc.svid_client, "cert_path", None, raising=False)


@pytest.fixture
def filed(tmp_path, monkeypatch, cas):
    """The partner's bundle is in the trust bundle, with a CA among it that names this frame's own trust domain; SPIRE
    filed that CA under the partner's trust domain."""
    published = _ca(_name("published-root"), OWN_TD)
    certs = (cas["own"][1], cas["peer"][1], cas["partner"][1], published[1])
    p = tmp_path / "bundle.pem"
    p.write_bytes(b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs))
    monkeypatch.setattr(ma, "_bundle_path", lambda: str(p))
    monkeypatch.setitem(ma._BUNDLE_CACHE, "key", None)
    view = {OWN_TD: (cas["own"][1],), PEER_TD: (cas["peer"][1],), PARTNER_TD: (cas["partner"][1], published[1])}
    monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: dict(view), raising=False)
    monkeypatch.setenv("SVID_CERT_DIR", str(tmp_path))
    return types.SimpleNamespace(published=published, path=tmp_path)


def _fresh(**held):
    """This worker armed, its copy of the holds read a moment ago."""
    import time
    ma._BINDING_ARMED = True
    ma._BINDING_READ_STARTED = time.time()
    ma._BINDING_LAST_TRY = time.monotonic()
    ma._BINDING_HOLDS = frozenset(held.get("tds", ()))


# ------------------------------------------------------------------------------------------------ the binding
def test_a_trust_domain_held_refuses_a_partner_signed_certificate_for_this_frame(filed, cas):
    forged = _der(_leaf(*filed.published, [OWN_ID]))
    _fresh()
    assert ma.binding_on() is False
    assert ma.issuer_binding_refusal(forged) is None, "with nothing held and no partner row, nothing binds"
    _fresh(tds={PARTNER_TD})
    assert ma.binding_on() is True
    assert ma.issuer_binding_refusal(forged) == FILED_ELSEWHERE
    for key, uri in (("own", OWN_ID), ("peer", PEER_ID), ("partner", PARTNER_ID)):
        assert ma.issuer_binding_refusal(_der(_leaf(*cas[key], [uri]))) is None, key
    snap = ma.licence_verdicts_snapshot()
    assert PARTNER_TD in snap["binding"] and PARTNER_TD in snap["refused"] and snap["binding_on"] is True
    assert snap["binding_holds_read_seconds_ago"] is not None
    assert set(snap) >= {"bundle_domains_read_seconds_ago", "bundle_domains_refresh_seconds"}


def test_the_lane_reads_the_holds_before_it_judges_a_certificate(lane, filed, cas, monkeypatch):
    monkeypatch.setattr(ma, "CERT_CHAIN_MODE", "enforce")
    import time
    ma._BINDING_ARMED = True
    ma._BINDING_READ_STARTED = time.time()    # a fresh copy that holds nothing, last tried long ago
    reads = []

    async def fetch():
        reads.append(1)
        return [PARTNER_TD]
    monkeypatch.setattr(ma, "_fetch_binding_holds", fetch)
    with pytest.raises(HTTPException) as e:
        _run(ma.get_client_spiffe_id(_Req(_leaf(*filed.published, [OWN_ID]))))
    assert e.value.status_code == 401 and reads == [1], reads
    assert e.value.detail == "Client certificate is not signed by a CA of its own trust domain"
    assert _run(ma.get_client_spiffe_id(_Req(_leaf(*cas["own"], [OWN_ID])))) == OWN_ID


def test_once_armed_a_worker_binds_until_it_has_read_the_holds_and_while_its_copy_is_stale(filed):
    forged = _der(_leaf(*filed.published, [OWN_ID]))
    reads = []

    async def none_held():
        reads.append(1)
        return []
    assert _run(ma.refresh_binding_holds(fetch=none_held)) == frozenset() and reads == [], "an unarmed process read"
    assert ma.binding_holds_stale() is False and ma.issuer_binding_refusal(forged) is None
    ma.arm_binding_holds()
    assert ma.binding_holds_stale() is True and ma.binding_on() is True, "an armed worker that never read did not bind"
    assert ma.issuer_binding_refusal(forged) == FILED_ELSEWHERE
    assert _run(ma.refresh_binding_holds(fetch=none_held, now=lambda: 1000.0, mono=lambda: 50.0)) == frozenset()
    stale = ma.binding_stale_seconds()
    assert ma.binding_holds_stale(now=lambda: 1000.0 + stale) is False
    assert ma.binding_holds_stale(now=lambda: 1000.1 + stale) is True, "a stale copy did not bind"
    assert ma.binding_on(now=lambda: 1000.0 + stale) is False and ma.binding_on(now=lambda: 1000.1 + stale) is True


def test_the_holds_are_read_once_per_period_unless_forced_and_a_failed_read_keeps_the_copy():
    ma.arm_binding_holds()
    reads = []

    async def held():
        reads.append(1)
        return [f"SPIFFE://{PARTNER_TD.upper()}/", "", None]

    async def broken():
        reads.append(1)
        raise RuntimeError("database away")
    period = ma.binding_read_seconds()
    assert _run(ma.refresh_binding_holds(fetch=held, now=lambda: 10.0, mono=lambda: 50.0)) == {PARTNER_TD}
    assert _run(ma.refresh_binding_holds(fetch=broken, now=lambda: 11.0, mono=lambda: 50.0 + period - 0.1)) == \
        {PARTNER_TD} and len(reads) == 1, "read again within the period"
    assert _run(ma.refresh_binding_holds(fetch=broken, now=lambda: 12.0, mono=lambda: 50.0 + period)) == {PARTNER_TD}
    assert len(reads) == 2 and ma._BINDING_READ_STARTED == 10.0 and "database away" in ma._BINDING_LAST_ERROR
    assert _run(ma.refresh_binding_holds(fetch=held, now=lambda: 13.0, mono=lambda: 50.0 + period, force=True)) == \
        {PARTNER_TD} and len(reads) == 3, "a forced read waited for the period"
    assert ma._BINDING_READ_STARTED == 13.0 and ma._BINDING_LAST_ERROR == ""


def test_the_read_period_is_bounded_and_the_stale_time_is_two_periods_and_a_second(monkeypatch):
    assert (ma.binding_read_seconds(), ma.binding_stale_seconds()) == (2.0, 5.0)
    for value, want in (("0.1", 1.0), ("100", 30.0), ("soon", 2.0), ("7", 7.0)):
        monkeypatch.setenv("PARTNER_BINDING_READ_SECONDS", value)
        assert ma.binding_read_seconds() == want, value
    assert ma.binding_stale_seconds() == 15.0


# ------------------------------------------------------------------------------------------------ without the view
def test_without_the_view_this_frames_own_certificates_count_under_the_ca_that_signed_its_own_svid(filed, cas,
                                                                                                   monkeypatch):
    _fresh(tds={PARTNER_TD})
    monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: None, raising=False)
    (filed.path / "svid.0.pem").write_bytes(_leaf(*cas["own"], [OWN_ID]).public_bytes(serialization.Encoding.PEM))
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["own"], [OWN_ID]))) is None
    assert ma.issuer_binding_refusal(_der(_leaf(*filed.published, [OWN_ID]))) == FILED_ELSEWHERE
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["peer"], [PEER_ID]))) == (
        "this registry holds no trust bundle by trust domain from SPIRE to bind it with")
    assert ma.own_ca_fingerprints(ma._load_trust_roots()) == {_fp(cas["own"][1])}
    (filed.path / "svid.0.pem").unlink()
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["own"], [OWN_ID]))) == (
        "this registry holds no trust bundle by trust domain from SPIRE, and no CA of its own trust domain that signed "
        "its own SVID, to bind it with")


def test_an_own_svid_signed_by_a_ca_of_another_trust_domain_lends_no_ca(filed, cas, monkeypatch):
    _fresh(tds={PARTNER_TD})
    monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: None, raising=False)
    (filed.path / "svid.0.pem").write_bytes(_leaf(*cas["peer"], [OWN_ID]).public_bytes(serialization.Encoding.PEM))
    assert ma.own_ca_fingerprints(ma._load_trust_roots()) == frozenset()
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "")
    (filed.path / "svid.0.pem").write_bytes(_leaf(*cas["own"], [OWN_ID]).public_bytes(serialization.Encoding.PEM))
    assert ma.own_ca_fingerprints(ma._load_trust_roots()) == frozenset(), "a registry with no trust domain lent one"


@pytest.mark.parametrize("with_view", [True, False], ids=["with the view", "without the view"])
def test_a_ca_with_the_subject_of_the_ca_that_signed_this_registrys_svid_lends_nothing_unless_it_signed_it(
        filed, cas, monkeypatch, with_view):
    """A CA of this frame's trust domain in the trust bundle that carries the exact subject of the CA that signed this
    registry's own SVID, but did not sign it, is no own CA: a certificate it signed for this frame's trust domain is
    refused, with the view (SPIRE filed that CA under the partner's trust domain) and without it."""
    _fresh(tds={PARTNER_TD})
    same_subject = _ca(cas["own"][1].subject, OWN_TD)
    certs = (cas["own"][1], cas["peer"][1], cas["partner"][1], same_subject[1])
    (filed.path / "bundle.pem").write_bytes(b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs))
    monkeypatch.setitem(ma._BUNDLE_CACHE, "key", None)
    view = {OWN_TD: (cas["own"][1],), PEER_TD: (cas["peer"][1],), PARTNER_TD: (cas["partner"][1], same_subject[1])}
    monkeypatch.setattr(ma, "_federated_cas_by_domain", (lambda: dict(view)) if with_view else (lambda: None),
                        raising=False)
    (filed.path / "svid.0.pem").write_bytes(_leaf(*cas["own"], [OWN_ID]).public_bytes(serialization.Encoding.PEM))
    assert ma.own_ca_fingerprints(ma._load_trust_roots()) == {_fp(cas["own"][1])}
    assert ma.issuer_binding_refusal(_der(_leaf(*same_subject, [OWN_ID]))) == FILED_ELSEWHERE
    assert ma.issuer_binding_refusal(_der(_leaf(*cas["own"], [OWN_ID]))) is None      # the CA that signed the SVID


# ------------------------------------------------------------------------------------------------ ensure()
class _Rig:
    def __init__(self, monkeypatch, *, ready_in=5.5, kept=None, post=None, get=None, reg_held=None, reg_on=True):
        self.events = []
        self.monkeypatch = monkeypatch
        self.ready_in, self.kept_answer, self.post, self.get = ready_in, kept, post, get
        self.reg_held, self.reg_on = reg_held, reg_on

        async def refresh(**kw):
            self.events.append(("refresh", kw.get("force")))
            return frozenset(self.reg_held if self.reg_held is not None else self.tds)
        monkeypatch.setattr(ma, "refresh_binding_holds", refresh)
        monkeypatch.setattr(ma, "binding_on", lambda **kw: self.reg_on)
        monkeypatch.setattr(ma, "binding_stale_seconds", lambda: 5.0)

    async def keep(self, td, *, partner_root, site, by):
        self.events.append(("keep", td, partner_root, site, by))
        if isinstance(self.kept_answer, Exception):
            raise self.kept_answer
        return self.kept_answer or {"trust_domain": td, "new": True, "held_at": 100.0, "committed_at": 100.0}

    async def teg(self, method, body=None):
        self.events.append((method, body))
        answer = self.post if method == "POST" else self.get
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return answer
        if method == "POST":
            return {"held": {td: 100 for td in self.tds}, "ready_in": self.ready_in}
        return {"held": {td: 100 for td in self.tds}, "binding_on": True}

    async def sleep(self, seconds):
        self.events.append(("sleep", seconds))

    def run(self, targets, *, wait_max=15.0):
        self.tds = sorted({td for td, _r in targets})
        return _run(_pb().ensure(targets, site="approve", by=7, wait_max=wait_max, keep=self.keep, teg=self.teg,
                                 sleep=self.sleep, now=lambda: 100.0))


def test_ensure_holds_here_then_on_the_teg_waits_and_reads_both_back(monkeypatch):
    rig = _Rig(monkeypatch)
    assert rig.run([(PARTNER_TD, "partner-root.example")]) == {"held": [PARTNER_TD], "waited": 5.5}
    assert rig.events == [("keep", PARTNER_TD, "partner-root.example", "approve", 7),
                          ("POST", {"trust_domains": [PARTNER_TD]}), ("sleep", 5.5), ("refresh", True), ("GET", None)]
    rig = _Rig(monkeypatch, ready_in=9.0)
    assert rig.run([(PARTNER_TD, None)])["waited"] == 9.0, "the TEG's longer wait was not waited"
    rig = _Rig(monkeypatch, ready_in=0.0, kept={"trust_domain": PARTNER_TD, "new": False, "held_at": 10.0,
                                                "committed_at": 100.0})
    assert rig.run([(PARTNER_TD, None)]) == {"held": [PARTNER_TD], "waited": 0.0}
    assert ("sleep", 0.0) not in rig.events and [e[0] for e in rig.events] == ["keep", "POST", "refresh", "GET"]
    rig = _Rig(monkeypatch)
    assert rig.run([]) == {"held": [], "waited": 0.0} and rig.events == []


@pytest.mark.parametrize("case,words", [
    ("keep fails", "could not be kept here"),
    ("teg unreachable", "was not reached"),
    ("teg lists no hold", "does not list"),
    ("teg wait unreadable", "without a wait"),
    ("registry reads no hold", "this registry does not read"),
    ("registry binding off", "this registry does not read"),
    ("teg reads no hold", "this frame's TEG does not read"),
    ("teg binding off", "this frame's TEG does not read"),
])
def test_ensure_refuses_when_any_step_fails(monkeypatch, case, words):
    kw = {"keep fails": dict(kept=RuntimeError("database away")),
          "teg unreachable": dict(post=_pb().BindingNotReady("this frame's TEG was not reached (ConnectError)")),
          "teg lists no hold": dict(post={"held": {}, "ready_in": 1.0}),
          "teg wait unreadable": dict(post={"held": {PARTNER_TD: 1}, "ready_in": "soon"}),
          "registry reads no hold": dict(reg_held=()),
          "registry binding off": dict(reg_on=False),
          "teg reads no hold": dict(get={"held": {}, "binding_on": True}),
          "teg binding off": dict(get={"held": {PARTNER_TD: 1}, "binding_on": False})}[case]
    rig = _Rig(monkeypatch, **kw)
    with pytest.raises(_pb().BindingNotReady) as e:
        rig.run([(PARTNER_TD, None)])
    assert words in str(e.value) and e.value.retry_after is None, str(e.value)


@pytest.mark.parametrize("kept", [{"new": True, "held_at": 101.0, "committed_at": 101.0},
                                  {"new": False, "held_at": 99.0, "committed_at": 101.0}],
                         ids=["a new hold", "a hold first kept a moment before"])
def test_ensure_waits_for_this_registrys_workers_after_its_commit_when_the_teg_needs_no_wait(monkeypatch, kept):
    """The TEG answers ready_in 0: a hold this registry's workers may not have read yet is still waited for, until
    binding_stale_seconds() and half a second after its commit, and a caller that waits less is told when to come back."""
    rig = _Rig(monkeypatch, ready_in=0.0, kept={"trust_domain": PARTNER_TD, **kept})
    assert rig.run([(PARTNER_TD, None)]) == {"held": [PARTNER_TD], "waited": 6.5}       # 101.0 + 5.0 + 0.5, at 100.0
    assert [e for e in rig.events if e[0] == "sleep"] == [("sleep", 6.5)]
    rig = _Rig(monkeypatch, ready_in=0.0, kept={"trust_domain": PARTNER_TD, **kept})
    with pytest.raises(_pb().BindingNotReady) as e:
        rig.run([(PARTNER_TD, None)], wait_max=6.0)
    assert e.value.retry_after == 7 and [x[0] for x in rig.events] == ["keep", "POST"]


def test_ensure_refuses_a_wait_longer_than_the_caller_waits_and_says_when_to_come_back(monkeypatch):
    rig = _Rig(monkeypatch, ready_in=20.2)
    with pytest.raises(_pb().BindingNotReady) as e:
        rig.run([(PARTNER_TD, None)], wait_max=15.0)
    assert e.value.retry_after == math.ceil(20.2) and [x[0] for x in rig.events] == ["keep", "POST"]


def test_the_holds_are_a_peer_of_a_partner_root_or_each_root_for_a_peer_this_network_has_not_verified():
    t = _pb().binding_targets
    roots = ["Partner-Root.example", "other-root.example", ""]
    assert t(trust_domain=PARTNER_TD.upper(), partner=True, partner_root="Partner-Root.example", same_network=False,
             partner_roots=roots) == [(PARTNER_TD, "partner-root.example")]
    assert t(trust_domain=PEER_TD, partner=False, partner_root=None, same_network=False, partner_roots=roots) == [
        ("other-root.example", "other-root.example"), ("partner-root.example", "partner-root.example")]
    assert t(trust_domain=PEER_TD, partner=False, partner_root=None, same_network=True, partner_roots=roots) == []
    assert t(trust_domain=PEER_TD, partner=False, partner_root=None, same_network=False, partner_roots=[]) == []


def test_the_teg_hold_call_refuses_any_answer_but_a_map(monkeypatch):
    from agentvault_registry.routers import teg_integration as ti

    class _Resp:
        def __init__(self, status, body):
            self.status_code, self._body, self.text = status, body, str(body)

        def json(self):
            if isinstance(self._body, Exception):
                raise self._body
            return self._body

    class _Client:
        def __init__(self, resp):
            self.resp, self.calls = resp, []

        async def post(self, url, json=None, headers=None, timeout=None):
            self.calls.append(("POST", url, json))
            if isinstance(self.resp, Exception):
                raise self.resp
            return self.resp

        async def get(self, url, headers=None, timeout=None):
            self.calls.append(("GET", url, None))
            return self.resp
    good = _Client(_Resp(200, {"held": {PARTNER_TD: 1}}))
    monkeypatch.setattr(ti, "_get_teg_client", lambda: good)
    assert _run(_pb().teg_hold("POST", {"trust_domains": [PARTNER_TD]})) == {"held": {PARTNER_TD: 1}}
    assert good.calls[0][1].endswith("/api/v1/admin/licence/partner-hold")
    for resp, words in ((_Resp(503, "no"), "answered 503"), (_Resp(200, ValueError("x")), "no JSON"),
                        (_Resp(200, [1]), "something else than a map"), (OSError("refused"), "was not reached")):
        monkeypatch.setattr(ti, "_get_teg_client", lambda resp=resp: _Client(resp))
        with pytest.raises(_pb().BindingNotReady) as e:
            _run(_pb().teg_hold("POST", {"trust_domains": [PARTNER_TD]}))
        assert words in str(e.value), (words, str(e.value))


# ------------------------------------------------------------------------------------------------ the view
class _BundleSet:
    def __init__(self, mapping):
        self._bundles = {td: types.SimpleNamespace(x509_authorities=tuple(cas)) for td, cas in mapping.items()}


def test_the_view_is_read_on_its_own_and_a_failed_or_older_read_keeps_the_view(cas, monkeypatch):
    c = sc.SVIDClient()
    c._using_mock = False
    assert c.refresh_view(fetch=lambda: _BundleSet({OWN_TD: [cas["own"][1]], PEER_TD: [cas["peer"][1]]})) is True
    assert set(c.bundle_domains) == {OWN_TD, PEER_TD} and c.bundle_domains_at > 0 and c.view_error == ""
    view = c.bundle_domains

    def boom():
        raise RuntimeError("agent away")
    assert c.refresh_view(fetch=boom) is False and c.bundle_domains is view and "agent away" in c.view_error

    def slow():   # the SVID poll stored a view while this read was under way
        c.bundle_domains_at = c.bundle_domains_at + 3600.0
        return _BundleSet({OWN_TD: [cas["own"][1]]})
    assert c.refresh_view(fetch=slow) is True and c.bundle_domains is view
    c._using_mock = True
    assert c.refresh_view(fetch=lambda: _BundleSet({})) is False and c.bundle_domains is view


def test_the_view_period_is_bounded(monkeypatch):
    assert sc.SVIDClient.view_refresh_seconds() == 60
    for value, want in (("1", 15), ("100000", 900), ("often", 60), ("120", 120)):
        monkeypatch.setenv("SVID_VIEW_REFRESH_SECONDS", value)
        assert sc.SVIDClient.view_refresh_seconds() == want, value


def test_each_worker_reads_the_view_again_between_its_svid_polls(monkeypatch):
    c = sc.SVIDClient()
    c._running = True
    ticks, views, polls = [], [], []
    monkeypatch.setenv("SVID_VIEW_REFRESH_SECONDS", "15")
    monkeypatch.setattr(sc, "PYSPIFFE_AVAILABLE", True)
    monkeypatch.setattr(sc, "default_workload_api_client", object())

    def sleep(_s):
        ticks.append(1)
    monkeypatch.setattr(sc.time, "sleep", sleep)
    monkeypatch.setattr(c, "refresh_view", lambda: views.append(len(ticks)))

    def poll():
        polls.append(len(ticks))
        c._running = False
        return True
    monkeypatch.setattr(c, "_fetch_and_store_svid", poll)
    c._watch_svid_updates()
    assert polls == [1801], polls                       # the jitter, then 1800 one-second ticks, then the SVID poll
    assert views == [1 + 15 * k for k in range(1, 120)], views[:3]   # every 15 s between, none at the poll itself


def test_after_a_bundle_change_the_rail_reads_the_view_again_until_it_lists_the_trust_domain(monkeypatch):
    from agentvault_registry.routers import frame_invitations as fi
    views = [{OWN_TD: ()}, {OWN_TD: ()}, {OWN_TD: (), PARTNER_TD: ()}]
    refreshed, slept = [], []
    monkeypatch.setattr(sc.svid_client, "refresh_now", lambda: (refreshed.append(1) or (True, "refreshed")))
    monkeypatch.setattr(sc.svid_client, "domain_authorities", lambda: views[min(len(refreshed), len(views)) - 1])

    async def sleep(s):
        slept.append(s)
    clock = {"t": 0.0}

    def tick():
        clock["t"] += 0.4
        return clock["t"]
    got = _run(fi._refresh_trust_view("approve", PARTNER_TD, present=True, wait_max=10.0, sleep=sleep, clock=tick))
    assert got["ok"] is True and got["listed"] is True and len(refreshed) == 3 and slept == [1.0, 1.0], got
    assert got["every_worker_within_seconds"] == sc.svid_client.view_refresh_seconds()
    refreshed.clear()
    got = _run(fi._refresh_trust_view("finalize", PARTNER_TD, present=True, sleep=sleep, clock=tick))
    assert got["listed"] is False and len(refreshed) == 1, "a call that does not wait refreshed more than once"
    refreshed.clear()
    views[:] = [{OWN_TD: ()}]
    assert _run(fi._refresh_trust_view("revoke", PARTNER_TD, present=False, sleep=sleep, clock=tick))["listed"] is False

    def broken():
        raise RuntimeError("agent away")
    monkeypatch.setattr(sc.svid_client, "refresh_now", broken)
    got = _run(fi._refresh_trust_view("revoke", PARTNER_TD, present=False, sleep=sleep, clock=tick))
    assert got["ok"] is False and got["listed"] is None, got


def test_the_startup_arms_the_check_and_reads_the_holds_before_the_registry_serves():
    """A source check of main.py's startup (the arming itself is tested above)."""
    import importlib.util
    src = open(importlib.util.find_spec("agentvault_registry.main").origin, encoding="utf-8").read()
    body = src[src.index("async def startup_event("):]
    assert "arm_binding_holds()" in body[:20000] and "refresh_binding_holds(force=True)" in body[:20000]


def test_nothing_in_the_view_route_names_a_ca_beyond_its_fingerprint(cas, monkeypatch):
    """The verdicts copy (a public route) carries the view's fingerprints and its age, never a certificate or an error."""
    monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: {OWN_TD: (cas["own"][1],)}, raising=False)
    monkeypatch.setattr(sc.svid_client, "view_error", "agent away at /run/spire/sockets/agent.sock", raising=False)
    snap = ma.licence_verdicts_snapshot()
    assert snap["bundle_domains"] == {OWN_TD: [_fp(cas["own"][1])]}
    assert "agent away" not in repr(snap) and "BEGIN CERTIFICATE" not in repr(snap)


def test_a_partner_row_alone_still_binds_with_nothing_held(filed):
    _fresh()
    ma._PARTNER_BINDING_DOMAINS = frozenset({PARTNER_TD})
    assert ma.binding_on() is True
    assert ma.issuer_binding_refusal(_der(_leaf(*filed.published, [OWN_ID]))) == FILED_ELSEWHERE


def test_an_error_while_deciding_binds(monkeypatch):
    def broken():
        raise RuntimeError("no rows")
    monkeypatch.setattr(ma, "partner_binding_active", broken)
    assert ma.binding_on() is True

