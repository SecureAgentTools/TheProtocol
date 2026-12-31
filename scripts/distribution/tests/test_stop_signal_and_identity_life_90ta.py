"""90-TA: the server process gets the stop signal itself and has 40 seconds to finish, in the three templates, and a network's identity lasts 30 days.

``sh -c "a && b && gunicorn ..."`` keeps the shell as the container's first process: the stop signal stays there and Docker kills after its grace. Proven once
with a request under way when the stop came: lost in that form, answered with ``exec`` and 40 s, lost again with ``exec`` and 10 s. Stdlib and pytest only."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = {
    "frame": ("templates/frame-test/docker-compose.frame-test.yml.tmpl", "{{REGISTRY_NAME}}-registry", "{{REGISTRY_NAME}}-teg"),
    "standalone": ("scripts/distribution/docker-compose.standalone.yml", "registry", "teg-layer"),
    "operator": ("scripts/distribution/nginx-templates/docker-compose.operator.yml", "registry", "teg-layer"),
}


def service(path: str, name: str) -> str:
    lines = (ROOT / path).read_text().split("\n")
    start = [i for i, line in enumerate(lines) if line.rstrip() == f"  {name}:"]
    assert len(start) == 1, (path, name, start)
    end = start[0] + 1
    while end < len(lines) and not re.match(r"^  [^\s#]", lines[end]):
        end += 1
    return "\n".join(line for line in lines[start[0]:end] if not line.lstrip().startswith("#"))


@pytest.mark.parametrize("which", sorted(TEMPLATES))
def test_the_registry_and_the_ledger_replace_the_shell_and_have_40_seconds(which):
    path, registry, ledger = TEMPLATES[which]
    reg, teg = service(path, registry), service(path, ledger)
    assert "&& exec env PYTHONPATH=/app/src gunicorn agentvault_registry.main:app" in reg
    assert len(re.findall(r"\b(?:gunicorn|uvicorn) [\w.]+:app", reg)) == 1
    assert re.search(r"&& exec (?:gunicorn|uvicorn) src\.teg_core_service\.main:app", teg)
    for block in (reg, teg):
        assert re.findall(r"(?m)^    stop_grace_period: (\S+)$", block) == ["40s"]


def test_a_new_network_s_identity_lasts_30_days():
    text = (ROOT / "templates/frame-test/server.conf.tmpl").read_text()
    assert re.findall(r'(?m)^\s*ca_ttl\s*=\s*"([^"]+)"', text) == ["720h"]
