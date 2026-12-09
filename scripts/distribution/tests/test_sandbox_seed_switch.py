"""V0683 83-SN: sandbox-seed-switch.py, the one step of the sandbox roll that turns the test seed on for sbx-alpha and sbx-beta.

The switch must never go on with a seed that rewrites non_admin_dev's password at every boot (the seed before V0683: a random value
nobody is told while SANDBOX_NON_ADMIN_PASSWORD is unset, which it is on both frames). So the gate is the thing proven here: it reads the
seed out of the image the compose will run, refuses ALL frames when any one is unsafe, and writes nothing then. Docker is a fake; the
frames are temporary directories; the real images and files were probed live and are in the hand-in (sessionlogs2026/handins_v0683)."""
import importlib.util
import json
import os
import stat

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("sandbox_seed_switch", os.path.join(HERE, "..", "sandbox-seed-switch.py"))
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)

# the two seeds' non-admin blocks, as they stand in test_seed.py before and after V0683 83-SN
OLD_SEED = '''        else:
            # Always rewrite the password in case the row got anonymized.
            non_admin_existing.hashed_password = hash_password(NON_ADMIN_DEV["password"])
            await db.commit()
            logger.info(f"  ↻ Reset non-admin fixture password: {email_for_log(NON_ADMIN_DEV['email'])}")
'''
NEW_SEED = '''        non_admin_outcome = await ensure_developer_fixture(db, NON_ADMIN_DEV, "SANDBOX_NON_ADMIN_PASSWORD")
        await db.commit()
        logger.info(f"  ✓ Non-admin fixture {email_for_log(NON_ADMIN_DEV['email'])}: {non_admin_outcome}")
'''
SECRET_ENV = "SECRETPW-must-never-print"
SECRET_DEV = "SECRETDEV-must-never-print"
ENV_FILE = f"A=1\nPG_PASS_REGISTRY={SECRET_ENV}\nSEED_TEST_ACCOUNTS=false\nB=2\n"


class FakeDocker:
    """The answers docker gives about two frames: where each lives, which image its compose resolves, what that image's seed is."""

    def __init__(self, tmp, images, seeds, log="", login="login 200 token=yes\n"):
        self.frames = {}
        for name in ("sbx-alpha", "sbx-beta"):
            d = tmp / name
            d.mkdir()
            env = d / ".env.frame-test"
            env.write_text(ENV_FILE)
            mode = 0o640 if name == "sbx-beta" else 0o600     # not mkstemp's 0600 for both: a lost chmod must show
            os.chmod(env, mode)
            self.frames[name] = {"dir": str(d), "image": images[name], "mode": mode}
        self.seeds, self.log, self.login, self.calls = seeds, log, login, []

    def by_registry(self, reg):
        return self.frames[reg.removesuffix("-registry")]

    def __call__(self, *a, input=None, cwd=None, timeout=0):
        self.calls.append(a)
        if a[0] == "inspect":
            fmt = a[3]
            if "working_dir" in fmt:
                return 0, self.by_registry(a[1])["dir"] + "\n", ""
            if "Config.Env" in fmt:
                return 0, f"DATABASE_URL=postgresql+asyncpg://registry:{SECRET_ENV}@{a[1].removesuffix('-registry')}-db:5432/frame_test_registry\n" \
                          f"SANDBOX_DEVELOPER_PASSWORD={SECRET_DEV}\n", ""
            if "Config.Cmd" in fmt:
                return 0, json.dumps(["sh", "-c", "[ xfalse = xtrue ] && python -m agentvault_registry.test_seed"]), ""
            if "StartedAt" in fmt:
                return 0, "2026-12-07T08:00:00.12345Z\n", ""
        if a[0] == "compose":
            name = os.path.basename(cwd)
            return 0, json.dumps({"services": {f"{name}-registry": {"image": self.frames[name]["image"],
                                                                      "environment": {"X": SECRET_ENV}}}}), ""
        if a[0] == "run":
            return 0, self.seeds[a[a.index("-c") - 1]], ""
        if a[0] == "logs":
            return 0, self.log, ""
        if a[0] == "exec" and a[1] == "-i":
            return 0, self.login, ""
        if a[0] == "exec":
            return 0, "3 | developer@test.sandbox | f | t | f\n", ""
        raise AssertionError(f"unexpected docker call {a}")


def _env(fake, name):
    return os.path.join(fake.frames[name]["dir"], ".env.frame-test")


def _read(fake, name):
    return open(_env(fake, name)).read()


@pytest.fixture
def both_safe(tmp_path):
    return FakeDocker(tmp_path, {"sbx-alpha": "reg:v0683", "sbx-beta": "reg:v0683"}, {"reg:v0683": NEW_SEED})


@pytest.fixture
def beta_old(tmp_path):
    return FakeDocker(tmp_path, {"sbx-alpha": "reg:v0683", "sbx-beta": "reg:v0682"}, {"reg:v0683": NEW_SEED, "reg:v0682": OLD_SEED})


# ── the text edits ─────────────────────────────────────────────────

def test_the_switch_is_replaced_in_place_and_every_other_line_is_kept():
    out = ss.with_switch(ENV_FILE, True)
    assert out == f"A=1\nPG_PASS_REGISTRY={SECRET_ENV}\nSEED_TEST_ACCOUNTS=true\nB=2\n"


def test_a_missing_switch_is_appended_with_its_note_and_taking_it_out_restores_the_file():
    base = "A=1\nB=2\n"
    on = ss.with_switch(base, True)
    assert on == f"A=1\nB=2\n{ss.NOTE}\nSEED_TEST_ACCOUNTS=true\n"
    assert ss.with_switch(on, True) == on, "idempotent"
    assert ss.with_switch(on, False) == base, "the line and its note are both gone, nothing else moved"
    assert ss.with_switch(base, False) == base, "no line, nothing to take out"


def test_off_sets_a_line_that_was_there_before_to_false_rather_than_removing_it():
    assert ss.with_switch(ENV_FILE, False) == ENV_FILE
    assert ss.with_switch("A=1\nSEED_TEST_ACCOUNTS=true\n", False) == "A=1\nSEED_TEST_ACCOUNTS=false\n"
    assert ss.with_switch(ss.with_switch(ENV_FILE, True), False) == ENV_FILE


def test_a_file_without_a_final_newline_still_ends_in_one_after_the_append():
    assert ss.with_switch("A=1", True) == f"A=1\n{ss.NOTE}\nSEED_TEST_ACCOUNTS=true\n"
    assert ss.with_switch("", True) == f"{ss.NOTE}\nSEED_TEST_ACCOUNTS=true\n"


def test_two_switch_lines_are_an_error_not_a_guess():
    with pytest.raises(ValueError):
        ss.with_switch("SEED_TEST_ACCOUNTS=false\nSEED_TEST_ACCOUNTS=true\n", True)


def test_the_switch_value_is_read_as_written():
    assert ss.switch_value(ENV_FILE) == "false"
    assert ss.switch_value("A=1\n") is None
    assert ss.switch_value("SEED_TEST_ACCOUNTS = true\n") == "true"


# ── the gate's question, answered by its own function on a known positive and a known negative ──

def test_the_new_seed_is_safe_and_the_old_one_is_not():
    assert ss.seed_source_is_safe(NEW_SEED) is True
    assert ss.seed_source_is_safe(OLD_SEED) is False


@pytest.mark.parametrize("src", ["", "x = 1\n", NEW_SEED + OLD_SEED, OLD_SEED.replace("Always rewrite the password", "x") ])
def test_anything_that_is_not_plainly_the_new_seed_is_not_safe(src):
    """The mark must be there AND the old block gone; a file that merely lacks the old words is not the new seed."""
    assert ss.seed_source_is_safe(src) is False


def test_an_image_that_cannot_be_read_is_not_safe():
    assert ss.carries_new_seed("reg:v0683", lambda *a, **k: (125, "", "no such image")) is False


# ── apply: all or none ─────────────────────────────────────────────

def test_apply_refuses_every_frame_when_any_one_is_unsafe_and_changes_nothing(beta_old):
    lines = []
    rc = ss.cmd_apply(["sbx-alpha", "sbx-beta"], beta_old, lines.append)
    assert rc == 2
    assert _read(beta_old, "sbx-alpha") == ENV_FILE, "alpha's image is safe, and it still is not touched while beta's is not"
    assert _read(beta_old, "sbx-beta") == ENV_FILE
    for n in ("sbx-alpha", "sbx-beta"):
        assert not os.path.exists(_env(beta_old, n) + ss.BAK_SUFFIX), "no bak: nothing was written"
    assert any("REFUSED" in ln for ln in lines) and any("NOT safe" in ln for ln in lines)


def test_apply_with_both_safe_writes_the_switch_keeps_the_mode_and_the_first_state(both_safe):
    rc = ss.cmd_apply(["sbx-alpha", "sbx-beta"], both_safe, lambda *_: None)
    assert rc == 0
    for n in ("sbx-alpha", "sbx-beta"):
        p = _env(both_safe, n)
        assert open(p).read() == ss.with_switch(ENV_FILE, True)
        assert open(p + ss.BAK_SUFFIX).read() == ENV_FILE, "the state before the switch, kept"
        want = both_safe.frames[n]["mode"]
        assert stat.S_IMODE(os.stat(p).st_mode) == want, "an env file keeps its mode (beta's is 640, not what a temp file gets)"
        assert stat.S_IMODE(os.stat(p + ss.BAK_SUFFIX).st_mode) == want


def test_a_second_apply_changes_nothing_and_does_not_replace_the_first_bak(both_safe):
    ss.cmd_apply(["sbx-alpha"], both_safe, lambda *_: None)
    once = _read(both_safe, "sbx-alpha")
    lines = []
    assert ss.cmd_apply(["sbx-alpha"], both_safe, lines.append) == 0
    assert _read(both_safe, "sbx-alpha") == once
    assert open(_env(both_safe, "sbx-alpha") + ss.BAK_SUFFIX).read() == ENV_FILE
    assert any("already" in ln for ln in lines)


def test_rollback_puts_the_file_back_exactly(both_safe):
    """A frame whose file already said SEED_TEST_ACCOUNTS=false gets that line back as false, not removed."""
    ss.cmd_apply(["sbx-alpha", "sbx-beta"], both_safe, lambda *_: None)
    assert ss.cmd_rollback(["sbx-alpha", "sbx-beta"], both_safe, lambda *_: None) == 0
    for n in ("sbx-alpha", "sbx-beta"):
        assert _read(both_safe, n) == ENV_FILE
        assert open(_env(both_safe, n) + ss.BAK_SUFFIX).read() == ENV_FILE, "the bak is still the FIRST state after a second write"
        assert stat.S_IMODE(os.stat(_env(both_safe, n)).st_mode) == both_safe.frames[n]["mode"]


def test_rollback_of_a_line_this_tool_appended_removes_it_and_its_note(tmp_path):
    """The real frames: no such line at all before the roll."""
    fake = FakeDocker(tmp_path, {"sbx-alpha": "reg:v0683", "sbx-beta": "reg:v0683"}, {"reg:v0683": NEW_SEED})
    plain = "A=1\nPG_PASS_REGISTRY=x\n"
    for n in ("sbx-alpha", "sbx-beta"):
        open(_env(fake, n), "w").write(plain)
    ss.cmd_apply(["sbx-alpha"], fake, lambda *_: None)
    assert ss.switch_value(_read(fake, "sbx-alpha")) == "true"
    ss.cmd_rollback(["sbx-alpha"], fake, lambda *_: None)
    assert _read(fake, "sbx-alpha") == plain


@pytest.mark.parametrize("name", ["sandbox-r", "sandbox-g", "eu", "asia", "sbx-alpha-registry", ""])
def test_only_the_two_long_lived_sandbox_frames_can_be_named(both_safe, name):
    with pytest.raises(SystemExit):
        ss.frame_state(name, both_safe)


# ── verify ──────────────────────────────────────────────────────

GOOD_LOG = ("2026-12-07 08:00:01 - test_seed - INFO -   ✓ Non-admin fixture n***@test.sandbox: kept\n"
            "2026-12-07 08:00:01 - test_seed - INFO - ✓ Test DB already seeded (admin exists) — skipping the rest; developer fixture: unchanged.\n")


def test_fixture_outcomes_read_the_real_log_lines_and_the_last_boot_wins():
    assert ss.fixture_outcomes(GOOD_LOG) == ("kept", "unchanged")
    first = "  ✓ Non-admin fixture n***@test.sandbox: created\n  ✓ Developer fixture d***@test.sandbox: created\n"
    assert ss.fixture_outcomes(first + GOOD_LOG) == ("kept", "unchanged")
    assert ss.fixture_outcomes(first) == ("created", "created")
    assert ss.fixture_outcomes("nothing of the seed here") == (None, None)


def test_the_login_line_is_parsed():
    assert ss.parse_login("login 200 token=yes\n") == ("200", True)
    assert ss.parse_login("login 401 token=no\n") == ("401", False)
    assert ss.parse_login("login none token=no (unset)") == ("none", False)
    assert ss.parse_login("garbage") == (None, False)


def test_verify_passes_only_with_both_fixture_lines_and_a_working_login(tmp_path):
    (tmp_path / "a").mkdir()
    ok = FakeDocker(tmp_path / "a", {"sbx-alpha": "r", "sbx-beta": "r"}, {}, GOOD_LOG)
    lines = []
    assert ss.cmd_verify(["sbx-alpha", "sbx-beta"], ok, lines.append) == 0
    assert all(ln.endswith("OK") for ln in lines) and len(lines) == 2


@pytest.mark.parametrize("log,login,why", [
    ("", "login 200 token=yes\n", "the seed did not run (no fixture lines at all)"),
    (GOOD_LOG, "login 401 token=no\n", "the developer fixture does not log in"),
    (GOOD_LOG, "login 200 token=no\n", "a 200 without a token is not a login"),
    ("  ✓ Non-admin fixture n***@test.sandbox: kept\n", "login 200 token=yes\n", "the developer line is missing"),
])
def test_verify_fails_on_each_missing_proof(tmp_path, log, login, why):
    (tmp_path / "b").mkdir()
    fake = FakeDocker(tmp_path / "b", {"sbx-alpha": "r", "sbx-beta": "r"}, {}, log, login)
    lines = []
    assert ss.cmd_verify(["sbx-alpha"], fake, lines.append) == 1, why
    assert lines[0].endswith("FAIL")


# ── the login probe that runs INSIDE the registry container, executed here against a stubbed urlopen ──

def _run_probe(monkeypatch, capsys, env_value, answer):
    """Runs ss.LOGIN_SCRIPT for real; `answer` is (status, body) or an HTTPError status. Returns (printed line, the request sent)."""
    import io
    import urllib.error
    import urllib.request
    sent = []

    class _Resp:
        def __init__(self, status, body):
            self.status, self._b = status, body

        def read(self):
            return self._b

    def fake_urlopen(req, timeout=0):
        sent.append(req)
        status, body = answer
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "x", {}, io.BytesIO(body))
        return _Resp(status, body)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    if env_value is None:
        monkeypatch.delenv("SANDBOX_DEVELOPER_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("SANDBOX_DEVELOPER_PASSWORD", env_value)
    try:
        exec(compile(ss.LOGIN_SCRIPT, "<login-probe>", "exec"), {"__name__": "probe"})
    except SystemExit:
        pass
    return capsys.readouterr().out.strip(), sent


def test_the_probe_logs_in_as_the_developer_with_the_containers_own_variable(monkeypatch, capsys):
    import urllib.parse
    line, sent = _run_probe(monkeypatch, capsys, SECRET_DEV, (200, b'{"access_token": "t"}'))
    assert line == "login 200 token=yes"
    assert len(sent) == 1 and sent[0].full_url == "http://localhost:8000/api/v1/auth/login" and sent[0].get_method() == "POST"
    form = urllib.parse.parse_qs(sent[0].data.decode())
    assert form == {"username": ["developer@test.sandbox"], "password": [SECRET_DEV]}, "form-encoded, the variable's value, never a literal"
    assert SECRET_DEV not in line


def test_the_probe_reports_a_refusal_and_a_missing_token_and_an_unset_variable(monkeypatch, capsys):
    assert _run_probe(monkeypatch, capsys, SECRET_DEV, (401, b'{"detail": "no"}'))[0] == "login 401 token=no"
    assert _run_probe(monkeypatch, capsys, SECRET_DEV, (200, b'{"detail": "no token"}'))[0] == "login 200 token=no"
    line, sent = _run_probe(monkeypatch, capsys, None, (200, b'{"access_token": "t"}'))
    assert line.startswith("login none token=no") and sent == [], "no variable: no request, and the line says why"
    assert ss.parse_login(line) == ("none", False)


# ── nothing secret reaches the output ─────────────────────────────────────

def test_no_command_prints_a_secret_from_the_env_file_the_container_or_the_compose(both_safe):
    lines = []
    both_safe.log, both_safe.login = GOOD_LOG, "login 200 token=yes\n"
    ss.cmd_check(["sbx-alpha", "sbx-beta"], both_safe, lines.append)
    ss.cmd_apply(["sbx-alpha", "sbx-beta"], both_safe, lines.append)
    ss.cmd_verify(["sbx-alpha", "sbx-beta"], both_safe, lines.append)
    ss.cmd_rollback(["sbx-alpha", "sbx-beta"], both_safe, lines.append)
    text = "\n".join(lines)
    assert "REFUSED" not in text and "OK" in text and "variables:" in text, "the commands ran and said something"
    assert SECRET_ENV not in text and SECRET_DEV not in text
