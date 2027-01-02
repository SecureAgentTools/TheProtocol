"""The standalone kit is used inside its clone: its settings and, without `--to`, its backups land in scripts/distribution. Git must not
see them, and must go on seeing every file the kit ships (a hidden one refuses the export, G6)."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
HERE = "scripts/distribution"


@pytest.fixture
def clone(tmp_path):
    """A repository with this one ignore file, as the public copy has it: nothing at its root."""
    (tmp_path / HERE).mkdir(parents=True)
    shutil.copy(ROOT / HERE / ".gitignore", tmp_path / HERE / ".gitignore")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def _hidden(repo, rel):
    run = subprocess.run(["git", "-C", str(repo), "-c", "core.excludesFile=/dev/null", "check-ignore", "-q", "--no-index", rel])
    assert run.returncode in (0, 1), run
    return run.returncode == 0


@pytest.mark.parametrize("name", [".env", ".env.operator", ".env.operator.tmp", "operator-backup-oak-STAMP.tar.gz",
                                  "frame-backup-oak-STAMP.tar.gz", "pre-restore-STAMP.tar.gz", "registry.dump",
                                  "pre-update-STAMP.tar.gz", "operator-backup-oak-STAMP.tar.gz.tmp",
                                  ".tp-before-restore/.env.operator", "certs/agent-attestation.key", "nginx/certs/privkey.pem",
                                  "nginx/nginx-federation.conf", "pgbouncer.ini", "userlist.txt", "redis-users.acl", "redis-users.acl.tmp", "license.jwt",
                                  "monitoring/alertmanager.local.yml", "monitoring/secrets/smtp.secret"])
def test_git_does_not_see_what_the_tools_write(clone, name):
    assert _hidden(clone, f"{HERE}/{name}"), f"{name} would be offered to a commit"


def test_every_file_the_kit_ships_stays_visible(clone):
    shipped = [str(p.relative_to(ROOT)) for p in (ROOT / HERE).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", HERE], capture_output=True, text=True).stdout.split("\n")
    files = [f for f in listed if f] or shipped   # the public CI may run from an unpacked copy
    assert len(files) > 30
    assert [f for f in files if _hidden(clone, f)] == []
