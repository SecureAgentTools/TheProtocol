"""V0686 86-NW: what a frame joining a network needs before the federate step's dance, done by the step itself.

A runner frame joining a network that holds licences needed hand steps before the step would run: the licence settings
with the genesis pinned, a licence-signing key, each frame's root in the bundle list the other's store vhost verifies
with, and the genesis wired first. The step now writes the settings (one registry recreate), makes the key, adds the
lines (a production file never), orders the genesis first or refuses with a sentence naming the order, keeps the
networks a container was joined to by hand across its own recreates, names a peer's SPIRE server by its container name
where the two frames share a network (in the invitation and in the relationship), and replaces a pending invitation an
older registry refuses a new one on. A teardown takes back the lines it added. Pinned on fixture files and recording
fakes, never on this host's live lists, containers or frames.
"""
import contextlib
import importlib.util
import inspect
import json
import os
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
DRIVER_DIR = os.path.dirname(HERE)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(DRIVER_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fed = _load("standup_federate")
sc = _load("sidecars")
_REAL_LICENCE_FACTS = fed.licence_facts

GENESIS = {"state": "genesis", "hash": "ab" * 32, "certificate": "ROOT.JWS", "key": {"kty": "OKP", "crv": "Ed25519", "x": "g" * 43}}
LICENSED = {"state": "licensed", "network": "alpha.invalid", "hash": "cd" * 32, "certificate": "BETA.JWS",
            "key": {"kty": "OKP", "crv": "Ed25519", "x": "b" * 43}}
UNLICENSED = {"state": "unlicensed"}
ALPHA = {"name": "alpha", "td": "alpha.invalid", "licence_mode": "enforce", "genesis_td": "alpha.invalid", "genesis_pin": "",
         "env_label": "sandbox", "bundle_url": "https://alpha.invalid:8465/"}
BETA = {"name": "beta", "td": "beta.invalid", "licence_mode": "enforce", "genesis_td": "alpha.invalid", "genesis_pin": "",
        "env_label": "sandbox", "bundle_url": "https://beta.invalid:8565/"}
NEW = {"name": "x1a", "td": "x1a.invalid", "licence_mode": "", "genesis_td": "", "genesis_pin": "", "env_label": "sandbox",
       "bundle_url": "https://x1a.invalid:8815/"}


# ── the networks a container was joined to by hand survive the step's own recreate ─────────────────────────────────

def test_a_recreate_joins_the_networks_it_dropped_again_with_their_aliases_and_nothing_else(monkeypatch, tmp_path):
    before = {"x1a_network": ["x1a-registry", "registry"], "x1a_network_identity": ["x1a-registry"],
              "shared-net": ["x1a-registry", "0123456789ab", "x1a-api"], "bridge": []}
    after = {"x1a_network": ["x1a-registry", "registry"], "x1a_network_identity": ["x1a-registry"]}
    reads, calls = iter([before, after]), []
    monkeypatch.setattr(fed, "container_networks", lambda c: next(reads))

    def fake_sh(argv, timeout=60):
        calls.append(argv)
        return 0, ""
    monkeypatch.setattr(fed, "sh", fake_sh)
    fed.compose_recreate({"name": "x1a", "stack_dir": str(tmp_path)}, "registry")
    joins = [c for c in calls if c[:3] == ["docker", "network", "connect"]]
    assert joins == [["docker", "network", "connect", "--alias", "x1a-api", "shared-net", "x1a-registry"]], calls
    assert any("--force-recreate" in c for c in calls)


def test_a_recreate_that_cannot_join_a_network_again_stops_and_names_the_command(monkeypatch, tmp_path):
    reads = iter([{"shared-net": []}, {}])
    monkeypatch.setattr(fed, "container_networks", lambda c: next(reads))
    monkeypatch.setattr(fed, "sh", lambda argv, timeout=60: (1, "network not found") if "connect" in argv else (0, ""))
    with pytest.raises(SystemExit) as e:
        fed.compose_recreate({"name": "x1a", "stack_dir": str(tmp_path)}, "teg")
    assert "docker network connect shared-net x1a-teg" in str(e.value)


def test_a_container_that_did_not_exist_before_is_joined_to_nothing(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(fed, "container_networks", lambda c: seen.append(c) or {})
    monkeypatch.setattr(fed, "sh", lambda argv, timeout=60: (0, ""))
    fed.compose_recreate({"name": "x1a", "stack_dir": str(tmp_path)}, "event-store")
    assert seen == ["x1a-event-store"], "no second read when there was nothing to keep"


# ── the licence settings, the pin and the key ──────────────────────────────────────────────────────────────────────

def test_a_frame_joining_the_genesis_gets_its_trust_domain_mode_and_pin():
    assert fed.licence_env_plan(NEW, UNLICENSED, ALPHA, GENESIS) == {
        "FEDERATION_GENESIS_TRUST_DOMAIN": "alpha.invalid", "FEDERATION_LICENCE_MODE": "enforce",
        "FEDERATION_GENESIS_CERT_HASH": "ab" * 32}
    own = fed.licence_env_plan({**NEW, "licence_mode": "observe"}, UNLICENSED, ALPHA, GENESIS)
    assert "FEDERATION_LICENCE_MODE" not in own and own["FEDERATION_GENESIS_TRUST_DOMAIN"] == "alpha.invalid"


def test_a_frame_that_already_names_the_genesis_gets_only_the_pin_and_one_with_the_pin_nothing():
    named = {**NEW, "genesis_td": "alpha.invalid", "licence_mode": "enforce"}
    assert fed.licence_env_plan(named, {"state": "unverified"}, ALPHA, GENESIS) == {"FEDERATION_GENESIS_CERT_HASH": "ab" * 32}
    assert fed.licence_env_plan({**named, "genesis_pin": "ab" * 32}, {"state": "unverified"}, ALPHA, GENESIS) == {}


@pytest.mark.parametrize("joiner,joiner_lic,genesis,genesis_lic", [
    ({**NEW, "genesis_td": "other.invalid"}, UNLICENSED, ALPHA, GENESIS),   # a frame of another network is left alone
    (NEW, UNLICENSED, BETA, LICENSED),                                      # only the genesis's settings are written
    (NEW, LICENSED, ALPHA, GENESIS),                                        # a licensed frame needs nothing
    (NEW, {}, ALPHA, GENESIS),                                              # an image without licences: as before
    (NEW, UNLICENSED, {**ALPHA, "licence_mode": ""}, UNLICENSED),           # two frames of no network (the nightly pair)
])
def test_no_licence_settings_are_written_where_none_are_needed(joiner, joiner_lic, genesis, genesis_lic):
    assert fed.licence_env_plan(joiner, joiner_lic, genesis, genesis_lic) == {}


def test_the_licence_settings_go_into_the_env_after_a_bak_and_read_back(tmp_path):
    envp = tmp_path / ".env.frame-test"
    envp.write_text("FRAME_CURRENCY=X1C\nFEDERATION_LICENCE_MODE=\n")
    f = {**NEW, "stack_dir": str(tmp_path)}
    plan = fed.licence_env_plan(NEW, UNLICENSED, ALPHA, GENESIS)
    assert fed.write_licence_env(f, plan, "alpha", log_fn=lambda m: None) is True
    back = fed.read_env(str(envp))
    assert {k: back[k] for k in plan} == plan and back["FRAME_CURRENCY"] == "X1C"
    assert (tmp_path / ".env.frame-test.bak-pre-federate-licence-alpha").read_text() == "FRAME_CURRENCY=X1C\nFEDERATION_LICENCE_MODE=\n"
    assert f["genesis_td"] == "alpha.invalid" and f["genesis_pin"] == "ab" * 32
    assert fed.write_licence_env(f, {}, "alpha") is False


def test_settings_that_do_not_read_back_as_written_stop_the_step(monkeypatch, tmp_path):
    (tmp_path / ".env.frame-test").write_text("FRAME_CURRENCY=X1C\n")
    monkeypatch.setattr(fed, "upsert_env_line", lambda txt, k, v: (txt, False))
    with pytest.raises(SystemExit, match="do not read back as written"):
        fed.write_licence_env({**NEW, "stack_dir": str(tmp_path)}, {"FEDERATION_GENESIS_TRUST_DOMAIN": "alpha.invalid"}, "alpha",
                              log_fn=lambda m: None)


def test_a_frame_without_a_licence_key_gets_one_and_a_frame_with_one_is_left(monkeypatch):
    calls = []

    def fake_http(method, url, body=None, headers=None, timeout=30, form=False):
        calls.append((method, url, dict(headers or {})))
        return 200, {"key": {"kty": "OKP", "crv": "Ed25519", "x": "n" * 43}}
    monkeypatch.setattr(fed, "http", fake_http)
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:9")
    assert fed.ensure_licence_key(NEW, "TOK", UNLICENSED, log_fn=lambda m: None) is True
    assert calls == [("POST", "http://127.0.0.1:9/api/v1/admin/federation/licence/key", {"Authorization": "Bearer TOK"})]
    assert fed.ensure_licence_key(NEW, "TOK", {"state": "unlicensed", "key": {"x": "n" * 43}}) is False and len(calls) == 1
    monkeypatch.setattr(fed, "http", lambda *a, **k: (403, {"detail": "no"}))
    with pytest.raises(SystemExit, match="licence-signing key answered HTTP 403"):
        fed.ensure_licence_key(NEW, "TOK", UNLICENSED)


def test_a_licence_held_unverified_from_before_the_pin_is_installed_again_through_it(monkeypatch):
    calls = []

    def fake_http(method, url, body=None, headers=None, timeout=30, form=False):
        calls.append((method, url, body))
        return 200, {"installed": True, "verdict": {"state": "licensed", "reason": ""}}
    monkeypatch.setattr(fed, "http", fake_http)
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:9")
    held = {"state": "unverified", "certificate": "X1A.JWS"}
    assert fed.reinstall_held_licence(NEW, "TOK", held, GENESIS, log_fn=lambda m: None).startswith("licensed")
    assert calls == [("POST", "http://127.0.0.1:9/api/v1/admin/federation/licence/install",
                      {"certificate": "X1A.JWS", "chain": ["ROOT.JWS"]})]
    assert fed.reinstall_held_licence(NEW, "TOK", {**held, "state": "licensed"}, GENESIS) is None
    assert fed.reinstall_held_licence(NEW, "TOK", UNLICENSED, GENESIS) is None and len(calls) == 1


# ── the genesis first: ordered, or refused with the order ──────────────────────────────────────────────────────────

def test_a_frame_without_a_licence_federates_with_the_genesis_first_and_others_keep_their_order():
    peers = [("/s/beta", LICENSED), ("/s/gamma", LICENSED), ("/s/alpha", GENESIS)]
    assert fed.genesis_order(UNLICENSED, peers) == ["/s/alpha", "/s/beta", "/s/gamma"]
    assert fed.genesis_order(LICENSED, peers) == ["/s/beta", "/s/gamma", "/s/alpha"]
    assert fed.genesis_order({}, peers) == ["/s/beta", "/s/gamma", "/s/alpha"]


def test_a_pair_the_genesis_must_come_before_is_refused_with_a_sentence_naming_it():
    why = fed.genesis_first_refusal(NEW, UNLICENSED, BETA, LICENSED, "research")
    assert why and "Federate x1a with the genesis alpha.invalid first" in why and "then with beta" in why
    assert fed.genesis_first_refusal(BETA, LICENSED, NEW, UNLICENSED, "research") == why   # either side
    nop = fed.genesis_first_refusal(NEW, UNLICENSED, ALPHA, GENESIS, "")
    assert nop and "--federate-licence-plan" in nop
    assert fed.genesis_first_refusal(NEW, UNLICENSED, ALPHA, GENESIS, "research") is None
    assert fed.genesis_first_refusal(NEW, UNLICENSED, {**BETA, "licence_mode": "observe"}, LICENSED, "") is None
    assert fed.genesis_first_refusal(NEW, UNLICENSED, {**NEW, "name": "x1b", "td": "x1b.invalid"}, UNLICENSED, "") is None


# ── each frame's root in the bundle list the other's store vhost verifies with ─────────────────────────────────────

def _host(tmp_path, *, ca_x="/etc/nginx/x1-identity-federated-spire-bundle.pem", lists_extra=""):
    lists = tmp_path / "federated-bundles.list"
    own, sbx, prod = tmp_path / "x1.list", tmp_path / "sbx.list", tmp_path / "fresh.list"
    lists.write_text(f"# header\n{prod} /etc/nginx/fresh-federated-spire-bundle.pem\n{sbx} /etc/nginx/sbx-federated-spire-bundle.pem\n"
                     f"{own} {ca_x}\n{lists_extra}")
    own.write_text("/etc/nginx/x1a-spire-bundle.pem\n")
    sbx.write_text("/etc/nginx/alpha-spire-bundle.pem\n/etc/nginx/beta-spire-bundle.pem\n")
    prod.write_text("/etc/nginx/eu-spire-bundle.pem\n")
    return str(lists), str(own), str(sbx), str(prod)


def test_two_store_vhosts_with_different_files_need_each_frames_root_in_the_others_list(tmp_path):
    lists, own, sbx, _ = _host(tmp_path)
    need, why = fed.bundle_lines_needed(NEW, ALPHA, "/etc/nginx/x1-identity-federated-spire-bundle.pem",
                                        "/etc/nginx/sbx-federated-spire-bundle.pem", lists, exists=lambda p: True)
    assert why is None
    assert need == [(sbx, "/etc/nginx/x1a-spire-bundle.pem"), (own, "/etc/nginx/alpha-spire-bundle.pem")]
    with open(sbx, "a") as fh:
        fh.write("/etc/nginx/x1a-spire-bundle.pem\n")
    with open(own, "a") as fh:
        fh.write("/etc/nginx/alpha-spire-bundle.pem\n")
    assert fed.bundle_lines_needed(NEW, ALPHA, "/etc/nginx/x1-identity-federated-spire-bundle.pem",
                                   "/etc/nginx/sbx-federated-spire-bundle.pem", lists, exists=lambda p: True) == ([], None)


def test_the_production_file_and_a_production_frame_are_never_written_and_the_refusal_names_the_lines(tmp_path):
    lists, own, _, prod = _host(tmp_path)
    need, why = fed.bundle_lines_needed(NEW, {**ALPHA, "name": "eu"}, "/etc/nginx/x1-identity-federated-spire-bundle.pem",
                                        "/etc/nginx/fresh-federated-spire-bundle.pem", lists, exists=lambda p: True)
    assert need == [] and why and f"/etc/nginx/x1a-spire-bundle.pem to {prod}" in why
    need, why = fed.bundle_lines_needed(NEW, {**ALPHA, "env_label": "production"}, "/etc/nginx/x1-identity-federated-spire-bundle.pem",
                                        "/etc/nginx/sbx-federated-spire-bundle.pem", lists, exists=lambda p: True)
    assert need == [] and why and "production" in why


def test_a_file_built_from_no_known_list_or_a_root_not_under_refresh_leaves_it_to_the_preconditions(tmp_path):
    lists, *_ = _host(tmp_path)
    assert fed.bundle_lines_needed(NEW, ALPHA, "/etc/nginx/x1-identity-federated-spire-bundle.pem", "/etc/nginx/unknown.pem",
                                   lists, exists=lambda p: True) == ([], None)
    assert fed.bundle_lines_needed(NEW, ALPHA, "/etc/nginx/x1-identity-federated-spire-bundle.pem",
                                   "/etc/nginx/sbx-federated-spire-bundle.pem", lists,
                                   exists=lambda p: "x1a" not in p) == ([], None)


def test_the_store_vhost_names_its_client_ca_file(tmp_path):
    (tmp_path / "x1a-es.theprotocol.cloud").write_text(
        "server {\n    listen 443 ssl;\n    ssl_client_certificate /etc/nginx/x1-identity-federated-spire-bundle.pem;  # roots\n"
        "    ssl_verify_client optional;\n}\n")
    f = {"es_public_url": "https://x1a-es.theprotocol.cloud"}
    assert fed.store_client_ca(f, enabled_dir=str(tmp_path)) == "/etc/nginx/x1-identity-federated-spire-bundle.pem"
    assert fed.store_client_ca({"es_public_url": "https://none.invalid"}, enabled_dir=str(tmp_path)) is None


def _fake_sc(tmp_path, appended, gets_lock=True):
    held = [False]

    @contextlib.contextmanager
    def lock(log=None, timeout=None):
        held[0] = gets_lock
        try:
            yield gets_lock
        finally:
            held[0] = False

    def append(path, line, mode=0o640):
        assert held[0], "a bundle list line is written only under the bundle writer lock"
        appended.append((path, line))
        return True

    def append_lines(pairs, log=None):
        return [(p, line) for p, line in pairs if append(p, line)]
    return types.SimpleNamespace(resolve=lambda m, p: p, _bundle_writer_lock=lock, _append_line=append, held=held,
                                 append_lines=append_lines, bundle_lock_refusal=lambda what: f"sidecars: {what}: nothing written")


def test_the_step_adds_the_lines_rebuilds_the_files_and_reads_each_svid_against_the_others_file(monkeypatch, tmp_path):
    lists, own, sbx, _ = _host(tmp_path)
    cas = {"x1a": "/etc/nginx/x1-identity-federated-spire-bundle.pem", "alpha": "/etc/nginx/sbx-federated-spire-bundle.pem"}
    monkeypatch.setattr(fed, "store_client_ca", lambda f, enabled_dir=None: cas[f["name"]])
    runs, appended, read = [], [], []
    sc_ = _fake_sc(tmp_path, appended)

    def run(argv, **kw):
        assert not sc_.held[0], "the refresh takes the lock itself: it runs once the lock is released"
        runs.append((argv, kw.get("env", {}).get("FORCE")))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(fed.subprocess, "run", run)
    m = {"bundles": {"federated_lists": lists, "refresh": "/usr/local/bin/frame-spire-bundle.sh"}}
    added = fed.wire_bundle_lists(NEW, ALPHA, sc_, m, log_fn=lambda s: None,
                                  verifies=lambda f, ca: read.append((f["name"], ca)) or True, exists=lambda p: True)
    assert added == appended == [(sbx, "/etc/nginx/x1a-spire-bundle.pem"), (own, "/etc/nginx/alpha-spire-bundle.pem")]
    assert runs == [(["/usr/local/bin/frame-spire-bundle.sh"], "1")]
    assert read == [("x1a", cas["alpha"]), ("alpha", cas["x1a"])]
    with pytest.raises(SystemExit) as e:
        fed.wire_bundle_lists(NEW, ALPHA, _fake_sc(tmp_path, []), m, log_fn=lambda s: None, verifies=lambda f, ca: f["name"] != "x1a",
                              exists=lambda p: True)
    assert e.value.code == 2


def test_two_frames_whose_vhosts_share_a_file_need_no_line(monkeypatch):
    monkeypatch.setattr(fed, "store_client_ca", lambda f, enabled_dir=None: "/etc/nginx/sbx-federated-spire-bundle.pem")
    m = {"bundles": {"federated_lists": "/nonexistent.list", "refresh": "/bin/true"}}
    assert fed.wire_bundle_lists(ALPHA, BETA, None, m, log_fn=lambda s: None, verifies=lambda f, ca: False) == []


def test_lines_that_would_go_into_the_production_file_are_refused_and_nothing_is_written(monkeypatch, tmp_path):
    lists, *_ = _host(tmp_path)
    cas = {"x1a": "/etc/nginx/x1-identity-federated-spire-bundle.pem", "eu": "/etc/nginx/fresh-federated-spire-bundle.pem"}
    monkeypatch.setattr(fed, "store_client_ca", lambda f, enabled_dir=None: cas[f["name"]])
    appended, logged = [], []
    m = {"bundles": {"federated_lists": lists, "refresh": "/bin/true"}}
    with pytest.raises(SystemExit) as e:
        fed.wire_bundle_lists(NEW, {**ALPHA, "name": "eu"}, _fake_sc(tmp_path, appended), m, log_fn=logged.append,
                              verifies=lambda f, ca: True, exists=lambda p: True)
    assert e.value.code == 2 and appended == [] and "REFUSED" in logged[-1]


def test_a_manifest_that_names_no_bundle_lists_leaves_it_to_the_preconditions(monkeypatch):
    cas = {"x1a": "/etc/nginx/x1-identity-federated-spire-bundle.pem", "alpha": "/etc/nginx/sbx-federated-spire-bundle.pem"}
    monkeypatch.setattr(fed, "store_client_ca", lambda f, enabled_dir=None: cas[f["name"]])
    for m in ({}, {"bundles": {"refresh": "/bin/true"}}, {"bundles": {"federated_lists": "/nonexistent.list"}}):
        assert fed.wire_bundle_lists(NEW, ALPHA, None, m, log_fn=lambda s: None, verifies=lambda f, ca: False) == []


# ── a peer's SPIRE server by its container name where the frames share a network ───────────────────────────────────

NETS = {"x1a-registry": {"x1_identity": [], "sandbox-federation-identity": []},
        "x1a-spire-server": {"x1_identity": [], "sandbox-federation-identity": []},
        "alpha-spire-server": {"sandbox-federation-identity": [], "alpha_network": []},
        "alpha-registry": {"sandbox-federation-identity": [], "alpha_network": []},
        "eu-spire-server": {"fresh-identity": []}, "eu-registry": {"fresh-identity": []}, "asia-spire-server": {"fresh-identity": []}}


def test_an_invitation_names_the_peers_spire_server_by_container_name_only_where_both_probers_reach_it():
    shared = lambda a, b: fed.shares_network(a, b, nets=lambda c: NETS.get(c, {}))
    assert fed.invitation_bundle_url(ALPHA, NEW, shared=shared) == "https://x1a-spire-server:8443/"
    assert fed.invitation_bundle_url(NEW, ALPHA, shared=shared) == "https://alpha-spire-server:8443/"
    alone = lambda a, b: fed.shares_network(a, b, nets=lambda c: {} if c == "alpha-registry" else NETS.get(c, {}))
    assert fed.invitation_bundle_url(ALPHA, NEW, shared=alone) == NEW["bundle_url"]
    nospire = lambda a, b: fed.shares_network(a, b, nets=lambda c: {} if c == "alpha-spire-server" else NETS.get(c, {}))
    assert fed.invitation_bundle_url(ALPHA, NEW, shared=nospire) == NEW["bundle_url"]
    eu = {"name": "eu", "env_label": "production", "bundle_url": "https://eu.invalid:8665/"}
    asia = {"name": "asia", "env_label": "production", "bundle_url": "https://asia.invalid:8675/"}
    assert fed.invitation_bundle_url(eu, asia, shared=shared) == asia["bundle_url"]
    assert fed.invitation_bundle_url(ALPHA, {**NEW, "env_label": "production"}, shared=shared) == NEW["bundle_url"]
    assert fed.invitation_bundle_url({**ALPHA, "env_label": "Production"}, NEW, shared=shared) == NEW["bundle_url"]
    assert not fed.shares_network("a", "b", nets=lambda c: {"bridge": []})


LIST = """Found 2 federation relationships

Trust domain              : alpha.invalid
Bundle endpoint URL       : https://alpha.invalid:8465
Bundle endpoint profile   : https_spiffe
Endpoint SPIFFE ID        : spiffe://alpha.invalid/spire/server

Trust domain              : web.invalid
Bundle endpoint URL       : https://web.invalid
Bundle endpoint profile   : https_web
"""


def test_a_relationship_is_pointed_at_the_container_name_only_when_it_names_another_address():
    rels = fed.parse_federation_list(LIST)
    assert rels["alpha.invalid"] == {"url": "https://alpha.invalid:8465", "profile": "https_spiffe",
                                     "endpoint_spiffe_id": "spiffe://alpha.invalid/spire/server"}
    assert fed.relationship_update_argv(rels, "alpha.invalid", "https://alpha-spire-server:8443") == [
        "federation", "update", "-trustDomain", "alpha.invalid", "-bundleEndpointURL", "https://alpha-spire-server:8443",
        "-bundleEndpointProfile", "https_spiffe", "-endpointSpiffeID", "spiffe://alpha.invalid/spire/server"]
    assert fed.relationship_update_argv(rels, "alpha.invalid", "https://alpha.invalid:8465/") is None
    assert fed.relationship_update_argv(rels, "web.invalid", "https://web-spire-server:8443") is None
    assert fed.relationship_update_argv(rels, "none.invalid", "https://none-spire-server:8443") is None


def test_alignment_updates_each_side_that_names_another_address_and_says_so(monkeypatch):
    lists = {"x1a": LIST, "alpha": "Trust domain : x1a.invalid\nBundle endpoint URL : https://x1a-spire-server:8443\n"
                                    "Bundle endpoint profile : https_spiffe\nEndpoint SPIFFE ID : spiffe://x1a.invalid/spire/server\n"}
    monkeypatch.setattr(fed, "spire", lambda f, *a: lists[f["name"]])
    calls = []
    monkeypatch.setattr(fed, "sh", lambda argv, timeout=60: calls.append(argv) or (0, ""))
    done = fed.align_relationships({**NEW, "td": "x1a.invalid"}, ALPHA, log_fn=lambda s: None)
    assert done == {"x1a": "https://alpha-spire-server:8443"}
    assert calls == [["docker", "exec", "x1a-spire-server", "/opt/spire/bin/spire-server", "federation", "update",
                      "-trustDomain", "alpha.invalid", "-bundleEndpointURL", "https://alpha-spire-server:8443",
                      "-bundleEndpointProfile", "https_spiffe", "-endpointSpiffeID", "spiffe://alpha.invalid/spire/server"]]
    monkeypatch.setattr(fed, "sh", lambda argv, timeout=60: (1, "rpc error"))
    with pytest.raises(SystemExit, match="could not point its SPIRE federation for alpha.invalid"):
        fed.align_relationships({**NEW, "td": "x1a.invalid"}, ALPHA, log_fn=lambda s: None)


# ── an invitation an older registry refuses because an earlier one is still pending ────────────────────────────────

def test_a_pending_invitation_for_the_same_trust_domain_is_rejected_and_the_new_one_sent(monkeypatch):
    calls, creates = [], []

    def fake_http(method, url, body=None, headers=None, timeout=30, form=False):
        calls.append((method, url.replace("http://127.0.0.1:9", ""), dict(body or {})))
        if url.endswith("/api/v1/federation/frame-invitations"):
            creates.append(dict(body))
            if len(creates) == 1:
                return 409, {"detail": "A pending invitation already exists for trust domain x1a.invalid"}
            return 201, {"id": "inv-new"}
        if "status=pending" in url:
            return 200, {"invitations": [{"id": "inv-old", "status": "pending", "initiator_trust_domain": "x1a.invalid"},
                                         {"id": "inv-else", "status": "pending", "initiator_trust_domain": "x2a.invalid"}]}
        if url.endswith("/reject"):
            return 200, {"status": "rejected"}
        if url.endswith("/approve"):
            return 200, {"status": "completed", "peer_registry_id": 7}
        return 200, {}
    monkeypatch.setattr(fed, "http", fake_http)
    monkeypatch.setattr(fed, "completed_invitation_for", lambda approver, tok, td: None)
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:9")
    peer = {"td": "x1a.invalid", "bundle_url": "https://x1a.invalid:8815/", "fed_url": "https://x1a-registry:8443/",
            "es_public_url": "https://x1a-es.invalid", "name": "x1a", "admin_email": "admin@x1a.invalid"}
    pid = fed.ensure_approved({"name": "alpha"}, "TOK", peer, "notes", bundle_url="https://x1a-spire-server:8443/")[0]
    assert pid == 7
    rejects = [c for c in calls if c[1].endswith("/reject")]
    assert [c[1] for c in rejects] == ["/api/v1/admin/federation/frame-invitations/inv-old/reject"] and rejects[0][2]["reason"]
    assert len(creates) == 2 and creates[0]["initiator_nonce"] != creates[1]["initiator_nonce"]
    assert {c["bundle_endpoint_url"] for c in creates} == {"https://x1a-spire-server:8443/"}


def test_a_pending_invitation_that_cannot_be_rejected_stops_the_step(monkeypatch):
    def fake_http(method, url, body=None, headers=None, timeout=30, form=False):
        if "status=pending" in url:
            return 200, {"invitations": [{"id": "inv-old", "status": "pending", "initiator_trust_domain": "X1A.invalid"}]}
        return 403, {"detail": "not a federation admin"}
    monkeypatch.setattr(fed, "http", fake_http)
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:9")
    with pytest.raises(SystemExit, match="rejecting the pending invitation inv-old answered HTTP 403"):
        fed.reject_pending({"name": "alpha"}, "TOK", "x1a.invalid", "replaced")


def test_any_other_refusal_of_the_invitation_is_final(monkeypatch):
    monkeypatch.setattr(fed, "http", lambda method, url, body=None, headers=None, timeout=30, form=False:
                        (409, {"detail": "this frame does not take invitations"}) if url.endswith("frame-invitations") else (200, {}))
    monkeypatch.setattr(fed, "completed_invitation_for", lambda approver, tok, td: None)
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:9")
    monkeypatch.setattr(fed, "reject_pending", lambda *a: pytest.fail("rejected an invitation on another refusal"))
    peer = {"td": "x1a.invalid", "bundle_url": "u", "fed_url": "f", "es_public_url": "e", "name": "x1a", "admin_email": "a"}
    with pytest.raises(SystemExit, match="refused HTTP 409"):
        fed.ensure_approved({"name": "alpha"}, "TOK", peer, "notes")


# ── the step's own order of these, driven through run() with recording fakes ───────────────────────────────────────

def _stack(tmp_path, name, env):
    d = tmp_path / name
    d.mkdir()
    (d / "hetzner-demo-run.json").write_text(json.dumps({"name": name, "ts": 1, "public_url": f"https://{name}.invalid"}))
    # a sandbox frame states it (V0686 86-NW: the step federates nothing else)
    (d / ".env.frame-test").write_text("\n".join([*env, "REGISTRY_ENVIRONMENT=sandbox"]) + "\n")
    (d / "docker-compose.frame-test.yml").write_text("services: {}\n")
    return str(d)


class _Stop(Exception):
    pass


def _rig(monkeypatch, tmp_path, lic):
    me = _stack(tmp_path, "x1a", ["SPIRE_TRUST_DOMAIN=x1a.invalid", "EVENT_STORE_PUBLIC_URL=https://x1a-es.invalid",
                                  "FIRST_ADMIN_EMAIL=admin@x1a.invalid"])
    alpha = _stack(tmp_path, "alpha", ["SPIRE_TRUST_DOMAIN=alpha.invalid", "EVENT_STORE_PUBLIC_URL=https://alpha-es.invalid",
                                       "FIRST_ADMIN_EMAIL=admin@alpha.invalid", "FEDERATION_LICENCE_MODE=enforce",
                                       "FEDERATION_GENESIS_TRUST_DOMAIN=alpha.invalid"])
    beta = _stack(tmp_path, "beta", ["SPIRE_TRUST_DOMAIN=beta.invalid", "EVENT_STORE_PUBLIC_URL=https://beta-es.invalid",
                                     "FIRST_ADMIN_EMAIL=admin@beta.invalid", "FEDERATION_LICENCE_MODE=enforce",
                                     "FEDERATION_GENESIS_TRUST_DOMAIN=alpha.invalid"])
    manifest = tmp_path / "sidecars.json"   # a fixture manifest: the step never reads this host's own
    manifest.write_text(json.dumps({"bundles": {"frames_list": str(tmp_path / "frames.list"),
                                                "federated_lists": str(tmp_path / "federated.list"), "refresh": "/bin/true"}}))
    monkeypatch.setenv("FRAME_SIDECARS_MANIFEST", str(manifest))
    events = []
    monkeypatch.setattr(fed, "licence_facts", lambda f: lic[f["name"]]())
    monkeypatch.setattr(fed, "wire_bundle_lists", lambda me_, peer, s, m, log_fn=None: events.append(("bundles", peer["name"])) or [])
    monkeypatch.setattr(fed, "classify_preconditions", lambda *a, **k: events.append(("preconditions",)) or [])
    monkeypatch.setattr(fed, "_code", lambda url, timeout=10: 200)
    monkeypatch.setattr(fed, "host_pem_roots", lambda pem: 2)
    monkeypatch.setattr(fed, "svid_verifies", lambda f, pem: True)
    monkeypatch.setattr(fed, "login", lambda f: f"TOK-{f['name']}")
    monkeypatch.setattr(fed, "compose_recreate", lambda f, s: events.append(("recreate", f["name"], s)))
    monkeypatch.setattr(fed, "health_after_recreate", lambda f, s: None)
    monkeypatch.setattr(fed, "reinstall_held_licence", lambda *a, **k: None)
    monkeypatch.setattr(fed, "ensure_licence_key", lambda f, tok, l, log_fn=None: events.append(("key", f["name"])))
    monkeypatch.setattr(fed, "invitation_bundle_url", lambda a, b: f"https://{b['name']}-spire-server:8443/")

    def stop(approver, tok, peer, notes, **kw):
        events.append(("approve", approver["name"], peer["name"], kw.get("bundle_url")))
        raise _Stop()
    monkeypatch.setattr(fed, "ensure_approved", stop)
    return me, alpha, beta, events


def _args(*peers, plan="research"):
    return types.SimpleNamespace(federate_with=list(peers), federate_licence_plan=plan, fx_anchor="", fx_peer_cap="")


def test_run_orders_the_genesis_first_writes_the_settings_and_the_key_then_lets_the_genesis_approve(monkeypatch, tmp_path):
    state = {"x1a": UNLICENSED}
    me, alpha, beta, events = _rig(monkeypatch, tmp_path, {"x1a": lambda: state["x1a"], "alpha": lambda: GENESIS, "beta": lambda: LICENSED})
    with pytest.raises(_Stop):
        fed.run(_args(beta, alpha), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=lambda s: None)
    assert events[:2] == [("bundles", "alpha"), ("preconditions",)], "the genesis first, the bundle lists before the preconditions"
    assert events[2:] == [("recreate", "x1a", "registry"), ("key", "x1a"), ("approve", "alpha", "x1a", "https://x1a-spire-server:8443/")], events
    env = fed.read_env(os.path.join(me, ".env.frame-test"))
    assert env["FEDERATION_GENESIS_TRUST_DOMAIN"] == "alpha.invalid" and env["FEDERATION_GENESIS_CERT_HASH"] == "ab" * 32


def test_run_refuses_a_licensed_peer_before_the_genesis_and_approves_nothing(monkeypatch, tmp_path):
    me, alpha, beta, events = _rig(monkeypatch, tmp_path, {"x1a": lambda: UNLICENSED, "alpha": lambda: GENESIS, "beta": lambda: LICENSED})
    with pytest.raises(SystemExit) as e:
        fed.run(_args(beta), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=lambda s: None)
    assert e.value.code == 2
    assert not [x for x in events if x[0] in ("approve", "key", "recreate")], events


def test_run_writes_nothing_for_two_frames_of_no_network(monkeypatch, tmp_path):
    me, alpha, beta, events = _rig(monkeypatch, tmp_path, {"x1a": lambda: UNLICENSED, "alpha": lambda: UNLICENSED, "beta": lambda: UNLICENSED})
    for p in (alpha,):
        with open(os.path.join(p, ".env.frame-test"), "w") as fh:
            fh.write("SPIRE_TRUST_DOMAIN=alpha.invalid\nEVENT_STORE_PUBLIC_URL=https://alpha-es.invalid\nFIRST_ADMIN_EMAIL=admin@alpha.invalid\n"
                     "REGISTRY_ENVIRONMENT=sandbox\n")
    before = open(os.path.join(me, ".env.frame-test")).read()
    with pytest.raises(_Stop):
        fed.run(_args(alpha, plan=""), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=lambda s: None)
    assert [x for x in events if x[0] != "bundles"] == [("preconditions",), ("approve", "x1a", "alpha", "https://alpha-spire-server:8443/")], events
    assert open(os.path.join(me, ".env.frame-test")).read() == before
    assert not os.path.exists(os.path.join(me, ".env.frame-test.bak-pre-federate-licence-alpha"))


def test_run_stops_on_a_bundle_list_refusal_before_anything_else(monkeypatch, tmp_path):
    me, alpha, beta, events = _rig(monkeypatch, tmp_path, {"x1a": lambda: UNLICENSED, "alpha": lambda: GENESIS, "beta": lambda: LICENSED})

    def refuse(me_, peer, s, m, log_fn=None):
        raise SystemExit(2)
    monkeypatch.setattr(fed, "wire_bundle_lists", refuse)
    with pytest.raises(SystemExit) as e:
        fed.run(_args(alpha), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=lambda s: None)
    assert e.value.code == 2 and events == []


@pytest.mark.parametrize("own", [["FEDERATION_GENESIS_TRUST_DOMAIN=other.invalid"],
                                 ["FEDERATION_GENESIS_TRUST_DOMAIN=alpha.invalid", "FEDERATION_LICENCE_MODE=enforce",
                                  "FEDERATION_GENESIS_CERT_HASH=" + "ab" * 32]])
def test_run_leaves_the_settings_of_a_frame_that_needs_none_as_they_are(monkeypatch, tmp_path, own):
    me, alpha, beta, events = _rig(monkeypatch, tmp_path, {"x1a": lambda: UNLICENSED, "alpha": lambda: GENESIS, "beta": lambda: LICENSED})
    with open(os.path.join(me, ".env.frame-test"), "a") as fh:
        fh.write("\n".join(own) + "\n")
    before = open(os.path.join(me, ".env.frame-test")).read()
    with pytest.raises(_Stop):
        fed.run(_args(alpha), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=lambda s: None)
    assert not [x for x in events if x[0] == "recreate"], events
    assert open(os.path.join(me, ".env.frame-test")).read() == before


def test_run_aligns_the_relationships_after_both_approves_and_records_the_lines(monkeypatch, tmp_path):
    src = inspect.getsource(fed.run)
    assert src.index("resync_es(peer") < src.index("align_relationships(me, peer") < src.index("write_post_approve_envs(")
    assert "if not production_pair(me, peer) and shares_network(" in src, "a production pair's relationships stay as they are"
    assert '"bundle_lines_added": bundle_lines' in src and '"relationships_aligned": aligned' in src


# ── a teardown takes back the lines the step added ─────────────────────────────────────────────────────────────────

def _manifest(tmp_path):
    lists = tmp_path / "federated-bundles.list"
    own, sbx, prod = tmp_path / "x1-identity.list", tmp_path / "sbx.list", tmp_path / "fresh.list"
    lists.write_text(f"{prod} /etc/nginx/fresh-federated-spire-bundle.pem\n{sbx} /etc/nginx/sbx-federated-spire-bundle.pem\n"
                     f"{own} /etc/nginx/x1-identity-federated-spire-bundle.pem\n")
    own.write_text("/etc/nginx/x1a-spire-bundle.pem\n/etc/nginx/alpha-spire-bundle.pem\n/etc/nginx/beta-spire-bundle.pem\n")
    sbx.write_text("/etc/nginx/alpha-spire-bundle.pem\n/etc/nginx/beta-spire-bundle.pem\n/etc/nginx/x1a-spire-bundle.pem\n")
    prod.write_text("/etc/nginx/eu-spire-bundle.pem\n/etc/nginx/x1a-spire-bundle.pem\n")
    m = {"bundles": {"federated_lists": str(lists),
                     "federated_by_net": {"fresh-identity": {"list": str(prod), "pem": "/etc/nginx/fresh-federated-spire-bundle.pem"},
                                          "sandbox-federation-identity": {"list": str(sbx), "pem": "/etc/nginx/sbx-federated-spire-bundle.pem"}}}}
    return m, str(own), str(sbx), str(prod)


def test_a_teardown_takes_its_root_from_the_other_nets_list_and_the_others_roots_from_its_own(monkeypatch, tmp_path):
    m, own, sbx, prod = _manifest(tmp_path)
    monkeypatch.setattr(sc, "federated_bundle_for_net", lambda m_, net: (own, "/etc/nginx/x1-identity-federated-spire-bundle.pem")
                        if net == "x1-identity" else (sbx, "/etc/nginx/sbx-federated-spire-bundle.pem"))
    plan = sc.plan_unjoin(m, "x1a", "x1-identity", net_members=lambda net: ["x1a-spire-server", "x1a-registry"])
    assert plan == {sbx: ["/etc/nginx/x1a-spire-bundle.pem"],
                    own: ["/etc/nginx/alpha-spire-bundle.pem", "/etc/nginx/beta-spire-bundle.pem"]}
    assert prod not in plan, "the production network's list is never touched"


def test_a_frame_still_on_the_net_keeps_the_roots_it_needs(monkeypatch, tmp_path):
    m, own, sbx, _ = _manifest(tmp_path)
    with open(own, "a") as fh:
        fh.write("/etc/nginx/x1b-spire-bundle.pem\n")
    monkeypatch.setattr(sc, "federated_bundle_for_net", lambda m_, net: (own, "p") if net == "x1-identity" else (sbx, "q"))
    plan = sc.plan_unjoin(m, "x1a", "x1-identity", net_members=lambda net: ["x1a-spire-server", "x1b-spire-server"])
    assert plan == {sbx: ["/etc/nginx/x1a-spire-bundle.pem"]}


def test_the_teardown_takes_the_lines_back_before_its_own_line_goes_and_rebuilds_after_its_vhosts(tmp_path):
    step = inspect.getsource(sc.unwire_bundle)
    assert step.index('plan_unjoin(m, f["name"], f["identity_net"])') < step.index('unregister_bundle(m, f["name"], f["identity_net"]')
    src = inspect.getsource(sc.unwire)
    assert src.index("unwire_bundle(m, f, done, log=log)") < src.index("os.remove(p); removed_vh += 1")
    assert src.index('done["vhosts_removed"] = removed_vh') < src.index('done["joined_refresh_rc"]')


def test_a_standing_nets_list_loses_nothing_here(tmp_path):
    m, own, sbx, _ = _manifest(tmp_path)
    plan = sc.plan_unjoin(m, "alpha", "sandbox-federation-identity", net_members=lambda net: ["alpha-spire-server"])
    assert sbx not in plan and own in plan and plan[own] == ["/etc/nginx/alpha-spire-bundle.pem"]



# ── what each frame states it is: the step federates sandboxes only ─────────────────────────────────────────────────

EU_SHAPED = ["SPIRE_TRUST_DOMAIN=eu.invalid", "EVENT_STORE_PUBLIC_URL=https://eu-es.invalid", "FIRST_ADMIN_EMAIL=admin@eu.invalid"]


def _raw_stack(tmp_path, name, env, meta=None):
    d = tmp_path / name
    d.mkdir()
    (d / "hetzner-demo-run.json").write_text(json.dumps({"name": name, "ts": 1, "public_url": f"https://{name}.invalid", **(meta or {})}))
    (d / ".env.frame-test").write_text("\n".join(env) + "\n")
    (d / "docker-compose.frame-test.yml").write_text("services: {}\n")
    return str(d)


def test_frame_facts_reads_a_missing_label_as_unknown_and_each_statement_as_written(tmp_path):
    f = fed.frame_facts(_raw_stack(tmp_path, "eu", EU_SHAPED))
    assert (f["env_label"], f["env_label_stated"], f["registry_environment"], f["frame_posture"]) == ("", None, None, None)
    f = fed.frame_facts(_raw_stack(tmp_path, "sbx", ["SPIRE_TRUST_DOMAIN=sbx.invalid", "REGISTRY_ENVIRONMENT=sandbox",
                                                    "FRAME_POSTURE=sandbox"], {"env_label": "sandbox"}))
    assert (f["env_label"], f["env_label_stated"], f["registry_environment"], f["frame_posture"]) == ("sandbox", "sandbox", "sandbox", "sandbox")


@pytest.mark.parametrize("facts", [
    {"registry_environment": "sandbox"},                                                             # the network's sandbox pair
    {"registry_environment": " sandbox ", "frame_posture": "Sandbox", "env_label_stated": "sandbox"},   # a frame the driver stood up
])
def test_a_frame_that_states_it_is_a_sandbox_passes(facts):
    assert fed.sandbox_refusal({"name": "s", **facts}) is None


@pytest.mark.parametrize("facts, words", [
    ({}, "REGISTRY_ENVIRONMENT in its env file is not set (its registry reads production)"),
    ({"env_label_stated": "sandbox"}, "is not set"),                                  # a label alone states nothing
    ({"registry_environment": "Sandbox"}, "names another environment"),               # the registry's own check is exact
    ({"registry_environment": "production"}, "names another environment"),
    ({"registry_environment": "sandbox", "env_label_stated": "production"}, "its env_label says production"),
    ({"registry_environment": "sandbox", "frame_posture": "production"}, "its FRAME_POSTURE says production"),
    ({"registry_environment": "sandbox", "env_label_stated": "candidate"}, "its env_label says another value"),
])
def test_a_frame_that_does_not_positively_state_it_is_a_sandbox_is_refused(facts, words):
    why = fed.sandbox_refusal({"name": "f1", **facts})
    assert why and words in why and why.startswith("f1 "), why


class _Reached(Exception):
    pass


@pytest.mark.parametrize("who", ["peer", "me", "neither"])
def test_run_refuses_a_frame_that_states_nothing_before_it_reads_or_writes_anything(monkeypatch, tmp_path, who):
    sbx = ["REGISTRY_ENVIRONMENT=sandbox"]
    me = _raw_stack(tmp_path, "x1a", (EU_SHAPED if who == "me" else ["SPIRE_TRUST_DOMAIN=x1a.invalid", *sbx]))
    peer = _raw_stack(tmp_path, "p1", (EU_SHAPED if who == "peer" else ["SPIRE_TRUST_DOMAIN=p1.invalid", *sbx]))
    before = {d: open(os.path.join(d, ".env.frame-test")).read() for d in (me, peer)}
    reached = []
    for name in ("licence_facts", "login", "wire_bundle_lists", "classify_preconditions", "write_licence_env", "compose_recreate",
                 "ensure_approved", "seed_license", "write_post_approve_envs", "add_peer_ledger_lane"):
        def _rec(*a, _n=name, **k):
            reached.append(_n)
            raise _Reached(_n)
        monkeypatch.setattr(fed, name, _rec)
    logged = []
    if who == "neither":    # control: two frames that state they are sandboxes go on to the step's first read
        with pytest.raises(_Reached):
            fed.run(_args(peer), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=logged.append)
        assert len(reached) == 1, reached     # past the statement check, to the step's first read or write
        return
    with pytest.raises(SystemExit) as e:
        fed.run(_args(peer), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=logged.append)
    assert e.value.code == 2 and reached == [], reached
    named = "x1a" if who == "me" else "p1"
    assert [x for x in logged if "REFUSED" in x] == [f"federate: REFUSED — {named} does not state that it is a sandbox: "
                                                      f"REGISTRY_ENVIRONMENT in its env file is not set (its registry reads "
                                                      f"production). This step writes into and recreates both frames, so it "
                                                      f"federates only frames whose env file says REGISTRY_ENVIRONMENT=sandbox"]
    assert {d: open(os.path.join(d, ".env.frame-test")).read() for d in (me, peer)} == before, "nothing written"


drv = _load("standup_driver")


def test_the_driver_preflight_names_a_peer_that_states_nothing_and_a_frame_not_stood_up_as_a_sandbox(tmp_path):
    eu = _raw_stack(tmp_path, "eu", EU_SHAPED)
    sbx = _raw_stack(tmp_path, "sbx", ["SPIRE_TRUST_DOMAIN=sbx.invalid", "REGISTRY_ENVIRONMENT=sandbox"])
    got = drv.federate_posture_problems(types.SimpleNamespace(federate_with=[eu, sbx], posture="sandbox", env_label="sandbox"))
    assert len(got) == 1 and got[0].startswith("--federate-with eu: eu does not state that it is a sandbox"), got
    got = drv.federate_posture_problems(types.SimpleNamespace(federate_with=[sbx], posture="production", env_label="production"))
    assert len(got) == 1 and "stood up with --posture production --env-label production" in got[0], got
    got = drv.federate_posture_problems(types.SimpleNamespace(federate_with=[sbx], posture="sandbox", env_label="candidate"))
    assert len(got) == 1 and "--env-label candidate" in got[0], got
    assert drv.federate_posture_problems(types.SimpleNamespace(federate_with=[sbx], posture="sandbox", env_label="sandbox")) == []
    assert drv.federate_posture_problems(types.SimpleNamespace(federate_with=[], posture="production", env_label="prod")) == []
    assert "problems += federate_posture_problems(args)" in inspect.getsource(drv.preflight_problems)


# ── the licence route answers for the frame itself, and one network's genesis at most ───────────────────────────────

def test_a_licence_route_that_answers_for_another_trust_domain_stops_the_step(monkeypatch):
    f = {"name": "x1a", "td": "x1a.invalid", "registry_port": 8815}
    answers = iter([(200, {"trust_domain": "other.invalid", "state": "genesis", "hash": "ab" * 32}),
                    (200, {"state": "genesis", "hash": "ab" * 32}),
                    (200, {"trust_domain": "X1A.invalid", "state": "unlicensed"}),
                    (404, {"detail": "Not Found"})])
    monkeypatch.setattr(fed, "http", lambda *a, **k: next(answers))
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:8815")
    logged = []
    monkeypatch.setattr(fed, "log", logged.append)
    with pytest.raises(SystemExit) as e:
        fed.licence_facts(f)
    assert e.value.code == 2 and logged[-1] == ("federate: REFUSED — x1a's licence route at 127.0.0.1:8815 answers for other.invalid, "
                                                "not for x1a.invalid: the step reads no licence (and no genesis pin) from another registry")
    with pytest.raises(SystemExit):
        fed.licence_facts(f)
    assert "answers for no trust domain, not for x1a.invalid" in logged[-1]
    assert fed.licence_facts(f)["state"] == "unlicensed", "the same name in another case is the same name"
    assert fed.licence_facts(f) == {}, "an image without licences: the frame federates as before"


def test_run_reads_no_licence_and_no_pin_from_a_route_that_answers_for_another_frame(monkeypatch, tmp_path):
    me, alpha, beta, events = _rig(monkeypatch, tmp_path, {"x1a": lambda: UNLICENSED, "alpha": lambda: GENESIS, "beta": lambda: LICENSED})
    monkeypatch.setattr(fed, "licence_facts", _REAL_LICENCE_FACTS)
    routes = {"x1a": {"trust_domain": "x1a.invalid", **UNLICENSED}, "alpha": {"trust_domain": "beta.invalid", **GENESIS}}
    monkeypatch.setattr(fed, "_licence_route", lambda f: routes[f["name"]])
    logged = []
    monkeypatch.setattr(fed, "log", logged.append)
    with pytest.raises(SystemExit) as e:
        fed.run(_args(alpha), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=logged.append)
    assert e.value.code == 2 and events == [], events
    assert any("alpha's licence route" in x and "answers for beta.invalid, not for alpha.invalid" in x for x in logged), logged
    assert "FEDERATION_GENESIS_CERT_HASH" not in fed.read_env(os.path.join(me, ".env.frame-test")), "no pin from it"


@pytest.mark.parametrize("peers, lics", [
    (("beta", "alpha"), {"x1a": UNLICENSED, "alpha": GENESIS, "beta": GENESIS}),
    (("alpha",), {"x1a": GENESIS, "alpha": GENESIS, "beta": LICENSED}),
])
def test_run_refuses_two_frames_that_each_read_as_a_genesis_before_any_write(monkeypatch, tmp_path, peers, lics):
    me, alpha, beta, events = _rig(monkeypatch, tmp_path, {k: (lambda v=v: v) for k, v in lics.items()})
    dirs = {"alpha": alpha, "beta": beta}
    logged = []
    with pytest.raises(SystemExit) as e:
        fed.run(_args(*[dirs[p] for p in peers]), types.SimpleNamespace(stack_dir_host=me), {}, {}, log_fn=logged.append)
    assert e.value.code == 2 and events == [], events
    refused = [x for x in logged if "REFUSED" in x]
    assert len(refused) == 1 and "each read as a network's genesis" in refused[0], logged
    assert all(n in refused[0] for n, lic in lics.items() if lic is GENESIS)


def test_one_genesis_or_none_is_no_refusal():
    assert fed.genesis_count_refusal([("x1a", UNLICENSED), ("alpha", GENESIS), ("beta", LICENSED)]) is None
    assert fed.genesis_count_refusal([("x1a", {}), ("alpha", None)]) is None


# ── each invitation the step or the approver's registry rejects is named, with why ──────────────────────────────────

def test_reject_pending_names_each_invitation_it_rejects_and_why(monkeypatch):
    rows = [{"id": "inv-a", "status": "pending", "initiator_trust_domain": "x1a.invalid", "initiator_name": "x1a"},
            {"id": "inv-b", "status": "pending", "initiator_trust_domain": "X1A.invalid", "initiator_name": "someone\nelse"},
            {"id": "inv-c", "status": "pending", "initiator_trust_domain": "other.invalid", "initiator_name": "o"}]
    posted, logged = [], []

    def fake_http(method, url, body=None, headers=None, timeout=30, form=False):
        if method == "GET":
            return 200, {"invitations": rows}
        posted.append((url.rsplit("/", 2)[-2], body))
        return 200, {"status": "rejected"}
    monkeypatch.setattr(fed, "http", fake_http)
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:9")
    monkeypatch.setattr(fed, "log", logged.append)
    assert fed.reject_pending({"name": "alpha"}, "TOK", "x1a.invalid", "an earlier try left it pending") == ["inv-a", "inv-b"]
    assert posted == [("inv-a", {"reason": "an earlier try left it pending"}), ("inv-b", {"reason": "an earlier try left it pending"})]
    assert logged == ["federate: [alpha] invitation inv-a (sent as x1a) rejected by this step: an earlier try left it pending",
                      "federate: [alpha] invitation inv-b (sent as someone else) rejected by this step: an earlier try left it pending"]


def test_the_approve_names_each_invitation_the_registry_replaced_with_its_recorded_reason(monkeypatch):
    rows = [{"id": "inv-old", "status": "pending", "initiator_trust_domain": "kit.invalid", "initiator_name": "kit"},
            {"id": "inv-done", "status": "pending", "initiator_trust_domain": "kit.invalid", "initiator_name": "kit"}]
    reason = "replaced by invitation inv-new: this registry's admin sent a new invitation for kit.invalid"
    reads = {"inv-old": {"id": "inv-old", "status": "rejected", "rejection_reason": reason},
             "inv-done": {"id": "inv-done", "status": "completed", "rejection_reason": None}}
    logged = []

    def fake_http(method, url, body=None, headers=None, timeout=30, form=False):
        if method == "GET" and "status=pending" in url:
            return 200, {"invitations": rows}
        if method == "GET":
            return 200, reads.get(url.rsplit("/", 1)[-1], {})
        if url.endswith("/api/v1/federation/frame-invitations"):
            return 201, {"id": "inv-new"}
        if url.endswith("/approve"):
            return 200, {"status": "completed", "peer_registry_id": 3}
        return 200, {}
    monkeypatch.setattr(fed, "http", fake_http)
    monkeypatch.setattr(fed, "completed_invitation_for", lambda approver, tok, td: None)
    monkeypatch.setattr(fed, "base", lambda f: "http://127.0.0.1:9")
    monkeypatch.setattr(fed, "log", logged.append)
    peer = {"td": "kit.invalid", "bundle_url": "https://kit-spire-server:8443/", "fed_url": "https://kit-registry:8443/",
            "es_public_url": "https://kit-es.invalid", "name": "kit", "admin_email": "admin@kit.invalid"}
    fed.ensure_approved({"name": "sbxa"}, "TOK", peer, "notes")
    assert f"federate: [sbxa] invitation inv-old (sent as kit) rejected by the registry: {reason}" in logged, logged
    assert ("federate: [sbxa] invitation inv-done (sent as kit) was pending before invitation inv-new and now reads completed: "
            "left as it is") in logged, logged


# ── a teardown keeps this host's nginx valid: every container on the net, no named pem deleted, nginx -t around it ──

def test_the_net_members_are_every_container_running_or_stopped(monkeypatch):
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        return types.SimpleNamespace(returncode=0, stdout="x1a-spire-server\nx1b-spire-server\n", stderr="")
    monkeypatch.setattr(sc.subprocess, "run", run)
    assert sc.net_member_names("x1-identity") == ["x1a-spire-server", "x1b-spire-server"]
    assert seen == [["docker", "ps", "-a", "--filter", "network=x1-identity", "--format", "{{.Names}}"]]


def test_a_stopped_sibling_on_the_net_keeps_the_roots_it_needs(monkeypatch, tmp_path):
    m, own, sbx, _ = _manifest(tmp_path)
    with open(own, "a") as fh:
        fh.write("/etc/nginx/x1b-spire-bundle.pem\n")
    monkeypatch.setattr(sc, "federated_bundle_for_net", lambda m_, net: (own, "p") if net == "x1-identity" else (sbx, "q"))
    # docker ps -a lists x1b's server although it is stopped (docker network inspect lists running containers only)
    monkeypatch.setattr(sc.subprocess, "run", lambda argv, **kw: types.SimpleNamespace(
        returncode=0, stdout="x1a-spire-server\nx1b-spire-server\n" if argv[:3] == ["docker", "ps", "-a"] else "", stderr=""))
    assert sc.plan_unjoin(m, "x1a", "x1-identity") == {sbx: ["/etc/nginx/x1a-spire-bundle.pem"]}


def test_a_net_whose_containers_cannot_be_listed_plans_nothing_and_the_teardown_keeps_the_lines(monkeypatch, tmp_path):
    m, own, sbx, _ = _manifest(tmp_path)
    monkeypatch.setattr(sc, "federated_bundle_for_net", lambda m_, net: (own, "p") if net == "x1-identity" else (sbx, "q"))
    monkeypatch.setattr(sc.subprocess, "run", lambda argv, **kw: types.SimpleNamespace(returncode=1, stdout="", stderr="daemon down"))
    with pytest.raises(SystemExit, match="the containers on x1-identity could not be listed"):
        sc.plan_unjoin(m, "x1a", "x1-identity")


def _nets_file(tmp_path):
    f = tmp_path / "identity-nets"
    f.write_text("x1-identity\nother-identity\n")
    return {"identity_nets": str(f)}, f


def test_an_identity_net_with_a_stopped_container_keeps_its_opt_in_line(monkeypatch, tmp_path):
    m, f = _nets_file(tmp_path)
    monkeypatch.setattr(sc.subprocess, "run", lambda argv, **kw: types.SimpleNamespace(
        returncode=0, stdout="x1b-spire-server\n" if argv[:3] == ["docker", "ps", "-a"] else "", stderr=""))
    logged = []
    assert sc.unwire_identity_net(m, "x1-identity", log=logged.append) is None
    assert f.read_text() == "x1-identity\nother-identity\n" and "running or stopped" in logged[-1], logged


def test_an_identity_net_whose_containers_cannot_be_listed_keeps_its_opt_in_line(monkeypatch, tmp_path):
    m, f = _nets_file(tmp_path)
    monkeypatch.setattr(sc.subprocess, "run", lambda argv, **kw: types.SimpleNamespace(returncode=1, stdout="", stderr="daemon down"))
    logged = []
    assert sc.unwire_identity_net(m, "x1-identity", log=logged.append) is None
    assert f.read_text() == "x1-identity\nother-identity\n" and logged[-1].endswith("the opt-in line of identity net x1-identity stays")


def test_an_identity_net_with_no_container_left_loses_only_its_own_line(monkeypatch, tmp_path):
    m, f = _nets_file(tmp_path)
    monkeypatch.setattr(sc.subprocess, "run", lambda argv, **kw: types.SimpleNamespace(returncode=0, stdout="", stderr=""))
    assert sc.unwire_identity_net(m, "x1-identity", log=lambda s: None) == 1
    assert f.read_text() == "other-identity\n"


def test_both_teardown_steps_ask_the_same_question_of_the_identity_net():
    assert 'done["identity_net_line_removed"] = unwire_identity_net(m, f["identity_net"], log=log)' in inspect.getsource(sc.unwire_bundle)
    src = open(os.path.join(DRIVER_DIR, "sidecars.py")).read()
    assert 'unwire_identity_net(m, cmd[1], log=print)' in src and '"{{len .Containers}}"' not in src


def _teardown_rig(tmp_path, monkeypatch, docker_ps_rc=0):
    m, own, sbx, prod = _manifest(tmp_path)
    frames, nets = tmp_path / "frames.list", tmp_path / "identity-nets"
    frames.write_text("/etc/nginx/x1a-spire-bundle.pem x1a-spire-server\n/etc/nginx/alpha-spire-bundle.pem alpha-spire-server\n")
    nets.write_text("x1-identity\n")
    m["bundles"].update({"frames_list": str(frames), "refresh": "/bin/true"})
    m["identity_nets"] = str(nets)
    monkeypatch.setattr(sc, "federated_bundle_for_net", lambda m_, net: (own, "/etc/nginx/x1-identity-federated-spire-bundle.pem")
                        if net == "x1-identity" else (sbx, "/etc/nginx/sbx-federated-spire-bundle.pem"))
    monkeypatch.setattr(sc, "FRAME_SPIRE_BUNDLE_LOCK", str(tmp_path / "bundle.lock"))
    monkeypatch.setattr(sc, "BUNDLE_LOCK_WAIT_S", 0.6)
    monkeypatch.setattr(sc.subprocess, "run", lambda argv, **kw: types.SimpleNamespace(
        returncode=docker_ps_rc if argv[:3] == ["docker", "ps", "-a"] else 0,
        stdout="x1a-spire-server\nx1a-registry\n" if argv[:3] == ["docker", "ps", "-a"] and not docker_ps_rc else "", stderr=""))
    files = {n: p for n, p in (("frames", str(frames)), ("own", own), ("sbx", sbx), ("prod", prod), ("nets", str(nets)),
                                ("lists", m["bundles"]["federated_lists"]))}
    return m, files


def _texts(files):
    return {n: open(p).read() for n, p in files.items()}


def test_the_bundle_step_takes_back_the_joined_lines_and_its_own_and_hands_its_files_on(monkeypatch, tmp_path):
    m, files = _teardown_rig(tmp_path, monkeypatch)
    done = {}
    bundle_files, refresh = sc.unwire_bundle(m, {"name": "x1a", "identity_net": "x1-identity"}, done, log=lambda s: None)
    t = _texts(files)
    assert "x1a" not in t["sbx"] and t["own"] == "" and "x1a" not in t["frames"] and files["own"] not in t["lists"]
    assert "x1a" in t["prod"], "the production network's list is never touched"
    assert bundle_files == ["/etc/nginx/x1a-spire-bundle.pem", files["own"], "/etc/nginx/x1-identity-federated-spire-bundle.pem"]
    assert refresh is True and done["identity_net_line_removed"] is None and "bundle_lines_kept" not in done


def test_a_busy_lock_keeps_every_list_as_it_was_and_the_teardown_goes_on(monkeypatch, tmp_path):
    import fcntl
    m, files = _teardown_rig(tmp_path, monkeypatch)
    before = _texts(files)
    fd = os.open(sc.FRAME_SPIRE_BUNDLE_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        done = {}
        assert sc.unwire_bundle(m, {"name": "x1a", "identity_net": "x1-identity"}, done, log=lambda s: None) == ([], False)
    finally:
        os.close(fd)
    assert _texts(files) == before
    assert "nothing written" in done["bundle_lines_kept"] and f"held by pid {os.getpid()} (" in done["bundle_lines_kept"]
    assert "identity_net_line_removed" in done, "the step goes on past the lists"


def test_a_net_that_cannot_be_listed_keeps_the_joined_lines_and_the_frame_still_leaves_its_own(monkeypatch, tmp_path):
    m, files = _teardown_rig(tmp_path, monkeypatch, docker_ps_rc=1)
    before = _texts(files)
    done = {}
    bundle_files, refresh = sc.unwire_bundle(m, {"name": "x1a", "identity_net": "x1-identity"}, done, log=lambda s: None)
    t = _texts(files)
    assert t["sbx"] == before["sbx"] and "could not be listed" in done["joined_lines_kept"] and refresh is False
    assert "x1a" not in t["frames"] and "/etc/nginx/x1a-spire-bundle.pem" not in t["own"]
    assert bundle_files == ["/etc/nginx/x1a-spire-bundle.pem"] and t["nets"] == before["nets"]


def _nginx(monkeypatch, *results):
    seq = list(results)
    calls = []

    def nginx_test():
        calls.append(1)
        ok = seq.pop(0) if seq else True
        return ok, "" if ok else "nginx: [emerg] cannot load certificate"
    monkeypatch.setattr(sc, "nginx_test", nginx_test)
    return calls


def _files(tmp_path, *names):
    out = []
    for n in names:
        p = tmp_path / n
        p.write_text(f"-----BEGIN CERTIFICATE-----\n{n}\n-----END CERTIFICATE-----\n")
        p.chmod(0o664)          # a mode no usual umask leaves as it is
        out.append(str(p))
    return out


def test_a_pem_an_enabled_vhost_still_names_is_kept_and_an_unnamed_one_goes(monkeypatch, tmp_path):
    monkeypatch.setattr(sc, "FRAME_SPIRE_BUNDLE_LOCK", str(tmp_path / "bundle.lock"))
    named, free = _files(tmp_path, "net-federated.pem", "x1a.pem")
    enabled = tmp_path / "sites-enabled"
    enabled.mkdir()
    (enabled / "x1b-es.conf").write_text(f"ssl_client_certificate {named};\n")
    calls, logged = _nginx(monkeypatch, True, True), []
    assert sc.remove_bundle_files([named, free, str(tmp_path / "gone.pem")], log=logged.append, enabled_dir=str(enabled)) == [free]
    assert os.path.exists(named) and not os.path.exists(free) and len(calls) == 2, "nginx -t before and after"
    assert any(f"{named} is still named by" in x and "x1b-es.conf" in x for x in logged), logged


def test_files_whose_removal_fails_nginx_are_put_back(monkeypatch, tmp_path):
    monkeypatch.setattr(sc, "FRAME_SPIRE_BUNDLE_LOCK", str(tmp_path / "bundle.lock"))
    (pem,) = _files(tmp_path, "net-federated.pem")
    pem_text = open(pem).read()
    enabled = tmp_path / "sites-enabled"
    enabled.mkdir()
    calls = _nginx(monkeypatch, True, False, True)
    with pytest.raises(SystemExit, match="put back, nginx -t now passes"):
        sc.remove_bundle_files([pem], log=lambda s: None, enabled_dir=str(enabled))
    assert open(pem).read() == pem_text and (os.stat(pem).st_mode & 0o777) == 0o664 and len(calls) == 3


@pytest.mark.parametrize("before", [False, None])
def test_a_host_whose_nginx_fails_before_or_cannot_run_keeps_every_file(monkeypatch, tmp_path, before):
    monkeypatch.setattr(sc, "FRAME_SPIRE_BUNDLE_LOCK", str(tmp_path / "bundle.lock"))
    (pem,) = _files(tmp_path, "net-federated.pem")
    _nginx(monkeypatch, before)
    logged = []
    assert sc.remove_bundle_files([pem], log=logged.append, enabled_dir=str(tmp_path)) == []
    assert os.path.exists(pem) and "kept" in logged[-1], logged


def test_vhosts_that_cannot_be_read_keep_the_file(monkeypatch, tmp_path):
    monkeypatch.setattr(sc, "FRAME_SPIRE_BUNDLE_LOCK", str(tmp_path / "bundle.lock"))
    (pem,) = _files(tmp_path, "net-federated.pem")
    _nginx(monkeypatch, True, True)
    logged = []
    assert sc.remove_bundle_files([pem], log=logged.append, enabled_dir=str(tmp_path / "no-such-dir")) == []
    assert os.path.exists(pem) and "could not all be read" in logged[-1], logged


def test_the_teardown_removes_the_files_only_after_the_vhosts_that_name_them(tmp_path):
    assert ('bundle_files = unregister_bundle(m, f["name"], f["identity_net"], log=log, remove_files=False)'
            in inspect.getsource(sc.unwire_bundle))
    src = inspect.getsource(sc.unwire)
    assert src.index("os.remove(p); removed_vh += 1") < src.index("remove_bundle_files(bundle_files, log=log)")


def test_unregister_bundle_hands_its_files_back_instead_of_deleting_them(monkeypatch, tmp_path):
    monkeypatch.setattr(sc, "FRAME_SPIRE_BUNDLE_LOCK", str(tmp_path / "bundle.lock"))
    frames, fedl, net_list, net_pem = (tmp_path / n for n in ("frames.list", "federated.list", "net.list", "net.pem"))
    pem = "/etc/nginx/zzlastonnet-spire-bundle.pem"
    frames.write_text(f"{pem} zzlastonnet-spire-server\n")
    net_list.write_text(f"{pem}\n")
    net_pem.write_text("PEM\n")
    fedl.write_text(f"{net_list} {net_pem}\n")
    m = {"bundles": {"frames_list": str(frames), "federated_lists": str(fedl), "refresh": "/bin/true",
                     "federated_by_net": {"zznet": {"list": str(net_list), "pem": str(net_pem)}}}}
    monkeypatch.setattr(sc, "nginx_test", lambda: pytest.fail("nothing is removed here, so nothing is tested"))
    files = sc.unregister_bundle(m, "zzlastonnet", "zznet", log=lambda s: None, remove_files=False)
    assert files == [pem, str(net_list), str(net_pem)] and net_pem.exists() and net_list.exists()
    assert frames.read_text() == "" and net_list.read_text() == "" and fedl.read_text() == ""


# ── bundle lists: written whole, under the lock or not at all, all lines or none ────────────────────────────────────

def test_a_list_is_replaced_whole_so_a_reader_never_sees_it_half_written(tmp_path):
    lst = tmp_path / "frames.list"
    lst.write_text("/etc/nginx/a.pem a-spire-server\n")
    lst.chmod(0o600)
    with open(lst) as reader:              # a refresh that opened the list a moment earlier
        assert sc._append_line(str(lst), "/etc/nginx/b.pem b-spire-server") is True
        assert reader.read() == "/etc/nginx/a.pem a-spire-server\n", "the reader still reads the whole old list"
    assert lst.read_text() == "/etc/nginx/a.pem a-spire-server\n/etc/nginx/b.pem b-spire-server\n"
    assert (os.stat(lst).st_mode & 0o777) == 0o600, "an existing list keeps its mode"
    assert sc._remove_lines(str(lst), lambda l: l.startswith("/etc/nginx/a.pem")) == 1
    assert lst.read_text() == "/etc/nginx/b.pem b-spire-server\n" and (os.stat(lst).st_mode & 0o777) == 0o600
    new = tmp_path / "sub" / "new.list"
    assert sc._append_line(str(new), "x") is True and (os.stat(new).st_mode & 0o777) == 0o640
    assert sorted(os.listdir(tmp_path)) == ["frames.list", "sub"], "no temp file left behind"


def test_a_second_line_that_fails_takes_the_first_back(monkeypatch, tmp_path):
    first, second = tmp_path / "a.list", tmp_path / "b.list"
    first.write_text("old\n")
    real = sc._write_atomic

    def write(path, text, mode=0o640):
        if path == str(second):
            raise OSError("disk full")
        return real(path, text, mode)
    monkeypatch.setattr(sc, "_write_atomic", write)
    with pytest.raises(OSError, match="disk full"):
        sc.append_lines([(str(first), "line-1"), (str(second), "line-2")], log=lambda s: None)
    assert first.read_text() == "old\n" and not second.exists()
    assert sc.append_lines([(str(first), "old"), (str(first), "line-1")], log=lambda s: None) == [(str(first), "line-1")]


def _held_lock(tmp_path, monkeypatch):
    lock = tmp_path / "bundle.lock"
    monkeypatch.setattr(sc, "FRAME_SPIRE_BUNDLE_LOCK", str(lock))
    monkeypatch.setattr(sc, "BUNDLE_LOCK_WAIT_S", 0.6)
    fd = os.open(str(lock), os.O_RDWR | os.O_CREAT, 0o600)
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def test_no_lock_no_list_written_and_the_sentence_names_the_holder(monkeypatch, tmp_path):
    frames, fedl, net_list = tmp_path / "frames.list", tmp_path / "federated.list", tmp_path / "net.list"
    frames.write_text("/etc/nginx/zzheld-spire-bundle.pem zzheld-spire-server\n/etc/nginx/o.pem o-spire-server\n")
    net_list.write_text("/etc/nginx/zzheld-spire-bundle.pem\n/etc/nginx/o.pem\n")
    fedl.write_text(f"{net_list} {tmp_path / 'net.pem'}\n")
    m = {"bundles": {"frames_list": str(frames), "federated_lists": str(fedl), "refresh": "/bin/true",
                     "federated_by_net": {"zznet": {"list": str(net_list), "pem": str(tmp_path / "net.pem")}}}}
    before = (frames.read_text(), net_list.read_text(), fedl.read_text())
    fd = _held_lock(tmp_path, monkeypatch)
    try:
        for call in (lambda: sc.unregister_bundle(m, "zzheld", "zznet", log=lambda s: None),
                     lambda: sc.register_bundle(m, "zznew", "zznet", log=lambda s: None)):
            with pytest.raises(SystemExit) as e:
                call()
            assert "nothing written" in str(e.value) and f"held by pid {os.getpid()} (" in str(e.value), e.value
        assert (frames.read_text(), net_list.read_text(), fedl.read_text()) == before
        (pem,) = _files(tmp_path, "zzheld.pem")
        monkeypatch.setattr(sc, "nginx_test", lambda: (True, ""))
        logged = []
        assert sc.remove_bundle_files([pem], log=logged.append, enabled_dir=str(tmp_path / "none")) == []
        assert os.path.exists(pem) and "nothing written" in logged[-1], logged
    finally:
        os.close(fd)


def test_the_federate_step_writes_no_bundle_line_without_the_lock(monkeypatch, tmp_path):
    lists, *_ = _host(tmp_path)
    cas = {"x1a": "/etc/nginx/x1-identity-federated-spire-bundle.pem", "alpha": "/etc/nginx/sbx-federated-spire-bundle.pem"}
    monkeypatch.setattr(fed, "store_client_ca", lambda f, enabled_dir=None: cas[f["name"]])
    monkeypatch.setattr(fed.subprocess, "run", lambda *a, **k: pytest.fail("no refresh after a refusal"))
    appended, logged = [], []
    m = {"bundles": {"federated_lists": lists, "refresh": "/usr/local/bin/frame-spire-bundle.sh"}}
    with pytest.raises(SystemExit) as e:
        fed.wire_bundle_lists(NEW, ALPHA, _fake_sc(tmp_path, appended, gets_lock=False), m, log_fn=logged.append,
                              verifies=lambda f, ca: True, exists=lambda p: True)
    assert e.value.code == 2 and appended == []
    assert logged[-1] == "federate: REFUSED — sidecars: the bundle lines of x1a and alpha: nothing written", logged
