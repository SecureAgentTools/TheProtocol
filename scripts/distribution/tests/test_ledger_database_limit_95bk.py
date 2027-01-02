"""The ledger service stops at its start when its database sets no 15 s statement limit (agentvault_teg_layer_mvp main.py, in production, which
is what an unset ENVIRONMENT means since V0682). So every stack the kit ships sets it. The standalone one did not and never came up."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
FILES = {"standalone": "scripts/distribution/docker-compose.standalone.yml", "operator": "scripts/distribution/nginx-templates/docker-compose.operator.yml",
         "frame": "templates/frame-test/docker-compose.frame-test.yml.tmpl"}


@pytest.mark.parametrize("kind", FILES)
def test_the_ledgers_database_sets_its_statement_limit(kind):
    text = (ROOT / FILES[kind]).read_text()
    block = re.search(r"(?m)^  (?:\{\{REGISTRY_NAME\}\}-)?teg-db:\n(.*?)(?=^  \S|\Z)", text, re.S).group(1)
    live = "\n".join(line for line in block.splitlines() if not line.strip().startswith("#"))
    assert re.search(r"statement_timeout\s*=\s*15000", live), f"{FILES[kind]}: teg-db has no `-c statement_timeout=15000`"
