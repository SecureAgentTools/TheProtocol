"""87-OU: the PRESS CELL recipe (proxy/recipes/press_cell) and its fake press, on OPC UA.

The recipe is read as written and run through the real runtime against a press of the tests' own (tests/opcua_fake.py,
no network, no asyncua) and a fake registry: a finished lot (the press's counter of lots at 1, then 2, with status Good) is a
milestone's evidence once, also when the counter moved on while the proxy was away; the state, the program's hash,
the energy counter (as a summary) and the operator's badge (a marked field about a person) go into the signed evidence; a
lost connection is a gap there; a suspension makes the park loop write the ONE park node, and nothing else is ever
written. The same recipe against a REAL OPC UA server process (fake/fake_machine.py) is in tests/test_proxy_opcua_server.py.
Red before 87-OU: the recipe does not exist.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime
import json
import pathlib
import socket

import pytest
import yaml

import opcua_fake as O
import proxy_fake as F
from opcua_fake import until
from test_proxy_recipe_foundry import FoundryRegistry
from theprotocol.proxy import mapping as M
from theprotocol.proxy.opcua import guard
from theprotocol.proxy.plugins import Record
from theprotocol.proxy.sinks.opcua import OpcUaSink
from theprotocol.proxy.sources.opcua import OpcUaSource
from theprotocol.proxy.spec import SpecError, parse

RECIPE = pathlib.Path(__file__).resolve().parent.parent / "proxy" / "recipes" / "press_cell"
CONTRACT = "ctr_press_demo"
BADGE = "B-1742"
PARK_NODE = "s=Press1.ParkRequest"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PRESS_READER_PASSWORD", "reader-pw")
    monkeypatch.setenv("PRESS_PARK_PASSWORD", "park-pw")
    monkeypatch.setenv("TP_WEBHOOK_SECRET", "w" * 32)


def _doc() -> dict:
    return yaml.safe_load((RECIPE / "proxy.yaml").read_text())


# ── the recipe as written ───────────────────────────────────────────────────�

def test_the_recipe_asks_for_nothing_less_than_the_boundary():
    doc = _doc()
    for where in (doc["sources"]["press"]["config"], doc["sinks"]["park"]["config"]):
        assert guard.security_problems(where["security"]) == [] and guard.user_problems(where["user"]) == []
        assert where["security"]["policy"] in guard.POLICIES
        assert where["security"]["private_key"].startswith("file:") and where["security"]["server_certificates"]
        assert where["user"].get("username") and where["user"]["password"].startswith("env:")
    park = doc["sinks"]["park"]["config"]["park"]
    assert list(park) == ["write"] and set(park["write"]) == {"node", "value"}
    assert guard.node_problems(doc["sources"]["press"]["config"]["nodes"], guard.compile_site_deny(None)[0]) == []


def test_every_node_the_recipe_names_is_one_the_fake_press_has():
    fake = (RECIPE / "fake" / "fake_machine.py").read_text()
    doc = _doc()
    named = [n["node"] for n in doc["sources"]["press"]["config"]["nodes"]]
    named.append(doc["sinks"]["park"]["config"]["park"]["write"]["node"])
    for node in named:
        ident = node.split(";", 1)[1].split("=", 1)[1]
        assert ident in fake or ident.replace("Press1.", "") in fake, node


def test_a_site_that_adds_a_safety_node_or_a_motion_set_point_to_the_recipe_is_refused():
    for node in ("s=SafetyCell.Status", "s=Press1.Axis1.SetPoint", "s=Press1.EStop", "s=Press1.SafePark"):
        doc = _doc()
        doc["sources"]["press"]["config"]["nodes"].append({"name": "extra", "node": f"nsu=urn:plant:press;{node}"})
        with pytest.raises(SpecError, match="extra"):
            parse(doc, base=RECIPE)
    doc = _doc()
    doc["sinks"]["park"]["config"]["park"]["write"]["node"] = "nsu=urn:plant:press;s=Press1.Axis1.SetPoint"
    with pytest.raises(SpecError):
        parse(doc, base=RECIPE)


@pytest.mark.parametrize("change", [
    lambda c: c["security"].update(policy="None"),
    lambda c: c["security"].update(policy="Basic128Rsa15"),
    lambda c: c["security"].update(mode="Sign"),
    lambda c: c["security"].pop("server_certificates"),
    lambda c: c.pop("user"),
    lambda c: c["security"].update(private_key="env:CLIENT_KEY"),
])
def test_no_edit_of_the_recipe_opens_a_weaker_connection(change):
    doc = _doc()
    change(doc["sources"]["press"]["config"])
    with pytest.raises(SpecError):
        parse(doc, base=RECIPE)


def test_the_operators_badge_is_marked_with_its_purpose_and_no_other_field_names_a_person():
    spec = parse(_doc(), base=RECIPE)
    personal = {m.name: m.personal for m in spec.mappings if m.personal}
    assert set(personal) == {"press-operator"} and "audit" in personal["press-operator"]["badge"]
    doc = _doc()
    next(m for m in doc["mappings"] if m["name"] == "press-operator").pop("personal")
    # the mark is what the person's field is taken out of the evidence's plain fields by: `tp-proxy personal` lists it
    assert not [m for m in parse(doc, base=RECIPE).mappings if m.personal]


# ── the mappings, over records shaped as the source builds them ─────────────────────────────

def _value(name, value, node="nsu=urn:plant:press;s=Press1.X", at="2026-12-19T22:00:01.000Z", status="Good"):
    return Record(record_id=f"{name}@1#abc", payload={"kind": "value", "name": name, "node": node, "value": value,
                                                      "status": status, "source_time": at, "server_time": at,
                                                      "received_at": at}, source="press", observed_at=None, meta={})


def _mapping(name):
    return next(m for m in _doc()["mappings"] if m["name"] == name)


def _apply(name, rec):
    m = _mapping(name)
    return M.apply(m["fields"], rec) if M.takes(m.get("when"), rec) else None


LOTS = "nsu=urn:plant:press;s=Press1.LotsDone"


def _lots(value, status="Good", name="lots_done"):
    return _value(name, value, node=LOTS, status=status)


def test_a_lot_is_a_milestone_when_the_counter_of_lots_says_so_and_not_before():
    assert all(_apply(m, _lots(n)) is None for m in ("lot-1-done", "lot-2-done") for n in (0, 3, 100, 200))
    assert all(_apply(m, _lots(1, name=name)) is None for m in ("lot-1-done", "lot-2-done") for name in ("parts", "energy_kwh", "state"))
    one = _apply("lot-1-done", _lots(1))
    assert one["seq"] == 1 and one["lots_done"] == 1 and one["contract_id"] and _apply("lot-2-done", _lots(1)) is None
    both = (_apply("lot-1-done", _lots(2)), _apply("lot-2-done", _lots(2)))          # the counter went 0 -> 2 while the proxy was away
    assert [x["seq"] for x in both] == [1, 2]
    assert {"source_time", "server_time", "received_at", "node"} <= set(one)       # the server's times and ours


def test_the_readme_widening_for_a_press_that_goes_on_delivers_both_lots_on_a_3_and_each_once():
    """The README tells a site whose counter can pass the contract's last lot to widen the two readings: this runs that advice."""
    doc = _doc()
    wide = {"lot-1-done": [1, 2, 3], "lot-2-done": [2, 3]}
    for m in doc["mappings"]:
        if m["name"] in wide:
            cond = next(c for c in m["when"]["all"] if c["path"] == "$.payload.value")
            cond["in"] = wide[m["name"]]
            m["version"] = 2
    spec = parse(doc, base=RECIPE)
    by_name = {m.name: m for m in spec.mappings}
    assert by_name["lot-1-done"].version == 2 and by_name["lot-2-done"].version == 2
    plain = {m["name"]: m for m in _doc()["mappings"]}

    def run(mapping, rec):
        return M.apply(mapping["fields"], rec) if M.takes(mapping.get("when"), rec) else None

    mine = {m["name"]: m for m in doc["mappings"]}
    # what the recipe as shipped does with a 3, and what the widened one does
    assert run(plain["lot-1-done"], _lots(3)) is None and run(plain["lot-2-done"], _lots(3)) is None
    assert [run(mine[n], _lots(3))["seq"] for n in ("lot-1-done", "lot-2-done")] == [1, 2]
    # the same node keys every reading of the counter, so 1, then 2, then 3 is one delivery per lot and never two
    assert {M.lookup({"payload": _lots(v).payload}, mine[n]["key"]) for n in ("lot-1-done", "lot-2-done") for v in (1, 2, 3)} == {LOTS}


@pytest.mark.parametrize("status", ["Uncertain", "Bad", "BadNodeIdUnknown", "UncertainLastUsableValue", "", None])
def test_a_reading_that_is_not_good_is_no_finished_lot(status):
    assert all(_apply(m, _lots(2, status=status)) is None for m in ("lot-1-done", "lot-2-done"))
    assert _apply("lot-1-done", _lots(1, status="Good")) is not None


def test_a_milestone_is_keyed_on_the_counters_node_not_on_the_reading():
    spec = parse(_doc(), base=RECIPE)
    keys = {m.name: m.key for m in spec.mappings if m.name.startswith("lot-")}
    assert keys == {"lot-1-done": "$.payload.node", "lot-2-done": "$.payload.node"}
    # the same counter stamped anew (a reconnect, a restart of the press's server) is the same milestone under the same key
    a = _lots(1)
    b = dataclasses.replace(a, record_id="lots_done@2#def",
                            payload={**a.payload, "source_time": "2026-12-19T23:00:00.000Z", "received_at": "2026-12-19T23:00:01Z"})
    assert a.record_id != b.record_id
    assert M.lookup({"payload": a.payload}, "$.payload.node") == M.lookup({"payload": b.payload}, "$.payload.node")


def test_the_park_machine_reads_only_a_reading_that_is_good():
    when = _doc()["service"]["park"]["machine"]["when"]
    assert M.takes(when, _value("state", "Parked")) is True
    assert M.takes(when, _value("state", "Parked", status="Uncertain")) is False
    assert M.takes(when, _value("state", "Parked", status="Bad")) is False
    assert M.takes(when, _value("parts", 3)) is False


def test_the_state_and_the_program_carry_the_readings_status_into_the_evidence():
    assert _apply("press-state", _value("state", "Running", status="Uncertain"))["status"] == "Uncertain"
    assert _apply("press-program", _value("program_hash", "ab", status="Bad"))["status"] == "Bad"


def test_the_parts_counter_is_kept_as_a_summary_and_is_no_milestone():
    assert _mapping("press-parts")["summarize"]["change"] == {"parts": 100} and _mapping("press-parts")["to"] == "evidence"
    assert all(_apply(m, _value("parts", n)) is None for m in ("lot-1-done", "lot-2-done") for n in (1, 2, 100, 200))


def test_a_gap_is_mapped_as_a_gap_and_a_value_is_not():
    gap = Record(record_id="gap-r1-1", payload={"kind": "gap", "reason": "server_restart", "from": "2026-12-19T22:00:00Z",
                                                "to": "2026-12-19T22:00:09Z", "nodes": ["state", "parts"]},
                 source="press", observed_at=None, meta={})
    got = _apply("press-gap", gap)
    assert got["reason"] == "server_restart" and got["from"] < got["to"]
    assert json.loads(got["nodes"]) == ["state", "parts"] if isinstance(got["nodes"], str) else got["nodes"] == ["state", "parts"]
    assert _apply("press-gap", _value("state", "Idle")) is None
    assert all(_apply(m["name"], gap) is None for m in _doc()["mappings"] if m["name"] != "press-gap")


# ── the recipe through the runtime ──────────────────────────────────────────────

class PressLink(O.FakeLink):
    """What a real press does when its park node is written: finish the part, then stand."""

    async def write(self, ref, value):
        await super().write(ref, value)
        if ref.text.endswith(PARK_NODE) and value is True:
            asyncio.get_running_loop().call_later(0.05, self.m.set, "s=Press1.State", "ParkRequested")
            asyncio.get_running_loop().call_later(0.25, self.m.set, "s=Press1.State", "Parked")


class Press(O.FakeMachine):
    def __init__(self):
        super().__init__({"s=Press1.State": "Idle", "s=Press1.Parts": 98, "s=Press1.LotsDone": 0, "s=Press1.ProgramHash": "9f2c41d7a0b1",
                          "s=Press1.EnergyKwh": 12.5, "s=Press1.OperatorBadge": BADGE})

    def link(self, settings, logger=None):
        return PressLink(self, settings)


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _recipe(tmp_path, port):
    """The recipe as written, pointed at the fakes: the identity, a local receiver, a local evidence folder, the contract
    the test agent works. Nothing else changes."""
    from theprotocol.proxy.evidence import keygen
    doc = _doc()
    base = F.spec_doc(tmp_path)
    doc["registry"], doc["identity"], doc["state"] = base["registry"], dict(base["identity"]), str(tmp_path / "state.db")
    for k in ("client_id", "client_secret"):
        doc["identity"][k] = doc["identity"][k].replace("file:.env.secret", f"file:{tmp_path}/.env.secret")
    (tmp_path / "hook.txt").write_text("w" * 32)
    if not (tmp_path / "evidence.pem").exists():           # a second start in the same folder keeps the signing key
        keygen(str(tmp_path / "evidence.pem"))
    doc["sources"]["events"]["config"].update(listen=f"127.0.0.1:{port}", secret=f"file:{tmp_path}/hook.txt")
    doc["sources"]["press"]["config"].update(check_every_s=0.05)
    pki = O.make_pki(tmp_path / "pki")                    # the proxy's key and certificate, the press's certificate (pinned)
    for where in (doc["sources"]["press"]["config"], doc["sinks"]["park"]["config"]):
        where["security"].update(certificate_file=pki["client"], private_key=f"file:{pki['client_key']}",
                                 server_certificates=[pki["server"]])
    doc["sinks"]["evidence"]["config"].update(dir=str(tmp_path / "export"), signing_key=f"file:{tmp_path}/evidence.pem")
    for m in doc["mappings"]:
        if m["name"] in ("lot-1-done", "lot-2-done"):
            m["fields"]["contract_id"] = CONTRACT
    doc["service"] = {**doc["service"], "enabled": False}
    doc["service"].pop("listen")
    doc["retry"] = {"first_s": 0.01, "max_s": 0.05, "attempts": 4}
    return doc


@pytest.fixture
def press(monkeypatch):
    m = Press()
    monkeypatch.setattr(OpcUaSource, "link_factory", staticmethod(m.link))
    monkeypatch.setattr(OpcUaSource, "reconnect_min_s", 0.02)
    monkeypatch.setattr(OpcUaSource, "reconnect_max_s", 0.1)
    monkeypatch.setattr(OpcUaSink, "link_factory", staticmethod(m.link))
    monkeypatch.setattr(OpcUaSink, "reconnect_min_s", 0.02)
    monkeypatch.setattr(OpcUaSink, "reconnect_max_s", 0.1)
    return m


@contextlib.asynccontextmanager
async def _running(tmp_path, reg, edit=None):
    """The recipe as written, running; `edit` changes the document first (a site's own changes: a version, a contract id)."""
    from theprotocol.proxy.runtime import Proxy
    doc = _recipe(tmp_path, _port())
    if edit is not None:
        edit(doc)
    p = Proxy(parse(doc, base=RECIPE), transport=reg.transport, service=False, poll_s=0.01,
              report_every_s=0.05, park_repeat_s=60.0)
    p.report_floor_s = 0.02
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    try:
        await until(lambda: p.targets["park"].control_connected(), timeout=8, what="the park lane")
        yield p
    finally:
        stop.set()
        await asyncio.wait_for(task, 20)
        p.close()


def _evidence(tmp_path):
    out = []
    for f in sorted((tmp_path / "export").glob("evidence-*.jsonl")):
        out.extend(json.loads(ln)["event"] for ln in f.read_text().splitlines())
    return out


def _lines(tmp_path, kind):
    return [e["data"] for e in _evidence(tmp_path) if e.get("event_type") == kind]


async def test_a_finished_lot_is_the_milestones_evidence_once_and_the_rest_is_in_the_evidence(press, tmp_path):
    reg = FoundryRegistry()
    async with _running(tmp_path, reg):
        await until(lambda: _lines(tmp_path, "press-state") and _lines(tmp_path, "press-operator"), timeout=10, what="the first readings")
        press.set("s=Press1.Parts", 99)
        press.set("s=Press1.Parts", 100)
        press.set("s=Press1.LotsDone", 1)
        press.set("s=Press1.ProgramHash", "00ff00ff00ff")
        press.set("s=Press1.State", "Running")
        press.set("s=Press1.EnergyKwh", 14.0)
        await until(lambda: len(reg.submissions) == 1, timeout=10, what="the lot's evidence")
        await until(lambda: _lines(tmp_path, "press-energy") and len(_lines(tmp_path, "press-program")) == 2,
                    timeout=10, what="the program's change and the energy summary")
        # the connection drops and a new subscription starts with the counter's current value: the same reading again,
        # stamped anew (a new record, a new id), so the same milestone under the same key, and the lot is not delivered twice
        press.break_sessions()
        press.times["s=Press1.LotsDone"] += datetime.timedelta(minutes=10)
        await until(lambda: _lines(tmp_path, "press-gap"), timeout=10, what="the gap of the lost session")
        await until(lambda: press.live() >= 1, timeout=10, what="the new session")
        press.set("s=Press1.Parts", 101)
        await asyncio.sleep(0.5)
        assert len(reg.submissions) == 1, "the lot was delivered more than once"
        press.set("s=Press1.Parts", 200)
        press.set("s=Press1.LotsDone", 2)
        await until(lambda: len(reg.submissions) == 2, timeout=10, what="the second lot's evidence")
        await until(lambda: _lines(tmp_path, "press-parts") and _lines(tmp_path, "press-parts")[-1]["summary"]["last"]["parts"] == 200,
                    timeout=10, what="the parts counter's summary, at once when it moved by a lot")
    assert [(c, s) for c, s, _k, _b in reg.submissions] == [(CONTRACT, 1), (CONTRACT, 2)]
    evidence = reg.submissions[0][3]["deliverable"]["evidence"]
    assert evidence["lots_done"] == 1 and evidence["source_time"] and evidence["server_time"] and evidence["received_at"]
    assert reg.submissions[0][2] != reg.submissions[1][2]
    assert {d["state"] for d in _lines(tmp_path, "press-state")} == {"Idle", "Running"}
    assert [d["program_sha"] for d in _lines(tmp_path, "press-program")][-1] == "00ff00ff00ff"
    summary = _lines(tmp_path, "press-energy")[-1]["summary"]
    assert summary["last"]["energy_kwh"] == 14.0 and summary["why"] in ("change", "window", "full")
    # the person's field is in the evidence folder on the box and nowhere else
    assert [d["badge"] for d in _lines(tmp_path, "press-operator")] == [BADGE]
    assert BADGE not in json.dumps(reg.submissions) and BADGE not in json.dumps(reg.reports)
    assert press.writes == [] and press.calls == [], "nothing was written to the press"


async def test_two_lots_finished_while_the_proxy_was_away_are_both_delivered_once_it_is_back(press, tmp_path):
    reg = FoundryRegistry()
    async with _running(tmp_path, reg):
        await until(lambda: _lines(tmp_path, "press-state"), timeout=10, what="the first readings")
        press.down = True
        press.break_sessions()
        await until(lambda: press.live() == 0, timeout=5, what="the loss of the session")
        press.set("s=Press1.LotsDone", 2)                      # the press counted two lots with nobody reading
        press.set("s=Press1.Parts", 200)
        await asyncio.sleep(0.3)
        assert reg.submissions == []
        press.down = False
        await until(lambda: len(reg.submissions) == 2, timeout=15, what="both milestones after the gap")
        await asyncio.sleep(0.5)
    assert sorted((c, s) for c, s, _k, _b in reg.submissions) == [(CONTRACT, 1), (CONTRACT, 2)]
    assert _lines(tmp_path, "press-gap"), "the gap is in the evidence"


def _lots_in_the_outbox(p):
    """The statuses of each lot mapping's records (a lot sent again under a new version is a second record)."""
    return {m: sorted(r[0] for r in p.outbox._x("SELECT status FROM outbox WHERE mapping = ?", (m,)).fetchall())
            for m in ("lot-1-done", "lot-2-done")}


def _ready_to_retry(doc):
    doc["retry"] = {"first_s": 0.01, "max_s": 0.05, "attempts": 8}


@pytest.mark.parametrize("away,run", [(1, 0), (2, 0), (2, 1), (2, 2), (2, 3)])
async def test_two_lots_behind_a_short_outage_are_both_delivered_in_order_and_neither_ends_in_the_dead_letters(press, tmp_path, away, run):
    """The registry takes milestones IN ORDER (409 for lot 2 while lot 1 is pending). The first submissions answer 503 (the
    connection is not back yet), the waits are jittered, so lot 2 can come before lot 1: that is "not yet", never a refusal."""
    reg = FoundryRegistry(away=away)
    async with _running(tmp_path, reg, edit=_ready_to_retry) as p:
        await asyncio.sleep(0.15)
        press.set("s=Press1.LotsDone", 2)
        await until(lambda: len(reg.submissions) == 2, timeout=15, what="both lots after the short outage")
        await asyncio.sleep(0.3)
        rows = _lots_in_the_outbox(p)
    assert [(c, s) for c, s, _k, _b in reg.submissions] == [(CONTRACT, 1), (CONTRACT, 2)]
    assert rows == {"lot-1-done": ["done"], "lot-2-done": ["done"]}, (rows, reg.attempts)
    assert reg.attempts[-2:] == [(1, 200), (2, 200)] and (1, 503) in reg.attempts


def _widen_and_keep_the_version(doc):
    for m in doc["mappings"]:
        wide = {"lot-1-done": [1, 2, 3], "lot-2-done": [2, 3]}.get(m["name"])
        if wide:
            next(c for c in m["when"]["all"] if c["path"] == "$.payload.value")["in"] = wide


def _widen_and_start_a_new_version(doc):
    _widen_and_keep_the_version(doc)
    for m in doc["mappings"]:
        if m["name"] in ("lot-1-done", "lot-2-done"):
            m["version"] = 2


async def test_the_widened_recipe_with_the_same_version_sends_only_the_lot_that_is_still_owed(press, tmp_path):
    """The README's advice for a press that goes on, run through the outbox: lot 1 is delivered, the proxy is away, the counter
    reads 3, and the proxy comes back with the readings widened and the version kept: lot 2 goes out, lot 1 does not again."""
    reg = FoundryRegistry()
    async with _running(tmp_path, reg, edit=_ready_to_retry):
        await asyncio.sleep(0.15)
        press.set("s=Press1.LotsDone", 1)
        await until(lambda: len(reg.submissions) == 1, timeout=10, what="lot 1")
    press.set("s=Press1.LotsDone", 3)                          # the press went on with another job while the proxy was away
    def widened(doc):
        _ready_to_retry(doc)
        _widen_and_keep_the_version(doc)
    async with _running(tmp_path, reg, edit=widened) as p:
        await until(lambda: len(reg.submissions) == 2, timeout=10, what="lot 2 after the widening")
        await asyncio.sleep(0.5)
        rows = _lots_in_the_outbox(p)
    assert [(c, s) for c, s, _k, _b in reg.submissions] == [(CONTRACT, 1), (CONTRACT, 2)]
    assert reg.attempts == [(1, 200), (2, 200)], "lot 1 was not sent a second time"
    assert rows == {"lot-1-done": ["done"], "lot-2-done": ["done"]}


async def test_a_new_version_sends_lot_1_again_and_the_registry_refuses_it(press, tmp_path):
    """The other half of the README's sentence: the version is part of the key, so a new version inside a running contract is
    a different record for lot 1, the registry has the lot, and the delivery is refused (a refusal, not a wait)."""
    reg = FoundryRegistry()
    async with _running(tmp_path, reg, edit=_ready_to_retry):
        await asyncio.sleep(0.15)
        press.set("s=Press1.LotsDone", 1)
        await until(lambda: len(reg.submissions) == 1, timeout=10, what="lot 1")
    press.set("s=Press1.LotsDone", 3)
    def widened_and_versioned(doc):
        _ready_to_retry(doc)
        _widen_and_start_a_new_version(doc)
    async with _running(tmp_path, reg, edit=widened_and_versioned) as p:
        await until(lambda: len(reg.submissions) == 2 and "dead" in _lots_in_the_outbox(p)["lot-1-done"], timeout=10,
                    what="lot 2 delivered and lot 1 refused")
        rows = _lots_in_the_outbox(p)
    assert rows == {"lot-1-done": ["dead", "done"], "lot-2-done": ["done"]}, rows
    assert (1, 409) in reg.attempts and [(c, s) for c, s, _k, _b in reg.submissions] == [(CONTRACT, 1), (CONTRACT, 2)]


async def test_a_new_version_started_while_the_counter_still_shows_2_delivers_both_lots_of_the_new_contract_at_once(press, tmp_path):
    """The README says to start a new version only when the counter is back at 0: with the counter still at 2 from the job
    before, the new version takes that reading as its own and both lots of the NEW contract go out with the first reading."""
    first = FoundryRegistry()
    async with _running(tmp_path, first, edit=_ready_to_retry):
        await asyncio.sleep(0.15)
        press.set("s=Press1.LotsDone", 2)
        await until(lambda: len(first.submissions) == 2, timeout=10, what="the first contract's lots")
    second = FoundryRegistry()
    def next_contract(doc):
        _ready_to_retry(doc)
        for m in doc["mappings"]:
            if m["name"] in ("lot-1-done", "lot-2-done"):
                m["version"] = 2
                m["fields"]["contract_id"] = "ctr_press_next"
    async with _running(tmp_path, second, edit=next_contract):
        await until(lambda: len(second.submissions) == 2, timeout=10, what="both lots of the new contract at the first reading")
    assert [(c, s) for c, s, _k, _b in second.submissions] == [("ctr_press_next", 1), ("ctr_press_next", 2)]


async def test_a_lot_the_press_reports_with_a_status_that_is_not_good_is_not_delivered(press, tmp_path):
    reg = FoundryRegistry()
    async with _running(tmp_path, reg):
        await until(lambda: _lines(tmp_path, "press-state"), timeout=10, what="the first readings")
        press.set("s=Press1.LotsDone", 1, status="Uncertain")
        await asyncio.sleep(0.8)
        assert reg.submissions == [], "an uncertain reading is no finished lot"
        press.set("s=Press1.LotsDone", 1)                      # the same value, now with a good status
        await until(lambda: len(reg.submissions) == 1, timeout=10, what="the lot once its reading is good")


async def test_a_lost_connection_and_a_restart_are_gaps_in_the_evidence(press, tmp_path):
    reg = FoundryRegistry()
    async with _running(tmp_path, reg):
        await until(lambda: _lines(tmp_path, "press-state"), timeout=10, what="the first state")
        press.break_sessions()
        await until(lambda: [g for g in _lines(tmp_path, "press-gap")], timeout=8, what="the gap of the lost session")
        await until(lambda: press.live() >= 1, timeout=8, what="the new session")
        press.restart()
        await until(lambda: len(_lines(tmp_path, "press-gap")) >= 2, timeout=8, what="the gap of the restart")
    gaps = _lines(tmp_path, "press-gap")
    assert {g["reason"] for g in gaps} <= {"connection_lost", "server_restart"} and gaps[0]["from"] <= gaps[0]["to"]


async def test_a_suspension_writes_the_park_node_and_nothing_else_and_the_press_stands(press, tmp_path):
    reg = FoundryRegistry()
    async with _running(tmp_path, reg) as p:
        await until(lambda: _lines(tmp_path, "press-state"), timeout=10, what="the press's state")
        press.set("s=Press1.State", "Running")
        await until(lambda: p.park.get("machine", {}).get("state") == "working", timeout=10, what="the press working")
        reg.status = "suspended"
        await until(lambda: press.writes, timeout=8, what="the park request")
        await until(lambda: p.park.get("machine", {}).get("state") == "parked", timeout=8, what="the press parked")
        await asyncio.sleep(0.3)
    assert [(ref.split(";")[-1], v) for ref, v in press.writes] == [(PARK_NODE, True)]
    assert press.calls == []
    assert reg.submissions == [], "the agent is held: the registry takes no submission"
