"""V0677 77-CA: a card made with no usable address of its own names its own frame, never another network's apex.

Found on Sandbox Regulator (work room): cards made there named https://theprotocol.cloud/agents/<id>, which does not
resolve on that frame. The console sent http://localhost:8000/agents/<id> when no endpoint was given, and the MCP tool
fell back to the apex when the frame's address was unknown. POST /onboard/create_agent now fills a card's missing or
loopback address (and its provider's) with this frame's public address from core/public_url; an address the caller
chose is kept; a frame with no public address keeps the card as sent and says so in card_address_note.
"""
from __future__ import annotations

import ast
import pathlib

from agentvault_registry.services.card_address import default_card_address, is_unusable_address

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
BASE = "https://sandbox-r.theprotocol.cloud"


def _card(url="", provider_url="", hri="regdemo-greta-577c"):
    return {"name": "Greta's Authority Official", "humanReadableId": hri, "url": url,
            "provider": {"name": "DEMO", "url": provider_url},
            "supportedInterfaces": [{"url": url, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}]}


def test_a_card_with_no_address_names_its_own_frame_in_both_places_and_its_provider():
    out, note = default_card_address(_card(), BASE)
    assert note is None
    assert out["url"] == out["supportedInterfaces"][0]["url"] == f"{BASE}/agents/regdemo-greta-577c"
    assert out["supportedInterfaces"][0]["protocolBinding"] == "JSONRPC"
    assert out["provider"] == {"name": "DEMO", "url": BASE}


def test_a_loopback_address_is_replaced_like_a_missing_one():
    for lo in ("http://localhost:8000/agents/x", "http://127.0.0.1/agents/x", "http://[::1]:8000/a", "http://web.localhost/a"):
        out, _ = default_card_address(_card(url=lo, provider_url=BASE), BASE)
        assert out["supportedInterfaces"][0]["url"] == f"{BASE}/agents/regdemo-greta-577c", lo


def test_an_address_the_caller_chose_is_kept_and_the_input_is_not_changed():
    mine = "https://agents.example.org/greta"
    card = _card(url=mine, provider_url="https://example.org")
    out, note = default_card_address(card, BASE)
    assert note is None and out == card and out is not card


def test_a_frame_without_a_public_address_invents_none_and_says_so():
    card = _card()
    out, note = default_card_address(card, None)
    assert out == card
    assert note and "no public address" in note and "PUBLIC_URL" in note


def test_a_card_with_no_interfaces_gets_one_and_a_slug_from_its_name():
    out, _ = default_card_address({"name": "Jonas's Authority Approver"}, BASE + "/")
    assert out["supportedInterfaces"] == [{"url": f"{BASE}/agents/jonas-s-authority-approver", "protocolBinding": "JSONRPC",
                                           "protocolVersion": "1.0"}]
    assert out["url"] == f"{BASE}/agents/jonas-s-authority-approver"


def test_what_counts_as_unusable():
    assert all(is_unusable_address(u) for u in (None, "", "  ", "ftp://x/y", "localhost:8000", "http://0.0.0.0/a"))
    assert not any(is_unusable_address(u) for u in ("https://theprotocol.cloud/agents/a", "http://10.0.0.5/a", BASE))


def test_create_agent_applies_the_default_on_the_card_path_before_the_card_is_stored():
    """The route's own source: the default runs on the legacy card path (not when agent_host names the address), with the
    reader core/public_url gives, before create_agent_card stores the card, and the note reaches the response."""
    s = (SRC / "routers" / "onboarding.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.walk(ast.parse(s)) if isinstance(n, ast.AsyncFunctionDef) and n.name == "create_agent")
    body = ast.get_source_segment(s, fn)
    i_default = body.index("default_card_address(card_data_to_persist, public_base_url_static())")
    assert "if sent_legacy_card and not sent_agent_host:" in body[:i_default]
    assert i_default < body.index("card_crud.create_agent_card(")
    assert "card_address_note=card_address_note" in body
    assert "card_address_note: Optional[str] = Field(" in s
