# SPDX-License-Identifier: Apache-2.0
"""A registry takes a DID in a form's `by` only of an agent of the same owner. The keeper's agents belong to several
accounts, so a refusal of `by` is answered once by the same form with "other" in the DID's place."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import keeper  # noqa: E402

LEAD = "did:theprotocol:registry.example:11111111-1111-1111-1111-111111111111"


def refusal(error, message):
    """The 422 as the registry sends it: its error envelope, the refusal's object as JSON text in both places."""
    text = json.dumps({"error": error, "message": message})
    return {"error": {"detail": text, "type": "validation_error", "code": None, "field": None, "context": None},
            "type": "https://registry.example/errors/validation_error", "title": "Validation Error", "status": 422,
            "detail": text, "instance": "/api/v1/agents/me/sessions/main"}


class Seat:
    """A registry that refuses a DID in `by`, or answers every form with the refusal it was given."""

    def __init__(self, always=None):
        self.always, self.sent = always, []

    def http(self, method, path, body=None, retry=True, timeout=60):
        self.sent.append(body)
        if self.always:
            return 422, refusal(self.always, "no"), {}
        if any(str(b).startswith("did:") for b in [body["by"]] + [c["by"] for c in body["calls"]]):
            return 422, refusal("by", "`by` is one of owner, order, other, or the DID of an agent of the same owner."), {}
        return 200, {"last_call": len(body["calls"]), "late": False}, {}


def chat_with(seat):
    chat = keeper.Chat({"agents": {}})
    chat.sending["release"] = seat
    return chat


def form():
    return {"state": "works", "by": LEAD, "calls": [{"n": 1, "at": "a", "by": LEAD}, {"n": 2, "at": "b", "by": "owner"},
                                                   {"n": 3, "at": "c", "by": "order"}]}


def bys(body):
    return [body["by"]] + [c["by"] for c in body["calls"]]


def test_a_refused_by_is_sent_again_as_other_and_so_from_the_first_time_on():
    seat, sent = Seat(), form()
    chat = chat_with(seat)
    assert chat.put_session("release", "main", sent)["last_call"] == 3
    assert [bys(b) for b in seat.sent] == [[LEAD, LEAD, "owner", "order"], ["other", "other", "owner", "order"]]
    assert sent == form()                                       # the keeper's own form keeps its names
    chat.put_session("release", "main", form())
    assert len(seat.sent) == 3 and bys(seat.sent[2]) == ["other", "other", "owner", "order"]
    chat.put_session("release", "second", form())
    assert bys(seat.sent[3])[0] == LEAD                         # another role of the seat asks for itself
    again = Seat()
    chat_with(again).put_session("release", "main", form())     # a keeper that starts again asks again
    assert bys(again.sent[0])[0] == LEAD


@pytest.mark.parametrize("error", ["state", "calls", "by"])
def test_any_other_refusal_stays_one(error):
    seat = Seat(error)
    chat = chat_with(seat)
    with pytest.raises(OSError, match="HTTP 422"):
        chat.put_session("release", "main", form())
    assert len(seat.sent) == (2 if error == "by" else 1)       # "by" is answered once, never in a ring
    with pytest.raises(OSError):
        chat.put_session("release", "main", form())
    assert len(seat.sent) == (3 if error == "by" else 2)


def test_the_refusal_is_read_from_text_and_from_a_plain_object_and_nothing_else():
    plain = {"detail": {"error": "by", "message": "no"}}
    assert keeper.refused_by(422, refusal("by", "no")) and keeper.refused_by(422, plain)
    for status, body in ((200, refusal("by", "no")), (422, refusal("state", "no")), (422, {"detail": "by is wrong"}),
                         (422, {"detail": "[1]"}), (422, {"detail": None}), (422, "by"), (422, {})):
        assert not keeper.refused_by(status, body)
