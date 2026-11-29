"""V0674 74-TH: a template-born frame is scraped on its registry only. Its TEG and event store listen on unix sockets behind mTLS sidecars, so a
plain `<name>-teg:8080` or `<name>-event-store:8200` target can never answer: those dead targets fired FrameComponentDown for a healthy frame
(Sandbox Regulator, 73-R1, 2026-11-22). Both writers (the file_sd one and the static yml one) agree."""
import importlib.util
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sidecars as sc  # noqa: E402

_spec = importlib.util.spec_from_file_location("standup_extras_mon674", HERE.parent / "standup_extras.py")
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)


def test_file_sd_names_no_plain_teg_or_store_target_for_the_frame():
    t = sc.file_sd_targets({"name": "rosa", "env_label": "sandbox", "operators": []})
    flat = [x for g in t for x in g["targets"]]
    assert flat == ["rosa-registry:8000"], flat
    assert not any(x.endswith(":8080") or x.endswith(":8200") for x in flat)


def test_the_static_writer_writes_the_same_one_job(tmp_path, monkeypatch):
    prom = tmp_path / "prometheus.yml"
    prom.write_text("global:\n  scrape_interval: 15s\nscrape_configs:\n")
    monkeypatch.setattr(ex, "_bak", lambda *a, **k: None)
    monkeypatch.setattr(ex.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0, "stdout": b"", "stderr": b""})())
    n = ex.prometheus_jobs("rosa", "sandbox", [], prom_path=str(prom), join=lambda *a, **k: None)
    text = prom.read_text()
    assert n == 1 and "job_name: 'rosa-registry'" in text
    assert "rosa-teg" not in text and "rosa-event-store" not in text


def test_the_operators_keep_their_registry_and_teg_targets():
    t = sc.file_sd_targets({"name": "rosa", "env_label": "sandbox", "operators": ["rosaop"]})
    assert [x["labels"]["job"] for x in t] == ["rosa-registry", "rosaop-registry", "rosaop-teg"]
