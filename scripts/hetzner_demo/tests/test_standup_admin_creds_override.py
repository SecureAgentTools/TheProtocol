"""73-R1 (session-release): standup_federate.frame_facts takes a frame's CURRENT admin login from STANDUP_ADMIN_CREDS_FILE, because a rotated frame's env file still carries the
standup's FIRST_ADMIN_PASSWORD (401). Unset is byte-inert; a world-readable file or one without the frame is ignored.
    python3 -m pytest scripts/hetzner_demo/tests/test_standup_admin_creds_override.py -q"""
import importlib.util, json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
spec = importlib.util.spec_from_file_location("standup_federate", HERE.parent / "standup_federate.py")
SF = importlib.util.module_from_spec(spec); sys.modules["standup_federate"] = SF; spec.loader.exec_module(SF)


def stack(tmp_path):
    (tmp_path / "hetzner-demo-run.json").write_text(json.dumps({"name": "fx-a", "ts": 1, "public_url": "https://fx-a.example"}))
    (tmp_path / ".env.frame-test").write_text("FIRST_ADMIN_EMAIL=old@example\nFIRST_ADMIN_PASSWORD=stale\nSPIRE_TRUST_DOMAIN=fx-a.example\n")
    (tmp_path / "docker-compose.frame-test.yml").write_text('ports:\n  - "127.0.0.1:8100:8000"\n  - "127.0.0.1:8200:8200"\n')
    return str(tmp_path)


def creds_file(tmp_path, mode=0o600, name="fx-a"):
    p = tmp_path / "creds.json"
    p.write_text(json.dumps({name: {"admin_email": "new@example", "admin_password": "fresh"}})); os.chmod(p, mode)
    return str(p)


def test_unset_is_byte_inert(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    f = SF.frame_facts(stack(tmp_path))
    assert (f["admin_email"], f["admin_password"]) == ("old@example", "stale")


def test_the_file_replaces_the_stale_login(tmp_path, monkeypatch):
    s = stack(tmp_path)
    monkeypatch.setenv("STANDUP_ADMIN_CREDS_FILE", creds_file(tmp_path))
    f = SF.frame_facts(s)
    assert (f["admin_email"], f["admin_password"]) == ("new@example", "fresh")


def test_a_world_readable_file_and_a_file_without_the_frame_are_ignored(tmp_path, monkeypatch):
    s = stack(tmp_path)
    monkeypatch.setenv("STANDUP_ADMIN_CREDS_FILE", creds_file(tmp_path, mode=0o644))
    assert SF.frame_facts(s)["admin_password"] == "stale"
    monkeypatch.setenv("STANDUP_ADMIN_CREDS_FILE", creds_file(tmp_path, name="other"))
    assert SF.frame_facts(s)["admin_password"] == "stale"
