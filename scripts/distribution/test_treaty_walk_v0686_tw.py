"""86-TW (V0686): the treaty walk's own tests. The walk is a script that is run once against a real partner network; these tests are what
shows, before that run, that it can fail, that it refuses production, that it undoes what it did and that it never calls a step it could not
measure a pass. Nothing here opens a network connection or runs docker: the walk is driven against its recorded answers (ModelRig) and the
real rig against a fake `call`.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
from decimal import Decimal

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location("treaty_walk", os.path.join(HERE, "treaty_walk.py"))
tw = importlib.util.module_from_spec(SPEC)
sys.modules["treaty_walk"] = tw
SPEC.loader.exec_module(tw)

STEP_IDS = ["A0", "A1", "A2", "A3", "A4", "A5", "A8", "G1", "G2", "G3", "G4", "G5", "A6", "A6b", "G6", "A7a", "A7", "G7", "G7b"]


class Clock:
    """A walk against recorded answers must not wait: sleeping moves this clock."""

    def __init__(self):
        self.t = 0.0

    def sleep(self, s):
        self.t += s

    def now(self):
        return self.t


def walk(rig=None, **kw):
    rig = rig or tw.ModelRig()
    ck = Clock()
    lines = []
    w = tw.run_walk(rig, rig.A, rig.B, person=True, auditor_ident=(rig.registry_name(rig.B), "auditor-1"), out=lines.append, sleep=ck.sleep, clock=ck.now, **kw)
    return w, rig, lines


def verdicts(w):
    return {r["id"]: r["verdict"] for r in w.results}


# ── the walk passes against faithful answers, and it passes every step by name ─────────────────────
def test_the_walk_against_faithful_answers_passes_every_step():
    w, rig, _ = walk()
    assert [r["id"] for r in w.results] == STEP_IDS
    assert set(verdicts(w).values()) == {tw.PASS}, {k: v for k, v in verdicts(w).items() if v != tw.PASS}
    assert w.exit_code() == 0 and not w.stopped


def test_every_step_prints_what_it_expected_and_what_it_got_and_reads_both_supply_audits():
    w, rig, lines = walk()
    text = "\n".join(lines)
    for r in w.results:
        assert r["expected"] and r["got"], r["id"]
        assert r["audits"]["before"] == {rig.A: 0.0, rig.B: 0.0} and r["audits"]["after"] == {rig.A: 0.0, rig.B: 0.0}, r["id"]
    assert text.count("expected:") == len(STEP_IDS) and text.count("got:") == len(STEP_IDS)
    assert text.count("supply audit before") == len(STEP_IDS)


def test_the_walk_gives_everything_back_and_leaves_every_switch_as_found():
    w, rig, _ = walk()
    assert rig.bal == {}                                        # both agents retired, their units given back
    assert all(v == "off" for (f, n), v in rig.sw.items() if n != tw.SMART) and rig.sw[(rig.A, tw.SMART)] == "false"
    assert rig.treaty == "severed"                              # the walk's last act on the treaty: a severed treaty stays severed
    assert any("stays severed" in u and "fresh one" in u for u in w.undone), w.undone
    assert not [u for u in w.undone if "opt-in" in u]           # nothing is renewed after a sever (the model, like the registry, would refuse)
    assert all(g["state"] == "revoked" for g in rig.grants.values())
    assert not [u for u in w.undone if "NOT" in u], w.undone
    assert not [t for t in rig.tokens if t["status"] in ("authorized", "consumed")]


# ── the walk can fail: one wrong answer is reported as a failed step, never passed over ───────────
@pytest.mark.parametrize("wrong,step", sorted(tw.WRONG_ANSWERS.items()))
def test_one_wrong_answer_is_reported_failed(wrong, step):
    w, rig, _ = walk(rig=tw.ModelRig(wrong=wrong))
    v = verdicts(w)
    assert v[step] == tw.FAIL, (wrong, v)
    assert w.exit_code() == 1


def test_a_wrong_answer_changes_only_what_it_should_in_the_steps_before_it():
    w, _, _ = walk(rig=tw.ModelRig(wrong="grant-without-stamp"))
    v = verdicts(w)
    assert all(v[s] == tw.PASS for s in ("A0", "A1", "A2", "A3", "A4", "A5", "A8", "G1"))
    assert v["G2"] == tw.FAIL


def test_the_walk_stops_at_the_first_amount_that_does_not_fit_and_names_the_rest_not_run():
    w, rig, _ = walk(rig=tw.ModelRig(wrong="settle-pays-nothing"))
    v = verdicts(w)
    assert v["A4"] == tw.FAIL and w.stopped.startswith("A4")
    assert all(v[s] == tw.NOT_RUN for s in STEP_IDS[STEP_IDS.index("A4") + 1:])
    assert len(rig.tokens) == 1                                  # A2's token, settled by A4: nothing after A4 asked either network anything
    assert rig.treaty == "active" and all(rig.opted.values()) and not w.withdrawn
    assert not [u for u in w.undone if "NOT" in u], w.undone     # what it had done was still undone after the stop


def test_a_supply_audit_that_is_not_zero_stops_the_walk_whatever_the_step_said():
    w, _, _ = walk(rig=tw.ModelRig(wrong="supply-not-zero"))
    assert verdicts(w)["A4"] == tw.FAIL and "supply audit is not 0.0" in w.stopped
    assert w.exit_code() == 1


class LooseG4Rig(tw.ModelRig):
    def grant_issue(self, frame, body, admin=False):
        if body.get("scope_kind") == "frame_money":
            return 403, {"code": "partner_root", "detail": "refused for another reason"}
        return super().grant_issue(frame, body, admin)


def test_a_403_with_another_code_is_not_the_refusal_the_walk_looks_for():
    w, _, _ = walk(rig=LooseG4Rig())
    assert verdicts(w)["G4"] == tw.FAIL


class PresenceRig(tw.ModelRig):
    def grant_issue(self, frame, body, admin=False):
        if body.get("scope_kind") == "frame_money":
            return 403, {"code": "presence_required", "detail": "a frame-wide grant needs your two-factor code (totp)"}
        return super().grant_issue(frame, body, admin)


def test_a_refusal_for_the_presence_proof_is_not_measured_not_failed_and_not_passed():
    w, _, _ = walk(rig=PresenceRig())
    assert verdicts(w)["G4"] == tw.NOT_MEASURED


def test_a_step_that_is_not_an_amount_does_not_stop_the_walk():
    w, _, _ = walk(rig=tw.ModelRig(wrong="verify-treaty-active"))
    v = verdicts(w)
    assert v["A6"] == tw.FAIL and not w.stopped and v["G7b"] == tw.PASS


# ── "not measured" is never "passed" ─────────────────────────────────────────────────────────────
class NoAuditRig(tw.ModelRig):
    def supply_delta(self, frame):
        raise tw.Unmeasured("the ledger did not answer")


def test_a_supply_audit_that_cannot_be_read_makes_the_step_not_measured_never_passed():
    w, _, _ = walk(rig=NoAuditRig())
    assert tw.PASS not in verdicts(w).values() and w.exit_code() == 1
    assert all("could not be read" in r["note"] for r in w.results if r["verdict"] == tw.NOT_MEASURED)


class CrashRig(tw.ModelRig):
    def a2a(self, agent, op, body):
        if op == "settle" and self.settled_count >= 1 and self.treaty == "active":
            raise RuntimeError("the walk's own bug")
        return super().a2a(agent, op, body)


def test_a_crash_inside_a_step_is_not_measured_and_the_undoing_still_runs():
    w, rig, _ = walk(rig=CrashRig())
    v = verdicts(w)
    crashed = [r for r in w.results if "RuntimeError" in r["note"]]
    assert crashed and all(r["verdict"] == tw.NOT_MEASURED for r in crashed)
    assert "A8" in [r["id"] for r in crashed] and v["G3"] == tw.PASS      # the walk went on past the crash
    assert v["A6"] == tw.PASS                                              # and A8's switch was put back on at once, not left off for the steps after it
    assert w.exit_code() == 1
    assert rig.bal == {} and rig.sw[(rig.A, tw.A2A_MODE)] == "off"        # the switch the crashed step had moved is back as found


def test_without_the_two_logins_every_grant_step_is_not_measured_and_the_exit_is_not_zero():
    rig = tw.ModelRig()
    ck = Clock()
    w = tw.run_walk(rig, rig.A, rig.B, person=False, auditor_ident=None, out=lambda *_: None, sleep=ck.sleep, clock=ck.now)
    v = verdicts(w)
    assert all(v[s] == tw.NOT_MEASURED for s in ("G1", "G2", "G3", "G4", "G5"))
    assert w.exit_code() == 1


def test_without_switch_commands_the_real_rig_measures_nothing_that_needs_a_switch():
    fr = {"a": tw.FrameCfg("a", {"base": "http://x.invalid", "admin_secret": "/nonexistent"}), "b": tw.FrameCfg("b", {"base": "http://y.invalid", "admin_secret": "/nonexistent"})}
    rig = tw.HttpRig.__new__(tw.HttpRig)
    rig.frames, rig.switch_read_cmd, rig.switch_cmd = fr, None, None
    with pytest.raises(tw.Unmeasured, match="no switch command"):
        rig.switch_get("a", tw.A2A_MODE)
    with pytest.raises(tw.Unmeasured, match="no switch command"):
        rig.switch_set("a", tw.A2A_MODE, "on")


# ── production is refused before anything is sent ────────────────────────────────────────────────
@pytest.mark.parametrize("addr", [
    "https://theprotocol.cloud", "https://api.theprotocol.cloud", "https://eu.theprotocol.cloud/api/v1", "https://ASIA.theprotocol.cloud:443",
    "https://registry.theprotocol.cloud", "https://amsterdam.op.theprotocol.cloud", "eu.theprotocol.cloud", "https://auditor.theprotocol.cloud",
])
def test_production_addresses_are_refused_by_name(addr):
    with pytest.raises(tw.Refused, match="PRODUCTION address"):
        tw.refuse_production(addr, lambda p: ["sbx-alpha-registry"])


@pytest.mark.parametrize("addr", ["https://something-new.theprotocol.cloud", "http://example.com", "http://203.0.113.9:8350", "http://10.0.0.5:8150"])
def test_an_address_that_is_not_placed_as_a_sandbox_is_refused(addr):
    with pytest.raises(tw.Refused):
        tw.refuse_production(addr, lambda p: ["sbx-alpha-registry"])


@pytest.mark.parametrize("port", sorted(tw.PRODUCTION_PORTS))
def test_the_production_ports_on_this_hosts_loopback_are_refused_whatever_docker_says(port):
    with pytest.raises(tw.Refused, match="PRODUCTION port"):
        tw.refuse_production(f"http://127.0.0.1:{port}", lambda p: ["sbx-alpha-registry"])


def test_a_loopback_port_is_judged_by_the_container_that_publishes_it():
    assert tw.refuse_production("http://127.0.0.1:28553", lambda p: ["sbx-alpha-registry"]) is None
    assert tw.refuse_production("http://127.0.0.1:28553", lambda p: ["sandbox-r-registry"]) is None
    assert tw.refuse_production("http://localhost:39001", lambda p: ["nt261220x1-registry"]) is None
    with pytest.raises(tw.Refused, match="not a sandbox container"):
        tw.refuse_production("http://127.0.0.1:28553", lambda p: ["eu-registry"])
    with pytest.raises(tw.Refused, match="not a sandbox container"):
        tw.refuse_production("http://127.0.0.1:28553", lambda p: ["sbx-alpha-registry", "cloud-op-amsterdam-registry"])
    with pytest.raises(tw.Refused, match="no container publishes"):
        tw.refuse_production("http://127.0.0.1:28553", lambda p: [])
    with pytest.raises(tw.Refused, match="needs its port"):
        tw.refuse_production("http://127.0.0.1", lambda p: ["sbx-alpha-registry"])


def test_sandbox_names_are_allowed():
    for addr in ("https://sbx-alpha.theprotocol.cloud", "https://sbx-beta.theprotocol.cloud", "https://sandbox-r.theprotocol.cloud", "https://nt261220x1.theprotocol.cloud"):
        assert tw.refuse_production(addr) is None


def test_the_real_rig_refuses_a_production_frame_before_any_call():
    calls = []
    fr = {"a": tw.FrameCfg("a", {"base": "https://eu.theprotocol.cloud", "admin_secret": "/x"}), "b": tw.FrameCfg("b", {"base": "https://sbx-beta.theprotocol.cloud", "admin_secret": "/x"})}
    with pytest.raises(tw.Refused):
        tw.HttpRig(fr, call=lambda *a, **k: calls.append(a))
    assert calls == []


def test_the_command_line_refuses_production_with_exit_2_and_sends_nothing(tmp_path, monkeypatch, capsys):
    f = tmp_path / "frames.json"
    f.write_text(json.dumps({"frames": {"a": {"base": "https://eu.theprotocol.cloud", "admin_secret": "/x"}, "b": {"base": "https://sbx-beta.theprotocol.cloud", "admin_secret": "/x"}}}))

    def boom(*a, **k):
        raise AssertionError("a call was made")
    monkeypatch.setattr(tw, "http", boom)
    assert tw.main(["--frame-a", "a", "--frame-b", "b", "--frames-file", str(f)]) == 2
    assert "REFUSED" in capsys.readouterr().out


# ── the real rig: normal routes only, no database, no secrets printed ──────────────────────────────
def test_the_script_names_no_database_and_no_container_exec():
    src = open(os.path.join(HERE, "treaty_walk.py")).read()
    code = re.sub(r'"""[\s\S]*?"""', "", src)
    for banned in ("psql", "sqlalchemy", "sqlite3", "asyncpg", "psycopg", "INSERT INTO", "UPDATE ", "DELETE FROM", "docker exec", "docker cp", "docker run", "shutil.rmtree"):
        assert banned not in code, banned


def test_every_route_the_real_rig_asks_is_a_documented_api_route():
    src = open(os.path.join(HERE, "treaty_walk.py")).read()
    rig = src[src.index("class HttpRig"):src.index("# ── recorded answers")]
    routes = set(re.findall(r'["\'](/(?:api/v1|health)[^"\'{?]*)', rig))
    allowed_prefixes = ("/api/v1/auth/", "/api/v1/onboard/", "/api/v1/teg/", "/api/v1/a2a-payment/", "/api/v1/audit-grants", "/api/v1/audit-passport/",
                        "/api/v1/admin/federation/partners", "/api/v1/developers/me/agents/", "/api/v1/notifications", "/api/v1/projections/supply-audit", "/health")
    assert routes and all(r.startswith(allowed_prefixes) for r in routes), sorted(r for r in routes if not r.startswith(allowed_prefixes))


class FakeNet:
    """A fake `call`: records (method, path) and answers from a table."""

    def __init__(self, table):
        self.table, self.seen = table, []

    def __call__(self, method, url, body=None, headers=None, form=False, timeout=30):
        path = re.sub(r"^https?://[^/]+", "", url).split("?")[0]
        self.seen.append((method, path, dict(headers or {})))
        ans = self.table.get((method, path))
        return ans(body) if callable(ans) else ans or (404, {})


def test_the_real_rig_makes_an_agent_through_the_normal_routes_and_prints_no_secret(tmp_path, capsys):
    sec = tmp_path / "admin.json"
    sec.write_text(json.dumps({"admin_email": "a@b.test", "admin_password": "pw-not-printed"}))
    net = FakeNet({("POST", "/api/v1/auth/login"): (200, {"access_token": "JWT-ADMIN"}),
                   ("POST", "/api/v1/onboard/bootstrap/request-token"): (200, {"bootstrap_token": "BOOT"}),
                   ("POST", "/api/v1/onboard/create_agent"): (201, {"agent_did": "did:theprotocol:x", "client_id": "cid", "client_secret": "csecret"}),
                   ("POST", "/api/v1/teg/treasury/fund-agent"): (200, {})})
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": str(sec)})}
    rig = tw.HttpRig(fr, call=net, names_on_port=lambda p: ["sbx-alpha-registry"])
    ag = rig.new_agent("a", "payer", Decimal("20"))
    assert ag.did == "did:theprotocol:x"
    assert [(m, p) for m, p, _ in net.seen] == [("POST", "/api/v1/auth/login"), ("POST", "/api/v1/onboard/bootstrap/request-token"),
                                                 ("POST", "/api/v1/onboard/create_agent"), ("POST", "/api/v1/teg/treasury/fund-agent")]
    assert net.seen[2][2].get("Bootstrap-Token") == "BOOT"
    out = capsys.readouterr()
    assert "pw-not-printed" not in out.out + out.err and "JWT-ADMIN" not in out.out + out.err and "csecret" not in out.out + out.err


def test_the_partners_page_is_cut_down_to_the_other_networks_root_and_an_absent_root_is_not_measured(tmp_path):
    sec = tmp_path / "admin.json"
    sec.write_text(json.dumps({"admin_email": "a@b.test", "admin_password": "pw"}))
    page = {"opt_ins": [{"trust_domain": "old.example", "treaty": "severed", "frames": [{"x": 1}]},
                        {"trust_domain": "NEW.example", "treaty": "active", "frames": [{"x": 2}]}]}
    net = FakeNet({("POST", "/api/v1/auth/login"): (200, {"access_token": "J"}), ("GET", "/api/v1/admin/federation/partners"): (200, page)})
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": str(sec), "partner_root": "new.example"})}
    rig = tw.HttpRig(fr, call=net, names_on_port=lambda p: ["sbx-alpha-registry"])
    got = rig.partners("a")
    assert [o["trust_domain"] for o in got["opt_ins"]] == ["NEW.example"] and rig.treaty_state_at("a") == "active"
    fr["a"].partner_root = "gone.example"
    with pytest.raises(tw.Unmeasured, match="names no opt-in"):
        rig.partners("a")
    assert rig.treaty_state_at("a") is None


def _rig_with(tmp_path, net, **frame_extra):
    sec = tmp_path / "admin.json"
    sec.write_text(json.dumps({"admin_email": "a@b.test", "admin_password": "pw"}))
    fr = {"b": tw.FrameCfg("b", {"base": "http://127.0.0.1:28553", "admin_secret": str(sec), **frame_extra})}
    return tw.HttpRig(fr, call=net, names_on_port=lambda p: ["sbx-alpha-registry"])


def test_the_auditor_is_the_frame_admin_by_default_and_its_id_comes_from_its_profile(tmp_path):
    net = FakeNet({("POST", "/api/v1/auth/login"): (200, {"access_token": "J"}), ("GET", "/api/v1/auth/profile"): (200, {"id": 42, "email": "x"})})
    rig = _rig_with(tmp_path, net)
    assert rig.auditor_identity("b") == "42"
    assert rig.login_words("auditor", "b") == "the frame admin of b" and rig.login_words("person", "b") == "the frame admin of b"


def test_a_login_file_with_a_remote_identity_is_taken_as_it_is(tmp_path):
    f = tmp_path / "aud.json"
    f.write_text(json.dumps({"email": "x@y.test", "password": "pw", "remote_identity": "handle-7"}))
    net = FakeNet({})
    rig = _rig_with(tmp_path, net)
    rig.auditor_login = str(f)
    assert rig.auditor_identity("b") == "handle-7" and net.seen == []
    assert rig.login_words("auditor", "b") == "the login file aud.json"


def test_a_profile_without_an_id_is_not_measured(tmp_path):
    net = FakeNet({("POST", "/api/v1/auth/login"): (200, {"access_token": "J"}), ("GET", "/api/v1/auth/profile"): (200, {"email": "x"})})
    with pytest.raises(tw.Unmeasured, match="without an id"):
        _rig_with(tmp_path, net).auditor_identity("b")


def test_a_plain_send_goes_by_the_smart_send_route_with_its_own_field_names():
    net = FakeNet({("POST", "/api/v1/auth/agent/token"): (200, {"access_token": "AJ"}), ("POST", "/api/v1/teg/send"): (403, {"detail": "the treaty is winding down"})})
    bodies = []
    inner = net.table[("POST", "/api/v1/teg/send")]
    net.table[("POST", "/api/v1/teg/send")] = lambda body: (bodies.append(body), inner)[1]
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": "/x"})}
    rig = tw.HttpRig(fr, call=net, names_on_port=lambda p: ["sbx-alpha-registry"])
    assert rig.send(tw.Agent("a", "x", "did:x", "c", "s"), "did:theprotocol:other", "1.0")[0] == 403
    assert set(bodies[0]) == {"receiver_did", "amount", "message"} and bodies[0]["receiver_did"] == "did:theprotocol:other"


def test_the_notification_feed_is_read_from_its_own_route(tmp_path):
    net = FakeNet({("POST", "/api/v1/auth/login"): (200, {"access_token": "J"}),
                   ("GET", "/api/v1/notifications/feed"): (200, {"available": True, "unread_count": 1, "entries": [{"id": 1, "title": "An audit grant ended"}]})})
    rig = _rig_with(tmp_path, net)
    assert rig.notifications("b") == [{"id": 1, "title": "An audit grant ended"}]
    net.table[("GET", "/api/v1/notifications/feed")] = (200, {"available": False, "entries": []})
    with pytest.raises(tw.Unmeasured, match="without a readable feed"):
        rig.notifications("b")


def test_a_relayed_read_carries_the_walks_agent_and_a_missing_agent_is_not_measured(tmp_path):
    bodies = []
    net = FakeNet({("POST", "/api/v1/auth/login"): (200, {"access_token": "J"}),
                   ("POST", "/api/v1/audit-passport/read"): lambda body: (bodies.append(body), (200, {"rows": 1}))[1]})
    rig = _rig_with(tmp_path, net)
    assert rig.audit_read("b", "host", "grant_1", "records_summary", "did:theprotocol:agent")[0] == 200
    assert bodies[0] == {"registry": "host", "grant_id": "grant_1", "read": "records_summary", "agent_did": "did:theprotocol:agent"}
    net.table[("POST", "/api/v1/audit-passport/read")] = (409, {"code": "no_agent", "detail": "create one first"})
    with pytest.raises(tw.Unmeasured, match="no agent of their own"):
        rig.audit_read("b", "host", "grant_1", "records_summary")


def test_the_walks_own_agent_of_the_home_frame_carries_the_auditors_card_when_the_auditor_is_the_admin():
    class Spy(tw.ModelRig):
        seen = []

        def audit_read(self, home_frame, host_name, grant_id, read, agent_did=None):
            Spy.seen.append(agent_did)
            return super().audit_read(home_frame, host_name, grant_id, read, agent_did)
    w, rig, _ = walk(rig=Spy())
    assert Spy.seen and all(x and x.startswith("did:theprotocol:payee") for x in Spy.seen)


def test_a_refusal_is_an_answer_but_a_silent_network_is_not_measured():
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": "/x"})}

    def silent(*a, **k):
        raise tw.Unmeasured("did not answer")
    rig = tw.HttpRig(fr, call=silent, names_on_port=lambda p: ["sbx-alpha-registry"])
    with pytest.raises(tw.Unmeasured):
        rig.balance(tw.Agent("a", "x", "did:x", "c", "s"))


def test_the_switch_commands_are_run_without_a_shell_and_the_last_line_is_the_value():
    seen = []

    def run(args, **kw):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="noise\non\n", stderr="")
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": "/x"})}
    rig = tw.HttpRig(fr, switch_read_cmd="flagtool read {frame} {name}", switch_cmd="flagtool set {frame} {name} {value}", run=run,
                     names_on_port=lambda p: ["sbx-alpha-registry"])
    assert rig.switch_get("a", tw.A2A_MODE) == "on"
    assert seen == [["flagtool", "read", "a", tw.A2A_MODE]]
    assert isinstance(seen[0], list)


def test_the_switch_tools_state_line_gives_the_value_of_the_name_asked_for():
    out = {"v": "ok\nSTATE sbx-alpha TREATY_A2A_MODE=closing TREATY_AUDIT_GRANTS_MODE=unset A2A_SETTLE_VIA_SMART_SEND=true\n"}
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": "/x"})}
    rig = tw.HttpRig(fr, switch_read_cmd="tool read {frame}", switch_cmd="tool set {frame} {name}={value}", names_on_port=lambda p: ["sbx-alpha-registry"],
                     run=lambda a, **k: subprocess.CompletedProcess(a, 0, stdout=out["v"], stderr=""))
    assert rig.switch_get("a", tw.A2A_MODE) == "closing"
    assert rig.switch_get("a", tw.AUDIT_MODE) == "unset"
    assert rig.switch_get("a", tw.SMART) == "true"
    out["v"] = "STATE sbx-alpha TREATY_A2A_MODE=on\n"
    with pytest.raises(tw.Unmeasured, match="names no TREATY_AUDIT_GRANTS_MODE"):
        rig.switch_get("a", tw.AUDIT_MODE)


def test_the_set_command_is_filled_in_with_the_name_and_the_value_and_a_gate_failure_is_not_measured():
    seen = []

    def run(args, **kw):
        seen.append(args)
        return subprocess.CompletedProcess(args, 2, stdout="STATE x TREATY_A2A_MODE=off\n", stderr="a gate failed")
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": "/x"})}
    rig = tw.HttpRig(fr, switch_read_cmd="tool read {frame}", switch_cmd="tool set {frame} {name}={value}", run=run, names_on_port=lambda p: ["sbx-alpha-registry"])
    with pytest.raises(tw.Unmeasured, match="rc 2"):
        rig.switch_set("a", tw.A2A_MODE, "on")
    assert seen == [["tool", "set", "a", "TREATY_A2A_MODE=on"]]


def test_a_failing_switch_command_is_not_measured_not_a_value():
    fr = {"a": tw.FrameCfg("a", {"base": "http://127.0.0.1:28553", "admin_secret": "/x"})}
    rig = tw.HttpRig(fr, switch_read_cmd="flagtool read {frame} {name}", run=lambda a, **k: subprocess.CompletedProcess(a, 1, stdout="", stderr="no such frame"),
                     names_on_port=lambda p: ["sbx-alpha-registry"])
    with pytest.raises(tw.Unmeasured, match="rc 1"):
        rig.switch_get("a", tw.A2A_MODE)


# ── one treaty carries the whole walk, and the waits are the real networks' ───────────────────────────
class LogRig(tw.ModelRig):
    """Records the order of what the walk asks, to pin the order of the one treaty."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.events = []

    def a2a(self, agent, op, body):
        out = super().a2a(agent, op, body)
        self.events.append((op, out[0], body.get("ttl_seconds")))
        return out

    def withdraw(self, frame, emergency):
        self.events.append(("withdraw", frame, emergency))
        return super().withdraw(frame, emergency)

    def opt_in(self, frame):
        self.events.append(("opt_in", frame))
        return super().opt_in(frame)


def test_one_treaty_three_tokens_before_the_first_withdrawal_then_b_then_a_then_the_sever():
    w, rig, _ = walk(rig=LogRig())
    ev = rig.events
    wd = [i for i, e in enumerate(ev) if e[0] == "withdraw"]
    assert [ev[i][1:] for i in wd] == [(rig.B, False), (rig.A, False), (rig.A, True)]
    before = ev[:wd[0]]
    assert len([e for e in before if e[0] == "authorize" and e[2] == 3600 and e[1] == 200]) == 3
    assert [e[0] for e in before[-5:]] == ["authorize", "authorize", "authorize", "verify", "verify"]     # the first two verified, the third left open
    assert not [e for e in ev if e[0] == "opt_in"]                       # no fresh treaty: a wind-down refuses a new opt-in and a sever cannot be undone
    assert verdicts(w)["A7"] == tw.PASS and "T0" not in verdicts(w)


def test_a2_asks_the_authorize_again_while_b_has_not_read_its_switch():
    w, rig, _ = walk(rig=tw.ModelRig(open_lag=3))
    r = {x["id"]: x for x in w.results}
    assert r["A2"]["verdict"] == tw.PASS and "on ask 4" in r["A2"]["got"]
    assert r["A1"]["verdict"] == tw.PASS


def test_a2_gives_up_after_ninety_seconds_and_says_so():
    w, _, _ = walk(rig=tw.ModelRig(open_lag=50))
    r = {x["id"]: x for x in w.results}
    assert r["A2"]["verdict"] == tw.FAIL and "HTTP 403 on ask" in r["A2"]["got"]
    asks = int(r["A2"]["got"].split("on ask ")[1].split()[0])
    assert 9 <= asks <= 10                                               # every 10 s for 90 s, not a flood and not one try
    assert r["A3"]["verdict"] == tw.NOT_MEASURED


def test_a5_waits_up_to_120_seconds_for_b_to_hear_of_the_release():
    w, _, _ = walk(rig=tw.ModelRig(release_lag=35))                      # 35 reads at 3 s: 105 s, past the old 75 s
    assert verdicts(w)["A5"] == tw.PASS
    w2, _, _ = walk(rig=tw.ModelRig(release_lag=50))                     # 150 s: past 120 s
    r = {x["id"]: x for x in w2.results}
    assert r["A5"]["verdict"] == tw.FAIL and "after up to 120 s" in r["A5"]["got"]


def test_a6_waits_for_a_to_say_winding_down_before_it_verifies_and_never_verifies_early():
    w, _, _ = walk(rig=tw.ModelRig(hear_lag=20))                         # 20 reads at 3 s: 60 s
    r = {x["id"]: x for x in w.results}
    assert r["A6"]["verdict"] == tw.PASS and "'winding_down'" in r["A6"]["got"] and "draining" in r["A6"]["got"]
    w2, _, _ = walk(rig=tw.ModelRig(hear_lag=1000))                      # A never hears of it: the step says so
    r2 = {x["id"]: x for x in w2.results}
    assert r2["A6"]["verdict"] == tw.FAIL and "NOT winding_down after 90 s" in r2["A6"]["got"]


class CountingRig(tw.ModelRig):
    """How many times the token's end was read while A's switch was off."""
    off_reads = 0

    def my_tokens(self, agent):
        if self.sw[(self.A, tw.A2A_MODE)] != "on":
            self.off_reads += 1
        return super().my_tokens(agent)


def test_a8_leaves_the_switch_off_until_the_sweep_has_moved_the_end_on():
    rig = CountingRig(sweep_lag=40)                                      # 40 reads at 3 s: 120 s, as the real sweep takes 2 to 3 minutes
    w, _, _ = walk(rig=rig)
    r = {x["id"]: x for x in w.results}
    assert r["A8"]["verdict"] == tw.PASS and "moved on" in r["A8"]["got"]
    assert rig.off_reads >= 40                                           # an early switch-on would measure nothing
    assert verdicts(w)["A6"] == tw.PASS                                  # and the switch is on again for the steps after it


def test_a8_fails_when_the_end_never_moves_and_still_puts_the_switch_back():
    w, rig, _ = walk(rig=tw.ModelRig(sweep_lag=500))
    r = {x["id"]: x for x in w.results}
    assert r["A8"]["verdict"] == tw.FAIL and "had NOT moved on after 300 s" in r["A8"]["got"]
    assert verdicts(w)["A6"] == tw.PASS and not w.stopped


class NoEndRig(tw.ModelRig):
    def my_tokens(self, agent):
        return [{k: v for k, v in t.items() if k != "expires_at"} for t in super().my_tokens(agent)]


def test_a8_is_not_measured_when_my_tokens_shows_no_end_and_the_switch_is_back_on():
    w, _, _ = walk(rig=NoEndRig())
    r = {x["id"]: x for x in w.results}
    assert r["A8"]["verdict"] == tw.NOT_MEASURED and "expires_at" in r["A8"]["note"]
    assert verdicts(w)["A6"] == tw.PASS


class PageNeverSaysWindingDownRig(tw.ModelRig):
    """Verify answers correctly, but A's partners page keeps reading the other side as active."""

    def partners(self, frame):
        page = super().partners(frame)
        for fr in tw.page_frames(page):
            if frame == self.A and isinstance(fr.get("outbound", {}).get("treaty"), dict) and fr["outbound"]["treaty"]["state"] == "winding_down":
                fr["outbound"]["treaty"]["state"] = "active"
        return page


def test_a6_fails_when_the_page_never_says_winding_down_even_if_verify_does():
    w, _, _ = walk(rig=PageNeverSaysWindingDownRig())
    r = {x["id"]: x for x in w.results}
    assert r["A6"]["verdict"] == tw.FAIL and "NOT winding_down after 90 s" in r["A6"]["got"] and "draining" in r["A6"]["got"]


class RefuseTheNthLongToken(tw.ModelRig):
    """Refuses the n-th authorize that asks for a one-hour token (the three the walk opens before the first withdrawal)."""

    def __init__(self, n, **kw):
        super().__init__(**kw)
        self.refuse_at, self.seen = n, 0

    def a2a(self, agent, op, body):
        if op == "authorize" and body.get("ttl_seconds") == 3600:
            self.seen += 1
            if self.seen == self.refuse_at:
                return 403, {"detail": "refused for this test"}
        return super().a2a(agent, op, body)


@pytest.mark.parametrize("n,step,words", [(1, "A6", "no token was authorized"), (2, "A7a", "second token"), (3, "A7", "third token")])
def test_a_token_that_could_not_be_opened_before_the_wind_down_leaves_its_step_not_measured(n, step, words):
    w, _, _ = walk(rig=RefuseTheNthLongToken(n))
    r = {x["id"]: x for x in w.results}
    assert r[step]["verdict"] == tw.NOT_MEASURED and words in r[step]["note"], r[step]
    assert tw.PASS not in [r[x]["verdict"] for x in ("A6", "A7a", "A7") if x == step]


class RecordRefusedVerifies(tw.ModelRig):
    """Keeps every verify answered valid:false, to read their shape."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.refused = []

    def a2a(self, agent, op, body):
        st, b = super().a2a(agent, op, body)
        if op == "verify" and isinstance(b, dict) and b.get("valid") is False:
            self.refused.append(b)
        return st, b


def test_a7_finds_its_token_by_the_id_the_authorize_gave_because_a_refused_verify_names_none():
    rig = RecordRefusedVerifies()
    w, _, _ = walk(rig=rig)
    r = {x["id"]: x for x in w.results}
    assert rig.refused and all("token_id" not in b and b.get("error") and b.get("status") for b in rig.refused)   # the registry's shape
    assert r["A7"]["verdict"] == tw.PASS and "valid False" in r["A7"]["got"] and "authorized" in r["A7"]["got"]


class NoIdRig(tw.ModelRig):
    """An authorize answer without token_id: the sever step cannot follow its token."""

    def a2a(self, agent, op, body):
        st, b = super().a2a(agent, op, body)
        if op == "authorize" and body.get("ttl_seconds") == 3600 and isinstance(b, dict):
            b = {k: v for k, v in b.items() if k != "token_id"}
        return st, b


def test_a7_is_not_measured_when_the_authorize_answer_has_no_token_id():
    w, _, _ = walk(rig=NoIdRig())
    r = {x["id"]: x for x in w.results}
    assert r["A7"]["verdict"] == tw.NOT_MEASURED and "token_id" in r["A7"]["note"]


# ── stop at the first failure and leave everything standing (the lead's word for the real run) ───────────
def test_stop_on_fail_stops_at_the_first_failed_step_and_undoes_nothing():
    w, rig, _ = walk(rig=tw.ModelRig(wrong="reservation-stays"), stop_on_fail=True)
    v = verdicts(w)
    assert v["A5"] == tw.FAIL and w.stopped.startswith("A5") and w.exit_code() == 1
    assert all(v[s] == tw.NOT_RUN for s in STEP_IDS[STEP_IDS.index("A5") + 1:])
    assert w.undone == []                                              # nothing given back
    assert rig.bal and len(w.agents) == 2                              # both agents stand with their units
    assert rig.sw[(rig.A, tw.A2A_MODE)] == "on" and rig.sw[(rig.B, tw.A2A_MODE)] == "on"      # the switches stay as the stop found them
    assert rig.treaty == "active" and not w.withdrawn                  # the treaty was never touched
    left = "\n".join(w.left)
    assert "NOTHING WAS UNDONE" in left and "agent payer-net-a" in left and "left changed" in left


def test_the_same_failure_without_the_flag_keeps_walking_and_undoes_as_before():
    w, rig, _ = walk(rig=tw.ModelRig(wrong="reservation-stays"))
    assert verdicts(w)["A6"] == tw.PASS and w.left == [] and rig.bal == {} and w.undone


def test_stop_on_fail_never_ends_the_treaty_to_go_on():
    w, rig, _ = walk(rig=tw.ModelRig(wrong="verify-treaty-active"), stop_on_fail=True)
    v = verdicts(w)
    assert v["A6"] == tw.FAIL and w.stopped.startswith("A6")
    assert rig.treaty == "draining" and w.withdrawn == {rig.B}          # B's wind-down stands; A did not withdraw, nothing was severed
    assert all(v[s] == tw.NOT_RUN for s in ("A6b", "G6", "A7a", "A7", "G7", "G7b"))
    assert w.undone == [] and any("withdrawn by the walk and left withdrawn" in u for u in w.left)
    assert [t for t in rig.tokens if t["status"] in ("authorized", "consumed")]       # the open tokens are left open, not released
    assert len([u for u in w.left if u.startswith("token apt_") and u.endswith("left open")]) >= 2
    assert not any(t["token"] in "\n".join(w.left) for t in rig.tokens)             # a payment token is never printed whole


def test_stop_on_fail_stops_at_a_step_that_could_not_be_measured_too():
    w, rig, _ = walk(rig=NoEndRig(), stop_on_fail=True)
    v = verdicts(w)
    assert v["A8"] == tw.NOT_MEASURED and w.stopped.startswith("A8") and v["G1"] == tw.NOT_RUN
    assert w.undone == [] and w.left


def test_stop_on_fail_stops_at_a_stop_the_walk_already_had_and_leaves_standing():
    w, rig, _ = walk(rig=tw.ModelRig(wrong="settle-pays-nothing"), stop_on_fail=True)
    assert w.stopped.startswith("A4") and w.undone == [] and rig.bal


def test_a_clean_walk_with_stop_on_fail_still_undoes_everything():
    w, rig, _ = walk(stop_on_fail=True)
    assert not w.stopped and w.left == [] and w.exit_code() == 0
    assert rig.bal == {} and w.undone and rig.treaty == "severed"


def test_undo_after_stop_undoes_after_the_stop_all_the_same():
    w, rig, _ = walk(rig=tw.ModelRig(wrong="reservation-stays"), stop_on_fail=True, undo_after_stop=True)
    assert w.stopped.startswith("A5") and w.left == [] and w.undone and rig.bal == {}


def test_a_crash_of_the_walk_itself_between_steps_leaves_everything_standing_in_stop_mode(monkeypatch):
    def boom(w, c):
        raise RuntimeError("the walk's own fault")
    monkeypatch.setattr(tw, "after_the_first_wind_down", boom)
    rig = tw.ModelRig()
    with pytest.raises(RuntimeError):
        walk(rig=rig, stop_on_fail=True)
    assert rig.bal                                                     # not given back


def test_the_report_names_what_was_left_standing_and_where_it_stopped(tmp_path, capsys):
    rep = tmp_path / "r.md"
    assert tw.main(["--recorded", "--wrong", "reservation-stays", "--stop-on-fail", "--report", str(rep)]) == 1
    out = capsys.readouterr().out
    assert "left standing: NOTHING WAS UNDONE" in out and "stopped at A5" in out and "undone:" not in out
    text = rep.read_text()
    assert "left standing:" in text and "stopped at A5" in text


def test_the_command_line_undoes_after_a_stop_only_when_asked(capsys):
    assert tw.main(["--recorded", "--wrong", "reservation-stays", "--stop-on-fail", "--undo-after-stop"]) == 1
    out = capsys.readouterr().out
    assert "undone:" in out and "left standing" not in out
    with pytest.raises(SystemExit):
        tw.main(["--recorded", "--undo-after-stop"])


def test_the_fund_must_cover_seven_amounts():
    tw.check_fund("1.0", "7")
    for fund in ("6.9", "1", "x"):
        with pytest.raises(tw.Refused, match="seven times"):
            tw.check_fund("1.0", fund)


def test_the_command_line_refuses_a_fund_that_is_too_small(capsys):
    assert tw.main(["--recorded", "--fund", "5"]) == 2
    assert "REFUSED" in capsys.readouterr().out


class NoPayInDrainRig(tw.ModelRig):
    def a2a(self, agent, op, body):
        if op == "settle" and self.treaty == "draining":
            t = next(x for x in self.tokens if x["token"] == body.get("token"))
            t["status"], t["reserved"] = "settling", False
            return 200, {"token_id": t["id"], "status": "settling"}      # answered, but nothing moves to the payee
        return super().a2a(agent, op, body)


def test_a_stop_after_the_first_withdrawal_says_plainly_that_the_treaty_is_left_as_it_was_ended():
    w, rig, _ = walk(rig=NoPayInDrainRig())
    v = verdicts(w)
    assert v["A6b"] == tw.FAIL and w.stopped.startswith("A6b")
    assert all(v[s] == tw.NOT_RUN for s in ("G6", "A7a", "A7", "G7", "G7b"))
    assert rig.treaty == "draining"                                     # A never withdrew, nothing was severed
    assert any("opt-in of net-b NOT renewed" in u and "left as the walk ended it" in u for u in w.undone), w.undone
    assert not [t for t in rig.tokens if t["status"] in ("authorized", "consumed")]       # what stayed open is given back


# ── the command line ────────────────────────────────────────────────────────────────────────────
def test_the_command_line_against_recorded_answers(capsys, tmp_path):
    rep = tmp_path / "report.md"
    assert tw.main(["--recorded", "--report", str(rep)]) == 0
    assert "summary: PASS 19, FAIL 0, NOT MEASURED 0, not run 0" in capsys.readouterr().out
    text = rep.read_text()
    assert "expected:" in text and "got:" in text and "undone:" in text


@pytest.mark.parametrize("wrong", sorted(tw.WRONG_ANSWERS))
def test_the_command_line_with_a_wrong_answer_exits_1(wrong, capsys):
    assert tw.main(["--recorded", "--wrong", wrong]) == 1
    assert "[FAIL]" in capsys.readouterr().out


def test_minutes_from_now_reads_an_iso_time():
    from datetime import timedelta
    iso = (tw.now_utc() + timedelta(minutes=15)).isoformat()
    assert 14.5 < tw.minutes_from_now(iso) <= 15.0
    assert tw.minutes_from_now("not a time") is None
