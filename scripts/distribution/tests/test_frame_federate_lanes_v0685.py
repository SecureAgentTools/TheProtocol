"""V0685 85-B3X: frame-federate.py federates a peer with the entries of the two lanes first, and with every other service
and operator entry only once the invitation completed and this frame's own rows for the peer read not partner.

Before the invitation a frame cannot tell which kind of peer it invites: the approver's licence is judged at finalize,
and a frame of a partner root is federated with its two lanes alone (the registry's partner_lane_entry). So step 3
federates the lane entries, step 4 waits for the lane terminators, and after step 6 the script reads this frame's rows
for the peer from its admin licence status: none of them partner, the other entries follow and the other terminators
are waited for; any of them partner, nothing more; rows that cannot be read, nothing more, and the run ends with exit 3
once the licence was applied. No docker, no network: SPIRE and the registry are fakes.
"""
import base64
import hashlib
import importlib.util
import json
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("frame_federate_lanes", HERE.parent / "frame-federate.py")
ff = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ff
SPEC.loader.exec_module(ff)

ENV = """REGISTRY_NAME=lantern
SPIRE_TRUST_DOMAIN=lantern.example.org
FT_REG_SPIRE_CONTAINER=lantern-spire-server
FT_CW_REFRESH_SEC=120
FT_CERT_DIR=/certs
"""
COMPOSE = """services:
  lantern-spire-server:
    container_name: lantern-spire-server
  lantern-nginx-federation:
    container_name: lantern-nginx-federation
  lantern-nginx-teg:
    container_name: lantern-nginx-teg
  lantern-registry:
    container_name: lantern-registry
    ports:
      - "127.0.0.1:8150:8000"
  lantern-nginx-event-store:
    container_name: lantern-nginx-event-store
"""
LANE_TERMINATORS = ["lantern-nginx-federation", "lantern-nginx-teg", "lantern-registry"]

# the frame's workload entries: five of the two lanes, three others (the store's terminator, the store, an operator),
# and two never federated by this script (the data identity, an agent)
PATHS = {
    "e1": "service/lantern-registry", "e2": "service/teg-layer", "e3": "service/registry",
    "e4": "service/lantern-nginx-federation", "e5": "service/lantern-nginx-teg",
    "e6": "service/lantern-nginx-event-store", "e7": "service/lantern-event-store", "e8": "operator/amsterdam/registry",
    "e9": "service/data", "e10": "agent/some-agent",
}
LANES = {"e1", "e2", "e3", "e4", "e5"}
OTHERS = {"e6", "e7", "e8"}
PEER_TD = "peer.example"

OWN, PEER = b"own-root-der-bytes", b"peer-root-der-bytes"
FP = hashlib.sha256(PEER).hexdigest()


def _pem(*ders):
    return "".join(f"-----BEGIN CERTIFICATE-----\n{base64.b64encode(d).decode()}\n-----END CERTIFICATE-----\n" for d in ders)


def _facts(compose=COMPOSE):
    return ff.frame_facts("/stack", ENV, compose)


def _show(paths, federated):
    blocks = []
    for eid, path in paths.items():
        lines = [f"Entry ID         : {eid}", f"SPIFFE ID        : spiffe://lantern.example.org/{path}",
                 "Parent ID        : spiffe://lantern.example.org/spire/agent/x509pop/abc",
                 f"Selector         : docker:label:com.agentvault.service:{eid}"]
        if eid in federated:
            lines.append(f"FederatesWith    : spiffe://{PEER_TD}")
        blocks.append("\n".join(lines))
    return f"Found {len(paths)} entries\n\n" + "\n\n".join(blocks) + "\n"


class _Spire:
    """A SPIRE server's CLI: `entry show` lists PATHS, `entry update` adds the peer to the entry it names."""

    def __init__(self, federated=(), paths=None):
        self.paths = dict(paths or PATHS)
        self.federated = set(federated)
        self.calls, self.updates = [], []

    def __call__(self, container, argv):
        self.calls.append(argv[1:3])
        if argv[1:3] == ["entry", "show"]:
            return 0, _show(self.paths, self.federated)
        if argv[1:3] == ["entry", "update"]:
            eid = argv[argv.index("-entryID") + 1]
            assert f"spiffe://{PEER_TD}" in argv
            self.updates.append(eid)
            self.federated.add(eid)
            return 0, "Entry updated"
        if argv[1:3] == ["bundle", "list"]:
            return 0, "****\n* someone.else\n****\n"
        if argv[1:3] == ["federation", "list"]:
            return 0, "Found 0 federation relationships\n"
        return 0, "ok"


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _status(rows):
    """The registry's admin licence status, asked with the admin token over loopback."""
    def get(method, url, **kw):
        assert (method, url) == ("GET", "http://127.0.0.1:8150/api/v1/admin/federation/licence/status")
        assert kw.get("headers") == {"Authorization": "Bearer tok"}
        other = {"name": "elsewhere", "trust_domain": "elsewhere.example", "peer_type": "partner", "licence_state": "partner"}
        return 200, {"mode": "enforce", "peers": [other, *rows]}
    return get


# ── the lane rule ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path, lane", [
    ("service/registry", True), ("service/teg-layer", True), ("service/lantern-registry", True),
    ("service/lantern-nginx-teg", True), ("service/lantern-nginx-federation", True),
    ("service/lantern-nginx-event-store", False), ("service/lantern-event-store", False), ("service/data", False),
    ("service/lantern-redpanda", False), ("operator/amsterdam/registry", False), ("service/-registry", False),
    ("service/a/b-registry", False), ("agent/lantern-registry", False),
])
def test_the_lane_entries_are_the_registrys(path, lane):
    assert ff.partner_lane_entry(path) is lane


# ── before the invitation: the lanes alone ─────────────────────────────────────────────────────────────────────────

def test_step_3_federates_the_lane_entries_and_holds_every_other_one():
    spire, lines = _Spire(), []
    out = ff.step3_import(_facts(), PEER_TD, "https://peer-spire.example/", exec_in=spire, cp=lambda *a: None,
                          fetch=lambda m, u, **kw: (200, json.dumps({"keys": [{"use": "x509-svid"}]})), log=lines.append,
                          binding=lambda: {"held": []})
    assert sorted(spire.updates) == sorted(LANES)
    assert (out["entries"]["updated"], out["entries"]["held"], out["entries"]["skipped"]) == (5, 3, 2)
    assert "held until the invitation completed 3" in lines[-1]


def test_step_4_waits_for_the_lane_terminators_and_never_reads_the_others():
    read, lines = [], []

    def exec_in(container, argv):
        read.append(container)
        return 0, _pem(OWN) if container == "lantern-nginx-event-store" else _pem(OWN, PEER)

    def no_sleep(_):
        raise AssertionError("step 4 waited")

    ff.step4_roots(_facts(), {}, False, roots=[FP], exec_in=exec_in, log=lines.append, clock=_Clock(), sleep=no_sleep)
    assert set(read) == set(LANE_TERMINATORS)
    assert lines == [f"[4/7] roots: the peer's root (sha256 {FP[:16]}) is already in every terminator's bundle "
                     f"({', '.join(LANE_TERMINATORS)}); nothing to wait for"]


def test_step_4_refuses_a_frame_whose_compose_names_no_lane_terminator():
    compose = """services:
  lantern-spire-server:
    container_name: lantern-spire-server
  registry:
    ports:
      - "127.0.0.1:8150:8000"
  lantern-nginx-event-store:
    container_name: lantern-nginx-event-store
"""
    facts = _facts(compose)
    assert facts.terminators == ["lantern-nginx-event-store"]
    with pytest.raises(ff.StepFailed, match="none of the lane terminators"):
        ff.step4_roots(facts, {}, False, roots=[FP], exec_in=lambda c, argv: (0, _pem(OWN, PEER)), log=lambda *_: None,
                       clock=_Clock(), sleep=lambda s: None)


# ── after the invitation completed: this frame's own rows for the peer decide ─────────────────────────────────────

@pytest.mark.parametrize("rows", [
    [{"name": "peer", "trust_domain": PEER_TD, "peer_type": "partner", "licence_state": "revoked"}],
    [{"name": "peer", "trust_domain": "spiffe://PEER.example/", "peer_type": "frame", "licence_state": "draining"}],
    [{"name": "peer", "trust_domain": PEER_TD, "peer_type": "frame", "licence_state": "licensed"},
     {"name": "peer-op", "trust_domain": PEER_TD, "peer_type": "cloud_operator", "licence_state": "partner"}],
], ids=["typed partner", "the draining verdict", "one of two rows"])
def test_rows_that_read_partner_keep_the_peer_on_its_two_lanes(rows):
    spire, lines = _Spire(federated=LANES), []
    out = ff.step6_rest(_facts(), PEER_TD, "tok", get=_status(rows), exec_in=spire, log=lines.append)
    assert (out["partner"], out["left"]) == (True, None)
    assert spire.calls == []
    assert "read partner" in lines[-1] and "stays on its two lanes" in lines[-1]


def test_rows_that_read_not_partner_federate_every_other_entry():
    spire, lines = _Spire(federated=LANES), []
    rows = [{"name": "peer", "trust_domain": PEER_TD, "peer_type": "frame", "licence_state": "licensed"}]
    out = ff.step6_rest(_facts(), PEER_TD, "tok", get=_status(rows), exec_in=spire, log=lines.append)
    assert (out["partner"], out["left"]) == (False, None)
    assert sorted(spire.updates) == sorted(OTHERS)
    assert (out["entries"]["updated"], out["entries"]["already"], out["entries"]["skipped"]) == (3, 5, 2)
    assert "read not partner" in lines[-1]


@pytest.mark.parametrize("answer", [
    (500, {"detail": "Internal Server Error"}), (401, {"detail": "Not authenticated"}), (0, None),
    (200, {"peers": "not a list"}), (200, ["not", "a", "dict"]),
    (200, {"peers": [{"name": "other", "trust_domain": "other.example", "peer_type": "frame", "licence_state": "licensed"}]}),
    (503, {"peers": [{"name": "peer", "trust_domain": PEER_TD, "peer_type": "frame", "licence_state": "licensed"}]}),
], ids=["a server error", "a lost session", "no connection", "peers of another shape", "another shape",
        "no row names the peer", "a listing under another status"])
def test_rows_that_cannot_be_read_federate_nothing_more(answer):
    spire, lines = _Spire(federated=LANES), []
    out = ff.step6_rest(_facts(), PEER_TD, "tok", get=lambda m, u, **kw: answer, exec_in=spire, log=lines.append)
    assert out["partner"] is None and "--no-licence" in out["left"]
    assert spire.calls == []
    assert "could not be read" in lines[-1]


def test_the_other_terminators_wait_names_the_frames_cert_writer():
    clock = _Clock()
    with pytest.raises(ff.TimedOut) as e:
        ff.step4_roots(_facts(), {}, False, roots=[FP], containers=ff.other_terminators(_facts().terminators),
                       tag="[6/7] roots", exec_in=lambda c, argv: (0, _pem(OWN)), log=lambda *_: None, clock=clock,
                       sleep=clock.sleep)
    assert "lantern-nginx-event-store does not carry the peer's root" in str(e.value)
    assert "docker logs lantern-cert-writer" in str(e.value)


# ── the run: the rest after completion, the licence before the run ends on what is left ──────────────────────────

def _run(monkeypatch, rest, *, late=False):
    order = []
    monkeypatch.setattr(ff, "step1_facts", lambda stack_dir: _facts())
    monkeypatch.setattr(ff, "step2_peer", lambda with_url, override, own_td: (PEER_TD, "https://peer-spire.example/",
                                                                             {"identity": {"trust_domain": PEER_TD}}))
    monkeypatch.setattr(ff, "read_admin_secret", lambda path: ("admin@lantern.example.org", "pw"))
    monkeypatch.setattr(ff, "root_counts", lambda exec_in, containers, cert_dir: {c: 1 for c in containers})
    monkeypatch.setattr(ff, "step3_import", lambda facts, peer_td, endpoint, **kw: order.append("3") or
                        {"already_held": False, "roots": [FP]})

    def step4(facts, before, already_held, **kw):
        order.append(("4", tuple(kw["containers"]) if kw.get("containers") else "lanes"))
        if late and kw.get("containers"):
            raise ff.TimedOut("lantern-nginx-event-store does not carry the peer's root")

    monkeypatch.setattr(ff, "step4_roots", step4)
    monkeypatch.setattr(ff, "step4_view", lambda *a, **kw: {})
    monkeypatch.setattr(ff, "admin_login", lambda facts, email, password: "tok")
    monkeypatch.setattr(ff, "existing_outbound", lambda facts, target, token: None)
    monkeypatch.setattr(ff, "step5_outbound", lambda *a, **kw: order.append("5") or "inv-1")
    monkeypatch.setattr(ff, "step6_wait", lambda *a, **kw: order.append("6") or {
        "status": "completed", "completed_at": "t", "peer_registry_id": 7,
        "review_notes": "[framelic] licence issued by approver, prefix tp_fed_ab"})
    monkeypatch.setattr(ff, "peer_row", lambda facts, rid: None)
    monkeypatch.setattr(ff, "step6_rest", lambda facts, peer_td, token: order.append("rows") or rest, raising=False)
    monkeypatch.setattr(ff, "step7_licence", lambda facts, inv_id, token: order.append("7") or {})
    rc = ff.main(["--stack-dir", "/stack", "--with", "https://peer.example", "--admin-secret-file", "/x"])
    return rc, order


def test_a_peer_that_reads_not_partner_gets_the_other_entries_and_terminators_before_the_licence(monkeypatch):
    rc, order = _run(monkeypatch, {"partner": False, "left": None})
    assert rc == 0
    assert order == ["3", ("4", "lanes"), "5", "6", "rows", ("4", ("lantern-nginx-event-store",)), "7"]


def test_a_peer_of_a_partner_root_gets_nothing_more_and_its_licence(monkeypatch):
    rc, order = _run(monkeypatch, {"partner": True, "left": None})
    assert rc == 0
    assert order == ["3", ("4", "lanes"), "5", "6", "rows", "7"]


def test_rows_that_cannot_be_read_end_the_run_with_exit_3_after_the_licence(monkeypatch, capsys):
    rc, order = _run(monkeypatch, {"partner": None, "left": "this frame's rows could not be read; re-run with --no-licence"})
    assert rc == 3
    assert order == ["3", ("4", "lanes"), "5", "6", "rows", "7"]
    assert "failed: this frame's rows could not be read" in capsys.readouterr().err


def test_a_late_root_on_the_other_terminators_ends_the_run_with_exit_4_after_the_licence(monkeypatch, capsys):
    rc, order = _run(monkeypatch, {"partner": False, "left": None}, late=True)
    assert rc == 4
    assert order[-2:] == [("4", ("lantern-nginx-event-store",)), "7"]
    assert "--no-licence" in capsys.readouterr().err
