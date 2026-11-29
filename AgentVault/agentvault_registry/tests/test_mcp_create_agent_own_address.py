"""§TESTBED (2026-09-19): an MCP-made agent card names the frame that made it, never the network's apex.

tools_developer.create_agent hardcoded https://theprotocol.cloud/agents/<slug> and the apex's token URL, so a kit frame
advertised our apex and probed it for every such agent. Pinned on the source. V0677 77-CA: no apex fallback at all; a node whose public address is unknown is told so.
"""
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "mcp" / "tools_developer.py"


def test_the_card_urls_are_built_from_this_frames_public_address():
    s = SRC.read_text()
    assert 'service_url = f"{_base}/agents/{human_readable_id}"' in s
    assert 'token_url = f"{_base}/api/v1/auth/agent/token"' in s
    # V0677 77-CA: no apex fallback; the address is read before any call, and a frame without one is told so
    assert 'public_base_url_static() or "https://theprotocol.cloud"' not in s
    assert '"url": "https://www.theprotocol.cloud"' not in s and '"url": _base,' in s
    i_read, i_call = s.index("_base = public_base_url_static()"), s.index("/api/v1/onboard/bootstrap/request-token")
    assert i_read < i_call and "if not _base:" in s[i_read:i_call]
    assert 'service_url = f"https://theprotocol.cloud/agents/' not in s
