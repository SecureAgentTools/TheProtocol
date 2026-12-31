"""91-CA A9: what an act will do (`act_facts`), the rules without a database: what is taken and what is refused, the digest of a request
with and without them, and the comparison a use makes."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from agentvault_registry.services import chat_act_facts as af
from agentvault_registry.services import chat_approvals as ca

FACTS = {"does": ["Rolls the harbour networks to the new release", "Reads every network back"], "where": ["North", "Quay operator"],
         "version": {"from": "V0912", "to": "V0913"}, "way_back": "Yes: a second run puts the last images back",
         "starts": "2027-01-04T05:05:00+00:00"}


def _with(**over):
    return {**FACTS, **over}


def _status(raw):
    with pytest.raises(ca.ApprovalError) as e:
        ca.normalize_act_facts(raw)
    assert e.value.status_code == 422, e.value.detail
    return e.value.detail


def test_the_facts_are_recorded_with_every_key_and_plain_spacing():
    got = ca.normalize_act_facts({"does": ["  Restarts \n one   registry "], "way_back": "None", "starts": "2027-01-04T06:05:00+01:00"})
    assert got == {"does": ["Restarts one registry"], "where": [], "version": None, "way_back": "None",
                   "starts": "2027-01-04T05:05:00+00:00"}
    assert ca.normalize_act_facts(None) is None
    assert ca.normalize_act_facts(FACTS) == FACTS


@pytest.mark.parametrize("raw,says", [
    (["a list"], "is an object"),
    (_with(note="free text"), "not note"),
    (_with(does=["x"] * 7), "1 to 6 lines"),
    (_with(does=[]), "1 to 6 lines"),
    (_with(does="one line"), "1 to 6 lines"),
    (_with(does=["x" * 161]), "1 to 160"),
    (_with(does=[""]), "1 to 160"),
    (_with(does=[7]), "a line of words"),
    (_with(where=["n"] * 13), "up to 12 names"),
    (_with(where=["n" * 61]), "1 to 60"),
    (_with(version={"from": "V1"}), "from"),
    (_with(version={"from": "V1", "to": "V2", "by": "x"}), "from"),
    (_with(way_back="Maybe"), "\"None\" or begins"),
    (_with(way_back="Yes: "), "\"None\" or begins"),
    ({"does": ["x"]}, "way_back"),
    (_with(way_back="Yes: " + "w" * 196), "1 to 200"),
    (_with(starts="2027-01-04T05:05:00"), "with its zone"),
    (_with(starts="tomorrow"), "with its zone"),
    (_with(starts=12), "with its zone"),
])
def test_what_cannot_stand_is_refused_by_name(raw, says):
    assert says in _status(raw)


@pytest.mark.parametrize("line", [
    "Sends the list to https://example.org/x", "See www.example.org", "Mail ops@example.org about it", "Writes to did:theprotocol:abc",
    "Connects to 10.0.0.7", "Points example.cloud at the new box", "Tells room:abc@https://a.example",
])
def test_an_address_in_a_line_or_a_name_is_refused(line):
    assert "names an address" in _status(_with(does=[line]))
    assert "names an address" in _status(_with(where=[line[:60]])) or len(line) > 60


@pytest.mark.parametrize("line", [
    "Runs run.sh, main.py and compose.yml", "Moves V0912 to V0913, e.g. one network at a time", "Pays 3.5 ECU, i.e. once",
])
def test_file_names_versions_and_sums_are_not_addresses(line):
    assert ca.normalize_act_facts(_with(does=[line]))["does"] == [line]


@pytest.mark.parametrize("line", ["Keeps the old volume‮", "Keeps​ the old volume", "Keeps the old\x07 volume"])
def test_a_character_that_reads_differently_from_what_it_is_is_refused(line):
    assert "not plain text" in _status(_with(does=[line]))


def _sized(total: int) -> dict:
    for names in range(12, 0, -1):
        for way in range(1, 196):
            raw = {"does": ["x" * 160] * 6, "where": ["y" * 60] * names, "way_back": "Yes: " + "z" * way,
                   "version": {"from": "v" * 60, "to": "w" * 60}}
            if len(ca.canonical(af.normalize(raw))) == total:
                return raw
    raise AssertionError(f"no facts of {total} bytes")


def test_two_thousand_bytes_stand_and_one_more_does_not():
    assert len(ca.canonical(ca.normalize_act_facts(_sized(2000)))) == 2000
    assert "at most 2000 bytes; these are 2001" in _status(_sized(2001))


def _request_facts(**over):
    at = dt.datetime(2027, 1, 4, 5, 0, tzinfo=dt.timezone.utc)
    return ca.request_facts(approval_id="apr_x", conversation_id="c1", org_id="o1", requester_agent_did="did:a", title="t", reason=None,
                            unlocks="u", artifact_sha256="ab" * 32, artifact_label=None, production_impact=True, created_at=at,
                            expires_at=at + dt.timedelta(hours=1), client_ref="ref-00001", **over)


# the canonical bytes a request without facts had before 91-CA, so its digest is the same
BEFORE = (b'{"approval_id":"apr_x","artifact_label":null,"artifact_sha256":"' + b"ab" * 32 + b'","client_ref":"ref-00001",'
          b'"conversation_id":"c1","created_at":"2027-01-04T05:00:00+00:00","expires_at":"2027-01-04T06:00:00+00:00","org_id":"o1",'
          b'"production_impact":true,"reason":null,"requester_agent_did":"did:a","title":"t",'
          b'"type":"theprotocol.chat-approval.request.v1","unlocks":"u"}')


def test_a_request_without_facts_is_written_byte_for_byte_as_before():
    assert ca.canonical(_request_facts()) == BEFORE == ca.canonical(_request_facts(act_facts=None))


def test_the_facts_are_inside_the_digest_the_decision_signs():
    a, b = _request_facts(act_facts=FACTS), _request_facts(act_facts=_with(way_back="None"))
    assert a["act_facts"] == FACTS and len({ca.digest(a), ca.digest(b), ca.digest(_request_facts())}) == 3


@pytest.mark.parametrize("sent,says", [
    (_with(does=[FACTS["does"][0], "Reads one network back"]), "line 2 of \"What it will do\""),
    (_with(does=FACTS["does"][:1]), "line 2 of \"What it will do\": the card says \"Reads every network back\", the act says nothing"),
    (_with(where=["North"]), "\"Where\""),
    (_with(version=None), "\"Version\""),
    (_with(way_back="None"), "\"Way back\""),
    (_with(starts=None), "\"Starts\""),
])
def test_the_refusal_names_the_first_line_that_differs(sent, says):
    got = af.refusal(FACTS, sent)
    assert says in got and got.endswith("Nothing opened"), got


def test_a_use_opens_only_what_the_card_showed():
    assert af.refusal(None, None) is None and af.refusal(FACTS, dict(FACTS)) is None
    assert "showed no facts" in af.refusal(None, FACTS)
    assert "must bring the same act_facts" in af.refusal(FACTS, None) and FACTS["does"][0] in af.refusal(FACTS, None)


def _row(facts):
    at = dt.datetime(2027, 1, 4, 5, 0, tzinfo=dt.timezone.utc)
    return SimpleNamespace(requester_developer_id=None, requester_agent_did="did:a", is_plan=False, consumed_at=None, options=None,
                           status="approved", expires_at=at + dt.timedelta(hours=1), production_impact=True, artifact_sha256="ab" * 32,
                           decided_by_developer_id=1, facts=facts)


def test_the_single_use_compares_them_and_the_server_side_uses_bring_none():
    now = dt.datetime(2027, 1, 4, 5, 30, tzinfo=dt.timezone.utc)
    ask = dict(agent_did="did:a", act_sha256="ab" * 32, now=now, role="owner")
    assert ca.consume_refusal(_row({"act_facts": FACTS}), **ask, act_facts=dict(FACTS)) is None
    status, why = ca.consume_refusal(_row({"act_facts": FACTS}), **ask)          # pack draws and certificates call it this way
    assert status == 409 and "must bring the same act_facts" in why
    assert ca.consume_refusal(_row({}), **ask) is None


def test_a_steps_facts_are_those_of_its_newest_approved_change():
    at = dt.datetime(2027, 1, 4, 5, 0, tzinfo=dt.timezone.utc)
    row = SimpleNamespace(facts={"steps": [{"step": 1, "act_facts": {"does": ["first"]}}]})

    def change(n, status, minutes, does):
        return SimpleNamespace(step=n, status=status, decided_at=at + dt.timedelta(minutes=minutes), id=f"ama_{minutes}",
                               facts={"new": {"act_facts": {"does": [does]}}})
    changes = [change(1, "approved", 20, "third"), change(1, "approved", 10, "second"), change(1, "denied", 30, "never"),
               change(2, "approved", 40, "another step's")]
    assert ca.step_act_facts(row, 1, []) == {"does": ["first"]}
    assert ca.step_act_facts(row, 1, changes) == {"does": ["third"]}
    assert ca.step_act_facts(row, 3, changes) is None
