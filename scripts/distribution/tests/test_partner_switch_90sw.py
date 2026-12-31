"""90-SW: the switch of the sandbox partner network, against a stand-in for docker, the doors and the alertmanager."""
import datetime as dt
import importlib.util
import json
import os
import pathlib
import stat
import subprocess
import sys
import threading

import pytest

_PATH = pathlib.Path(__file__).resolve().parents[1] / "partner_switch.py"
_spec = importlib.util.spec_from_file_location("partner_switch", _PATH)
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

SERVICES = [s for _, wave in ps.WAVES for s in wave]
HOUR = dt.timedelta(hours=1)


class World:
    """The network as the switch sees it. Time passes only when the switch sleeps."""

    def __init__(self, running=True):
        self.clock = dt.datetime(2026, 12, 29, 12, 0, tzinfo=dt.timezone.utc)
        self.cons = {s: {"name": f"{ps.NETWORK}-{s}", "running": running, "health": "", "restart": "unless-stopped" if running else "no"}
                     for s in SERVICES}
        self.cons["redpanda-init"] = {"name": f"{ps.NETWORK}-redpanda-init", "running": False, "health": "", "restart": "no"}
        self.done, self.busy, self.words = [], 0, {ps.PEER: "partner", ps.NETWORK: "partner"}
        self.public, self.stale, self.never_healthy, self.break_at = True, set(), set(), None
        self.held = {(ps.PEER, ps.NETWORK): {"n1"}, (ps.NETWORK, ps.PEER): {"p1"}}      # (who holds, whose)
        self.own = {ps.NETWORK: {"n1"}, ps.PEER: {"p1"}}
        self.spawned = []
        self.on_stop = None
        self.life, self.born = 168 * HOUR, self.clock - 24 * HOUR      # the newest authority of each server

    def _service(self, name):
        return name.removeprefix(f"{ps.NETWORK}-")

    def now(self):
        return self.clock

    def sleep(self, seconds):
        self.clock += dt.timedelta(seconds=seconds)

    def containers(self):
        return {s: dict(c) for s, c in self.cons.items()}

    def stop(self, names, grace=None):
        services = [self._service(n) for n in names]
        if self.on_stop:
            self.on_stop(services)
        if self.break_at and self.break_at[0] in services:
            raise self.break_at[1]
        self.done.append(("stop", services, grace))
        for s in services:
            self.cons[s]["running"] = False

    def start(self, names):
        services = [self._service(n) for n in names]
        self.done.append(("start", services))
        for s in services:
            self.cons[s]["running"] = True
            self.cons[s]["health"] = "unhealthy" if s in self.never_healthy else "healthy"

    def set_restart(self, name, policy):
        self.done.append(("restart", self._service(name), policy))
        self.cons[self._service(name)]["restart"] = policy

    def recreate(self, service):
        self.done.append(("recreate", service))
        self.never_healthy.discard(service + "-once")
        if f"{service}-once" not in self.stale:
            self.never_healthy.discard(service)
            self.cons[service]["health"] = "healthy"

    def cert_end(self, container):
        return self.clock - HOUR if self._service(container) in self.stale else self.clock + 4 * HOUR

    def authorities(self, network, of=None):
        keys = self.held[(network, of.split(".")[0])] if of else self.own[network]
        return {k: (self.born, self.born + self.life) for k in keys}

    def trust_domain(self, network):
        return f"{network}.example"

    def give_bundle(self, of_network, to_network, trust_domain):
        self.done.append(("bundle", of_network, to_network, trust_domain))
        self.held[(to_network, of_network)] = set(self.own[of_network])

    def under_way(self):
        self.busy = max(0, self.busy - 1)
        return self.busy

    def partner_word(self, network, other):
        return self.words[network]

    def door_answers(self, url):
        return self.public

    def federation_cert_end(self, network):
        return self.clock + HOUR

    def image(self, container):
        return f"sha256:{container}"

    def silence(self, until):
        self.done.append(("silence", ps.stamp(until)))
        return "silence-1"

    def unsilence(self, silence_id):
        self.done.append(("unsilence", silence_id))

    def spawn(self, argv, log):
        self.spawned.append(argv)
        return 4242

    def waves(self, verb):
        """The waves in the order the switch stopped or started them."""
        of = {s: wave for wave, services in ps.WAVES for s in services}
        return [of[entry[1][0]] for entry in self.done if entry[0] == verb]


def switch(tmp_path, **kw):
    world = World(**kw)
    return ps.Switch(world, tmp_path / "state"), world


def asleep(tmp_path):
    """A switch whose network was put to sleep by one run, with the record of what was done so far emptied."""
    s, w = switch(tmp_path)
    assert s.run("first", ["true"]) == 0 and s.read()["state"] == "asleep"
    w.done.clear()
    return s, w


def test_the_last_one_out_stops_in_waves_and_leaves_it_down_over_a_restart_of_the_host(tmp_path):
    s, w = switch(tmp_path)
    assert s.run("treaty-suite", ["true"]) == 0
    assert w.waves("stop") == [wave for wave, _ in ps.WAVES]
    assert [e[2] for e in w.done if e[0] == "stop"] == [None, None, None, None, None, 1, None, None]
    assert not any(c["running"] for c in w.cons.values()) and {c["restart"] for c in w.cons.values()} == {"no"}
    assert not any("redpanda-init" in e[1] for e in w.done if e[0] in ("stop", "start", "restart"))
    state = json.loads(s.state_file.read_text())
    assert stat.S_IMODE(s.state_file.stat().st_mode) == 0o600
    assert (state["version"], state["network"], state["state"], state["by"]) == (1, ps.NETWORK, "asleep", "treaty-suite")
    assert state["trust_safe_until"] == "2027-01-03T08:00:00Z"                    # the peer's newest authority + 140 h
    assert state["until"] == state["trust_safe_until"] and ("silence", state["until"]) in w.done
    assert state["image"].endswith(f"{ps.NETWORK}-registry") and state["peer_image"].endswith(f"{ps.PEER}-registry")
    assert state["last_sleep"] == {"stopped_at": "2026-12-29T12:00:00Z", "start_at": None, "doors_at": None, "could_not_run": None}


def test_a_hold_wakes_it_the_other_way_round_with_the_way_back_first(tmp_path):
    s, w = asleep(tmp_path)
    seen = tmp_path / "seen"
    assert s.run("treaty-suite", ["cp", str(s.state_file), str(seen)]) == 0
    at_work = json.loads(seen.read_text())
    assert at_work["state"] == "awake" and at_work["last_sleep"]["doors_at"] and at_work["last_sleep"]["could_not_run"] is None
    assert w.waves("start") == [wave for wave, _ in reversed(ps.WAVES)]
    first_start = next(i for i, e in enumerate(w.done) if e[0] == "start")
    assert [e[2] for e in w.done[:first_start] if e[0] == "restart"] == ["unless-stopped"] * len(SERVICES)
    assert ("unsilence", "silence-1") in w.done
    assert s.read()["state"] == "asleep"                                          # and the last one out again


def test_another_holder_keeps_it_awake(tmp_path):
    s, w = switch(tmp_path)
    other = s.take("volume")
    assert s.run("treaty-suite", ["true"], when_asleep="true") == 0
    assert w.waves("stop") == [] and w.spawned == [] and s.read()["state"] == "awake"
    s.leave(other, "volume")
    assert s.read()["state"] == "asleep" and w.spawned and w.spawned[-1][-1] == "supervise"


def test_of_two_holds_one_is_killed_and_the_other_still_holds_until_it_leaves(tmp_path):
    s, w = switch(tmp_path)
    mine = s.take("volume")
    code = ("import importlib.util, sys, time\n"
            f"spec = importlib.util.spec_from_file_location('ps', {str(_PATH)!r})\n"
            "ps = importlib.util.module_from_spec(spec); spec.loader.exec_module(ps)\n"
            f"held = ps.Switch(ps.World(), {str(s.root)!r}).take('killed')\n"
            "print('held', flush=True); time.sleep(60)\n")
    other = subprocess.Popen([sys.executable, "-I", "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline() == "held\n"
        assert sorted(h["name"] for h in s.holders()) == ["killed", "volume"]
    finally:
        other.kill()                                                              # no chance to let go
        other.wait()
    assert [h["name"] for h in s.holders()] == ["volume"] and w.waves("stop") == []
    s.leave(mine, "volume")
    assert s.read()["state"] == "asleep"


def test_a_waking_that_did_not_get_through_is_taken_up_by_the_next_holder(tmp_path):
    s, w = asleep(tmp_path)
    w.public = False
    kept_awake = s.take("volume")
    assert s.run("treaty-suite", ["true"]) == 3 and s.read()["state"] == "awake"
    started = s.read()["last_sleep"]["start_at"]
    ran = tmp_path / "ran"
    assert s.run("tester", ["touch", str(ran)]) == 3 and not ran.exists()         # running is not the same as open
    w.public = True
    w.sleep(60)
    assert s.run("tester", ["touch", str(ran)]) == 0 and ran.exists()
    last = s.read()["last_sleep"]
    assert last["start_at"] == started and last["doors_at"] > started and last["could_not_run"] is None
    s.let_go(kept_awake)


def test_a_repair_of_an_awake_network_leaves_the_times_of_its_last_sleep(tmp_path):
    s, w = asleep(tmp_path)
    keep = s.take("volume")
    assert s.run("first", ["true"]) == 0
    before = s.read()["last_sleep"]
    w.sleep(3600)
    w.cons["registry"]["running"] = False
    assert s.run("second", ["true"]) == 0 and w.cons["registry"]["running"]
    assert s.read()["last_sleep"] == before
    s.let_go(keep)


def test_the_held_command_can_tell_that_it_is_held(tmp_path):
    s, _ = switch(tmp_path)
    seen = tmp_path / "seen"
    assert s.run("treaty-suite", ["bash", "-c", f'echo "$PARTNER_SWITCH_HOLD" > {seen}']) == 0
    assert seen.read_text() == "treaty-suite\n"


def test_a_holder_that_died_holds_nothing(tmp_path):
    s, _ = switch(tmp_path)
    path, holder = s.take("gone")
    holder.close()                                                                # the process ended without letting go
    assert s.holders() == [] and not path.exists()


def test_a_hold_that_arrives_while_the_last_one_leaves_waits_and_wakes(tmp_path):
    s, w = switch(tmp_path)
    stopping, go = threading.Event(), threading.Event()

    def _slow(services):
        if "registry" in services:
            stopping.set()
            go.wait(10)
    w.on_stop = _slow
    first = threading.Thread(target=s.run, args=("first", ["true"]))
    first.start()
    assert stopping.wait(10)
    seen = tmp_path / "seen"
    second = threading.Thread(target=s.run, args=("second", ["cp", str(s.state_file), str(seen)]))
    second.start()
    second.join(0.5)
    assert second.is_alive() and not seen.exists()                                # it waits for the lock
    w.on_stop = None
    go.set()
    first.join(10)
    second.join(10)
    assert json.loads(seen.read_text())["state"] == "awake"
    assert w.waves("stop")[:8] == [wave for wave, _ in ps.WAVES] and w.waves("start") == [wave for wave, _ in reversed(ps.WAVES)]


def _all_up(w):
    return all(c["running"] and c["restart"] == "unless-stopped" for name, c in w.cons.items() if name != "redpanda-init")


def test_a_stop_that_breaks_brings_everything_back_and_keeps_the_commands_own_result(tmp_path, capsys):
    s, w = switch(tmp_path)
    w.break_at = ("teg", RuntimeError("docker failed"))
    assert s.run("treaty-suite", ["true"], when_asleep="true") == 0
    assert _all_up(w) and s.read()["state"] == "awake" and w.spawned == [] and not any(e[0] == "silence" for e in w.done)
    assert "NOT asleep" in capsys.readouterr().out


def _no_services(w):
    """The wave `services` does not start: what `docker start` says when it cannot."""
    start, of = w.start, dict(ps.WAVES)

    def _start(names):
        if w._service(names[0]) in of["services"]:
            raise RuntimeError("no such image")
        start(names)
    w.start = _start
    return start


def test_a_way_back_that_fails_names_the_waves_still_down_and_is_taken_up_again(tmp_path, capsys):
    s, w = switch(tmp_path)
    w.break_at = ("teg", RuntimeError("docker failed"))
    start = _no_services(w)
    assert s.run("treaty-suite", ["true"]) == 0                  # what the holder ran keeps its own result
    out = capsys.readouterr().out
    assert "waves still down: services, doors" in out and "NOT all of it is back" in out and "everything was brought back" not in out
    state = s.read()
    assert state["state"] == "awake" and "waves still down: services, doors" in state["last_sleep"]["could_not_run"]
    w.start, w.break_at = start, None                             # the next hold takes it up, then sleeps as usual
    assert s.run("treaty-suite", ["true"]) == 0
    assert s.read()["state"] == "asleep" and s.read()["last_sleep"]["could_not_run"] is None


def test_a_signal_with_a_way_back_that_fails_stays_a_signal_and_is_kept(tmp_path, capsys):
    s, w = switch(tmp_path)
    w.break_at = ("teg", ps.Stop())
    _no_services(w)
    with pytest.raises(ps.Stop):
        s.run("treaty-suite", ["true"])
    assert "NOT brought back: waves still down: services, doors" in capsys.readouterr().out
    assert "services" in s.read()["last_sleep"]["could_not_run"]


@pytest.mark.parametrize("life_h, less_h", [(168, 28), (720, 120), (2160, 168)])
def test_a_sleep_heals_until_the_newest_authority_ends_less_a_sixth_or_seven_days(life_h, less_h):
    made = dt.datetime(2026, 12, 28, 7, 0, tzinfo=dt.timezone.utc)
    older = (made - 100 * HOUR, made - 100 * HOUR + 168 * HOUR)
    newest = (made, made + life_h * HOUR)
    assert ps.trust_safe_until({"a": older, "b": newest}) == newest[1] - less_h * HOUR


def test_a_long_lived_authority_gives_a_silence_that_reaches_as_far(tmp_path):
    s, w = switch(tmp_path)
    w.life = 720 * HOUR
    assert s.run("treaty-suite", ["true"]) == 0
    safe = ps.stamp(w.born + 600 * HOUR)
    assert s.read()["trust_safe_until"] == safe and ("silence", safe) in w.done


def test_no_silence_is_asked_that_would_end_in_the_past(tmp_path, capsys):
    s, w = switch(tmp_path)
    w.born = w.clock - 200 * HOUR
    assert s.run("treaty-suite", ["true"]) == 0
    assert s.read()["state"] == "asleep" and not any(e[0] == "silence" for e in w.done)
    assert "no silence" in capsys.readouterr().out


def test_a_signal_during_the_stop_brings_everything_back(tmp_path):
    s, w = switch(tmp_path)
    w.break_at = ("teg", ps.Stop())
    with pytest.raises(ps.Stop):
        s.run("treaty-suite", ["true"])
    assert _all_up(w) and s.read()["state"] == "awake"


def test_a_signal_while_it_wakes_puts_it_back_to_sleep(tmp_path):
    s, w = asleep(tmp_path)

    def _ended(url):
        raise ps.Stop()
    w.door_answers = _ended
    ran = tmp_path / "ran"
    assert s.run("treaty-suite", ["touch", str(ran)]) == 130 and not ran.exists()
    assert s.read()["state"] == "asleep" and s.holders() == []


def test_a_service_in_no_wave_keeps_it_awake_and_is_named(tmp_path, capsys):
    s, w = switch(tmp_path)
    w.cons["newcomer"] = {"name": f"{ps.NETWORK}-newcomer", "running": True, "health": "", "restart": "unless-stopped"}
    assert s.run("treaty-suite", ["true"]) == 0
    assert w.waves("stop") == [] and "newcomer" in capsys.readouterr().out


def test_the_stop_waits_for_what_is_under_way_but_not_for_ever(tmp_path, capsys):
    s, w = switch(tmp_path)
    w.busy = 4
    before = w.clock
    assert s.run("treaty-suite", ["true"]) == 0 and w.clock - before == dt.timedelta(seconds=9)
    s, w = switch(tmp_path / "two")
    w.busy = 10 ** 6
    assert s.run("treaty-suite", ["true"]) == 0 and s.read()["state"] == "asleep"
    assert "still under way after 60 s" in capsys.readouterr().out


@pytest.mark.parametrize("break_it,named", [
    (lambda w: setattr(w, "public", False), "public door"),
    (lambda w: w.words.update({ps.NETWORK: "unverified"}), "word partner"),
    (lambda w: w.stale.add("teg-cert-writer"), "teg-cert-writer"),
    (lambda w: w.never_healthy.add("teg"), "teg"),
])
def test_a_network_that_does_not_open_could_not_run(tmp_path, break_it, named):
    s, w = asleep(tmp_path)
    break_it(w)
    ran = tmp_path / "ran"
    assert s.run("treaty-suite", ["touch", str(ran)]) == 3 and not ran.exists()
    assert s.read()["state"] == "asleep" and named in s.read()["last_sleep"]["could_not_run"]   # kept over that sleep
    assert s.holders() == []


def test_why_it_could_not_run_is_written_down(tmp_path):
    s, w = asleep(tmp_path)
    w.words[ps.PEER] = "unverified"
    with s.lock():
        with pytest.raises(ps.CouldNotRun):
            s.wake("by-test")
    assert "the word partner on sbx-alpha (it says unverified)" in s.read()["last_sleep"]["could_not_run"]


def test_an_own_agent_that_does_not_come_is_made_anew_once(tmp_path):
    s, w = asleep(tmp_path)
    w.never_healthy.add("spire-agent")
    assert s.run("treaty-suite", ["true"]) == 0
    assert [e for e in w.done if e[0] == "recreate"] == [("recreate", "spire-agent")]


def test_trust_is_set_both_ways_where_a_side_holds_an_old_copy(tmp_path):
    s, w = asleep(tmp_path)
    w.own[ps.PEER] = {"p2", "p3"}                          # the awake side moved on while it slept
    assert s.run("treaty-suite", ["true"]) == 0
    given = [e for e in w.done if e[0] == "bundle"]
    assert given == [("bundle", ps.PEER, ps.NETWORK, f"{ps.PEER}.example")]
    first_writer = next(i for i, e in enumerate(w.done) if e[0] == "start" and "teg-cert-writer" in e[1])
    assert w.done.index(given[0]) < first_writer


def test_a_kept_command_runs_once_and_only_while_asleep_and_unheld(tmp_path):
    s, w = asleep(tmp_path)
    mark = tmp_path / "meanwhile"
    with s.lock():
        s.keep("treaty-suite", f"echo ran >> {mark}; exit 7")
    hold = s.take("second")                                # a second hold arrives while the first leaves
    s.supervise()
    assert not mark.exists() and s.read()["when_asleep"]["started_at"] is None
    s.let_go(hold)
    s.supervise()
    s.supervise()
    kept = s.read()["when_asleep"]
    assert mark.read_text() == "ran\n" and kept["exit"] == 7 and kept["started_at"] and kept["ended_at"]
    assert pathlib.Path(kept["log"]).exists()


def test_a_later_kept_command_replaces_the_one_that_never_ran(tmp_path, capsys):
    s, w = switch(tmp_path)
    other = s.take("volume")
    s.run("treaty-suite", ["true"], when_asleep="echo one")
    s.run("tester", ["true"], when_asleep="echo two")
    s.run("roll", ["true"])                                # a hold without one leaves it
    assert s.read()["when_asleep"]["command"] == "echo two" and w.spawned == []
    assert "of treaty-suite is replaced by the one of tester" in capsys.readouterr().out
    s.leave(other, "volume")
    assert len(w.spawned) == 1


def test_a_red_command_is_handed_back_and_the_network_still_sleeps(tmp_path):
    s, _ = switch(tmp_path)
    assert ps.main(["run", "--name", "treaty-suite", "--", "bash", "-c", "exit 5"], switch=s) == 5
    assert s.read()["state"] == "asleep"


def test_by_hand_twelve_hours_at_most_and_release_asks_the_holder_to_end(tmp_path, monkeypatch):
    s, w = switch(tmp_path)
    assert ps.main(["hold", "--name", "ruffa", "--hours", "13"], switch=s) == 2 and w.spawned == []
    assert ps.main(["hold", "--name", "ruffa", "--hours", "2"], switch=s) == 0
    assert w.spawned[0][3:] == ["run", "--name", "ruffa", "--hand-hours", "2.0", "--", "sleep", "7200"]
    assert ps.main(["release", "--name", "ruffa"], switch=s) == 2                 # that process never took a hold here
    hold = s.take("ruffa", hand=True)
    asked = []
    monkeypatch.setattr(ps.os, "kill", lambda pid, sig: asked.append((pid, sig)))
    assert ps.main(["release", "--name", "ruffa"], switch=s) == 0 and asked == [(os.getpid(), ps.signal.SIGTERM)]
    s.let_go(hold)


def test_a_network_awake_without_a_holder_is_named_and_can_be_put_to_sleep(tmp_path, capsys):
    s, _ = switch(tmp_path)
    assert ps.main(["state"], switch=s) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["state"] == "awake" and shown["note"] == "awake without a holder" and shown["holders"] == []
    hold = s.take("volume")
    assert ps.main(["sleep"], switch=s) == 2
    s.let_go(hold)
    assert ps.main(["sleep"], switch=s) == 0 and s.read()["state"] == "asleep"


@pytest.mark.parametrize("network", ["sbxbetaop", "sbx-alpha", "eu"])
def test_every_other_name_is_refused(tmp_path, network):
    s, w = switch(tmp_path)
    assert ps.main(["--network", network, "sleep"], switch=s) == 2 and w.done == []
