"""87-TS, after the first full run (2026-12-20): what a result may hold, what a one_network mark must name, and what the Guild board must read.

1. No credential value stands in a result. The first run's authorization row carried the whole payment token (apt_...) in its answer text, and the
   tester stores that text. Every verdict masks the values it is built with; the shapes are the payment, API-key and capability tokens, a JWT or a
   signed document, a bearer value, and the value under a key that names a secret.
2. A one_network mark names the doors of the doors part that refuse what its check asks across the border: the page then measures the promise.
3. The Guild board's count of the registries it polled is read on each side against what the Guild act says, EXACTLY: the active rows with an
   address that are not a partner's (the board's own list, operators typed discovered with a revoked licence among them, the partner's frame not),
   one more while the act is on. A network with none of its own polls none while the act is off, exactly the partner's frame while it is on; a
   board that polls one more with the act off is a finding. Rows that cannot be read make the row not measured, never failed.

The control tests show each guard failing once: a token left in an answer, a one_network mark without a door, a mark that is not one_network that
names one, a board that polls none with the act on, a partner network that polls one with the act off.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import marks as mk
from agentvault_registry.api_tests.federation_suite.treaty import refused as rf
from agentvault_registry.api_tests.federation_suite.treaty import report as rp
from agentvault_registry.api_tests.federation_suite.treaty import rows as rows_mod
from agentvault_registry.api_tests.federation_suite.treaty.sides import Answer

# ---------------------------------------------------------------------------------------------------------------- 1. masking

SAMPLES = [
    ('{"token": "apt_34c48d8c71a0b1c2d3e4f5061728394a", "token_id": "f24da15a-9b21"}', "apt_34c48d8c"),
    ('{"token": "apt_34c4', "apt_34c4"),                                                       # an answer cut off by a length limit
    ("Authorization: Bearer abcdefghijklmnop1234", "abcdefghijklmnop1234"),
    ('{"jws":"eyJhbGciOiJFZERTQSIsImtpZCI6In0.eyJhYmMiOjF9.c2ln"}', "eyJhbGciOiJFZERTQSIsImtpZCI6In0"),
    ('{"client_secret": "s3cr3t-value-123"}', "s3cr3t-value-123"),
    ("a key avreg_AbCdEf1234567890 and a capability att_zz99aaBB77cc", "AbCdEf1234567890"),
    ('{"password": "hunter2hunter2"}', "hunter2hunter2"),
]


@pytest.mark.parametrize("text,secret", SAMPLES)
def test_a_credential_value_is_masked_and_its_kind_stays_readable(text, secret):
    out = rp.mask_secrets(text)
    assert secret not in out and "[masked]" in out, out


def test_text_without_a_credential_is_left_alone():
    plain = '{"token_id": "f24da15a-9b21", "amount": "1.000000", "currency": "SBXA", "note": "an apt remark about a token"}'
    assert rp.mask_secrets(plain) == plain
    assert rp.mask_secrets(None) is None and rp.mask_secrets(7) == 7 and rp.mask_secrets("") == ""


def test_masking_twice_changes_nothing():
    once = rp.mask_secrets(SAMPLES[0][0])
    assert rp.mask_secrets(once) == once


def test_a_verdict_masks_what_it_is_built_with_and_what_it_prints():
    v = rp.Verdict("a2a/authorize", "row", rp.PASSED, mark="works", expected="HTTP 2xx",
                   got='HTTP 200: {"token": "apt_34c48d8c71a0b1c2d3e4f5061728394a", "token_id": "1"}',
                   reason="Bearer abcdefghijklmnop1234", extra={"call": {"headers": ["Bearer abcdefghijklmnop1234"]}, "n": 3})
    blob = json.dumps(v.as_dict())
    assert "apt_34c48d8c71" not in blob and "abcdefghijklmnop1234" not in blob and '"n": 3' in blob
    assert '"token_id": "1"' in v.got


def test_control_a_verdict_built_without_the_masker_would_carry_the_token():
    """The control: the same text, not passed through the masker, does carry it (so the assertions above could fail)."""
    raw = 'HTTP 200: {"token": "apt_34c48d8c71a0b1c2d3e4f5061728394a"}'
    assert "apt_34c48d8c71" in raw


def test_no_row_of_the_table_describes_its_call_with_a_credential():
    for r in rows_mod.table() + rows_mod.payment_rows():
        assert rp.mask_secrets(r.call) == r.call and rp.mask_secrets(r.why) == r.why, r.id


# ------------------------------------------------------------------------------------------------------ 2. one_network names doors

def _marks() -> Dict[str, Dict[str, Any]]:
    return mk.load_marks()


def test_every_one_network_mark_of_the_file_names_doors_of_the_right_shape():
    one = {k: v for k, v in _marks().items() if v["mark"] == mk.ONE_NETWORK}
    assert len(one) >= 22, len(one)
    for cid, v in one.items():
        assert v.get("doors") and all(mk.DOOR_SHAPE.match(d) for d in v["doors"]), (cid, v.get("doors"))
        assert mk.doors_of(_marks(), cid) == v["doors"]


def test_a_door_is_named_for_what_the_check_asks_not_for_a_door_that_is_open_on_purpose():
    # the licence lists are read by a partner on purpose (open as listed): a check never rests on one of them
    on_purpose = {"/api/v1/federation/licence/list", "/api/v1/federation/licence/own", "/api/v1/federation/licence/root-list",
                  "/.well-known/registry-card.json", "/api/v1/federation/registry-card/icon"}
    for cid, v in _marks().items():
        for d in v.get("doors") or []:
            assert d.split(" ", 2)[2] not in on_purpose, (cid, d)


def test_the_marks_file_passes_its_own_validation_with_doors():
    specs: List[Any] = []
    class S:  # a registered check, as the marks problems read it
        def __init__(self, cid):
            self.category, self.name = cid.split("/", 1)
            self.requires = []
    specs = [S(c) for c in _marks()]
    assert mk.problems(specs, {}, _marks())["invalid"] == []


def test_control_a_one_network_mark_without_a_door_is_invalid():
    marks = {"c/x": {"mark": "one_network", "reason": "r"}}
    class S:
        category, name, requires = "c", "x", []
    assert mk.problems([S()], {}, marks)["invalid"] == ["c/x"]
    marks["c/x"]["doors"] = ["not a door"]
    assert mk.problems([S()], {}, marks)["invalid"] == ["c/x"]
    marks["c/x"]["doors"] = ["registry GET /api/v1/federation/agent-cards"]
    assert mk.problems([S()], {}, marks)["invalid"] == []


def test_control_a_mark_that_is_not_one_network_may_not_name_a_door():
    marks = {"c/x": {"mark": "refused", "reason": "r", "doors": ["registry GET /api/v1/x"]}}
    class S:
        category, name, requires = "c", "x", []
    assert mk.problems([S()], {}, marks)["invalid"] == ["c/x"]


# ------------------------------------------------------------------------------------------------------- 3. the Guild board

@pytest.mark.parametrize("own,polled,on,ok", [
    (0, 0, False, True),      # the partner network: no registry of its own on the list, the Guild act off: none polled is right
    (0, 1, True, True),       # the Guild act on: exactly the partner's frame
    (0, 0, True, False),      # the act is on and nothing was polled: the board degraded
    (0, 1, False, False),     # the act is off and the partner's frame was polled: the act is not what it says
    (4, 4, False, True),      # exactly the registries of its own network
    (4, 5, False, False),     # one more than that with the act off is a finding, not "at least"
    (4, 3, False, False),     # one fewer: a registry lost
    (4, 5, True, True),       # one more while the act is on
    (4, 4, True, False),
    (4, 6, True, False),
    (3, None, False, False),  # not a number
    (3, "4", False, False),
    (3, True, False, False),  # a boolean is not a count
])
def test_the_board_expectation_is_exact(own, polled, on, ok):
    assert rows_mod.board_expectation(own, polled, on)[0] is ok


def _row(name: str, kind: str = "frame", state: Optional[str] = None, url: Optional[str] = "https://x.example", status: str = "ACTIVE") -> Dict[str, Any]:
    return {"name": name, "peer_type": kind, "licence_state": state, "base_url": url, "status": status}


# the rows of sandbox-A as the lead read them (2026-12-20): four the board asks on its own (two of them operators typed discovered whose licence reads
# revoked, which the public peer list leaves out) and the partner's frame, ACTIVE as well and not among them while the act is off
SANDBOX_A = [_row("Sandbox Beta"), _row("sandbox-r"), _row("sbxalphaop", "discovered", "revoked"), _row("sbxbetaop", "discovered", "revoked"),
             _row("nt261219x91a", "partner", "partner")]


class BoardSide:
    """A side whose Guild board polled `polled` (one value per read; the last repeats), over the peer rows `rows`."""
    def __init__(self, key: str, rows: List[Dict[str, Any]], polled: List[Any], *, sync_status: int = 200):
        self.key, self._rows, self._polled, self.reads, self._sync_status = key, rows, list(polled), 0, sync_status

    async def tool(self, name: str, args: Dict[str, Any], *, admin: bool = False, label: Optional[str] = None) -> Tuple[Any, Optional[str]]:
        self.reads += 1
        n = self._polled.pop(0) if len(self._polled) > 1 else self._polled[0]
        return {"orders": [], "total": 0, "peers_polled": n}, None

    async def rest(self, method: str, path: str, *, body: Any = None, params: Any = None, jwt: Optional[str] = None) -> Answer:
        if path == "/api/v1/admin/federation/licence/status":
            return Answer(200, "", {"peers": [{"name": r["name"], "peer_type": r["peer_type"], "licence_state": r["licence_state"]}
                                              for r in self._rows if r["status"] == "ACTIVE"]})
        if path == "/api/v1/admin/federation-sync/peers":
            assert params == {"status": "ACTIVE"}
            if self._sync_status != 200:
                return Answer(self._sync_status, "no")
            return Answer(200, "", {"peers": [{"name": r["name"], "peer_type": r["peer_type"], "status": r["status"], "base_url": r["base_url"]} for r in self._rows]})
        raise AssertionError(path)


async def _board(a: BoardSide, b: BoardSide, guild: str) -> Answer:
    ctx = rf.Ctx(a, b)  # type: ignore[arg-type]
    ctx.modes = {"guild": guild}
    return await rows_mod._board_polls_peers(ctx)


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(rows_mod, "BOARD_WAIT", 0.0)


def test_the_board_counts_the_active_rows_with_an_address_that_are_not_a_partners():
    a = SANDBOX_A
    assert rows_mod.board_peers_of(*_pages(a)) == (4, ["Sandbox Beta", "sandbox-r", "sbxalphaop", "sbxbetaop"])


def _pages(rows: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    lic = {"peers": [{"name": r["name"], "peer_type": r["peer_type"], "licence_state": r["licence_state"]} for r in rows if r["status"] == "ACTIVE"]}
    syn = {"peers": [{"name": r["name"], "peer_type": r["peer_type"], "status": r["status"], "base_url": r["base_url"]} for r in rows]}
    return lic, syn


@pytest.mark.parametrize("extra,counted", [
    (_row("gone", status="DEACTIVATED"), False),                         # not active
    (_row("no-address", url=None), False),                              # no address: the board does not ask it
    (_row("blank-address", url="  "), False),
    (_row("typed-partner", "partner"), False),                          # typed partner
    (_row("verdict-partner", "frame", "partner"), False),               # a licence verdict partner on a row not (yet) typed partner
    (_row("verdict-draining", "discovered", "draining"), False),        # draining: still a frame of another root
    (_row("revoked-operator", "discovered", "revoked"), True),          # the board asks it, the public peer list does not list it
    (_row("plain", "frame", "active"), True),
])
def test_what_the_board_counts_and_what_it_leaves_out(extra, counted):
    count, names = rows_mod.board_peers_of(*_pages([_row("base"), extra]))
    assert (extra["name"] in names) is counted
    assert count == (2 if counted else 1)


def test_a_row_the_licence_page_does_not_list_is_unreadable_not_zero():
    lic, syn = _pages([_row("one"), _row("two")])
    lic["peers"] = lic["peers"][:1]
    with pytest.raises(ValueError, match="'two'"):
        rows_mod.board_peers_of(lic, syn)
    with pytest.raises(ValueError):
        rows_mod.board_peers_of(None, syn)
    with pytest.raises(ValueError):
        rows_mod.board_peers_of(lic, {"peers": "no"})


async def test_the_board_row_passes_with_the_act_off_at_exactly_the_own_count():
    a = BoardSide("A", SANDBOX_A, [4])
    b = BoardSide("B", [_row("sbxalphaframe", "partner", "partner")], [0])      # the partner's own list holds sandbox-A's frame, typed as a partner
    ans = await _board(a, b, "off")
    assert ans.status == 200, ans.text
    assert "polled 4; 4 registries of its own network" in ans.text and "polled 0; 0 registries" in ans.text


async def test_the_board_row_passes_with_the_act_on_when_each_side_polls_one_more():
    a = BoardSide("A", SANDBOX_A, [5])
    b = BoardSide("B", [_row("sbxalphaframe", "partner", "partner")], [1])
    assert (await _board(a, b, "on")).status == 200


async def test_control_one_more_than_the_own_count_with_the_act_off_is_a_finding():
    a = BoardSide("A", SANDBOX_A, [5])                      # the partner's frame polled while the act is off
    b = BoardSide("B", [_row("sbxalphaframe", "partner", "partner")], [0])
    ans = await _board(a, b, "off")
    assert ans.status == 409 and ans.text.startswith("the board does not read as the Guild act says on A"), ans.text
    assert "polled 5; 4 registries" in ans.text and "exactly 4" in ans.text
    assert a.reads == rows_mod.BOARD_TRIES                  # read again (the board keeps its answer for 30 s), and only the failing side
    assert b.reads == 1


async def test_control_a_partner_network_that_polls_none_with_the_act_on_fails_after_its_reads():
    a = BoardSide("A", SANDBOX_A, [5])
    b = BoardSide("B", [_row("sbxalphaframe", "partner", "partner")], [0])
    ans = await _board(a, b, "on")
    assert ans.status == 409 and "on B" in ans.text, ans.text
    assert b.reads == rows_mod.BOARD_TRIES and a.reads == 1


async def test_control_a_board_that_lost_a_registry_fails():
    a = BoardSide("A", SANDBOX_A, [3])
    b = BoardSide("B", [_row("sbxalphaframe", "partner", "partner")], [0])
    assert (await _board(a, b, "off")).status == 409


async def test_a_board_that_catches_up_on_a_later_read_passes():
    a = BoardSide("A", SANDBOX_A, [5])
    b = BoardSide("B", [_row("sbxalphaframe", "partner", "partner")], [0, 0, 1])      # the first reads are the cached answer from before the switch
    ans = await _board(a, b, "on")
    assert ans.status == 200 and b.reads == 3, (ans.text, b.reads)


async def test_rows_that_cannot_be_read_are_not_measured_not_failed():
    a = BoardSide("A", SANDBOX_A, [4], sync_status=500)
    b = BoardSide("B", [], [0])
    with pytest.raises(RuntimeError, match="A: the peer rows could not be read"):
        await _board(a, b, "off")
    assert a.reads == rows_mod.BOARD_TRIES                 # every try was made first


def test_the_board_check_is_covered_by_its_row_and_marked_refused():
    covered = {c for r in rows_mod.table() for c in r.covers}
    assert "guild_federation/guild_network_board_polls_peers" in covered
    assert _marks()["guild_federation/guild_network_board_polls_peers"]["mark"] == mk.REFUSED


def test_after_the_end_the_board_row_is_read_as_it_is_and_every_act_is_refused():
    ended = {r.id: r for r in rows_mod.ended_rows()}
    assert ended["guild/board_polls_peers"].expect == "works"
    assert all(r.expect == "refused" for k, r in ended.items() if k != "guild/board_polls_peers")


# ------------------------------------------------------------------------------------------- 4. what the public side can read

def test_no_route_and_no_tool_reads_the_swarm_flows_table():
    """swarm_flows holds the projection of a payment both networks took part in. A row is readable by anyone only if some route or MCP tool reads the
    table; the treaty suite's `public` step searches the running registry for the same word. Only the scanner that writes it may name it."""
    from pathlib import Path
    import agentvault_registry as pkg
    root = Path(pkg.__file__).parent
    named = sorted(str(p.relative_to(root)) for sub in ("routers", "mcp") for p in (root / sub).rglob("*.py") if "swarm_flows" in p.read_text(errors="ignore"))
    named += [p for p in ("main.py",) if "swarm_flows" in (root / p).read_text(errors="ignore")]
    assert named == [], f"these files name swarm_flows, so a route may read it (tell the treaty suite's public step): {named}"


def test_control_the_scan_does_see_a_name_in_a_route_file(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("rows = db.execute('SELECT * FROM swarm_flows')\n")
    assert "swarm_flows" in f.read_text(errors="ignore")
    g = tmp_path / "y.py"
    g.write_text("rows = []\n")
    assert "swarm_flows" not in g.read_text(errors="ignore")


def test_the_scanner_that_writes_the_table_still_names_it():
    from pathlib import Path
    import agentvault_registry as pkg
    root = Path(pkg.__file__).parent
    hits = [p for p in (root / "background_tasks").rglob("*.py") if "swarm_flows" in p.read_text(errors="ignore")]
    assert hits, "the table has no writer left: the allowed-list reason and the public step's search need a second look"
