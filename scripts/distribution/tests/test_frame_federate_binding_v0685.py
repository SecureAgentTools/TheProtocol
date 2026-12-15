"""V0685 85-B3X: frame-federate.py imports a peer's bundle only after this frame's registry put the issuer binding on,
here and on its TEG, and read it back (POST /api/v1/admin/federation/partners/binding); it refuses a trust domain this
frame's SPIRE server already holds unless it is the same peer's unchanged bundle; it undoes only what the run added; and
after the import it goes on only once the registry's own view by trust domain files the peer's roots. No docker, no
network: SPIRE, the registry and the peer are fakes.
"""
import base64
import email.message
import hashlib
import importlib.util
import io
import json
import pathlib
import sys
import urllib.error

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("frame_federate_binding", HERE.parent / "frame-federate.py")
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
PEER_TD = "peer.example"
ENDPOINT = "https://peer-spire.example/"
OTHER_ENDPOINT = "https://other-spire.example/"
BINDING_URL = "http://127.0.0.1:8150/api/v1/admin/federation/partners/binding"
REFRESH_URL = "http://127.0.0.1:8150/api/v1/admin/svid/refresh"
VERDICTS_URL = "http://127.0.0.1:8150/api/v1/federation/licence/verdicts"
ROOT, OTHER_ROOT = b"peer-root-der-bytes", b"another-root-der-bytes"
FP, FP_OTHER = hashlib.sha256(ROOT).hexdigest(), hashlib.sha256(OTHER_ROOT).hexdigest()
CARD = {"identity": {"trust_domain": PEER_TD, "federation_base_url": "https://peer.example:8443"},
        "federation": {"spire_bundle_endpoint": ENDPOINT}}
CHANGES = {("bundle", "set"), ("bundle", "delete"), ("federation", "create"), ("federation", "delete"),
           ("entry", "update")}

# the frame's workload entries: two of the lanes (e1 already federated with an older peer), one other, the data identity
PATHS = {"e1": "service/lantern-registry", "e2": "service/teg-layer", "e6": "service/lantern-nginx-event-store",
         "e9": "service/data"}


def _facts():
    return ff.frame_facts("/stack", ENV, COMPOSE)


def _pem(*ders):
    return "".join(f"-----BEGIN CERTIFICATE-----\n{base64.b64encode(d).decode()}\n-----END CERTIFICATE-----\n" for d in ders)


def _bundle(*ders):
    return json.dumps({"keys": [{"use": "x509-svid", "kty": "EC", "x5c": [base64.b64encode(d).decode()]} for d in ders]})


def _entry(eid):
    return {"entry_id": eid, "spiffe_id": f"spiffe://lantern.example.org/{PATHS[eid]}",
            "parent_id": "spiffe://lantern.example.org/spire/agent/x509pop/abc",
            "selectors": [f"docker:label:com.agentvault.service:{eid}"]}


class _Spire:
    """A SPIRE server's CLI. `held`: the roots of the peer's bundle it holds (None: none); `relationship`: the bundle
    endpoint URL of its federation relationship with the peer (None: none); `fail`: the commands that fail;
    `fail_entries`: the entries whose update fails."""

    def __init__(self, *, held=None, relationship=None, fail=(), fail_entries=()):
        self.held, self.relationship = held, relationship
        self.fail, self.fail_entries = set(fail), set(fail_entries)
        self.federates = {"e1": ["old.example"], "e2": [], "e6": [], "e9": []}
        self.calls = []

    def __call__(self, container, argv):
        assert container == "lantern-spire-server"
        a = argv[1:]
        self.calls.append(a)
        if tuple(a[:2]) in self.fail:
            return 1, "rpc error: the server refused"
        if a[:2] == ["bundle", "list"]:
            if "-id" in a:
                assert a[a.index("-id") + 1] == f"spiffe://{PEER_TD}"
                return (0, _pem(*self.held)) if self.held is not None else (1, "bundle not found")
            return 0, ("****\n* someone.else\n" + _pem(b"someone-else")
                       + (f"****\n* {PEER_TD}\n" + _pem(*self.held) if self.held is not None else ""))
        if a[:2] == ["federation", "list"]:
            if self.relationship is None:
                return 0, "Found 0 federation relationships\n"
            return 0, (f"Found 1 federation relationship\n\nTrust domain              : {PEER_TD}\n"
                       f"Bundle endpoint URL       : {self.relationship}\nBundle endpoint profile   : https_spiffe\n"
                       f"Endpoint SPIFFE ID        : spiffe://{PEER_TD}/spire/server\n")
        if a[:2] == ["entry", "show"]:
            blocks = []
            for eid in PATHS:
                e = _entry(eid)
                lines = [f"Entry ID         : {eid}", f"SPIFFE ID        : {e['spiffe_id']}",
                         f"Parent ID        : {e['parent_id']}", f"Selector         : {e['selectors'][0]}"]
                lines += [f"FederatesWith    : spiffe://{td}" for td in self.federates[eid]]
                blocks.append("\n".join(lines))
            return 0, f"Found {len(PATHS)} entries\n\n" + "\n\n".join(blocks) + "\n"
        if a[:2] == ["entry", "update"]:
            eid = a[a.index("-entryID") + 1]
            if eid in self.fail_entries:
                return 1, "rpc error: the entry update failed"
            self.federates[eid] = [a[i + 1].removeprefix("spiffe://") for i, x in enumerate(a) if x == "-federatesWith"]
            return 0, "Entry updated"
        return 0, "ok"

    def changes(self):
        return [c for c in self.calls if tuple(c[:2]) in CHANGES]


class _Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def _import(spire, *, binding=None, copied=None, refresh=None, lines=None):
    copied = [] if copied is None else copied
    return ff.step3_import(_facts(), PEER_TD, ENDPOINT, exec_in=spire,
                           cp=lambda src, container, dest: copied.append(dest),
                           fetch=lambda m, u, **kw: (200, _bundle(ROOT)),
                           log=(lines.append if lines is not None else (lambda *_: None)),
                           binding=binding or (lambda: {"trust_domain": PEER_TD, "held": []}), refresh=refresh)


def _never():
    raise AssertionError("the binding was asked")


# ── the binding comes before anything is imported ─────────────────────────────────────────────────────────────────

def test_the_binding_is_asked_after_spire_is_read_and_before_anything_is_imported():
    spire, copied, seen = _Spire(), [], []

    def binding():
        seen.append(([tuple(c[:2]) for c in spire.calls], list(copied)))
        return {"trust_domain": PEER_TD, "held": [PEER_TD]}

    out = _import(spire, binding=binding, copied=copied)
    assert seen == [([("bundle", "list"), ("federation", "list")], [])]
    assert out["binding"] == {"trust_domain": PEER_TD, "held": [PEER_TD]} and out["roots"] == [FP]
    assert [tuple(c[:2]) for c in spire.changes()][:2] == [("bundle", "set"), ("federation", "create")]
    assert copied == ["/tmp/frame_bundle_peer.example.spiffe"] and spire.federates["e2"] == [PEER_TD]


@pytest.mark.parametrize("raised", [ff.Refused("the card names another trust domain"),
                                    ff.StepFailed("the binding cannot be shown on"),
                                    ff.TimedOut("not honoured within 180 s")], ids=["refused", "failed", "timed out"])
def test_a_binding_that_refuses_fails_or_times_out_imports_nothing(raised):
    spire, copied = _Spire(), []

    def binding():
        raise raised

    with pytest.raises(type(raised)):
        _import(spire, binding=binding, copied=copied)
    assert spire.changes() == [] and copied == []


def test_the_binding_route_takes_the_card_the_endpoint_and_a_wait_and_says_what_was_held():
    seen, lines = [], []

    def post(method, url, **kw):
        seen.append((method, url, kw["headers"], kw["body"], "resp_headers" in kw))
        return 200, {"trust_domain": PEER_TD, "held": [PEER_TD], "partner_root": "root.example", "partner": True}

    out = ff.step3_binding(_facts(), PEER_TD, CARD, ENDPOINT, "tok", post=post, log=lines.append)
    assert seen == [("POST", BINDING_URL, {"Authorization": "Bearer tok"},
                     {"trust_domain": PEER_TD, "card": CARD, "bundle_endpoint": ENDPOINT, "wait": 15}, True)]
    assert out["held"] == [PEER_TD]
    assert "held for peer.example here and on this frame's TEG" in lines[-1] and "partner root root.example" in lines[-1]
    lines.clear()
    ff.step3_binding(_facts(), PEER_TD, CARD, ENDPOINT, "tok", log=lines.append,
                     post=lambda m, u, **kw: (200, {"trust_domain": PEER_TD, "held": []}))
    assert "nothing to hold" in lines[-1]


def _answers(*answers):
    """A registry that answers in turn, each (status, body, headers); the headers land in the caller's resp_headers."""
    queue, calls = list(answers), []

    def post(method, url, **kw):
        calls.append(url)
        st, body, headers = queue.pop(0)
        kw["resp_headers"].update(headers)
        return st, body
    return post, calls


def test_a_409_with_retry_after_is_asked_again_and_one_without_it_refuses():
    clock = _Clock()
    post, calls = _answers((409, {"detail": "the issuer binding is not on yet"}, {"retry-after": "7"}),
                           (200, {"trust_domain": PEER_TD, "held": [PEER_TD]}, {}))
    out = ff.step3_binding(_facts(), PEER_TD, CARD, ENDPOINT, "tok", post=post, clock=clock, sleep=clock.sleep,
                           log=lambda *_: None)
    assert out["held"] == [PEER_TD] and clock.slept == [7] and len(calls) == 2
    clock = _Clock()
    post, calls = _answers((409, {"detail": "the card names the trust domain x.example, not peer.example"}, {}))
    with pytest.raises(ff.Refused, match="the card names the trust domain x.example"):
        ff.step3_binding(_facts(), PEER_TD, CARD, ENDPOINT, "tok", post=post, clock=clock, sleep=clock.sleep,
                         log=lambda *_: None)
    assert clock.slept == [] and len(calls) == 1


def test_a_wait_past_the_total_times_out_and_imports_nothing():
    clock = _Clock()
    post, calls = _answers((409, {"detail": "ask again in 200 s"}, {"retry-after": "200"}))
    with pytest.raises(ff.TimedOut, match="nothing was imported"):
        ff.step3_binding(_facts(), PEER_TD, CARD, ENDPOINT, "tok", post=post, clock=clock, sleep=clock.sleep,
                         log=lambda *_: None)
    assert clock.slept == [] and len(calls) == 1


@pytest.mark.parametrize("answer, said", [
    ((503, {"detail": "the issuer binding is not on yet here and on this frame's TEG"}), "nothing was imported"),
    ((404, {"detail": "Not Found"}), "roll it before federating"),
    ((404, {"detail": "mainframe_only: this registry is a cloud operator"}), "not a frame's own registry"),
    ((200, {"trust_domain": "other.example", "held": []}), "without the binding's answer"),
    ((0, "URLError: [Errno 111] Connection refused"), "no connection"),
], ids=["a 503", "a route that is not there", "an operator", "another answer", "no connection"])
def test_a_503_a_404_and_an_answer_of_another_shape_fail_the_step(answer, said):
    with pytest.raises(ff.StepFailed, match=said):
        ff.step3_binding(_facts(), PEER_TD, CARD, ENDPOINT, "tok", post=lambda m, u, **kw: answer, log=lambda *_: None)


# ── a trust domain this frame's SPIRE server already holds ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("held, relationship, said", [
    ([OTHER_ROOT], OTHER_ENDPOINT, "another peer holds that trust domain here"),
    (None, OTHER_ENDPOINT, "another peer holds that trust domain here"),
    ([ROOT], None, "no federation relationship that says whose it is"),
    ([OTHER_ROOT], "https://peer-spire.example", "carries other roots"),
], ids=["a bundle and a relationship to another endpoint", "a relationship to another endpoint",
        "a bundle without a relationship", "the same endpoint and other roots"])
def test_a_trust_domain_held_for_another_peer_is_refused_before_any_change(held, relationship, said):
    spire, copied = _Spire(held=held, relationship=relationship), []
    with pytest.raises(ff.Refused, match=said):
        _import(spire, binding=_never, copied=copied)
    assert spire.changes() == [] and copied == []


@pytest.mark.parametrize("held, already", [([ROOT], True), (None, False)], ids=["its unchanged bundle", "no bundle yet"])
def test_the_same_peers_relationship_takes_the_run_again(held, already):
    spire, asked = _Spire(held=held, relationship="https://PEER-SPIRE.example"), []
    out = _import(spire, binding=lambda: asked.append(1) or {"trust_domain": PEER_TD, "held": []})
    assert asked == [1] and out["already_held"] is already and out["relationship"] == "already"
    assert ("federation", "create") not in [tuple(c[:2]) for c in spire.calls]
    assert ("bundle", "set") in [tuple(c[:2]) for c in spire.changes()]


@pytest.mark.parametrize("held, relationship, refused", [
    (False, None, False),
    (True, {"url": "https://Peer-Spire.example:8665"}, False),
    (True, {"url": "https://peer-spire.example:8666"}, True),
    (False, {"url": ""}, True),
], ids=["nothing held", "the same endpoint, by host and port", "another port", "a relationship without an endpoint"])
def test_the_same_endpoint_is_its_scheme_host_and_port(held, relationship, refused):
    why = ff.held_trust_domain_refusal(PEER_TD, "https://peer-spire.example:8665/some/path", held=held,
                                       relationship=relationship, held_roots=[FP] if held else None, roots=[FP])
    assert (why is not None) is refused


# ── the undo: only what this run added ─────────────────────────────────────────────────────────────────────────────

def test_the_undo_gives_back_only_what_this_run_added():
    spire, refreshed = _Spire(), []
    added = [{"entry": dict(_entry("e1"), federates_with=["old.example", PEER_TD]), "prior": ["old.example"]},
             {"entry": dict(_entry("e2"), federates_with=[PEER_TD]), "prior": []}]
    left = ff.undo_import(_facts(), PEER_TD, {"relationship": "already", "already_held": True, "bundle_set": True,
                                              "entries_added": added},
                          exec_in=spire, log=lambda *_: None, refresh=lambda: refreshed.append(1))
    assert left == [] and refreshed == [1]
    assert [tuple(c[:2]) for c in spire.calls] == [("entry", "update"), ("entry", "update")]
    assert (spire.federates["e1"], spire.federates["e2"]) == (["old.example"], [])
    spire, refreshed = _Spire(), []
    ff.undo_import(_facts(), PEER_TD, {"relationship": "create", "already_held": False, "bundle_set": True},
                   exec_in=spire, log=lambda *_: None, refresh=lambda: refreshed.append(1))
    assert spire.calls == [["federation", "delete", "-id", f"spiffe://{PEER_TD}"],
                           ["bundle", "delete", "-id", f"spiffe://{PEER_TD}", "-mode", "dissociate"]]
    assert refreshed == [1]
    spire = _Spire()                       # a bundle this run never set is not deleted

    def broken():
        raise RuntimeError("the registry did not answer")

    ff.undo_import(_facts(), PEER_TD, {"relationship": None, "already_held": False, "bundle_set": False},
                   exec_in=spire, log=lambda *_: None, refresh=broken)
    assert spire.calls == []


@pytest.mark.parametrize("case", ["the relationship cannot be created", "an entry fails on a bundle held before"])
def test_a_failure_after_the_bundle_was_set_undoes_what_this_run_added(case):
    if case == "the relationship cannot be created":
        spire = _Spire(fail={("federation", "create")})
    else:
        spire = _Spire(held=[ROOT], relationship="https://peer-spire.example", fail_entries={"e2"})
    refreshed, lines = [], []
    with pytest.raises(ff.StepFailed, match="What this run added was undone"):
        _import(spire, refresh=lambda: refreshed.append(1), lines=lines)
    kinds = [tuple(c[:2]) for c in spire.changes()]
    assert refreshed == [1] and "[3/7] this frame's half undone" in lines[-1]
    if case == "the relationship cannot be created":
        assert kinds == [("bundle", "set"), ("federation", "create"), ("bundle", "delete")]
    else:
        assert ("bundle", "delete") not in kinds and ("federation", "delete") not in kinds
        assert spire.federates["e1"] == ["old.example"] and spire.federates["e2"] == []


def test_a_bundle_set_that_fails_leaves_nothing_to_undo():
    spire, refreshed = _Spire(fail={("bundle", "set")}), []
    with pytest.raises(ff.StepFailed, match="bundle set") as exc:
        _import(spire, refresh=lambda: refreshed.append(1))
    assert "undone" not in str(exc.value) and refreshed == []
    assert [tuple(c[:2]) for c in spire.changes()] == [("bundle", "set")]


# ── after the import: the registry's own view by trust domain ─────────────────────────────────────────────────────

def _view(*answers, refresh=(200, {"ok": True})):
    queue, posts = list(answers), []

    def get(method, url, **kw):
        assert (method, url) == ("GET", VERDICTS_URL)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def post(method, url, **kw):
        posts.append((method, url, kw.get("headers")))
        return refresh
    return get, post, posts


def _snap(bundle_domains, *, binding_on=True, period=60):
    return 200, {"bundle_domains": bundle_domains, "binding_on": binding_on, "bundle_domains_refresh_seconds": period}


def test_after_the_import_the_registry_reads_again_and_the_run_waits_until_its_view_files_the_roots():
    clock, lines = _Clock(), []
    get, post, posts = _view(_snap({"someone.else": ["ab"]}), _snap({"someone.else": ["ab"], PEER_TD: [FP_OTHER]}),
                             _snap({f"spiffe://{PEER_TD.upper()}": [FP.upper(), FP_OTHER]}))
    out = ff.step4_view(_facts(), PEER_TD, [FP], "tok", get=get, post=post, clock=clock, sleep=clock.sleep,
                        log=lines.append)
    assert posts == [("POST", REFRESH_URL, {"Authorization": "Bearer tok"})]
    assert out == {"listed": True, "period": 60.0} and clock.slept == [ff.POLL_SEC, ff.POLL_SEC, 60]
    assert "files the peer's roots under peer.example" in lines[-1] and "one view period (60 s) more" in lines[-1]


@pytest.mark.parametrize("answer, said", [
    (_snap({PEER_TD: [FP_OTHER]}), "files 0 of the 1 root"),
    ((500, {"detail": "Internal Server Error"}), "answered 500"),
], ids=["other roots only", "a server error"])
def test_a_view_that_never_files_the_roots_times_out(answer, said):
    clock = _Clock()
    get, post, _ = _view(answer)
    with pytest.raises(ff.TimedOut, match=said):
        ff.step4_view(_facts(), PEER_TD, [FP], "tok", get=get, post=post, clock=clock, sleep=clock.sleep,
                      log=lambda *_: None)
    assert 150 <= clock.t <= 160                       # two view periods of 60 s and the margin


@pytest.mark.parametrize("binding_on", [False, True])
def test_a_registry_without_a_view_goes_on_only_while_it_binds_nothing(binding_on):
    clock, lines = _Clock(), []
    get, post, _ = _view(_snap(None, binding_on=binding_on))
    if binding_on:
        with pytest.raises(ff.TimedOut, match="holds no view by trust domain and binds client certificates"):
            ff.step4_view(_facts(), PEER_TD, [FP], "tok", get=get, post=post, clock=clock, sleep=clock.sleep,
                          log=lines.append)
    else:
        out = ff.step4_view(_facts(), PEER_TD, [FP], "tok", get=get, post=post, clock=clock, sleep=clock.sleep,
                            log=lines.append)
        assert out["listed"] is None and "nothing waits on it" in lines[-1] and clock.slept == []


def test_a_refused_refresh_is_said_and_the_view_still_decides():
    clock, lines = _Clock(), []
    get, post, posts = _view(_snap({PEER_TD: [FP]}, period=30), refresh=(403, {"detail": "Missing admin flag"}))
    out = ff.step4_view(_facts(), PEER_TD, [FP], "tok", get=get, post=post, clock=clock, sleep=clock.sleep,
                        log=lines.append)
    assert out["listed"] is True and len(posts) == 1 and clock.slept == [30]
    assert "its refresh answered 403" in lines[-1]


# ── the run ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _run(monkeypatch, *, refuse=False):
    order, logins = [], iter(["tok1", "tok2", "tok3"])
    monkeypatch.setattr(ff, "step1_facts", lambda stack_dir: _facts())
    monkeypatch.setattr(ff, "step2_peer", lambda with_url, override, own_td: (PEER_TD, ENDPOINT, CARD))
    monkeypatch.setattr(ff, "read_admin_secret", lambda path: ("admin@lantern.example.org", "pw"))
    monkeypatch.setattr(ff, "root_counts", lambda exec_in, containers, cert_dir: {c: 1 for c in containers})
    monkeypatch.setattr(ff, "admin_login", lambda facts, email, password: order.append("login") or next(logins))
    monkeypatch.setattr(ff, "step3_binding", lambda facts, peer_td, card, endpoint, token:
                        order.append(("binding", peer_td, card, endpoint, token)) or {"held": []})
    monkeypatch.setattr(ff, "refresh_view", lambda facts, token: order.append(("refresh", token)) or "read")

    def step3(facts, peer_td, endpoint, *, binding, refresh=None):
        binding()
        order.append("import")
        return {"already_held": False, "roots": [FP], "relationship": "create", "bundle_set": True}

    monkeypatch.setattr(ff, "step3_import", step3)
    monkeypatch.setattr(ff, "step4_roots", lambda facts, before, already_held, **kw: order.append("roots"))
    monkeypatch.setattr(ff, "step4_view", lambda facts, peer_td, roots, token: order.append(("view", roots, token)))
    monkeypatch.setattr(ff, "existing_outbound", lambda facts, target, token: None)

    def step5(facts, target, token, contact, description):
        order.append(("invite", token))
        if refuse:
            raise ff.PeerRefused("[5/7] the peer at https://peer.example refused the invitation (HTTP 422): no")
        return "inv-1"

    monkeypatch.setattr(ff, "step5_outbound", step5)

    def undo(facts, peer_td, imported, **kw):
        order.append("undo")
        kw["refresh"]()
        return []

    monkeypatch.setattr(ff, "undo_import", undo)
    monkeypatch.setattr(ff, "step6_wait", lambda *a, **kw: order.append("wait") or {
        "status": "completed", "completed_at": "t", "peer_registry_id": 7, "review_notes": ""})
    monkeypatch.setattr(ff, "peer_row", lambda facts, rid: None)
    monkeypatch.setattr(ff, "step6_rest", lambda facts, peer_td, token: order.append("rows") or
                        {"partner": True, "left": None})
    rc = ff.main(["--stack-dir", "/stack", "--with", "https://peer.example", "--admin-secret-file", "/x"])
    return rc, order


def test_the_run_logs_in_before_step_3_asks_the_binding_with_the_card_and_waits_for_the_view_before_the_invitation(
        monkeypatch):
    rc, order = _run(monkeypatch)
    assert rc == 0
    assert order == ["login", ("binding", PEER_TD, CARD, ENDPOINT, "tok1"), "import", "roots", ("view", [FP], "tok1"),
                     "login", ("invite", "tok2"), "wait", "rows"]


def test_a_refusal_by_the_peer_undoes_and_has_the_registry_read_its_view_again(monkeypatch):
    rc, order = _run(monkeypatch, refuse=True)
    assert rc == 3
    assert order[-3:] == [("invite", "tok2"), "undo", ("refresh", "tok2")]


def test_the_dry_run_names_the_binding_and_the_view_and_logs_in_nowhere(monkeypatch, capsys):
    monkeypatch.setattr(ff, "step1_facts", lambda stack_dir: _facts())
    monkeypatch.setattr(ff, "step2_peer", lambda with_url, override, own_td: (PEER_TD, ENDPOINT, CARD))

    def no_login(*a, **kw):
        raise AssertionError("the dry run logged in")

    monkeypatch.setattr(ff, "admin_login", no_login)
    assert ff.main(["--stack-dir", "/stack", "--with", "https://peer.example", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out.index("/admin/federation/partners/binding") < out.index("docker cp <bundle>")
    assert "/admin/svid/refresh" in out and "bundle_domains" in out


# ── the transport ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_transport_hands_back_the_answers_headers(monkeypatch):
    headers = email.message.Message()
    headers["Retry-After"] = "7"

    def refusing(req, timeout, context):
        raise urllib.error.HTTPError(req.full_url, 409, "Conflict", headers, io.BytesIO(b'{"detail": "not yet"}'))

    monkeypatch.setattr(ff.urllib.request, "urlopen", refusing)
    got = {}
    assert ff.http("POST", BINDING_URL, body={}, resp_headers=got) == (409, '{"detail": "not yet"}')
    assert got["retry-after"] == "7" and ff.retry_after_seconds(got) == 7

    class _Answer:
        status = 200

        def __init__(self):
            self.headers = email.message.Message()
            self.headers["X-Answer"] = "yes"

        def read(self):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(ff.urllib.request, "urlopen", lambda req, timeout, context: _Answer())
    got = {}
    assert ff.http("GET", VERDICTS_URL, resp_headers=got) == (200, "{}") and got["x-answer"] == "yes"
    assert [ff.retry_after_seconds(h) for h in ({"retry-after": "0"}, {"retry-after": "2.5"},
                                                {"retry-after": "soon"}, {}, None)] == [1, 2, None, None, None]
