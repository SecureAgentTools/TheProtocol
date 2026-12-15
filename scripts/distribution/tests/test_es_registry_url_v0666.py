"""D6-291 (V0666 docs package, gwo_3e8149aa1bbcfaab7f7c4300, session-tester): the event store names its own registry.

The store loads the emission policies' skip flags and known event types from REGISTRY_URL
(agentvault-event-store/src/services/projections._refresh_skip_policies), and neither the frame template nor the
standalone compose set it, so every store dialled the code default, http://registry-a:8000, a registry of the retired
network: the fetch failed at debug level and the store kept its built-in defaults, on every frame. Both now name their
own registry: the frame template the frame's registry (FT_TEG_REGISTRY_URL, the address its TEG already reads the same
policies from), the standalone compose its `registry` service. Read as text, as test_standalone_compose.py does.
Red on master a6c508ce.
"""
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
STANDALONE = HERE / "docker-compose.standalone.yml"
FRAME = ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl"
FRAME_ENV = ROOT / "templates" / "frame-test" / "frame-test.env.tmpl"


def _service(text, name):
    m = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [a-z{{][a-zA-Z0-9_{{}}-]*:\s*$|^\S)", text)
    assert m, f"no service {name}"
    return m.group(1)


def test_the_standalone_store_names_the_kits_own_registry():
    es = _service(STANDALONE.read_text(), "event-store")
    assert re.search(r"(?m)^      REGISTRY_URL: http://registry:8000\s*$", es), es[:400]


def test_the_frame_store_names_the_frames_own_registry():
    es = _service(FRAME.read_text(), "{{REGISTRY_NAME}}-event-store")
    assert re.search(r"(?m)^      REGISTRY_URL: \$\{FT_TEG_REGISTRY_URL\}\s*$", es), es[:400]
    assert re.search(r"(?m)^FT_TEG_REGISTRY_URL=http://\{\{REGISTRY_NAME\}\}-registry:8000\s*$", FRAME_ENV.read_text())


def test_no_kit_file_names_the_retired_registry_for_the_store():
    for p in (STANDALONE, FRAME):
        assert "registry-a:8000" not in p.read_text(), p
