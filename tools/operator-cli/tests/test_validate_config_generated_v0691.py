"""V0691 90-KY: validate-config on what the two env generators write. The store's key is asked of a standalone directory only."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))
from tp_operator.commands.validate_config import _validate  # noqa: E402
from tp_operator.config import is_standalone_env, parse_env_file  # noqa: E402

DIST = CLI.parents[1] / "scripts" / "distribution"
GENERATORS = {"standalone": (DIST / "generate-operator-env.sh", True),
              "operator": (DIST / "nginx-templates" / "generate-operator-env.sh", False)}


def _written(kind: str, tmp_path: Path) -> dict:
    script, _ = GENERATORS[kind]
    if not script.is_file() or not shutil.which("openssl") or not shutil.which("bash"):
        pytest.skip("the kit, bash or openssl is not here")
    subprocess.run(["bash", str(script), "cloud-op-test"], cwd=tmp_path, check=True, capture_output=True)
    return parse_env_file(tmp_path / ".env.operator")


def _failed(env: dict) -> list:
    return [c["check"] for c in _validate(env)["checks"] if c["result"] == "fail"]


@pytest.mark.parametrize("kind", sorted(GENERATORS))
def test_what_a_generator_writes_gets_no_fail(kind, tmp_path):
    env = _written(kind, tmp_path)
    assert is_standalone_env(env) is GENERATORS[kind][1], env.get("MINTING_AUTHORITY")
    assert _failed(env) == []


def test_a_standalone_directory_without_the_stores_key_still_fails(tmp_path):
    env = _written("standalone", tmp_path)
    del env["EVENT_STORE_INTERNAL_API_KEY"]
    assert _failed(env) == ["required:EVENT_STORE_INTERNAL_API_KEY"]


def test_a_comment_after_a_value_is_not_part_of_it(tmp_path):
    p = tmp_path / ".env"
    p.write_text('A=teg-layer  # why\nB="x # y"  # why\nC=#not-a-comment\nD= # nothing\nE=a#b\n')
    assert parse_env_file(p) == {"A": "teg-layer", "B": "x # y", "C": "#not-a-comment", "D": "", "E": "a#b"}
