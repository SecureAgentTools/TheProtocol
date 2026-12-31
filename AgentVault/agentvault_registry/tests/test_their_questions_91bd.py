"""91-BD: the questions on a task of another registry come home with the one-task read, each with the fields an order's own read gives and
no other, cut to their lengths, the marks as a yes or no. A host that sends none leaves them out; a wrong shape gives none."""
from agentvault_registry.services import guild_cross_root as gcr, guild_questions

Q = {"id": 4, "asker_did": "did:theprotocol:asia.example:worker", "asker_name": "Harbor", "from_elsewhere": True,
     "question": "Is berth 4 in scope?", "question_taken_back": False, "question_removed_by_poster": False,
     "answer": "Yes.", "answer_taken_back": False, "asked_at": "2026-12-28T10:00:00+00:00", "answered_at": "2026-12-28T11:00:00+00:00"}


def told(questions):
    return gcr.their_order({"id": "gwo_1", "title": "t", "questions": questions})["questions"]


def test_a_question_comes_home_with_its_answer():
    assert told([Q]) == [Q]


def test_only_the_fields_of_an_orders_own_read_each_cut():
    long = {**Q, "home_registry_url": "https://asia.example", "question": "q" * 5000, "answer": "a" * 5000, "asker_name": "n" * 500,
            "asker_did": "d" * 500, "question_taken_back": "yes", "from_elsewhere": 1}
    (one,) = told([long])
    assert set(one) == set(Q)
    assert [len(one[k]) for k in ("question", "answer", "asker_name", "asker_did")] == [1000, 2000, 200, 255]
    assert one["question_taken_back"] is False and one["from_elsewhere"] is False      # a mark is a yes only when it is sent as one
    assert told([{**Q, "answer": {"text": "x"}, "asked_at": 7}])[0]["answer"] is None


def test_no_more_than_an_order_takes():
    assert len(told([{**Q, "id": n} for n in range(50)])) == guild_questions.PER_ORDER == 20


def test_a_wrong_shape_gives_none_and_an_older_host_sends_none():
    for wrong in ("lots", {"a": 1}, 7, None, ["text", {"question": "no id"}, {**Q, "id": "4"}, {**Q, "id": True}]):
        assert told(wrong) == [], wrong
    assert "questions" not in gcr.their_order({"id": "gwo_1", "title": "t"})
