"""V0676 76-SR (session-release, 2026-11-25; found by the rehearsal 73-R3b): the federate step waits until every proxy's bundle holds its
PEER's own roots, BY FINGERPRINT, before it reloads the proxies. A count of roots passed at once on a peer that already held other frames'
roots and an OLD root of the same trust domain (Sandbox Regulator torn down and stood up again), so the reload came before the new root,
the peer answered 400 "The SSL certificate error" and the 5-minute wait for FX rates timed out.
    python3 -m pytest scripts/hetzner_demo/tests/test_federate_waits_for_peer_root_v0676.py -q"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import standup_federate as sf  # noqa: E402

A = "-----BEGIN CERTIFICATE-----\nQUFBQQ==\n-----END CERTIFICATE-----\n"
B = "-----BEGIN CERTIFICATE-----\nQkJCQg==\n-----END CERTIFICATE-----\n"


def test_a_root_is_named_by_its_fingerprint():
    fa, fb = sf.pem_fingerprints(A), sf.pem_fingerprints(B)
    assert len(fa) == 1 and len(fb) == 1 and fa != fb
    assert sf.pem_fingerprints(A + B) == fa | fb
    assert sf.pem_fingerprints("") == set() and sf.pem_fingerprints("no pem here") == set()


def test_a_count_that_is_high_enough_is_not_enough():
    new_root, old_root, other = "n" * 64, "o" * 64, "x" * 64
    held = {"alpha-nginx-teg": {old_root, other, "a1", "a2", "b1"}}          # five roots, the NEW frame's not among them
    assert sf.missing_roots(held, {"alpha-nginx-teg": {new_root}}) == {"alpha-nginx-teg": {new_root}}
    held["alpha-nginx-teg"].add(new_root)
    assert sf.missing_roots(held, {"alpha-nginx-teg": {new_root}}) == {}


def test_the_wait_ends_when_the_root_arrives():
    want = {"alpha-nginx-teg": {"n"}, "alpha-nginx-federation": {"n"}}
    reads = iter([{"alpha-nginx-teg": set(), "alpha-nginx-federation": set()},
                  {"alpha-nginx-teg": {"n"}, "alpha-nginx-federation": set()},
                  {"alpha-nginx-teg": {"n"}, "alpha-nginx-federation": {"n", "z"}}])
    t = [0.0]
    slept = []
    ok, miss = sf.wait_for_peer_roots(lambda: next(reads), want, bound=60, step=10, clock=lambda: t[0],
                                      sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)))
    assert ok and miss == {} and slept == [10, 10]


def test_the_wait_is_bounded_and_names_what_is_missing():
    t = [0.0]
    ok, miss = sf.wait_for_peer_roots(lambda: {"beta-nginx-teg": {"old"}}, {"beta-nginx-teg": {"new"}}, bound=30, step=10,
                                      clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
    assert not ok and miss == {"beta-nginx-teg": {"new"}} and t[0] <= 40
