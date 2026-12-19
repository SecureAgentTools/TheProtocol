"""V0686 86-NW (Guild gwo_6abcf779a07e8c335ad6e857): the federation rail's refusals name their real cause, and a peer whose
registry card moves to a name this frame did not know is marked on its row and counted.

Pure functions only (no database, no network). Pinned here:
  - a frame that holds no root yet is told to pin the genesis (FEDERATION_GENESIS_CERT_HASH) and, when the frame asking is
    not the genesis, to federate with the genesis first; any other verdict keeps the caller's own sentence;
  - the licence install's "root not trusted" reason names the pin and no longer promises that the next sync cycle
    fetches the root (it cannot: the sync needs a peer row for the genesis, which the joiner's own approve writes);
  - none of the new sentences carries the two phrases the stack's rail waits out (a list not yet fetched, a list too old);
  - the card identity bookkeeping: the first identity is accepted, a frame whose card always named another name than its
    row stays quiet, a move to an unknown name is marked once (since when) and the accepted identity kept, a move back or
    to the row's own name clears it, and a row cached before the column existed is judged against its cached card;
  - the gauge's input, one value per accepted identity (an inactive row is never moved), and its write;
  - the whole identity is compared (the row's own name under another trust domain is a move), and a card that names no
    identity on a row that has one is a move (a row without one, or no card at all, changes nothing);
  - the sync cycle's full write gives 0 to an identity no row lists any more (written here, or left nonzero by another
    process), the accept route's write retracts nothing, a long identity is published under a capped label that stays
    distinct, and a 0 written by a worker that then exits stays the newest value (the gauge's multiprocess mode).
RED on 308209805 for the last two items: a move under another trust domain and a card without an identity pass unmarked,
publish_card_identity_moves takes no `full`, and the gauge is livemostrecent.
RED on 397092961 (85-SR's tip, the order's base): unknown_root_advice, note_card_identity, card_identity_moves,
publish_card_identity_moves and UNPINNED_ROOT_REASON do not exist, and the install's reason promises the sync cycle.
"""
import asyncio
import datetime as dt
import types

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry import models
from agentvault_registry.crud import crud_peer_registry as crud
from agentvault_registry.services import federation_licence as fl
from agentvault_registry.services import federation_reachability as reach

GTD = "genesis.example.org"
FTD = "frame.example.org"
NOW = 1_800_000_000
# what standup_federate.approve_could_not_verify waits out: a refusal carrying either is retried, so a final refusal must not
RAIL_RETRY_PHRASES = ("no verified licence list from ", " s old (max ")


def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return priv, jwk, fl.jwk_thumbprint(jwk)


def _genesis(priv, jwk, kid, td=GTD):
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": "EU", "url": "https://eu.example.org"},
                         iss={"trust_domain": td, "name": "EU", "kid": kid, "licence": None}, plan="genesis",
                         network=td, key=jwk, now=dt.datetime.fromtimestamp(NOW - 1000, dt.timezone.utc))
    return fl.sign_jws(p, priv, kid=kid)


def _frame(gpriv, gkid, root_hash, fjwk, *, td=FTD):
    p = fl.build_payload(type_="frame", sub={"trust_domain": td, "name": "ASIA", "url": "https://asia.example.org"},
                         iss={"trust_domain": GTD, "name": "EU", "kid": gkid, "licence": root_hash}, plan="research",
                         network=GTD, key=fjwk, now=dt.datetime.fromtimestamp(NOW - 500, dt.timezone.utc))
    return fl.sign_jws(p, gpriv, kid=gkid)


# --- the unknown root: what the approve tells the admin --------------------------------------------------------------

def test_a_frame_without_a_root_judging_the_genesis_is_told_to_pin_it(monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    gpriv, gjwk, gkid = _key()
    v = fl.evaluate(_genesis(gpriv, gjwk, gkid), [], expect_trust_domain=GTD, root_jws=None, genesis_td=GTD)
    assert (v.state, v.reason) == ("unverified", fl.NO_ROOT_REASON)
    advice = fl.unknown_root_advice(v, GTD)
    assert advice.startswith("This frame does not trust the network's root yet, and genesis.example.org is the genesis")
    assert "set FEDERATION_GENESIS_CERT_HASH to the licence hash on genesis.example.org's registry card" in advice
    assert "recreate the registry" in advice and advice.endswith("then approve again.")
    assert "first" not in advice, "the genesis itself needs no genesis-first step"


def test_a_frame_without_a_root_judging_another_frame_is_told_to_wire_the_genesis_first(monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    gpriv, gjwk, gkid = _key()
    fpriv, fjwk, fkid = _key()
    cert = _frame(gpriv, gkid, fl.licence_hash(_genesis(gpriv, gjwk, gkid)), fjwk)
    v = fl.evaluate(cert, [], expect_trust_domain=FTD, root_jws=None, genesis_td=GTD)
    assert v.reason == fl.NO_ROOT_REASON
    advice = fl.unknown_root_advice(v, FTD)
    assert "federate with the genesis genesis.example.org first" in advice
    assert "set FEDERATION_GENESIS_CERT_HASH to the licence hash on genesis.example.org's registry card" in advice


def test_a_frame_that_names_no_genesis_is_told_to_name_it_and_pin_it(monkeypatch):
    monkeypatch.delenv("FEDERATION_GENESIS_TRUST_DOMAIN", raising=False)
    v = fl.Verdict("unverified", fl.NO_ROOT_REASON)
    advice = fl.unknown_root_advice(v, FTD)
    assert "set FEDERATION_GENESIS_TRUST_DOMAIN and FEDERATION_GENESIS_CERT_HASH" in advice


NO_ROOT = "no genesis certificate known"     # what verify_root says when this frame holds no root


@pytest.mark.parametrize("state,reason", [
    (None, None),
    ("unlicensed", "no network licence presented"),
    ("unverified", "no verified licence list from genesis.example.org"),
    ("invalid", NO_ROOT),
])
def test_any_other_verdict_keeps_the_callers_sentence(monkeypatch, state, reason):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    assert fl.NO_ROOT_REASON == NO_ROOT
    verdict = fl.Verdict(state, reason) if state else None
    assert fl.unknown_root_advice(verdict, FTD) is None


def test_the_new_sentences_never_carry_what_the_rail_waits_out(monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    v = fl.Verdict("unverified", fl.NO_ROOT_REASON)
    for text in (fl.unknown_root_advice(v, GTD), fl.unknown_root_advice(v, FTD), fl.UNPINNED_ROOT_REASON):
        assert not any(p in text for p in RAIL_RETRY_PHRASES), text


# --- the licence install: the reason it stores -----------------------------------------------------------------------

class _Row(types.SimpleNamespace):
    pass


class _DB:
    async def flush(self):
        return None


def _store_for(monkeypatch, rows):
    """The certificate storage as test_federation_licence stands it in (the same three calls)."""
    async def get_certs(db, role):
        return [r for r in rows if r.role == role]

    async def get_cert(db, role):
        live = [r for r in rows if r.role == role and r.state not in ("revoked", "replaced")]
        return live[-1] if live else None

    async def store_cert(db, cert, *, role, chain=None, state="active", created_by=None):
        for r in rows:
            if r.hash == cert.hash and r.role == role:
                return r
        r = _Row(hash=cert.hash, role=role, jws=cert.jws, chain=list(chain or []), type=cert.type, state=state,
                 state_reason=None, checked_at=None, sub_trust_domain=cert.sub_td, sub_name=cert.sub_name,
                 iss_trust_domain=cert.iss_td, network=None, plan=cert.plan,
                 expires_at=(dt.datetime.fromtimestamp(cert.exp, dt.timezone.utc) if cert.exp else None),
                 updated_at=None)
        rows.append(r)
        return r

    monkeypatch.setattr(fl, "get_certs", get_certs)
    monkeypatch.setattr(fl, "get_cert", get_cert)
    monkeypatch.setattr(fl, "store_cert", store_cert)
    monkeypatch.setattr(fl, "_LISTS", {})
    monkeypatch.setattr(fl, "_now", lambda: dt.datetime.fromtimestamp(NOW, dt.timezone.utc))


def test_an_unpinned_install_names_the_pin_and_promises_no_sync(monkeypatch):
    gpriv, gjwk, gkid = _key()
    fpriv, fjwk, fkid = _key()
    root = _genesis(gpriv, gjwk, gkid)
    cert = _frame(gpriv, gkid, fl.licence_hash(root), fjwk)
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)
    monkeypatch.delenv("FEDERATION_GENESIS_CERT_HASH", raising=False)
    rows = []
    _store_for(monkeypatch, rows)

    async def own_key(db):
        return fjwk
    monkeypatch.setattr(fl, "active_key_jwk", own_key)
    row, v = asyncio.run(fl.install_network_licence(_DB(), cert, [root]))
    assert v.state == "unverified" and v.reason == fl.UNPINNED_ROOT_REASON
    assert "set FEDERATION_GENESIS_CERT_HASH to the licence hash on the genesis's registry card" in v.reason
    assert "the next sync cycle fetches it" not in v.reason
    assert len(fl.UNPINNED_ROOT_REASON) <= 240, "a verdict's reason is stored in 240 characters"


# --- the card identity a peer answers under --------------------------------------------------------------------------

SID = "spiffe://x73a.example.org/registry/{}"


def _card(name):
    return {"identity": {"spiffe_id": SID.format(name), "trust_domain": "x73a.example.org"}}


def _row(name="x73a", **kw):
    base = dict(name=name, card_identity=None, card_identity_moved_at=None, cached_registry_card=None, status="ACTIVE")
    base.update(kw)
    return types.SimpleNamespace(**base)


T0 = dt.datetime(2026, 12, 13, 10, 0, tzinfo=dt.timezone.utc)
T1 = T0 + dt.timedelta(minutes=5)


def test_the_first_card_is_accepted_and_nothing_moves():
    r = _row()
    assert crud.note_card_identity(r, _card("x73a"), now=T0) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), None)


def test_a_frame_whose_card_always_named_another_name_than_its_row_stays_quiet():
    r = _row(name="sandbox-r")
    for _ in range(3):
        assert crud.note_card_identity(r, _card("Sandbox Regulator"), now=T0) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("Sandbox Regulator"), None)


def test_a_move_to_an_unknown_name_is_marked_once_and_the_accepted_identity_kept():
    r = _row()
    crud.note_card_identity(r, _card("x73a"), now=T0)
    assert crud.note_card_identity(r, _card("ns-ghost-unknown"), now=T1) == SID.format("ns-ghost-unknown")
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), T1)
    assert crud.note_card_identity(r, _card("ns-ghost-unknown"), now=T1 + dt.timedelta(minutes=5)) is None, "one signal"
    assert r.card_identity_moved_at == T1, "since when it moved, not when it was last seen"


def test_a_move_back_clears_it():
    r = _row(card_identity=SID.format("x73a"), card_identity_moved_at=T1)
    assert crud.note_card_identity(r, _card("x73a"), now=T1) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), None)


def test_a_move_to_the_rows_own_name_is_known_and_accepted():
    r = _row(name="x73a", card_identity=SID.format("Old Name"), card_identity_moved_at=None)
    assert crud.note_card_identity(r, _card("X73A"), now=T1) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("X73A"), None)


def test_a_change_of_case_alone_is_no_move():
    r = _row(name="other", card_identity=SID.format("Sandbox Regulator"))
    assert crud.note_card_identity(r, _card("sandbox regulator"), now=T1) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("Sandbox Regulator"), None)


def test_a_row_cached_before_the_column_existed_is_judged_against_its_cached_card():
    r = _row(cached_registry_card=_card("x73a"))
    assert crud.note_card_identity(r, _card("ns-ghost-unknown"), now=T1) == SID.format("ns-ghost-unknown")
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), T1)


def test_a_card_naming_no_identity_changes_nothing():
    r = _row(card_identity=SID.format("x73a"), card_identity_moved_at=T1)
    assert crud.note_card_identity(r, {"identity": {}}, now=T1) is None
    assert crud.note_card_identity(r, None, now=T1) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), T1)


def test_the_model_reads_the_identity_the_cached_card_answers_under():
    assert models.registry_card_identity(_card("x73a")) == SID.format("x73a")
    assert models.registry_card_identity({"identity": {"spiffe_id": "  "}}) is None
    assert models.registry_card_identity("not a card") is None
    assert crud.card_identity_of is models.registry_card_identity, "one reader, not two copies"


def test_the_gauge_input_is_one_value_per_accepted_identity():
    rows = [_row(card_identity="a", card_identity_moved_at=T1),
            _row(card_identity="b"),
            _row(card_identity="c", card_identity_moved_at=T1, status="INACTIVE"),
            _row(card_identity=None, card_identity_moved_at=T1),
            _row(card_identity="b", card_identity_moved_at=T1)]
    assert crud.card_identity_moves(rows) == {"a": 1, "b": 1, "c": 0}


def test_the_gauge_writes_each_identity(monkeypatch):
    written = {}

    class _G:
        def labels(self, identity):
            return types.SimpleNamespace(set=lambda v: written.__setitem__(identity, v))
    monkeypatch.setattr(reach, "CARD_IDENTITY_MOVED", _G())
    monkeypatch.setattr(reach, "_PROM", True)
    reach.publish_card_identity_moves({"a": 1, "b": 0})
    assert written == {"a": 1, "b": 0}


async def test_the_sync_cycle_publishes_the_card_identity_gauge_before_it_can_return_early(monkeypatch):
    """A registry with no SPIFFE identity returns right after the publishes; the gauge is published there too."""
    from agentvault_registry.background_tasks import federation_sync as fs
    calls = []

    async def _reach():
        calls.append("reachability")

    async def _ids():
        calls.append("card identity")
    monkeypatch.setattr(fs, "_publish_reachability", _reach)
    monkeypatch.setattr(fs, "_publish_card_identity_moves", _ids, raising=False)
    monkeypatch.setattr(fs.svid_client, "get_spiffe_id", lambda: None)
    await fs.federation_sync_worker._perform_sync_cycle()
    assert calls == ["reachability", "card identity"]



# --- the whole identity, a card that names none, and the gauge's retraction ---------------------------------------------

OTHER_TD_SID = "spiffe://elsewhere.example.net/registry/{}"


def test_the_rows_own_name_under_another_trust_domain_is_a_move():
    r = _row(name="x73a", card_identity=SID.format("x73a"))
    moved = OTHER_TD_SID.format("x73a")
    assert crud.note_card_identity(r, {"identity": {"spiffe_id": moved}}, now=T1) == moved
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), T1)


def test_a_rename_to_the_rows_own_name_under_another_trust_domain_is_a_move():
    r = _row(name="x73a", card_identity=SID.format("Old Name"))
    moved = OTHER_TD_SID.format("X73A")
    assert crud.note_card_identity(r, {"identity": {"spiffe_id": moved}}, now=T1) == moved
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("Old Name"), T1)


def test_a_card_that_names_no_identity_on_a_row_that_has_one_is_a_move_marked_once():
    r = _row(card_identity=SID.format("x73a"))
    assert crud.note_card_identity(r, {"identity": {}}, now=T1) == "(a card that names no identity)"
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), T1)
    assert crud.note_card_identity(r, {"registry_card_version": "0.6"}, now=T1 + dt.timedelta(minutes=5)) is None, (
        "one signal")
    assert r.card_identity_moved_at == T1
    assert crud.note_card_identity(r, _card("x73a"), now=T1) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), None), "the accepted identity clears it"


def test_control_a_card_without_an_identity_on_a_row_without_one_and_no_card_at_all_change_nothing():
    r = _row()
    assert crud.note_card_identity(r, {"identity": {}}, now=T1) is None
    assert (r.card_identity, r.card_identity_moved_at) == (None, None)
    r = _row(card_identity=SID.format("x73a"))
    assert crud.note_card_identity(r, None, now=T1) is None
    assert (r.card_identity, r.card_identity_moved_at) == (SID.format("x73a"), None)


def _gauge(monkeypatch, elsewhere=()):
    written = []

    class _G:
        def labels(self, identity):
            return types.SimpleNamespace(set=lambda v: written.append((identity, v)))
    monkeypatch.setattr(reach, "CARD_IDENTITY_MOVED", _G())
    monkeypatch.setattr(reach, "_PROM", True)
    monkeypatch.setattr(reach, "_CARD_ID_SERIES", set(), raising=False)
    monkeypatch.setattr(reach, "_card_identity_labels_set_elsewhere", lambda: set(elsewhere), raising=False)
    return written


def test_a_full_write_gives_zero_to_an_identity_no_row_lists_any_more(monkeypatch):
    written = _gauge(monkeypatch)
    reach.publish_card_identity_moves({"a": 1}, full=True)
    reach.publish_card_identity_moves({"c": 0}, full=True)        # the row moved on to c, or a went with its row
    assert written == [("a", 1), ("c", 0), ("a", 0)]
    reach.publish_card_identity_moves({"c": 0}, full=True)
    assert written[3:] == [("c", 0)], "a retracted identity is written 0 once"


def test_the_accept_routes_write_retracts_nothing(monkeypatch):
    written = _gauge(monkeypatch)
    reach.publish_card_identity_moves({"a": 1}, full=True)
    reach.publish_card_identity_moves({"c": 0})
    assert written == [("a", 1), ("c", 0)]


def test_a_full_write_gives_zero_to_an_identity_another_process_left_nonzero(monkeypatch):
    written = _gauge(monkeypatch, elsewhere={"left-by-another-worker"})
    reach.publish_card_identity_moves({"c": 0}, full=True)
    assert written == [("c", 0), ("left-by-another-worker", 0)]


def test_identities_that_publish_under_one_label_publish_it_moved_when_one_of_them_is(monkeypatch):
    for moves in ({"a": 1, " a ": 0}, {" a ": 0, "a": 1}):
        written = _gauge(monkeypatch)
        reach.publish_card_identity_moves(moves, full=True)
        assert written == [("a", 1)], (moves, written)


def test_a_long_identity_is_published_under_a_capped_label_that_stays_distinct(monkeypatch):
    written = _gauge(monkeypatch)
    one, two = SID.format("n" * 400 + "1"), SID.format("n" * 400 + "2")
    reach.publish_card_identity_moves({one: 1, two: 0, SID.format("x73a"): 0}, full=True)
    labels = [label for label, _v in written]
    assert len(labels) == 3 and len(set(labels)) == 3 and all(len(label) <= 200 for label in labels)
    assert labels[2] == SID.format("x73a"), "a short identity is its own label"
    assert labels[0] == reach.card_identity_label(one) != reach.card_identity_label(two)


_CHILD = """
import sys
from prometheus_client import Gauge
g = Gauge("federation_peer_card_identity_moved", "test", ["identity"], multiprocess_mode=sys.argv[1])
g.labels(identity="spiffe://x73a.example.org/registry/x73a").set(float(sys.argv[2]))
print("written", flush=True)
if sys.argv[3] == "stay":
    sys.stdin.readline()
"""


def test_a_zero_written_by_a_worker_that_then_exits_stays_the_newest_value(tmp_path):
    """The accept route writes its 0 in whichever worker serves the click. When that worker exits, the arbiter's
    child_exit runs mark_process_dead and the fold (gunicorn_conf.py); the leader's older 1 must not show again."""
    import os
    import subprocess
    import sys
    import time
    from prometheus_client import CollectorRegistry, multiprocess
    from agentvault_registry.core import metrics_multiproc as mm
    mode = reach.CARD_IDENTITY_MOVED._multiprocess_mode
    env = {"PATH": os.environ.get("PATH", ""), "PROMETHEUS_MULTIPROC_DIR": str(tmp_path)}
    leader = subprocess.Popen([sys.executable, "-c", _CHILD, mode, "1", "stay"], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)
    try:
        assert leader.stdout.readline().strip() == "written"
        time.sleep(0.05)                                   # the accept's write is the newer one
        accept = subprocess.Popen([sys.executable, "-c", _CHILD, mode, "0", "exit"], env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        out, err = accept.communicate(timeout=60)
        assert out.strip() == "written", err
        multiprocess.mark_process_dead(accept.pid, str(tmp_path))
        mm.fold_dead_workers(str(tmp_path), live_pids=[leader.pid])
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=str(tmp_path))
        values = [smp.value for fam in registry.collect() if fam.name == "federation_peer_card_identity_moved"
                  for smp in fam.samples]
        assert values == [0.0], (mode, values)
    finally:
        leader.stdin.write("\n")
        leader.stdin.flush()
        leader.wait(timeout=60)
