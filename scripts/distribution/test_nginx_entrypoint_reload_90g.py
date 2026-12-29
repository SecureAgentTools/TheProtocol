"""V0690 item (g): the nginx sidecar reloads when its certificate or trust file changes, not only every RELOAD_SEC seconds (87-TS: a reopened treaty's doors answered after up to ten minutes,
the writer's 300 s and then the reload's 300 s; the writer's interval stays).

Both entrypoints run with a stand-in ``nginx`` on PATH that writes down every call. No docker, no network."""
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENTRYPOINTS = ["nginx/nginx-entrypoint.sh", "scripts/distribution/nginx-templates/nginx-entrypoint.sh"]
EMERG = "nginx: [emerg] cannot load the trust file"
STUB = """#!/bin/sh
echo "$*" >> "$NGX_LOG"
case "$*" in
  -t) [ -f "$NGX_FAIL" ] && { echo "nginx: [warn] a warning comes first" >&2; echo "nginx: [emerg] cannot load the trust file" >&2; echo "nginx: configuration file test failed" >&2; exit 1; }; exit 0 ;;
  "-s reload") exit 0 ;;
  *) exec sleep 60 ;;
esac
"""


class Sidecar:
    def __init__(self, tmp_path, entrypoint, reload_sec):
        self.certs = tmp_path / "certs"
        self.certs.mkdir()
        for name in (".ready", "bundle.0.pem", "svid.0.pem", "svid.0.key"):
            (self.certs / name).write_text("first " + name)
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "nginx").write_text(STUB)
        (bin_dir / "nginx").chmod(0o755)
        self.log = tmp_path / "calls"
        self.log.write_text("")
        self.fail = tmp_path / "config_test_fails"
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", CERT_DIR=str(self.certs), NGX_LOG=str(self.log),
                   NGX_FAIL=str(self.fail), WATCH_SEC="1", RELOAD_SEC=str(reload_sec), SERVICE_NAME="test")
        self.out = tmp_path / "out"
        self.proc = subprocess.Popen(["sh", str(ROOT / entrypoint)], env=env, stdout=self.out.open("w"), stderr=subprocess.DEVNULL,
                                     start_new_session=True)
        self.until(lambda: "-g daemon off;" in self.log.read_text())
        time.sleep(0.3)

    def reloads(self):
        return self.log.read_text().splitlines().count("-s reload")

    @staticmethod
    def until(what, seconds=8.0):
        end = time.time() + seconds
        while time.time() < end:
            if what():
                return True
            time.sleep(0.1)
        raise AssertionError("not seen in time")

    def stop(self):
        os.killpg(self.proc.pid, signal.SIGTERM)
        self.proc.wait(timeout=10)


@pytest.fixture(params=ENTRYPOINTS)
def sidecar(request, tmp_path):
    made = []

    def make(reload_sec=1000):
        made.append(Sidecar(tmp_path, request.param, reload_sec))
        return made[-1]

    yield make
    for s in made:
        s.stop()


def test_a_changed_trust_file_or_own_certificate_is_a_reload_and_nothing_else_is(sidecar):
    s = sidecar()
    time.sleep(2.5)
    assert s.reloads() == 0
    (s.certs / "bundle.0.pem").write_text("the partner's roots are in now")
    s.until(lambda: s.reloads() == 1)
    time.sleep(2.5)
    assert s.reloads() == 1
    (s.certs / "svid.0.pem").write_text("renewed after a sleep")
    s.until(lambda: s.reloads() == 2)


def test_a_failing_configuration_test_keeps_the_loaded_files_and_looks_again(sidecar):
    s = sidecar()
    s.fail.write_text("x")
    (s.certs / "bundle.0.pem").write_text("half written")
    time.sleep(3)
    assert s.reloads() == 0
    said = [line for line in s.out.read_text().splitlines() if "configuration test failed" in line]
    assert len(said) == 1 and said[0].endswith(EMERG)
    s.fail.unlink()
    s.until(lambda: s.reloads() == 1)


def test_the_timed_reload_stays(sidecar):
    s = sidecar(reload_sec=2)
    s.until(lambda: s.reloads() >= 2)
