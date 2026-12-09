#!/usr/bin/env python3
"""sandbox-seed-switch.py (V0683 83-SN, session-release): the test seed ON for the two long-lived sandbox frames, only with a seed that is safe.

sbx-alpha's and sbx-beta's start commands gate the seed (`[ x${SEED_TEST_ACCOUNTS:-false} = xtrue ] && ... test_seed`), so no boot
kept the fixtures the MCP tester logs in as (developer@test.sandbox, non_admin_dev@test.sandbox). Switching it on was unsafe until
V0683: the seed rewrote non_admin_dev's password at EVERY boot, to a random value nobody is told while SANDBOX_NON_ADMIN_PASSWORD
is unset (it is, on both frames). The V0683 seed keeps what is stored. So the switch goes on only when the image the NEXT recreate
runs carries that seed, and it is one step of the sandbox roll: this tool edits the frame's env file, the roll recreates the registry.

  sandbox-seed-switch.py check                   read only: per frame the switch, the image the compose resolves and its seed, the
                                                 variables (names only) and the fixture rows (emails and flags)
  sandbox-seed-switch.py apply [frame ...]       REFUSES, changing nothing, unless every named frame's image carries the safe seed;
                                                 then SEED_TEST_ACCOUNTS=true in each env file (a bak of the first state beside it)
  sandbox-seed-switch.py verify [frame ...]      after the roll's registry recreate: the boot's fixture lines and a login as
                                                 developer@test.sandbox (the container's own variable, read in the container)
  sandbox-seed-switch.py rollback [frame ...]    the switch off in the env file (the next recreate is the roll's)

Frames: sbx-alpha, sbx-beta. Never sandbox-r (no tester there) and never a production frame. No password, key or hash is printed."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

FRAMES = {"sbx-alpha": "sbx-alpha-registry", "sbx-beta": "sbx-beta-registry"}
SWITCH = "SEED_TEST_ACCOUNTS"
SEED_PATH = "/app/src/agentvault_registry/test_seed.py"
SAFE_MARK = 'ensure_developer_fixture(db, NON_ADMIN_DEV, "SANDBOX_NON_ADMIN_PASSWORD")'
UNSAFE_MARK = "Always rewrite the password"
NOTE = "# sandbox-seed-switch.py (V0683 83-SN): the test seed on, with the seed that keeps what is stored"
BAK_SUFFIX = ".bak-pre-seed-switch-v0683"
COMPOSE, ENVFILE = "docker-compose.frame-test.yml", ".env.frame-test"
FIXTURES = ("admin@test.sandbox", "developer@test.sandbox", "non_admin_dev@test.sandbox")
OUTCOME = r"(created|healed|unchanged|kept)"
LOGIN_SCRIPT = '''import json, os, urllib.error, urllib.parse, urllib.request
pw = os.environ.get("SANDBOX_DEVELOPER_PASSWORD", "")
if not pw:
    print("login none token=no (SANDBOX_DEVELOPER_PASSWORD is unset in this container)")
    raise SystemExit
data = urllib.parse.urlencode({"username": "developer@test.sandbox", "password": pw}).encode()
req = urllib.request.Request("http://localhost:8000/api/v1/auth/login", data=data, method="POST")
try:
    r = urllib.request.urlopen(req, timeout=20)
    code, body = r.status, r.read()
except urllib.error.HTTPError as e:
    code, body = e.code, e.read()
try:
    tok = bool(json.loads(body).get("access_token"))
except Exception:
    tok = False
print("login %s token=%s" % (code, "yes" if tok else "no"))
'''


def docker(*args, input=None, cwd=None, timeout=180):
    p = subprocess.run(["docker", *args], capture_output=True, text=True, input=input, cwd=cwd, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


# ── the pure parts ───────────────────────────────────────────────

def with_switch(text, on):
    """The env file's text with SEED_TEST_ACCOUNTS=true (on), or off: the line this tool appended gone with its note, a line that was
    there before set to false. Every other line is kept byte for byte, so apply then rollback gives the file back as it was."""
    lines = text.split("\n")
    idx = [i for i, ln in enumerate(lines) if re.match(rf"\s*{SWITCH}\s*=", ln)]
    if len(idx) > 1:
        raise ValueError(f"{SWITCH} appears {len(idx)} times in the env file: one line is the rule, and which one wins is not a guess to make")
    if on:
        if idx:
            lines[idx[0]] = f"{SWITCH}=true"
            return "\n".join(lines)
        head = text if (text == "" or text.endswith("\n")) else text + "\n"
        return f"{head}{NOTE}\n{SWITCH}=true\n"
    if idx:
        if idx[0] > 0 and lines[idx[0] - 1] == NOTE:      # a line this tool appended: it and its note go, the file is as it was
            del lines[idx[0] - 1:idx[0] + 1]
        else:                                             # a line that was there before: off, not gone
            lines[idx[0]] = f"{SWITCH}=false"
    return "\n".join(lines)


def switch_value(text):
    """The switch's value in an env file's text, or None when no line sets it. Never a guess: the last word of a duplicate is an error in with_switch."""
    for ln in text.split("\n"):
        m = re.match(rf"\s*{SWITCH}\s*=\s*(.*?)\s*$", ln)
        if m:
            return m.group(1)
    return None


def seed_source_is_safe(src):
    """True when this test_seed.py is the one that keeps a stored password (V0683 83-SN) and has not kept the always-rewrite block."""
    return SAFE_MARK in src and UNSAFE_MARK not in src


def fixture_outcomes(log):
    """(non_admin, developer) outcomes from the LAST boot-log lines naming them, or None where a line is missing."""
    na = re.findall(rf"Non-admin fixture [^\n]*?: {OUTCOME}\b", log)
    dev = re.findall(rf"[Dd]eveloper fixture[^:\n]*: {OUTCOME}\b", log)
    return (na[-1] if na else None), (dev[-1] if dev else None)


def parse_login(line):
    """(status, token) from the in-container login probe's one line."""
    m = re.search(r"login (\d+|none) token=(yes|no)", line)
    return (m.group(1), m.group(2) == "yes") if m else (None, False)


def write_env(path, new_text):
    """New text in place, mode and owner kept, atomically; the FIRST state of the file kept once beside it."""
    st = os.stat(path)
    bak = path + BAK_SUFFIX
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".env-tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(new_text)
        os.chmod(tmp, st.st_mode & 0o7777)
        os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ── what docker answers ───────────────────────────────────────────

def frame_state(name, dk=docker):
    if name not in FRAMES:
        raise SystemExit(f"{name!r} is not one of {sorted(FRAMES)}: this tool switches the two long-lived sandbox frames and nothing else")
    reg = FRAMES[name]
    rc, out, _ = dk("inspect", reg, "--format", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}')
    d = out.strip()
    if rc != 0 or not d:
        raise SystemExit(f"{name}: container {reg} not found or not a compose project")
    return {"name": name, "registry": reg, "dir": d, "env": os.path.join(d, ENVFILE), "compose": os.path.join(d, COMPOSE)}


def resolved_image(st, dk=docker):
    """The image the next `up` of the registry service runs, read out of compose's own resolution (only the image is kept)."""
    rc, out, err = dk("compose", "-f", COMPOSE, "--env-file", ENVFILE, "config", "--format", "json", cwd=st["dir"])
    if rc != 0:
        raise SystemExit(f"{st['name']}: docker compose config failed ({(err.strip().splitlines() or ['no message'])[0][:120]})")
    return json.loads(out)["services"][st["registry"]]["image"]


def carries_new_seed(image, dk=docker, extra=()):
    """Reads test_seed.py out of the image (no network, no env, nothing started but python) and asks seed_source_is_safe."""
    rc, out, _ = dk("run", "--rm", "--network", "none", "--entrypoint", "python", *extra, image, "-c",
                    f"import sys; sys.stdout.write(open({SEED_PATH!r}).read())")
    return rc == 0 and seed_source_is_safe(out)


def container_env(registry, dk=docker):
    rc, out, _ = dk("inspect", registry, "--format", "{{range .Config.Env}}{{println .}}{{end}}")
    env = {}
    for ln in out.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            env[k] = v
    return env


def fixture_rows(registry, dk=docker):
    env = container_env(registry, dk)
    u = urlsplit(env.get("DATABASE_URL", ""))
    if not (u.username and u.hostname and u.path):
        return ["(no DATABASE_URL in the container)"]
    emails = ",".join(f"'{e}'" for e in FIXTURES)
    sql = ("select id, email, is_admin, is_verified, (hashed_password='!deleted!') as anonymized from developers "
           f"where email in ({emails}) order by id")
    rc, out, _ = dk("exec", u.hostname, "psql", "-U", u.username, "-d", u.path.lstrip("/"), "-At", "-F", " | ", "-c", sql)
    return out.strip().splitlines() if rc == 0 else [f"(psql answered {rc})"]


# ── the commands ───────────────────────────────────────────────

def cmd_check(frames, dk=docker, out=print):
    for f in frames:
        st = frame_state(f, dk)
        text = open(st["env"]).read()
        img = resolved_image(st, dk)
        env = container_env(st["registry"], dk)
        cmd = dk("inspect", st["registry"], "--format", "{{json .Config.Cmd}}")[1]
        out(f"== {f}")
        out(f"   env file: {SWITCH}={switch_value(text)!r}; the running command seeds: {'[ xtrue = xtrue ]' in cmd}")
        out(f"   next recreate runs {img}: the seed there is {'SAFE (keeps what is stored)' if carries_new_seed(img, dk) else 'NOT safe (rewrites non_admin_dev at every boot)'}")
        out(f"   variables: SANDBOX_NON_ADMIN_PASSWORD {'set' if env.get('SANDBOX_NON_ADMIN_PASSWORD') else 'unset'}, "
            f"SANDBOX_DEVELOPER_PASSWORD {'set' if env.get('SANDBOX_DEVELOPER_PASSWORD') else 'unset'}")
        for row in fixture_rows(st["registry"], dk):
            out(f"   row: {row}")
    return 0


def cmd_apply(frames, dk=docker, out=print):
    plan = []
    for f in frames:
        st = frame_state(f, dk)
        img = resolved_image(st, dk)
        ok = carries_new_seed(img, dk)
        out(f"{f}: the next recreate runs {img}; its seed {'keeps what is stored (safe)' if ok else 'REWRITES non_admin_dev at every boot (NOT safe)'}")
        plan.append((st, ok))
    if not all(ok for _, ok in plan):
        out("REFUSED: nothing was changed. Put the registry image that carries the V0683 seed into the frame's compose (the roll's step) and run this again.")
        return 2
    for st, _ in plan:
        text = open(st["env"]).read()
        new = with_switch(text, True)
        if new == text:
            out(f"{st['name']}: {SWITCH}=true is already in {st['env']}")
            continue
        write_env(st["env"], new)
        out(f"{st['name']}: {SWITCH}=true written to {st['env']} (the first state: {st['env']}{BAK_SUFFIX}); the registry recreate is the roll's")
    return 0


def cmd_rollback(frames, dk=docker, out=print):
    for f in frames:
        st = frame_state(f, dk)
        text = open(st["env"]).read()
        new = with_switch(text, False)
        if new == text:
            out(f"{f}: no {SWITCH} line to take out")
            continue
        write_env(st["env"], new)
        out(f"{f}: {SWITCH} taken out of {st['env']}; the next recreate seeds nothing")
    return 0


def cmd_verify(frames, dk=docker, out=print):
    bad = 0
    for f in frames:
        st = frame_state(f, dk)
        reg = st["registry"]
        started = dk("inspect", reg, "--format", "{{.State.StartedAt}}")[1].strip()
        rc, o, e = dk("logs", "--since", started, reg)
        na, dev = fixture_outcomes(o + e)
        rc2, lo, _ = dk("exec", "-i", reg, "python3", "-", input=LOGIN_SCRIPT)
        status, token = parse_login(lo)
        good = na is not None and dev is not None and status == "200" and token
        out(f"{f}: non-admin fixture: {na or 'NO LINE (the seed did not run)'} | developer fixture: {dev or 'NO LINE (the seed did not run)'} "
            f"| login developer@test.sandbox: {status or 'no answer'} token={'yes' if token else 'no'} | {'OK' if good else 'FAIL'}")
        bad += 0 if good else 1
    return 1 if bad else 0


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    cmds = {"check": cmd_check, "apply": cmd_apply, "verify": cmd_verify, "rollback": cmd_rollback}
    if not a or a[0] not in cmds:
        print(__doc__)
        return 64
    frames = a[1:] or sorted(FRAMES)
    return cmds[a[0]](frames)


if __name__ == "__main__":
    sys.exit(main())
