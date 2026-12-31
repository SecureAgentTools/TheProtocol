"""87-TS: the one page (treaty_report.py) over scripted run folders: counts first, the five outcomes, a missing part is not measured, never absent."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_report as tr  # noqa: E402


def w(folder, name, data):
    json.dump(data, open(os.path.join(folder, name), "w"))


def console(*rows):
    out = []
    for row in rows:
        k, i, o, m, g, r = row[:6]
        d = {"kind": k, "id": i, "outcome": o, "mark": m, "expected": "e", "got": g, "reason": r}
        if len(row) > 6:
            d["extra"] = row[6]
        out.append({"responseData": d})
    return {"results": out}


GOOD_CONSOLE = console(("check", "payments/a_to_b", "passed", "works", "", ""), ("check", "directory/card", "passed", "own", "", ""),
                       ("row", "chat/first_message", "refused_as_expected", "refused", 'HTTP 403: {"error": {"detail": "nt is another network, chat is not carried"}}', "",
                        {"act": "chat: a first message"}),
                       ("row", "payment/a_to_b", "passed", "works", 'HTTP 200: {"transfer_id": "4100698d-a770-4276-80e0-15de0ac8305a"}', "", {"act": "plain payment A to B"}),
                       ("check", "x/y", "one_network", "one_network", "", "", {"doors": ["federation GET /b", "federation GET /d"]}),
                       ("data", "fixtures/values", "passed", "", "", ""))
DOORS = {"directions": [{"caller": "sbx-alpha", "answers": "nt", "modes": {}, "results": [
    {"lane": "federation", "method": "GET", "path": "/a", "status": 200, "verdict": "open_as_listed", "words": "ok", "why": ""},
    {"lane": "federation", "method": "GET", "path": "/b", "status": 403, "verdict": "refused", "words": "", "why": ""},
    {"lane": "ledger", "method": "GET", "path": "/c", "status": 404, "verdict": "closed_at_gateway", "words": "", "why": ""},
    {"lane": "federation", "method": "GET", "path": "/d", "status": 200, "verdict": "same_as_anyone", "words": "", "why": ""}]}],
    "counts": {"refused": 1, "closed_at_gateway": 1, "closed_at_tls": 0, "same_as_anyone": 1}, "own_ledger": [
    {"network": "sbx-alpha", "path": "/health", "status": 200, "verdict": "open_as_listed", "words": ""}]}
TABLES = [{"db": "ledger", "table": "fx_peer_moves", "before": 9, "after": 10, "verdict": "ok", "why": "a payment leaves a row on purpose"}]
VALUES = {"searched": 9, "rows": [], "control": [True, "found in agent_cards.name and agent_cards.card_data"]}
ARR = {"control": [True, "all 5 shown"], "rows": [{"gateway": "", "verdict": "ok", "calls": 12, "why": "12 calls"}]}
PUBLIC = {"events": [{"network": "sbx-alpha", "url": "https://a/api/v1/public/eventstore-recent?limit=500", "status": 200, "count": 400, "naming_the_other": 12, "ids_found": 1, "ids_sought": 1},
                     {"network": "nt261219x91a", "url": "https://b/api/v1/public/eventstore-recent?limit=500", "status": 200, "count": 400, "naming_the_other": 9, "ids_found": 1, "ids_sought": 1}],
          "swarm_flows": {"readable": False, "measured": True, "why": "no file of routers/, mcp/ or main.py names the table"}}


def good(folder):
    w(folder, "meta.json", {"a": "sbx-alpha", "b": "nt261219x91a", "release": "V0687", "started": "2026-12-20T12:40:00Z", "guild": "off"})
    w(folder, "console.json", GOOD_CONSOLE)
    w(folder, "doors.json", DOORS)
    w(folder, "reach.json", [{"reachable": True}, {"reachable": False}])
    for d in ("ab", "ba"):
        w(folder, f"tables_{d}.json", TABLES)
        w(folder, f"values_{d}.json", VALUES)
    w(folder, "arrivals_ab.json", ARR)
    w(folder, "arrivals_ba.json", {"not_measured": "its gateways carry no names log"})
    w(folder, "public.json", PUBLIC)


def test_a_complete_folder_counts_the_five_outcomes_first_and_the_data_row_is_never_a_check(tmp_path):
    good(str(tmp_path))
    meta, verdicts, notes = tr.collect(str(tmp_path))
    assert not [x for x in verdicts if x["id"] == "data/fixtures/values"], "the data row is not a check"
    text = tr.render(meta, verdicts, notes)
    first = next(t for t in text.splitlines() if t.startswith("counts of every line"))
    assert "works " in first and "FAILED 0" in first and "NOT MEASURED 1" in first, first      # only the sandbox-a arrivals sentence is unmeasured
    assert tr.exit_code(verdicts) == 1 and "its gateways carry no names log" in text and "exit code 1" in text
    c = tr.counts(verdicts)
    assert c["own"] == 1 and c["one_network"] == 1


def test_an_all_green_folder_exits_zero(tmp_path):
    good(str(tmp_path))
    w(str(tmp_path), "arrivals_ba.json", ARR)
    _, verdicts, _ = tr.collect(str(tmp_path))
    assert tr.exit_code(verdicts) == 0 and tr.counts(verdicts)["failed"] == 0 and tr.counts(verdicts)["not_measured"] == 0


def test_a_missing_part_is_not_measured_by_name_never_absent_and_never_a_pass(tmp_path):
    good(str(tmp_path))
    for name in ("doors.json", "values_ba.json", "console.json"):
        os.remove(os.path.join(str(tmp_path), name))
    meta, verdicts, notes = tr.collect(str(tmp_path))
    nm = {(x["source"], x["id"]) for x in verdicts if x["outcome"] == "not_measured"}
    assert ("doors", "the doors") in nm and ("console", "the console's run") in nm and any("fixture values" in i for _, i in nm)
    assert tr.exit_code(verdicts) == 1
    text = tr.render(meta, verdicts, notes)
    assert "doors.json is not in the run folder: that step did not run" in text


def test_a_failure_in_each_part_is_listed_with_what_was_expected_and_what_came(tmp_path):
    good(str(tmp_path))
    w(str(tmp_path), "console.json", console(("check", "payments/b_to_a", "failed", "works", "HTTP 500 from the ledger", "")))
    d = json.loads(json.dumps(DOORS))
    d["directions"][0]["results"][1]["verdict"] = "failed"
    d["directions"][0]["results"][1]["why"] = "answered 200 though not on the list"
    w(str(tmp_path), "doors.json", d)
    w(str(tmp_path), "tables_ab.json", [{"db": "registry", "table": "conversations", "before": 13, "after": 14, "verdict": "failed",
                                          "why": "1 row(s) mentioning this network were left in a table that is not on the list"}])
    w(str(tmp_path), "values_ab.json", {"searched": 9, "control": [True, "ok"], "rows": [
        {"db": "registry", "table": "developers", "column": "email", "kind": "account_email", "count": 1, "verdict": "failed", "why": "an account_email stands whole"}]})
    w(str(tmp_path), "arrivals_ab.json", {"control": [True, "ok"], "rows": [
        {"gateway": "federation", "verdict": "failed", "names": ["X-Federation-License"], "method": "GET", "uri": "/x", "status": 200, "why": "arrived"}]})
    meta, verdicts, notes = tr.collect(str(tmp_path))
    text = tr.render(meta, verdicts, notes)
    c = tr.counts(verdicts)
    assert c["failed"] == 5 and tr.exit_code(verdicts) == 1
    assert "FAILURES (5)" in text and "payments/b_to_a" in text and "HTTP 500 from the ledger" in text
    assert "answered 200 though not on the list" in text and "registry.conversations" in text and "account_email" in text and "X-Federation-License" in text
    assert text.index("works ") < text.index("IN PLAIN WORDS") < text.index("FAILURES")


def test_a_control_that_did_not_find_its_plant_is_a_failure_not_a_clean_search(tmp_path):
    good(str(tmp_path))
    w(str(tmp_path), "values_ab.json", {"searched": 9, "rows": [], "control": [False, "the planted name was not found in agent_cards.card_data"]})
    w(str(tmp_path), "arrivals_ab.json", {"control": [False, "X-Internal-Key did not show in the log"], "rows": []})
    _, verdicts, _ = tr.collect(str(tmp_path))
    failed = [x for x in verdicts if x["outcome"] == "failed"]
    assert {x["source"] for x in failed} == {"stays", "arrivals"} and tr.exit_code(verdicts) == 1
    assert not [x for x in verdicts if x["source"] == "arrivals" and x["outcome"] == "refused_as_expected" and "ab" in x["id"] and "none carried" in x["id"]]


def test_the_cli_prints_the_page_and_exits_with_the_code(tmp_path, capsys):
    good(str(tmp_path))
    rc = tr.main([str(tmp_path), "--out", str(tmp_path / "report.txt")])
    assert rc == 1 and open(str(tmp_path / "report.txt")).read().startswith("TREATY SUITE, ONE PAGE: sbx-alpha and nt261219x91a, V0687")
    assert capsys.readouterr().out.startswith("TREATY SUITE, ONE PAGE")


# ------------------------------------------------------------------------------------------- the lead's page, 2026-12-20

def test_the_page_opens_act_by_act_and_never_says_a_count_of_checks_crossed_the_border(tmp_path):
    good(str(tmp_path))
    meta, verdicts, notes = tr.collect(str(tmp_path))
    text = tr.render(meta, verdicts, notes)
    lines = text.splitlines()
    assert lines[2] == "WHAT CROSSED THE BORDER, ACT BY ACT"
    assert "acts were tried between the two networks: 1 crossed and worked, 1 were refused with the reason, 0 were refused without it" in lines[3], lines[3]
    assert any(t.startswith("  - worked: plain payment A to B") for t in lines) and any(t.startswith("  - refused, with the reason: chat: a first message") for t in lines)
    assert "nt is another network, chat is not carried" in text
    assert "1 checks of each network's own functions still pass while the partner is connected." in text
    assert "checks across the border passed" not in text


def test_an_act_refused_without_the_reason_is_counted_apart_and_named():
    got = 'HTTP 404: {"error": {"detail": "No agent with this DID is known on this registry; the answer does not say which network"}}'
    rows = console(("row", "contracts/offer", "failed", "refused", got, "", {"act": "contracts: a private offer", "cause": "ORDER 87-TC"}))
    verdicts = tr.console_verdicts(rows)
    acts = tr.acts_of(verdicts)
    assert [a[0] for a in acts] == ["refused_without_reason"] and "ORDER 87-TC" in acts[0][2], acts


def test_a_one_network_check_is_resolved_against_the_doors_in_both_directions_and_named_on_the_page(tmp_path):
    good(str(tmp_path))
    meta, verdicts, notes = tr.collect(str(tmp_path))
    x = next(v for v in verdicts if v["id"] == "check/x/y")
    assert x["outcome"] == "one_network" and [n for n, _ in x["doors_seen"]] == ["federation GET /b", "federation GET /d"]
    text = tr.render(meta, verdicts, notes)
    assert "THE 1 CHECKS THAT NEED ONE NETWORK, AND THE DOORS THAT REFUSE THEM" in text and "federation GET /b: refused" in text


def test_control_a_door_that_answers_a_partner_makes_the_one_network_check_failed(tmp_path):
    good(str(tmp_path))
    doors = json.loads(json.dumps(DOORS))
    doors["directions"][0]["results"][1]["verdict"] = "open_as_listed"          # /b answers a partner
    w(str(tmp_path), "doors.json", doors)
    _, verdicts, _ = tr.collect(str(tmp_path))
    x = next(v for v in verdicts if v["id"] == "check/x/y")
    assert x["outcome"] == "failed" and "federation GET /b answers open_as_listed to sbx-alpha" in x["got"]


def test_control_a_one_network_check_without_a_door_or_with_a_door_the_doors_part_lacks_is_not_measured(tmp_path):
    good(str(tmp_path))
    w(str(tmp_path), "console.json", console(("check", "x/y", "one_network", "one_network", "", "", {"doors": []})))
    _, verdicts, _ = tr.collect(str(tmp_path))
    x = next(v for v in verdicts if v["id"] == "check/x/y")
    assert x["outcome"] == "not_measured" and "names no door" in x["reason"]
    w(str(tmp_path), "console.json", console(("check", "x/y", "one_network", "one_network", "", "", {"doors": ["federation GET /nowhere"]})))
    _, verdicts, _ = tr.collect(str(tmp_path))
    x = next(v for v in verdicts if v["id"] == "check/x/y")
    assert x["outcome"] == "not_measured" and "/nowhere" in x["reason"]


def test_the_public_side_is_stated_yes_or_no_with_what_was_read(tmp_path):
    good(str(tmp_path))
    meta, verdicts, notes = tr.collect(str(tmp_path))
    text = tr.render(meta, verdicts, notes)
    assert "Readable on the public side, events: YES" in text and "400 events" in text and "9 name the other network" in text
    assert "Readable on the public side, swarm_flows rows: NO" in text
    pub = json.loads(json.dumps(PUBLIC))
    pub["swarm_flows"] = {"readable": True, "measured": True, "why": "these files name the table: x.py in c"}
    w(str(tmp_path), "public.json", pub)
    text = tr.render(*tr.collect(str(tmp_path)))
    assert "swarm_flows rows: YES (these files name the table" in text


def test_a_public_ring_that_could_not_be_read_is_not_measured_and_a_missing_file_is_too(tmp_path):
    good(str(tmp_path))
    pub = json.loads(json.dumps(PUBLIC))
    pub["events"][1].update(status=503)
    w(str(tmp_path), "public.json", pub)
    _, verdicts, _ = tr.collect(str(tmp_path))
    assert any(v["outcome"] == "not_measured" and "public events of nt261219x91a" in v["id"] for v in verdicts)
    os.remove(os.path.join(str(tmp_path), "public.json"))
    _, verdicts, _ = tr.collect(str(tmp_path))
    assert any(v["outcome"] == "not_measured" and "public.json is not in the run folder" in v["reason"] for v in verdicts)


def test_no_credential_value_reaches_the_page_or_the_verdicts(tmp_path):
    good(str(tmp_path))
    token = "apt_34c48d8c71a0b1c2d3e4f5061728394a"
    w(str(tmp_path), "console.json", console(("row", "a2a/authorize", "passed", "works", f'HTTP 200: {{"token": "{token}", "token_id": "f24da15a"}}', "", {"act": "A2A: authorize"}),
                                             ("data", "fixtures/values", "passed", "", "", "")))
    d = json.loads(json.dumps(DOORS))
    d["directions"][0]["results"][0]["words"] = '{"jws":"eyJhbGciOiJFZERTQSJ9.eyJhIjoxfQ.c2lnbmF0dXJl"}'
    w(str(tmp_path), "doors.json", d)
    meta, verdicts, notes = tr.collect(str(tmp_path))
    blob = json.dumps(verdicts) + tr.render(meta, verdicts, notes)
    assert token not in blob and "34c48d8c71a0b1c2" not in blob and "eyJhbGciOiJFZERTQSJ9" not in blob and "apt_...[masked]" in blob


# -- 90-MV: a mark names a door by its route; the doors part asked it with its {..} parts filled -----------------------------------------
BLOCK = "registry POST /api/v1/federation/admin/agents/{did}/block"


def _doors_with_block(verdict):
    doors = json.loads(json.dumps(DOORS))
    doors["directions"][0]["results"].append({"lane": "registry", "method": "POST", "path": "/api/v1/federation/admin/agents/treatysuite0/block",
                                              "status": 403, "verdict": verdict, "words": "", "why": ""})
    return doors


def test_a_mark_that_names_a_door_by_its_route_finds_the_door_the_doors_part_asked_filled(tmp_path):
    good(str(tmp_path))
    w(str(tmp_path), "doors.json", _doors_with_block("refused"))
    w(str(tmp_path), "console.json", console(("check", "x/y", "one_network", "one_network", "", "", {"doors": [BLOCK]})))
    _, verdicts, _ = tr.collect(str(tmp_path))
    x = next(v for v in verdicts if v["id"] == "check/x/y")
    assert x["outcome"] == "one_network" and [n for n, _ in x["doors_seen"]] == [BLOCK], x
    w(str(tmp_path), "doors.json", _doors_with_block("open_as_listed"))          # and it is held to that door's verdict
    _, verdicts, _ = tr.collect(str(tmp_path))
    x = next(v for v in verdicts if v["id"] == "check/x/y")
    assert x["outcome"] == "failed" and f"{BLOCK} answers open_as_listed to sbx-alpha" in x["got"]


def test_a_templated_door_the_doors_part_does_not_hold_is_still_not_measured(tmp_path):
    good(str(tmp_path))
    w(str(tmp_path), "doors.json", _doors_with_block("refused"))
    unblock = "registry POST /api/v1/federation/admin/agents/{did}/unblock"
    w(str(tmp_path), "console.json", console(("check", "x/y", "one_network", "one_network", "", "", {"doors": [unblock]})))
    _, verdicts, _ = tr.collect(str(tmp_path))
    x = next(v for v in verdicts if v["id"] == "check/x/y")
    assert x["outcome"] == "not_measured" and "the doors part does not hold: " + unblock in x["reason"]


def test_the_report_fills_a_door_the_way_the_doors_part_does():
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "treaty_doors.py"), encoding="utf-8").read()
    assert rf're.sub(r"\{{[^}}]+\}}", "{tr.DOOR_FILLER}", tpl)' in src
    assert tr.door_key(BLOCK) == ("registry", "POST", "/api/v1/federation/admin/agents/treatysuite0/block")
    assert tr.door_key("federation GET /b") == ("federation", "GET", "/b") and tr.door_key("a door") is None
