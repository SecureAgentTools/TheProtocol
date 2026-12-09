"""V0680 80-AU: a frame is filed by what it STATES, so the writers give the reader what it needs.

The supply auditor listed Rosa and Nila, two production frames, under SANDBOX: sidecars mapped `env_label != "prod"` to the slot's
mode "sandbox", and their standups wrote the label "production". The auditor now files each frame by its own signed card
(identity.environment, at the slot's registry_url); these writers:
  * auditor_slot records the frame's registry address (registry_url) in its entry, whatever the slot's shape;
  * sidecars passes the frame's public registry URL, and maps "production" as it maps "prod";
  * the standup driver writes REGISTRY_ENVIRONMENT=sandbox (the statement) only when both the posture and the label are sandbox,
    so a production posture (the frame kit's default) never states sandbox.
RED on the base: no registry_url in any entry, "production" filed as sandbox, and no standup wrote the statement.
    python3 -m pytest scripts/hetzner_demo/tests/test_frame_states_its_environment_80au.py -q
"""
import json
import os
import re
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.dirname(HERE)
import sys  # noqa: E402
sys.path.insert(0, DEMO)
import sidecars  # noqa: E402

# the host auditor's tracked compose as test_auditor_override_joins stands it in (the anchors auditor_slot edits)
TRACKED = ("services:\n  auditor-agent:\n    environment:\n      AUDITOR_EXTRA_FRAMES_JSON: ${AUDITOR_EXTRA_FRAMES_JSON:-[]}\n"
           "      SBX_EVENT_STORE_KEY: x\n    volumes:\n      - ./frames:/app/frames:ro\n    networks:\n      - agentvault_main_network\n"
           "networks:\n  agentvault_main_network:\n    external: true\n")


def _fake_docker(monkeypatch):
    env = "DATABASE_URL=postgresql+asyncpg://events:pw@f-es-db:5432/events\nINTERNAL_API_KEY=k-es\nPOSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\n"

    def run(argv, *a, **k):
        return subprocess.CompletedProcess(argv, 0, env if argv[:2] == ["docker", "inspect"] else "", "")
    monkeypatch.setattr(sidecars.extras.subprocess, "run", run)


@pytest.fixture()
def auditor_dir(tmp_path, monkeypatch):
    (tmp_path / "frames").mkdir()
    (tmp_path / "frames" / "frames.json").write_text("[]")
    (tmp_path / "docker-compose.yml").write_text(TRACKED)
    _fake_docker(monkeypatch)
    monkeypatch.setattr(sidecars.extras, "AUDITOR_DIR", str(tmp_path))
    monkeypatch.setattr(sidecars.extras, "auditor_reload", lambda *a, **k: (200, "ok"))
    monkeypatch.setattr(sidecars.extras, "auditor_slot_shapes", lambda *a, **k: ["public_only", "public_read"])
    return tmp_path


def _entry(d, fid):
    return [f for f in json.loads((d / "frames" / "frames.json").read_text()) if f["id"] == fid][0]


def test_red_the_slot_records_the_frames_registry_address(auditor_dir):
    sidecars.extras.auditor_slot("rosa", "Rosa Regulator", "RRU", "rosa-event-store", "rosa-es-db", mode="prod", public_read=True,
                                 public_url="https://rosa-es.example.test", registry_url="https://rosa.example.test/",
                                 frames_file=str(auditor_dir / "frames" / "frames.json"))
    assert _entry(auditor_dir, "rosa")["registry_url"] == "https://rosa.example.test"
    sidecars.extras.auditor_slot("t4", "T4", "T4C", "t4-event-store", "t4-es-db", mode="prod", public_only=True,
                                 public_url="https://t4-es.example.test", registry_url="https://t4.example.test",
                                 frames_file=str(auditor_dir / "frames" / "frames.json"))
    assert _entry(auditor_dir, "t4")["registry_url"] == "https://t4.example.test"


def test_control_no_address_given_writes_none(auditor_dir):
    sidecars.extras.auditor_slot("t5", "T5", "T5C", "t5-event-store", "t5-es-db", mode="prod", public_only=True,
                                 public_url="https://t5-es.example.test", frames_file=str(auditor_dir / "frames" / "frames.json"))
    assert "registry_url" not in _entry(auditor_dir, "t5")


def _source(name, fn):
    src = open(os.path.join(DEMO, name)).read()
    return src[src.index(fn):]


def test_red_sidecars_passes_the_public_registry_url_and_maps_production():
    fn = _source("sidecars.py", "extras.auditor_slot(f[\"name\"]")
    call = fn[:fn.index("finally:")]
    assert re.search(r'registry_url=f\.get\("public_url"\) or ""', call), "the slot must carry the frame's registry address"
    assert re.search(r'mode="prod" if f\["env_label"\] in \("prod", "production"\) else "sandbox"', call)


def test_red_the_driver_states_sandbox_only_when_posture_and_label_say_sandbox():
    fn = _source("standup_driver.py", "def mutate_rendered(")
    fn = fn[:fn.index("\ndef ", 1)]
    m = re.search(r'if args\.posture == "sandbox" and getattr\(args, "env_label", ""\) == "sandbox":\n\s+env = upsert_env_line\(env, '
                  r'"REGISTRY_ENVIRONMENT", "sandbox"\)', fn)
    assert m, "a sandbox standup must state it is one (REGISTRY_ENVIRONMENT=sandbox), and only a sandbox one"
    assert fn.count('"REGISTRY_ENVIRONMENT"') == 1, "no other branch writes the statement"
