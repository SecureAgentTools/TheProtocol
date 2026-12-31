"""90-MV: the MCP tester's slash row switches its fixture's automatic setting off again.

The row switched the fixture's automatic setting on, read it back and left it on, and the fixture is INACTIVE for good
after its run. The switches page lists every peer that is ACTIVE or has that setting on (services/switch_tree.py,
auto_slash_rows), so every night left one row more there: one on sbx-beta and 63 on sbx-alpha, measured 2026-12-28. The row
now switches it off again while the fixture is still ACTIVE (getPeerSlashConfig lists ACTIVE peers only) and judges that by
the same read; its finally switches it off on any early end too, a lost answer to the first write included.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_federation as F
from tests.test_tester_reds_v0679 import parse, run

UPDATE = "theprotocol_updatePeerSlashConfig"
READ = "theprotocol_getPeerSlashConfig"
PID = 4711
ON = {"auto_slash_enabled": True, "auto_slash_max_avt": 1}
OFF = {"auto_slash_enabled": False, "auto_slash_max_avt": 0}


class Registry:
    """The two slash routes as routers/federation_disputes.py answers them: the update writes the peer's row whatever its
    state, the read lists ACTIVE peers only, and a Numeric column reads as a decimal string."""

    def __init__(self, *, lose_first_answer: bool = False, ignore: Tuple[bool, ...] = (), refuse: Tuple[bool, ...] = (),
                 read_raises: bool = False):
        self.peer = {"id": PID, "status": "ACTIVE", "auto_slash_enabled": False, "auto_slash_max_avt": "0.00000000"}
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.lose_first_answer, self.ignore, self.refuse, self.read_raises = lose_first_answer, ignore, refuse, read_raises

    async def rpc(self, tool: str, args: Dict[str, Any], jwt: Any = None, timeout: int = 20):
        self.calls.append((tool, dict(args.get("config") or {})))
        if tool == UPDATE:
            cfg = args["config"]
            if cfg["auto_slash_enabled"] in self.refuse:
                return False, {"detail": "refused"}, "403"
            if cfg["auto_slash_enabled"] not in self.ignore:
                self.peer.update(auto_slash_enabled=cfg["auto_slash_enabled"],
                                 auto_slash_max_avt=f"{max(int(cfg['auto_slash_max_avt']), 0)}.00000000")
            if self.lose_first_answer and len(self.calls) == 1:
                return False, {}, "504"
            return True, {"peer_id": PID, "auto_slash_enabled": self.peer["auto_slash_enabled"]}, "200"
        if tool == READ:
            if self.read_raises:
                raise TimeoutError("the read timed out")
            return True, {"peers": [dict(self.peer)] if self.peer["status"] == "ACTIVE" else []}, "200"
        raise AssertionError(f"the slash row called {tool}")

    async def step(self, rpc_: Any, parse_: Any, tool: str, tier: str, args: Dict[str, Any], jwt: Any,
                   outcomes: Dict[str, dict], **kw: Any):
        ok, body, code = await self.rpc(tool, args, jwt=jwt)
        outcomes[tool] = {"tool_name": tool, "healthy": ok, "status": "ok" if ok else "fail", "args_used": {},
                          **({} if ok else {"fail_reason": f"step '{tool}' HTTP {code}"})}
        return ok, body

    def is_off(self) -> bool:
        return self.peer["auto_slash_enabled"] is False and float(self.peer["auto_slash_max_avt"]) == 0.0

    def updates(self) -> List[Dict[str, Any]]:
        return [cfg for tool, cfg in self.calls if tool == UPDATE]


def _slash(monkeypatch, reg: Registry) -> Dict[str, dict]:
    monkeypatch.setattr(F, "step", reg.step)
    outcomes: Dict[str, dict] = {}
    run(F._slash_config(reg.rpc, parse, SimpleNamespace(developer_jwt="admin.jwt"), outcomes, PID))
    return outcomes


def test_red_the_fixture_is_switched_off_again_and_read_back_while_it_is_active(monkeypatch):
    reg = Registry()
    outcomes = _slash(monkeypatch, reg)
    assert reg.calls == [(UPDATE, ON), (READ, {}), (UPDATE, OFF), (READ, {})]
    assert reg.is_off()
    assert outcomes[UPDATE]["healthy"] is True, outcomes[UPDATE]


def test_red_an_early_end_still_switches_it_off(monkeypatch):
    reg = Registry(read_raises=True)
    with pytest.raises(TimeoutError):
        _slash(monkeypatch, reg)
    assert reg.updates() == [ON, OFF]
    assert reg.is_off()


def test_red_a_lost_answer_to_the_first_write_still_switches_it_off(monkeypatch):
    reg = Registry(lose_first_answer=True)
    outcomes = _slash(monkeypatch, reg)
    assert reg.updates() == [ON, OFF]
    assert reg.is_off()
    assert outcomes[UPDATE]["healthy"] is False


def test_red_a_setting_that_stays_on_is_a_bug_find(monkeypatch):
    reg = Registry(ignore=(False,))
    outcomes = _slash(monkeypatch, reg)
    row = outcomes[UPDATE]
    assert row["healthy"] is False
    assert "switched off again, getPeerSlashConfig reads the fixture's config as enabled=True" in row.get("fail_reason", ""), row


def test_red_a_refused_switch_off_is_a_bug_find_and_is_asked_once_more(monkeypatch):
    reg = Registry(refuse=(False,))
    outcomes = _slash(monkeypatch, reg)
    assert "switching the fixture's automatic setting off again answered HTTP 403" in outcomes[UPDATE].get("fail_reason", "")
    assert reg.updates() == [ON, OFF, OFF]


def test_control_the_switch_on_is_still_read_back_and_switched_off_anyway(monkeypatch):
    reg = Registry(ignore=(True,))
    outcomes = _slash(monkeypatch, reg)
    assert "getPeerSlashConfig reads the fixture's config as enabled=False" in outcomes[UPDATE].get("fail_reason", "")
    assert reg.updates() == [ON, OFF]
    assert reg.is_off()


def test_control_a_refused_switch_on_writes_nothing_more_than_the_switch_off(monkeypatch):
    reg = Registry(refuse=(True,))
    outcomes = _slash(monkeypatch, reg)
    assert outcomes[UPDATE]["healthy"] is False
    assert reg.updates() == [ON, OFF]
    assert reg.is_off()
