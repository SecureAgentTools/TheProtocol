"""90-TA: a new network's identity authority lives 30 days (720 h). Stdlib and pytest only."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_a_new_network_s_identity_lasts_30_days():
    text = (ROOT / "templates/frame-test/server.conf.tmpl").read_text()
    assert re.findall(r'(?m)^\s*ca_ttl\s*=\s*"([^"]+)"', text) == ["720h"]
