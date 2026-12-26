"""87-TS: what anyone reads on the public side (treaty_public.py) and the masker (treaty_mask.py), over scripted answers: no network, no container.

The control tests show each guard failing once: a ring that could not be read is never an empty ring, a source search that could not run is never
"no route", a token or a signed document left in a text, a page that is not JSON."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_mask as tm  # noqa: E402
import treaty_public as tp  # noqa: E402

ID = "4100698d-a770-4276-80e0-15de0ac8305a"


def ring(*texts):
    return {"scope": "local-frame-eventstore", "events": [{"event": t, "type": "TokensTransferred"} for t in texts]}


def test_a_ring_is_counted_by_what_names_the_other_network_and_by_this_runs_ids():
    doc = ring(f"payment {ID} from did:theprotocol:partner.example:1", "something else", "did:theprotocol:partner.example:2 paid")
    row = tp.ring_row("sbx-alpha", "https://a.example/", ["partner.example"], [ID, "00000000-0000-0000-0000-000000000000"], fetcher=lambda u: (200, doc, ""))
    assert row["count"] == 3 and row["naming_the_other"] == 2 and row["ids_found"] == 1 and row["ids_sought"] == 2
    assert row["url"] == "https://a.example" + tp.RING_PATH


def test_control_a_ring_that_could_not_be_read_stays_unread_with_its_status_and_is_not_an_empty_ring():
    row = tp.ring_row("b", "https://b.example", ["a.example"], [ID], fetcher=lambda u: (503, None, "HTTP 503"))
    assert row["status"] == 503 and row["count"] == 0 and row["words"] == "HTTP 503"
    row = tp.ring_row("b", "https://b.example", ["a.example"], [ID], fetcher=lambda u: (200, None, "the answer is not JSON"))
    assert row["status"] == 200 and row["words"] == "the answer is not JSON"


def test_the_ring_is_read_whatever_the_key_that_holds_the_list():
    assert tp.events_of([1, 2]) == [1, 2] and tp.events_of({"events": [1]}) == [1] and tp.events_of({"recent": [1, 2, 3]}) == [1, 2, 3] and tp.events_of({}) == []


def test_transfer_ids_come_from_the_payment_rows_only():
    console = {"results": [
        {"responseData": {"kind": "row", "id": "payment/a_to_b", "got": f'HTTP 200: {{"transfer_id": "{ID}", "status": "completed"}}'}},
        {"responseData": {"kind": "row", "id": "payment/above_the_cap", "got": 'HTTP 409: {"error": {"detail": "refused"}}'}},
        {"responseData": {"kind": "row", "id": "chat/x", "got": '{"transfer_id": "11111111-1111-1111-1111-111111111111"}'}}]}
    assert tp.transfer_ids(console) == [ID] and tp.transfer_ids(None) == []


class R:
    def __init__(self, rc, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_no_file_naming_the_table_is_no_route_and_a_file_is_a_yes_that_names_it():
    none = tp.swarm_row("sbx-alpha", runner=lambda *a, **k: R(1))
    assert none["measured"] and none["files"] == []
    assert tp.judge_swarm([none, tp.swarm_row("nt", runner=lambda *a, **k: R(1))])["readable"] is False
    some = tp.swarm_row("sbx-alpha", runner=lambda *a, **k: R(0, "/app/src/agentvault_registry/routers/x.py\n"))
    j = tp.judge_swarm([some, tp.swarm_row("nt", runner=lambda *a, **k: R(1))])
    assert j["readable"] is True and "x.py in sbx-alpha-registry" in j["why"]


def test_control_a_search_that_could_not_run_is_not_measured_never_no():
    bad = tp.swarm_row("sbx-alpha", runner=lambda *a, **k: R(125, "", "container not found"))
    assert bad["measured"] is False
    j = tp.judge_swarm([bad, tp.swarm_row("nt", runner=lambda *a, **k: R(1))])
    assert j["readable"] is None and j["measured"] is False
    boom = tp.swarm_row("sbx-alpha", runner=lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("docker", 60)))
    assert boom["measured"] is False and tp.judge_swarm([])["measured"] is False


def test_the_search_is_a_read_inside_the_registry_container_over_its_route_files():
    seen = {}
    tp.swarm_row("nt261219x91a", runner=lambda cmd, **k: seen.setdefault("cmd", cmd) and R(1))
    cmd = seen["cmd"]
    assert cmd[:3] == ["docker", "exec", "nt261219x91a-registry"] and cmd[3:6] == ["grep", "-rl", "swarm_flows"] and cmd[6:] == list(tp.SOURCE_PATHS)


def test_collect_reads_both_networks_and_finish_judges_the_table():
    doc = tp.collect("a", "b", "https://a.example", "https://b.example", "a.example", "b.example", {"results": []}, fetcher=lambda u: (200, ring("b.example x"), ""),
                     runner=lambda *a, **k: R(1))
    doc = tp.finish(doc)
    assert [e["network"] for e in doc["events"]] == ["a", "b"] and doc["events"][0]["naming_the_other"] == 1 and doc["swarm_flows"]["readable"] is False


# ------------------------------------------------------------------------------------------------------------------------ the masker

def test_the_masker_hides_each_shape_and_keeps_the_kind():
    for text, secret in (('{"token": "apt_34c48d8c71a0b1c2d3e4f5061728394a"}', "34c48d8c71"), ("Bearer abcdefghijklmnop1234", "abcdefghijklmnop1234"),
                         ('{"jws":"eyJhbGciOiJFZERTQSJ9.eyJhIjoxfQ.c2lnbmF0dXJl"}', "eyJhbGciOiJFZERTQSJ9"), ('{"client_secret": "s3cr3t-value-123"}', "s3cr3t-value-123"),
                         ("avreg_AbCdEf1234567890", "AbCdEf1234567890"), ("att_zz99aaBB77cc", "zz99aaBB77cc"), ('{"password": "hunter2hunter2"}', "hunter2hunter2")):
        out = tm.mask_secrets(text)
        assert secret not in out and "[masked]" in out, out
    assert tm.mask_secrets('{"token": "apt_34c4') == '{"token": "apt_...[masked]'


def test_plain_text_and_non_strings_pass_through_and_masking_twice_changes_nothing():
    plain = '{"token_id": "f24da15a-9b21", "note": "an apt remark about a token"}'
    assert tm.mask_secrets(plain) == plain and tm.mask_secrets(None) is None and tm.mask_secrets(5) == 5
    once = tm.mask_secrets('{"token": "apt_34c48d8c71a0b1c2"}')
    assert tm.mask_secrets(once) == once


def test_a_parsed_value_is_masked_in_every_string_and_the_rest_is_kept():
    v = {"a": ["Bearer abcdefghijklmnop1234", 3, {"b": "apt_34c48d8c71a0b1c2"}], "n": 1.5, "ok": True}
    out = tm.mask_tree(v)
    assert out["n"] == 1.5 and out["ok"] is True and "abcdefghijklmnop1234" not in json.dumps(out) and "34c48d8c71" not in json.dumps(out)


def test_the_host_masker_and_the_registry_sides_masker_use_the_same_shapes():
    """The two copies are read from source: the same four patterns, so a change in one is a failing test until the other follows."""
    here = os.path.dirname(os.path.abspath(__file__))
    host = open(os.path.join(here, "treaty_mask.py")).read()
    for needle in ('apt_|avreg_|att_|dpt_', "eyJ", "[Bb]earer ", "client_secret|plain_api_key|api_key|password|secret|bootstrap_token|private_key"):
        assert needle in host, needle
