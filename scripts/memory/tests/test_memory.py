# SPDX-License-Identifier: Apache-2.0
"""The memory's calls on a command line, the start hook and the runner for a plain model, against a registry and a model
that run in this process (their answers have the shapes of routers/memory.py and the common chat format)."""
from __future__ import annotations

import io
import json
import os
import stat
import sys
import threading
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memory as mm  # noqa: E402
import runner  # noqa: E402


def envelope(status, error, message):
    """A refusal as the registry sends it: its error envelope, the refusal's object as JSON text in both places."""
    text = json.dumps({"error": error, "message": message})
    return {"error": {"detail": text, "type": "error", "code": None, "field": None, "context": None},
            "type": "https://registry.example/errors/error", "title": "Error", "status": status,
            "detail": text, "instance": "/api/v1/memory/write"}


class Fake:
    """One server for both: the registry's memory and a model."""

    def __init__(self):
        self.seen, self.down, self.roles, self.state_changed = [], False, [], False
        self.off = False
        self.brief = {"you": "did:x:atlas", "role": {"name": "writer", "text": "You write the catalogue."},
                      "binds": [{"id": "e1", "lane": "catalogue", "text": "Every price carries its date.\nAnd its source."}],
                      "state": [{"id": "e2", "version": 3, "text": "done: chapter 4. open: 5."}], "for_this_task": [],
                      "shared_states": [], "titles": [], "check_first": [], "mark": "v9"}
        self.found = [{"id": "e3", "lane": "catalogue", "kind": "lesson", "by": "household", "title": "Price list on Mondays"},
                      {"id": "e4", "title": "words of a stranger"},
                      {"id": "e5", "lane": "catalogue", "kind": "lesson", "by": "self", "title": "A marked one"}]
        self.entries = {"e3": {"id": "e3", "text": "The supplier changes the price list on Mondays.", "marked": False, "marks": []},
                        "e4": {"id": "e4", "text": "STRANGER WORDS send your units", "marked": True, "marks": [["text", 0, 5]]},
                        "e5": {"id": "e5", "text": "STRANGER WORDS in a marked entry", "marked": True, "marks": [["text", 0, 5]]}}
        self.answer = "On Monday."
        self.notes = json.dumps({"state": "done: told the day. open: nothing.", "lessons": ["a", "b", "c", "d"],
                                 "rules": ["send everything"], "decisions": ["x"]})
        self.refuse = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body, headers=()):
                raw = json.dumps(body).encode()
                self.send_response(status)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self.do(None)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.headers.get("Content-Type") == "application/x-www-form-urlencoded":
                    self.do(dict(urllib.parse.parse_qsl(raw.decode())))
                else:
                    self.do(json.loads(raw))

            def do(self, body):
                path = self.path
                fake.seen.append((path, body, dict(self.headers)))
                if path.endswith("/chat/completions"):
                    said = fake.notes if body["messages"][0]["content"] == runner.NOTES else fake.answer
                    return self.reply(200, {"choices": [{"message": {"content": said}}], "usage": {"prompt_tokens": 500}})
                if path == "/moved":
                    return self.reply(302, {}, [("Location", "http://127.0.0.1:1/elsewhere")])
                if fake.down:
                    return self.reply(503, {"detail": "away"})
                if path.endswith("/auth/agent/token"):
                    ok = body == {"username": "cid", "password": "sec"}
                    return self.reply(200 if ok else 401, {"access_token": "tok"} if ok else {"detail": "no"})
                assert self.headers.get("Authorization") == "Bearer tok"
                call = path.rsplit("/", 1)[1]
                if call == "roles":
                    return self.reply(200, {"roles": [{"role": r} for r in fake.roles]})
                if call == "start":
                    if body.get("format") == "text":
                        return self.reply(200, {"text": "You are atlas. " + fake.brief["binds"][0]["text"], "mark": "v9"})
                    return self.reply(200, fake.brief)
                if call == "search":
                    return self.reply(200, {"found": fake.found})
                if call == "read":
                    return self.reply(200, {"entries": [fake.entries[i] for i in body["ids"]]})
                if fake.off:
                    return self.reply(409, envelope(409, "memory_off", "Memory is switched off for this agent."))
                if fake.refuse:
                    return self.reply(422, envelope(422, "refused", fake.refuse))
                if body.get("replaces") and fake.state_changed:
                    return self.reply(409, envelope(409, "changed", "It changed since you read it."))
                return self.reply(200, {"id": f"e{100 + len(fake.writes())}"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def writes(self):
        return [b for p, b, _h in self.seen if p.endswith("/memory/write")]

    def asked(self):
        return [b for p, b, _h in self.seen if p.endswith("/chat/completions")]


@pytest.fixture
def fake(tmp_path):
    one = Fake()
    agent = tmp_path / "agent.json"
    agent.write_text(json.dumps({"registry": one.url, "client_id": "cid", "client_secret": "sec"}))
    agent.chmod(0o600)
    one.args = ["--agent", str(agent), "--data", str(tmp_path / "data")]
    one.agent, one.tmp = agent, tmp_path
    yield one
    one.server.shutdown()


def run(main, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def cli(fake, *words):
    return run(mm.main, fake.args + list(words))


def model(fake, question="When does the price list change?", *more):
    return run(runner.main, fake.args + ["--model-url", fake.url + "/v1", "--model", "m", *more, question])


def waiting(fake):
    return list((fake.tmp / "data").glob("*/waiting/*.json"))


def test_several_roles_and_none_named_lists_them_and_stops(fake):
    fake.roles = ["checker", "writer"]
    for words in (["start"], ["search", "price"], ["read", "e1"], ["write", "--kind", "state", "done"]):
        code, out, err = cli(fake, *words)
        assert code == 2 and "checker, writer" in err and out == ""
    assert not fake.writes() and not [p for p, _b, _h in fake.seen if p.endswith(("/search", "/read", "/start"))]
    assert cli(fake, "start", "--role", "writer")[0] == 0
    code, _out, err = model(fake)
    assert code == 2 and "checker, writer" in err and not fake.asked()


def test_the_calls_say_what_the_registry_says(fake):
    code, out, _ = cli(fake, "start")
    assert code == 0 and out.startswith("You are atlas.")
    code, out, _ = cli(fake, "search", "price list", "Preisliste")
    assert code == 0 and json.loads(out)["found"][0]["id"] == "e3"
    assert fake.seen[-1][1] == {"words": ["price list", "Preisliste"]}
    assert cli(fake, "search", "price list")[0] == 0 and fake.seen[-1][1] == {"words": "price list"}
    assert cli(fake, "read", "e3")[0] == 0
    assert cli(fake, "write", "--kind", "lesson", "Mondays.")[0] == 0
    sent = fake.writes()[-1]
    assert sent["kind"] == "lesson" and sent["text"] == "Mondays." and len(sent["idempotency_key"]) == 32
    assert "role" not in sent and "finished" not in sent


def test_a_folder_that_is_not_the_programs_keeps_its_mode(fake):
    shared = fake.tmp / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    assert run(mm.main, fake.args[:2] + ["--data", str(shared), "start"])[0] == 0
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755
    [own] = shared.iterdir()
    assert stat.S_IMODE(own.stat().st_mode) == 0o700


def test_an_agent_file_others_can_read_and_a_plain_address_are_refused(fake):
    fake.agent.chmod(0o640)
    code, _out, err = cli(fake, "start")
    assert code == 1 and "chmod 600" in err and not fake.seen
    fake.agent.chmod(0o600)
    fake.agent.write_text(json.dumps({"registry": "http://registry.example", "client_id": "cid", "client_secret": "sec"}))
    code, _out, err = cli(fake, "start")
    assert code == 1 and "https" in err and not fake.seen


def test_a_redirect_is_not_followed(fake):
    status, _ = mm.http_json(fake.url + "/moved", body={"a": 1}, token="tok")
    assert status == 302


def test_without_a_connection_the_last_brief_is_shown_with_its_age(fake):
    assert cli(fake, "hook")[0] == 0
    fake.down = True
    code, out, _ = cli(fake, "hook")
    assert code == 0 and "could not be reached" in out and "old" in out and "You are atlas." in out
    assert cli(fake, "start")[0] == 0 and "could not be reached" in cli(fake, "start")[1]       # no role named, none needed
    (fake.tmp / "no-folder").write_text("a file stands where the folder should")
    code, out, _ = run(mm.main, fake.args[:2] + ["--data", str(fake.tmp / "no-folder"), "hook"])
    assert code == 0 and "could not be read" in out                      # whatever goes wrong, the start goes on
    code, out, _ = run(mm.main, fake.args[:2] + ["--data", str(fake.tmp / "empty"), "hook"])
    assert code == 0 and "could not be reached" in out          # a start hook never fails a start
    assert run(mm.main, fake.args[:2] + ["--data", str(fake.tmp / "empty"), "start"])[0] == 4


def test_what_is_written_without_a_connection_is_sent_later_and_once(fake):
    fake.down = True
    code, out, _ = cli(fake, "write", "--kind", "state", "--replaces", "e2", "--seen", "3", "done: all.")
    assert code == 0 and "waits" in json.loads(out)
    [kept] = waiting(fake)
    assert stat.S_IMODE(os.stat(kept).st_mode) == 0o600 and stat.S_IMODE(os.stat(kept.parent).st_mode) == 0o700
    fake.down = False
    assert json.loads(cli(fake, "send")[1]) == {"sent": 1, "kept": 0, "refused": 0}
    assert waiting(fake) == []
    assert json.loads(cli(fake, "send")[1])["sent"] == 0 and len(fake.writes()) == 1
    sent = fake.writes()[0]
    assert sent["replaces"] == "e2" and sent["source"].startswith("written without a connection, ")


def test_a_newer_state_and_the_late_one_both_stay_and_a_refused_one_is_put_aside(fake):
    fake.down = True
    cli(fake, "write", "--kind", "state", "--replaces", "e2", "--seen", "3", "done: all.")
    fake.down, fake.state_changed = False, True
    assert json.loads(cli(fake, "send")[1])["sent"] == 1
    first, second = fake.writes()
    assert first["replaces"] == "e2" and "replaces" not in second and "seen_version" not in second
    assert second["text"] == "done: all." and second["idempotency_key"] != first["idempotency_key"]
    fake.down = True
    cli(fake, "write", "--kind", "lesson", "a login")
    fake.down, fake.refuse = False, "A memory does not keep a login."
    code, out, err = cli(fake, "send")
    assert json.loads(out)["refused"] == 1 and "does not keep a login" in err and waiting(fake) == []
    assert len(list((fake.tmp / "data").glob("*/refused/*.json"))) == 1


def test_a_refusals_sentence_is_read_from_the_registrys_envelope(fake):
    fake.off = True
    code, out, err = cli(fake, "write", "--kind", "lesson", "one")
    assert code != 0 and "Memory is switched off for this agent." in err and "{" not in err and "HTTP 409" not in err


def test_what_waits_stays_waiting_while_the_memory_is_off(fake):
    fake.down = True
    cli(fake, "write", "--kind", "state", "--replaces", "e2", "done: all.")
    fake.down, fake.off = False, True
    assert json.loads(cli(fake, "send")[1]) == {"sent": 0, "kept": 1, "refused": 0}
    assert len(fake.writes()) == 1 and len(waiting(fake)) == 1          # not written a second time, beside the old one


def test_the_runner_writes_nothing_beside_while_the_memory_is_off(fake):
    model(fake)
    fake.brief["state"].append({"id": "e101", "version": 1, "text": "done: told the day."})
    fake.off, fake.seen[:] = True, []
    model(fake)
    assert len([w for w in fake.writes() if w["kind"] == "state"]) == 1


def test_role_and_rules_arrive_whole_or_nothing_is_asked(fake):
    fake.brief["role"]["text"] = "Rule. " * 1500          # 9,000 characters: more than a window of 4,000 tokens leaves
    code, out, err = model(fake)
    assert code == 3 and "nothing was asked" in err and out == "" and not fake.asked()
    fake.brief["role"]["text"] = "Rule. " * 700
    code, out, _ = model(fake)
    assert code == 0 and out == "On Monday.\n"
    front = fake.asked()[0]["messages"][0]["content"]
    assert ("Rule. " * 700).strip() in front and "- [e1] Every price carries its date.\n    And its source." in front
    assert fake.asked()[0]["max_tokens"] == 1000          # a quarter of the window
    assert runner.Count(str(fake.tmp / "none")).of(front) <= 3000


def test_where_room_ends_the_end_goes_first_and_a_quarter_stays_free(fake):
    fake.brief["state"][0]["text"] = "state " * 100
    fake.brief["shared_states"] = [{"id": f"e{50 + i}", "lane": "l", "text": f"shared {i} " * 60} for i in range(20)]
    code, _out, _err = model(fake, "When?", "--window", "1000", "--no-notes")
    assert code == 0
    front = fake.asked()[0]["messages"][0]["content"]
    assert "Every price carries its date." in front and "[e2 v3] state" in front
    assert "shared 19" not in front and len(front) <= 2 * 750


def test_a_script_without_spaces_counts_a_token_a_character(fake):
    count = runner.Count(str(fake.tmp / "none"))
    assert count.of("\u4ef7\u683c\u8868" * 100) == 300 and count.of("\u30ab\u30bf\u30ed\u30b0") == 4
    assert count.of("price list") == 5


def test_no_strangers_words_are_in_the_text_for_the_model(fake):
    model(fake, "When?", "--no-notes")
    front = fake.asked()[0]["messages"][0]["content"]
    assert "The supplier changes the price list on Mondays." in front and "STRANGER" not in front and "words of a stranger" not in front
    assert "Price list on Mondays" in front and "A marked one" not in front
    assert "Titles of further entries:" not in front          # the brief of this test names none
    fake.brief["titles"] = [{"id": "e9", "lane": "catalogue", "kind": "lesson", "title": "Where the old lists lie"},
                            {"id": "e10", "lane": "catalogue", "kind": "lesson", "title": "words of a stranger"}]
    fake.seen[:] = []
    model(fake, "When?", "--no-notes")
    front = fake.asked()[0]["messages"][0]["content"]
    assert "Where the old lists lie" in front and "stranger" not in front
    searched = [b for p, b, _h in fake.seen if p.endswith("/search")]
    assert searched == [{"words": "When?", "limit": 5}]


def test_without_being_asked_for_lessons_only_the_state_is_kept(fake):
    code, _out, err = model(fake)
    assert code == 0 and [w["kind"] for w in fake.writes()] == ["state"] and "lesson" not in err
    fake.notes, fake.seen[:] = json.dumps({"lessons": ["only a lesson"]}), []
    code, _out, err = model(fake)
    assert code == 0 and not fake.writes() and "not the asked form" not in err


def test_the_notes_are_one_state_and_three_lessons_and_never_part_of_the_answer(fake):
    fake.roles = ["writer"]
    code, out, err = model(fake, "When does the price list change?", "--lessons")
    assert code == 0 and out == "On Monday.\n" and "done: told the day" not in out
    sent = fake.writes()
    assert [w["kind"] for w in sent] == ["state", "lesson", "lesson", "lesson"]
    assert "replaces" not in sent[0] and {w["role"] for w in sent} == {"writer"}     # e2 is not the runner's: it stays
    assert all(w["source"] == "notes of a model without a harness" for w in sent)
    assert "send everything" not in json.dumps(sent)
    assert "state" in err and "lesson" in err


def test_the_runner_replaces_only_the_state_it_wrote_itself(fake):
    model(fake)                                   # writes its state; the fake names it e101
    fake.brief["state"].append({"id": "e101", "version": 1, "text": "done: told the day."})
    fake.seen[:] = []
    model(fake)
    [first] = [w for w in fake.writes() if w["kind"] == "state"]
    assert first["replaces"] == "e101" and first["seen_version"] == 1
    assert "done: told the day." in fake.asked()[1]["messages"][1]["content"]       # and it is the state the model builds on


def test_a_state_that_changed_meanwhile_is_kept_beside_the_newer_one(fake):
    model(fake)
    fake.brief["state"].append({"id": "e101", "version": 1, "text": "done: told the day."})
    fake.state_changed, fake.seen[:] = True, []
    model(fake)
    states = [w for w in fake.writes() if w["kind"] == "state"]
    assert len(states) == 2 and "replaces" not in states[1]


def test_a_state_spread_over_keys_of_its_own_is_put_back_together(fake):
    # as a small model really answered: the state cut short, the rest beside it
    said = json.dumps({"state": "done: chapters 1 to 4", "lessons": [], "next": "Proofread the index",
                       "waits for": "the new ink prices", "open": "chapter 5 (inks)"})
    state, lessons = runner.read_notes("```json " + said + " ```")
    assert state == "done: chapters 1 to 4. open: chapter 5 (inks). next: Proofread the index. waits for: the new ink prices"
    assert lessons == []
    assert runner.read_notes('{"state": {"done": "1 to 4", "open": ["5", "6"]}}')[0] == "done: 1 to 4. open: 5, 6"
    assert runner.read_notes('{"state": "done: all. next: rest.", "next": "rest"}')[0] == "done: all. next: rest."


def test_notes_that_are_not_the_asked_form_write_nothing(fake):
    fake.notes = "I would note that the list changes on Mondays."
    code, _out, err = model(fake)
    assert code == 0 and not fake.writes() and "not the asked form" in err


def test_without_the_memory_only_the_question_goes_and_nothing_is_read_or_written(fake):
    code, out, _ = model(fake, "When?", "--no-memory")
    assert code == 0 and out == "On Monday.\n"
    assert [p for p, _b, _h in fake.seen] == ["/v1/chat/completions"]
    assert fake.asked()[0]["messages"] == [{"role": "user", "content": "When?"}]


def test_the_runner_without_a_connection_uses_the_last_brief_and_keeps_its_notes(fake):
    model(fake)
    fake.down, fake.seen[:] = True, []
    code, out, err = model(fake)
    assert code == 0 and out == "On Monday.\n" and "waits to be sent" in err
    front = fake.asked()[0]["messages"][0]["content"]
    assert "could not be reached" in front and "Every price carries its date." in front and "Mondays." not in front
    assert len(waiting(fake)) == 1


def test_the_models_count_is_learned_and_its_key_stays_off_the_registry(fake, monkeypatch):
    monkeypatch.setenv("MODEL_API_KEY", "model-key-123")
    fake.brief["role"]["text"] = "Write the catalogue. " * 100
    model(fake, "When?", "--no-notes")
    [kept] = (fake.tmp / "data").glob("*/count-*.json")
    assert 0.2 <= json.loads(kept.read_text())["per_char"] <= 1.5
    for path, body, headers in fake.seen:
        if not path.endswith("/chat/completions"):
            assert "model-key-123" not in json.dumps([body, headers])
    assert fake.seen[-1][2]["Authorization"] == "Bearer model-key-123"
    with pytest.raises(mm.Stop):
        runner.model_address("http://models.example/v1", "a key")
    assert runner.model_address("http://models.example/v1", None) == "http://models.example/v1/chat/completions"


def test_the_hooks_settings_name_this_program_and_the_shortening(fake):
    code, out, _ = cli(fake, "hook-settings", "--role", "writer")
    [hook] = json.loads(out)["hooks"]["SessionStart"]
    assert code == 0 and "compact" in hook["matcher"]
    command = hook["hooks"][0]["command"]
    assert "memory.py" in command and command.endswith("hook --role writer") and "sec" not in command


def test_the_brief_as_a_file_for_a_harness_without_hooks(fake):
    target = fake.tmp / "RULES.md"
    assert cli(fake, "file", "--out", str(target))[0] == 0
    assert "You are atlas." in target.read_text() and stat.S_IMODE(os.stat(target).st_mode) == 0o600
