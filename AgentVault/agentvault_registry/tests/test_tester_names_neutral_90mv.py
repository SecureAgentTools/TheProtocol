"""90-MV (RELEASE_CARRY_V0691, point 1): the names the MCP tester gives what it makes (a fixture partner, its frame, organizations,
teams, agents, keys, references) stand on pages afterwards, the compliance page among them, so they carry no word the console's
wording rule refuses (support/wording.ts: "earn" and its forms). They read "MCP fixture ..." and "mcp-fixture-..."."""
import pathlib
import re

import agentvault_registry.api_tests as api_tests

REFUSED_NAME = re.compile(r"(?i)\bmcp[- ]earn\b")


def _sources():
    return sorted(pathlib.Path(api_tests.__file__).parent.rglob("*.py"))


def test_no_name_the_tester_gives_carries_the_refused_word():
    files = _sources()
    assert any(p.name == "earned_ad_federation.py" for p in files)          # the probe reads the folder it means
    found = [f"{p.name}:{n}: {line.strip()[:120]}" for p in files
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if REFUSED_NAME.search(line)]
    assert found == []


def test_the_fixture_partner_has_its_neutral_name_and_address():
    from agentvault_registry.api_tests.contracts.earned_ad_federation import _fixture
    peer = _fixture("t1")
    assert peer["name"] == "MCP fixture partner t1"
    assert peer["base_url"] == "https://mcp-fixture-t1.theprotocol.test"
    assert peer["admin_contact_email"].startswith("mcp-fixture-")
    assert not REFUSED_NAME.search(" ".join(str(v) for v in peer.values()))
