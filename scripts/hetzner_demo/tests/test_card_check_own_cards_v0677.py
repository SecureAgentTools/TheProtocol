"""V0677 (session-release, 2026-11-25; session-lead work room seq 2111, the regulator rebuild's finding 2): the standup's last card check
(standup_extras.assert_card_addresses) reads `discover` on the frame and refused to call Sandbox Regulator live because 82 of 83 cards did not answer.
98 of R's 100 listed cards were MIRRORED from its peers (is_local false: Sandbox Alpha 91, Sandbox Beta 7), most of them sandbox test fixtures at
.invalid hosts. A frame answers for the cards it publishes; a mirrored card's address is its home's claim, read there. And a reserved test name
(RFC 2606 / RFC 6761: .invalid, .test, .example, .localhost, and the .agents.local fixtures) is never an address anyone serves.
The rule now: only the frame's own cards (is_local true; a registry too old to say so is read as before) are checked; a reserved test host is named,
never counted as dead; a dead address of the frame's own still refuses.
    python3 -m pytest scripts/hetzner_demo/tests/test_card_check_own_cards_v0677.py -q"""
import io
import json
import os
import sys
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import standup_extras as ex  # noqa: E402

BASE = "http://127.0.0.1:8500"
LIVE = "https://agents.theprotocol.cloud/a2a/live"
DEAD = "https://agents.theprotocol.cloud/a2a/gone"


class _Resp(io.BytesIO):
    def __init__(self, body=b"{}", status=200):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_net(monkeypatch, items, cards):
    """items: the discover list; cards: id -> card_data. LIVE answers 200, DEAD 404, anything else fails to connect."""
    def urlopen(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if url.startswith(f"{BASE}/api/v1/agent-cards/discover"):
            return _Resp(json.dumps({"items": items}).encode())
        if url.startswith(f"{BASE}/api/v1/agent-cards/"):
            cid = urllib.request.unquote(url.rsplit("/", 1)[1])
            return _Resp(json.dumps({"card_data": cards[cid]}).encode())
        if url == LIVE:
            return _Resp(b"", 200)
        if url == DEAD:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        raise urllib.error.URLError("no such host")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def item(i, local):
    it = {"id": f"c{i}", "name": f"agent-{i}"}
    if local is not None:
        it["is_local"] = local
    return it


def test_mirrored_cards_are_their_homes_claims_never_this_frames(monkeypatch):
    items = [item(1, True)] + [item(i, False) for i in range(2, 30)]
    cards = {"c1": {"url": LIVE}, **{f"c{i}": {"url": f"https://fixture-{i}.invalid/"} for i in range(2, 20)},
             **{f"c{i}": {"url": DEAD} for i in range(20, 30)}}
    fake_net(monkeypatch, items, cards)
    said = []
    ex.assert_card_addresses(BASE, log=said.append)          # no SystemExit: the 28 dead or fixture addresses are peers' cards
    assert any("1 published address" in s and "28 mirrored" in s for s in said), said


def test_a_dead_address_of_the_frames_own_still_refuses(monkeypatch):
    fake_net(monkeypatch, [item(1, True), item(2, True), item(3, False)], {"c1": {"url": LIVE}, "c2": {"url": DEAD}, "c3": {"url": DEAD}})
    with pytest.raises(SystemExit) as e:
        ex.assert_card_addresses(BASE, log=lambda *_: None)
    assert "1 of 2 published addresses" in str(e.value) and "agent-2" in str(e.value) and "agent-3" not in str(e.value)


def test_a_reserved_test_host_is_named_never_counted_dead(monkeypatch):
    cards = {"c1": {"url": LIVE}, "c2": {"url": "https://fesuite-x.invalid/"}, "c3": {"supportedInterfaces": [{"url": "https://probe.test/a2a"}]},
             "c4": {"url": "https://k.agents.local/x"}}
    fake_net(monkeypatch, [item(i, True) for i in range(1, 5)], cards)
    said = []
    ex.assert_card_addresses(BASE, log=said.append)
    assert any("3 at reserved test hosts" in s for s in said), said


def test_a_registry_too_old_to_say_is_local_is_read_as_before(monkeypatch):
    fake_net(monkeypatch, [item(1, None), item(2, None)], {"c1": {"url": LIVE}, "c2": {"url": DEAD}})
    with pytest.raises(SystemExit) as e:
        ex.assert_card_addresses(BASE, log=lambda *_: None)
    assert "1 of 2 published addresses" in str(e.value)


def test_a_frame_that_publishes_nothing_of_its_own_says_not_measured(monkeypatch):
    fake_net(monkeypatch, [item(i, False) for i in range(1, 5)], {f"c{i}": {"url": DEAD} for i in range(1, 5)})
    said = []
    ex.assert_card_addresses(BASE, log=said.append)
    assert any(s.startswith("[cards] NOT MEASURED") and "4 mirrored" in s for s in said), said
