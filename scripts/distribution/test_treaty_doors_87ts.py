"""87-TS: the doors check against scripted answers. No docker, no network: `call` and `exec_fn` are fakes. The controls are the order's: a route
answering though it is not on the list must read FAILED, a listed route that the treaty's gate refuses must read FAILED, a call that did not
complete must never read as a pass."""
import json

import pytest

import treaty_doors as td
from treaty_walk import Refused

TREATY_403 = '{"error":{"detail":"sandbox-a.theprotocol.cloud is a frame of a partner root: on this registry\'s federation lane a partner reaches only ..."}}'
TEG_403 = '{"detail": "sandbox-a.theprotocol.cloud is a frame of a partner root: on this TEG it may call GET /api/v1/admin/fx/reserve only; nothing was run"}'
GW_404 = '{"error":"Only federation endpoints are served via mTLS proxy"}'
TLS_400 = "<html><head><title>400 The SSL certificate error</title></head></html>"


def scripted(table, default=(403, TREATY_403)):
    def call(caller, base, calls, headers=None):
        return [list(table.get((base, m, p), default)) for m, p in calls]
    return call


# -- the judgement ---------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("is_open,status,text,verdict", [
    (False, 403, TREATY_403, td.REFUSED),
    (False, 403, TEG_403, td.REFUSED),
    (False, 404, GW_404, td.CLOSED_GATEWAY),
    (False, 404, '{"error":"Use /api/v1/ endpoints"}', td.CLOSED_GATEWAY),
    (False, 400, TLS_400, td.CLOSED_TLS),
    (False, 200, '{"status":"healthy"}', td.FAILED),               # off the list and it answered
    (False, 401, '{"detail":"X-Federation-License header required"}', td.FAILED),
    (False, 404, '{"detail":"Not Found"}', td.FAILED),             # a route's own 404 is an answer, not a refusal
    (True, 200, "{}", td.OPEN_OK),
    (True, 422, "{}", td.OPEN_OK),                                  # a made-up body: the route answered, the lane is open there
    (True, 403, '{"code":"card_malformed","detail":"the card is not a home-signed developer card"}', td.OPEN_OK),   # the route's own 403
    (True, 403, TREATY_403, td.FAILED),                             # the treaty's gate refused a listed route
    (True, 403, TEG_403, td.FAILED),
    (False, "ERR", "ConnectError: boom", td.NOT_MEASURED),
    (True, "ERR", "ConnectError: boom", td.NOT_MEASURED),
])
def test_judge(is_open, status, text, verdict):
    assert td.judge(is_open, status, text)[0] == verdict


def test_a_403_that_does_not_name_a_partner_root_is_still_a_refusal_but_says_so():
    v, why = td.judge(False, 403, '{"detail":"nope"}')
    assert v == td.REFUSED and "do not name a partner root" in why


# -- the control the order names: a route answering though not on the list -------------------------------------------------------------------
def test_control_a_route_answering_though_not_on_the_list_is_failed():
    doors = [("GET", "/api/v1/federation/a", False), ("GET", "/api/v1/federation/b", False)]
    call = scripted({("https://x", "GET", "/api/v1/federation/b"): (200, "{}")})
    res = td.run_lane("registry", "c", "https://x", doors, call=call)
    assert [r["verdict"] for r in res] == [td.REFUSED, td.FAILED]
    assert "must refuse" in res[1]["why"] and "200" in res[1]["why"]


def test_control_the_same_route_read_as_listed_passes_so_the_control_measures_the_list():
    doors = [("GET", "/api/v1/federation/b", True)]
    call = scripted({("https://x", "GET", "/api/v1/federation/b"): (200, "{}")})
    assert td.run_lane("registry", "c", "https://x", doors, call=call)[0]["verdict"] == td.OPEN_OK


def test_a_door_that_answers_on_purpose_needs_its_reason_and_is_named_in_the_report():
    doors = [("GET", "/health", False)]
    call = scripted({("https://x", "GET", "/health"): (200, "{}")})
    allowed = {("ledger", "GET", "/health"): {"reason": "the kit's own Prometheus scrapes it"}}
    res = td.run_lane("ledger", "c", "https://x", doors, allowed=allowed, call=call)
    assert res[0]["verdict"] == td.ALLOWED and "Prometheus" in res[0]["why"]
    assert td.run_lane("registry", "c", "https://x", doors, allowed=allowed, call=call)[0]["verdict"] == td.FAILED      # another lane: not allowed
    with pytest.raises(ValueError):
        import tempfile, os
        p = os.path.join(tempfile.mkdtemp(), "a.json")
        json.dump([{"lane": "ledger", "method": "GET", "path": "/health", "reason": ""}], open(p, "w"))
        td.load_allowed(p)


# -- NOT MEASURED is never a pass ------------------------------------------------------------------------------------------------------------
def _dirs(results):
    return [{"caller": "a", "answers": "b", "modes": {}, "results": results}]


def _r(verdict, lane="registry"):
    return {"lane": lane, "method": "GET", "path": "/x", "listed": False, "status": 200, "words": "", "verdict": verdict, "why": "w"}


def test_exit_code_is_zero_only_when_nothing_failed_nothing_is_unmeasured_and_a_listed_route_answered():
    assert td.exit_code(_dirs([_r(td.OPEN_OK), _r(td.REFUSED)])) == 0
    assert td.exit_code(_dirs([_r(td.OPEN_OK), _r(td.FAILED)])) == 1
    assert td.exit_code(_dirs([_r(td.OPEN_OK), _r(td.NOT_MEASURED)])) == 1
    assert td.exit_code(_dirs([_r(td.REFUSED)])) == 1               # no listed route answered: no refusal proves the lane was reachable
    assert td.exit_code([]) == 1


def test_a_lane_that_cannot_be_reached_is_not_measured_per_door():
    doors = [("GET", "/a", False), ("GET", "/b", True)]
    def dead(caller, base, calls, headers=None):
        return [["ERR", "ConnectError: no route to host"]] * len(calls)
    res = td.run_lane("ledger", "c", "https://x", doors, call=dead)
    assert [r["verdict"] for r in res] == [td.NOT_MEASURED, td.NOT_MEASURED]
    assert td.exit_code(_dirs(res)) == 1


def test_the_report_counts_first_then_every_failure_with_its_expected_and_got():
    text = td.render(_dirs([_r(td.OPEN_OK), _r(td.REFUSED), _r(td.FAILED)]))
    first = text.splitlines()[0]
    assert first.startswith("THE DOORS: 3 calls") and "1 FAILED" in first and "0 NOT MEASURED" in first
    assert "FAILED: a -> b registry lane GET /x: w" in text


# -- one direction, end to end with fakes ----------------------------------------------------------------------------------------------------
TABLES = {
    "registry": {"doors": [["GET", "/api/v1/federation/agent-cards", ["require_peer_registry_identity"], False],
                           ["POST", "/api/v1/federation/audit-read", ["require_peer_registry_identity"], True]],
                 "listed": [["GET", "/.well-known/registry-card.json"], ["POST", "/api/v1/federation/audit-read"]],
                 "modes": {"guild": "off", "a2a": "on"}},
    "teg": {"routes": [["GET", "/api/v1/admin/fx/reserve"], ["GET", "/api/v1/admin/all-agent-balances"], ["POST", "/api/v1/cross-teg/lock"], ["GET", "/health"]],
            "listed": [["GET", "/api/v1/admin/fx/reserve"]]},
    "es": {"routes": [["GET", "/api/v1/events/"]], "listed": []},
}


def fake_exec(container, code, args=(), stdin=None, timeout=300):
    if code is td.TD_CODE:
        return ["spiffe://nt261219x91a.theprotocol.cloud/service/nt261219x91a-registry"]
    return TABLES["registry" if container.endswith("-registry") else "teg" if container.endswith("-teg") else "es"]


def test_run_direction_calls_each_lane_with_the_callers_certificate_and_the_answering_networks_own_tables():
    seen = []
    base = "https://sandbox-a.theprotocol.cloud:8443"
    table = {
        (base, "GET", "/.well-known/registry-card.json"): (200, "{}"),
        (base, "POST", "/api/v1/federation/audit-read"): (403, '{"code":"card_malformed"}'),
        (base, "GET", "/api/v1/federation/agent-cards"): (403, TREATY_403),
        (base, "POST", "/api/v1/cross-teg/lock"): (403, TEG_403),
        ("https://sbx-alpha-nginx-teg:8443", "GET", "/api/v1/admin/fx/reserve"): (200, "{}"),
        ("https://sbx-alpha-nginx-teg:8443", "GET", "/health"): (200, "{}"),                                 # the finding of 09:05Z
        ("https://sbx-alpha-nginx-event-store:8443", "GET", "/api/v1/events/"): (400, TLS_400),
    }
    inner = scripted(table, default=(403, TEG_403))

    def call(caller, b, calls, headers=None):
        seen.append((caller, b, len(calls)))
        return inner(caller, b, calls, headers)

    fetch = lambda url: json.dumps({"identity": {"federation_base_url": base}})
    d = td.run_direction("nt261219x91a", "sbx-alpha", "https://sandbox-a.theprotocol.cloud", exec_fn=fake_exec, call=call, fetch=fetch, baseline_fn=lambda m, p: None)
    assert d["modes"] == {"guild": "off", "a2a": "on"} and d["caller"] == "nt261219x91a" and d["answers"] == "sbx-alpha"
    assert [(c, b) for c, b, _n in seen] == [("nt261219x91a-registry", base), ("nt261219x91a-registry", base),                 # the registry's doors, then the ledger's behind it
                                             ("nt261219x91a-registry", "https://sbx-alpha-nginx-teg:8443"),
                                             ("nt261219x91a-registry", "https://sbx-alpha-nginx-event-store:8443")]
    by = {(r["lane"], r["method"], r["path"]): r for r in d["results"]}
    assert by[("registry", "GET", "/.well-known/registry-card.json")]["verdict"] == td.OPEN_OK          # added from the list
    assert by[("registry", "POST", "/api/v1/federation/audit-read")]["verdict"] == td.OPEN_OK           # the route's own 403
    assert by[("registry", "GET", "/api/v1/federation/agent-cards")]["verdict"] == td.REFUSED
    assert by[("registry", "POST", "/api/v1/cross-teg/lock")]["verdict"] == td.REFUSED                  # the ledger's routes behind the registry gateway
    assert ("registry", "GET", "/api/v1/admin/all-agent-balances") not in by                            # only the cross-teg location is reachable there
    assert by[("ledger", "GET", "/api/v1/admin/fx/reserve")]["verdict"] == td.OPEN_OK
    assert by[("ledger", "GET", "/health")]["verdict"] == td.FAILED                                     # off the list and answering
    assert by[("store", "GET", "/api/v1/events/")]["verdict"] == td.CLOSED_TLS
    assert td.exit_code([d]) == 1 and "FAILED" in td.render([d])


def test_a_card_without_a_federation_base_url_is_not_measured_for_the_registry_lane():
    fetch = lambda url: json.dumps({"identity": {}})
    d = td.run_direction("a", "b", "https://b.example", exec_fn=fake_exec, call=scripted({}), fetch=fetch)
    reg = [r for r in d["results"] if r["lane"] == "registry"]
    assert len(reg) == 1 and reg[0]["verdict"] == td.NOT_MEASURED


# -- guards ----------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["eu-registry", "asia-registry", "amsterdam-registry", "theprotocol-registry", "frame-b-registry", ""])
def test_a_production_or_unknown_container_is_refused_before_any_call(name):
    with pytest.raises(Refused):
        td.refuse_unless_sandbox(name)
    with pytest.raises(Refused):
        td.exec_py(name, "print(1)")


@pytest.mark.parametrize("name", ["sbx-alpha-registry", "nt261219x91a-registry", "nt261219x91a-nginx-teg", "sbx-beta-teg"])
def test_a_sandbox_container_is_accepted(name):
    td.refuse_unless_sandbox(name)


def test_exec_py_sends_the_code_as_an_environment_value_and_never_writes_into_the_container(monkeypatch):
    got = {}

    class R:
        returncode, stdout, stderr = 0, '{"ok": 1}\n', ""

    def fake_run(cmd, **kw):
        got["cmd"], got["kw"] = cmd, kw
        return R()

    monkeypatch.setattr(td.subprocess, "run", fake_run)
    assert td.exec_py("sbx-alpha-registry", "print(1)", args=("a",), stdin="{}") == {"ok": 1}
    cmd = got["cmd"]
    assert cmd[:3] == ["docker", "exec", "-i"] and "cp" not in cmd and any(c.startswith("TS_CODE=") for c in cmd) and cmd[-1] == "a"
    assert got["kw"]["input"] == "{}"


# -- the doors a partner is NOT supposed to be stopped at by the route's own check: the baseline of a caller without any certificate -----------------
LANE_401 = '{"error":{"detail":"Not authenticated","type":"unauthorized"},"detail":"Not authenticated","status":401}'
ME = "spiffe://nt261219x91a.theprotocol.cloud/service/nt261219x91a-registry"


def _base(table):
    return lambda m, p: table.get((m, p))


def _judge_off_list(status, text, base, caller_id=ME):
    return td.judge_door("registry", "GET", "/api/v1/x", False, status, text, {}, baseline=base, caller_id=caller_id)


def test_a_route_that_answers_a_partner_as_it_answers_anyone_is_not_failed_and_is_counted_apart():
    v, why = _judge_off_list(401, LANE_401, _base({("GET", "/api/v1/x"): (401, LANE_401)}))
    assert v == td.SAME_AS_ANYONE and "same fields and words" in why
    d = [{"caller": "a", "answers": "b", "modes": {}, "results": [{"lane": "registry", "method": "GET", "path": "/api/v1/federation/info", "listed": False, "status": 200,
                                                                    "words": "{}", "verdict": td.SAME_AS_ANYONE, "why": "w"}, _r(td.OPEN_OK)]}]
    text = td.render(d)
    assert "1 answering a partner exactly as they answer anyone" in text.splitlines()[0] and "GET /api/v1/federation/info" in text
    assert td.exit_code(d) == 0


def test_control_the_certificate_changing_the_answer_is_failed_by_status_by_fields_and_by_words():
    assert _judge_off_list(200, '{"a":1}', _base({("GET", "/api/v1/x"): (401, LANE_401)}))[0] == td.FAILED                     # more with the certificate
    v, why = _judge_off_list(200, '{"a":1,"secret":2}', _base({("GET", "/api/v1/x"): (200, '{"a":1}')}))
    assert v == td.FAILED and "extra fields ['secret']" in why
    lane = '{"error":{"detail":"X-Federation-License header required"},"detail":"X-Federation-License header required"}'
    pub = '{"error":{"detail":"the operator lane is served only through this frame\'s terminator"},"detail":"the operator lane is served only through this frame\'s terminator"}'
    v, why = _judge_off_list(401, lane, _base({("GET", "/api/v1/x"): (401, pub)}))                  # operator-self: the same status and fields, other WORDS
    assert v == td.FAILED and "X-Federation-License header required" in why


def test_authenticated_by_may_carry_only_the_callers_own_name():
    pub = '{"status":"healthy","components":{"database":"healthy"}}'
    assert _judge_off_list(200, '{"status":"healthy","components":{"database":"healthy"},"authenticated_by":"%s"}' % ME, _base({("GET", "/api/v1/x"): (200, pub)}))[0] == td.SAME_AS_ANYONE
    v, why = _judge_off_list(200, '{"status":"healthy","components":{"database":"healthy"},"authenticated_by":"spiffe://other/x"}', _base({("GET", "/api/v1/x"): (200, pub)}))
    assert v == td.FAILED and "not the caller's own name" in why
    assert _judge_off_list(200, '{"status":"healthy","components":{"database":"healthy"},"authenticated_by":"%s"}' % ME, _base({("GET", "/api/v1/x"): (200, pub)}),
                           caller_id="")[0] == td.FAILED                                               # the caller's name could not be read: never passed


def test_a_baseline_that_could_not_be_read_is_not_measured_and_a_refusal_never_asks_for_one():
    assert _judge_off_list(200, "{}", _base({}))[0] == td.NOT_MEASURED
    asked = []
    v, _ = td.judge_door("registry", "GET", "/p", False, 403, TREATY_403, {}, baseline=lambda m, p: asked.append(p))
    assert v == td.REFUSED and asked == []
    v, _ = td.judge_door("ledger", "GET", "/health", False, 200, "{}", {}, baseline=None)
    assert v == td.FAILED                                                                              # the ledger has no public host: it stays red


def test_text_answers_are_compared_as_text_and_lists_by_their_fields():
    assert _judge_off_list(200, "<html>a</html>", _base({("GET", "/api/v1/x"): (200, "<html>a</html>")}))[0] == td.SAME_AS_ANYONE
    assert _judge_off_list(200, "<html>a</html>", _base({("GET", "/api/v1/x"): (200, "<html>b</html>")}))[0] == td.FAILED
    assert _judge_off_list(200, '[{"id":1,"name":"x"}]', _base({("GET", "/api/v1/x"): (200, '[{"id":2,"name":"y"}]')}))[0] == td.SAME_AS_ANYONE


def test_a_known_cause_is_named_beside_a_failure_and_only_then():
    doors = [("GET", "/api/v1/federation/operator-self/logs", False), ("GET", "/api/v1/ok", False)]
    call = scripted({("https://x", "GET", "/api/v1/federation/operator-self/logs"): (401, LANE_401), ("https://x", "GET", "/api/v1/ok"): (403, TREATY_403)})
    causes = {("registry", "GET", "/api/v1/federation/operator-self/logs"): "fixed in V0688 by order 87-TS (the guard meets the treaty first)",
              ("registry", "GET", "/api/v1/ok"): "this one is green: the cause must not be named"}
    res = td.run_lane("registry", "c", "https://x", doors, call=call, causes=causes)
    assert res[0]["verdict"] == td.FAILED and "cause: fixed in V0688 by order 87-TS" in res[0]["why"] and res[0]["cause"].startswith("fixed in V0688")
    assert res[1]["verdict"] == td.REFUSED and "cause" not in res[1] and "cause" not in res[1]["why"]
    assert "cause: fixed in V0688" in td.render(_dirs(res))


def test_the_baseline_reads_the_public_host_over_loopback_with_no_certificate_and_a_failed_read_is_none():
    seen = []

    class R:
        returncode = 0
        stdout = '{"detail":"x"}\n401'

    def runner(cmd, **kw):
        seen.append(cmd)
        return R()
    read = td.public_baseline("https://nt261219x91a.theprotocol.cloud", runner=runner, pause=0)
    assert read("POST", "/api/v1/federation/cli-audit") == (401, '{"detail":"x"}')
    cmd = seen[0]
    assert "--resolve" in cmd and "nt261219x91a.theprotocol.cloud:443:127.0.0.1" in cmd and "-X" in cmd and "POST" in cmd and "-d" in cmd
    assert not any(x in " ".join(cmd) for x in ("--cert", "--key", "-E"))                                 # no certificate is presented
    R.stdout = "\n000"
    assert read("GET", "/x") is None
    with pytest.raises(ValueError):
        td.public_baseline("https://bad host;rm.example")


# -- the route list that makes a new route a door by itself ----------------------------------------------------------------------------------
def _template_prefixes(path):
    import re as _re
    out = set()
    for m in _re.finditer(r"^\s*location\s+(?:(=|~\*?)\s+)?(\S+)\s*\{", open(path).read(), _re.M):
        mod, loc = m.group(1), m.group(2)
        if loc in ("/", "/api/v1/cross-teg/"):                         # the catch-all, and the location that goes to the ledger's socket
            continue
        out.add("/.well-known/" if mod and mod.startswith("~") and "well-known" in loc else loc)
    return out


def test_the_forwarded_prefixes_are_the_frame_gateways_own_locations():
    import os
    tpl = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "templates", "frame-test", "nginx-federation-frame-test.conf.tmpl")
    assert set(td.REGISTRY_FORWARDED) == _template_prefixes(tpl), (set(td.REGISTRY_FORWARDED) ^ _template_prefixes(tpl))


def test_every_registry_route_under_a_forwarded_prefix_is_enumerated_whatever_it_depends_on():
    code = td.ENUM_REGISTRY_CODE
    assert "PREFIXES = tuple(sys.argv[1:])" in code and "under = bool(tpl) and any(tpl.startswith(x) for x in PREFIXES)" in code
    assert "if not (hit or under)" in code                           # a route with an identity dependency OR under a prefix is a door
    seen = []
    td.doors_of("x", exec_fn=lambda c, code, args=(), stdin=None, timeout=300: (seen.append((c, tuple(args))) or
                                                                                   {"doors": [], "listed": [], "routes": [], "modes": {}}))
    assert seen[0] == ("x-registry", td.REGISTRY_FORWARDED)


def test_the_data_files_load_and_every_entry_has_its_words():
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    allowed, causes = td.load_allowed(os.path.join(here, "treaty_doors_allowed.json")), td.load_causes(os.path.join(here, "treaty_doors_causes.json"))
    assert isinstance(allowed, dict)
    assert ("registry", "GET", "/api/v1/federation/operator-self/logs") in causes and ("registry", "POST", "/api/v1/federation/operator-self/restart") in causes
    assert all("V0688" in v for v in causes.values())
    import tempfile
    p = os.path.join(tempfile.mkdtemp(), "c.json")
    json.dump([{"lane": "registry", "method": "GET", "path": "/x", "cause": ""}], open(p, "w"))
    with pytest.raises(ValueError):
        td.load_causes(p)


def test_the_networks_own_certificate_on_its_own_ledger_must_read_200_never_another_word():
    def call(caller, base, calls, headers=None, chunk=60):
        assert caller == "sbx-alpha-registry" and base == "https://sbx-alpha-nginx-teg:8443"
        return [[200, "ok"] if p == "/health" else [403, "partner fence"] for _m, p in calls]
    rows = td.own_ledger_reads("sbx-alpha", ("/health", "/metrics"), call)
    assert [(r["path"], r["verdict"]) for r in rows] == [("/health", td.OPEN_OK), ("/metrics", td.FAILED)], "a fence that refuses its own network is red"
    rows = td.own_ledger_reads("sbx-alpha", ("/health",), lambda *_a, **_k: [["ERR", "ConnectError: x"]])
    assert rows[0]["verdict"] == td.NOT_MEASURED, "a call that did not complete is never a pass"


# -- the server's view (the rerun of 2026-12-21): present the certificate, do not verify the server; a TLS alert of the server is closed at TLS --

@pytest.mark.parametrize("words", [
    "ConnectError: [SSL: TLSV1_ALERT_UNKNOWN_CA] tlsv1 alert unknown ca (_ssl.c:2580)",
    "ReadError: [SSL: SSLV3_ALERT_BAD_CERTIFICATE] sslv3 alert bad certificate (_ssl.c:2580)",
    "ReadError: [SSL: TLSV13_ALERT_CERTIFICATE_REQUIRED] tlsv13 alert certificate required (_ssl.c:2580)",
])
def test_a_tls_alert_the_server_sends_is_closed_at_tls(words):
    assert td.judge(True, "ERR", words)[0] == td.CLOSED_TLS and td.judge(False, "ERR", words)[0] == td.CLOSED_TLS


def test_the_callers_own_certificate_check_and_a_dead_lane_stay_not_measured():
    words = "ConnectError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1000)"
    assert td.judge(True, "ERR", words)[0] == td.NOT_MEASURED
    assert td.judge(False, "ERR", "ConnectError: [Errno 111] Connection refused")[0] == td.NOT_MEASURED


def test_the_server_view_presents_the_certificate_and_does_not_verify_the_server(monkeypatch):
    sent = []
    monkeypatch.setattr(td, "exec_py", lambda c, code, args=(), stdin=None, timeout=300: sent.append(json.loads(stdin)) or [[200, "{}"]])
    td.call_lane("sbx-alpha-registry", "https://x", [("GET", "/a")])
    td.call_lane("sbx-alpha-registry", "https://x", [("GET", "/a")], noverify=True)
    assert [x["noverify"] for x in sent] == [False, True]
    code = td.CLIENT_CODE
    assert code.index('ctx.load_cert_chain("/certs/svid.0.pem", "/certs/svid.0.key")') < code.index('if spec.get("noverify")') < code.index("ssl.CERT_NONE")


def test_run_direction_in_the_servers_view_dials_every_lane_without_verifying_and_says_which_view_it_is():
    seen = []

    def call(caller, b, calls, headers=None, noverify=False):
        seen.append(noverify)
        return [[403, TREATY_403]] * len(calls)

    fetch = lambda url: json.dumps({"identity": {"federation_base_url": "https://b:8443"}})
    d = td.run_direction("a", "b", "https://b.example", exec_fn=fake_exec, call=call, fetch=fetch, baseline_fn=lambda m, p: None, noverify=True)
    assert len(seen) == 4 and all(seen) and d["view"] == "server"
    seen.clear()
    d = td.run_direction("a", "b", "https://b.example", exec_fn=fake_exec, call=call, fetch=fetch, baseline_fn=lambda m, p: None)
    assert len(seen) == 4 and not any(seen) and d["view"] == "caller"



def test_after_the_end_every_door_is_judged_off_the_list_and_keeps_its_list_word():
    doors = [("GET", "/.well-known/registry-card.json", True), ("GET", "/api/v1/federation/licence/own", True), ("GET", "/api/v1/federation/x", True)]
    call = scripted({("https://x", "GET", "/.well-known/registry-card.json"): (200, '{"a": 1}'),
                     ("https://x", "GET", "/api/v1/federation/licence/own"): (200, '{"own": 1}'),
                     ("https://x", "GET", "/api/v1/federation/x"): (403, TREATY_403)})
    public = {("GET", "/.well-known/registry-card.json"): (200, '{"a": 2}')}
    res = td.run_lane("registry", "c", "https://x", doors, call=call, baseline=lambda m, p: public.get((m, p)), closed_all=True)
    by = {r["path"]: r for r in res}
    assert all(r["listed"] for r in res)
    assert by["/.well-known/registry-card.json"]["verdict"] == td.SAME_AS_ANYONE, "the public host answers anyone the same: the treaty gives nothing"
    assert by["/api/v1/federation/licence/own"]["verdict"] == td.NOT_MEASURED, "no public answer to compare with is never a pass"
    assert by["/api/v1/federation/x"]["verdict"] == td.REFUSED
    assert td.run_lane("registry", "c", "https://x", doors[:1], call=call)[0]["verdict"] == td.OPEN_OK, "before the end the listed door is open"


def test_run_direction_after_the_end_judges_the_ledgers_listed_route_as_closed_too():
    fetch = lambda url: json.dumps({"identity": {"federation_base_url": "https://b:8443"}})
    call = lambda caller, b, calls, headers=None: [[200, "{}"]] * len(calls)
    d = td.run_direction("a", "b", "https://b.example", exec_fn=fake_exec, call=call, fetch=fetch, baseline_fn=lambda m, p: None, closed_all=True)
    led = [r for r in d["results"] if r["lane"] == "ledger" and r["listed"]]
    assert led and all(r["verdict"] == td.FAILED for r in led)


def test_both_sides_keep_the_same_cap_and_two_reads_of_one_long_signed_list_compare_by_their_shape():
    assert f"r.text[:{td.BODY_CAP}]" in td.CLIENT_CODE, "the in-container client and the public baseline keep the same amount of an answer"
    entries = [{"trust_domain": f"td{i}.example", "status": "active", "issued_at": 1797800000 + i} for i in range(400)]

    def read(generated_at, jws):   # the same public list read twice: its own signature and generated_at each time
        return json.dumps({"jws": jws, "payload": {"kind": "tp.federation.licence-list.v1", "generated_at": generated_at, "entries": entries}, "count": 400})
    a, b = read(1797897597, "eyJ" + "a" * 3000), read(1797897599, "eyJ" + "b" * 3000)
    assert len(a) > 4000 and len(a) < td.BODY_CAP
    ok, why = td.same_as_baseline(200, a, 200, b, "spiffe://x")
    assert ok, why
    cut_ok, cut_why = td.same_as_baseline(200, a[:4000], 200, b[:4000], "spiffe://x")
    assert not cut_ok and "another text" in cut_why, "the control: cut at the old 4000 the same list read as two texts"


def test_the_baseline_keeps_a_long_public_answer_whole():
    big = json.dumps({"jws": "eyJ" + "c" * 20000, "count": 1})

    class R:
        returncode = 0
        stdout = big + "\n200"
    read = td.public_baseline("https://sandbox-a.theprotocol.cloud", runner=lambda cmd, **kw: R(), pause=0)
    status, body = read("GET", "/api/v1/federation/licence/list")
    assert status == 200 and json.loads(body) == json.loads(big)
