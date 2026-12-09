"""V0683 83-FE: the funds hold, ready to enforce: what needs no database (its database half: test_funds_hold_v0683_db).

- An owner told that funds are held is told, by default, that the hold ended: agent.funds_released reaches the in-app
  feed and the mail as well as the desktop push, and the owner can still switch it off (it is not mandatory).
- An escalation names the one slash it lets take money, on the admin MCP tool as on the route.

RED on the V0682 tip a5ab1de62: agent.funds_released reaches the desktop push only (in-app and mail are off by default);
the escalate tool takes no slash.
"""
from __future__ import annotations

from agentvault_registry.services.notification_catalog import get_type
from agentvault_registry.services.notification_prefs import DevCtx, decide


def test_the_owner_hears_by_default_that_a_hold_ended_and_can_switch_it_off():
    entry = get_type("agent.funds_released")
    assert entry is not None and not entry.mandatory
    plain = DevCtx(dev_id=1)
    for channel in ("inapp", "email", "push_desktop"):
        send, reason, _ = decide(entry, channel, ctx=plain, device_prefs=None, amount=None, now_hour=12)
        assert (send, reason) == (True, "default"), (channel, send, reason)
    for channel in ("inapp", "email"):
        off = DevCtx(dev_id=1, rows={("agent.funds_released", channel): (False, None)})
        send, reason, _ = decide(entry, channel, ctx=off, device_prefs=None, amount=None, now_hour=12)
        assert (send, reason) == (False, "row_off"), (channel, send, reason)


def test_control_the_hold_and_its_escalation_stay_mandatory():
    for key in ("agent.funds_held", "agent.funds_escalated"):
        entry = get_type(key)
        off = DevCtx(dev_id=1, rows={(key, "push_mobile"): (False, None)})
        assert decide(entry, "push_mobile", ctx=off, device_prefs=None, amount=None, now_hour=12)[:2] == (True, "mandatory")


def test_the_escalate_tool_names_the_slash_it_lets_take_money():
    from agentvault_registry.mcp import tools_admin
    schema = next(t for t in tools_admin.ADMIN_TOOL_SCHEMAS if t["name"] == "theprotocol_escalateFundsHold")
    props = schema["inputSchema"]["properties"]
    assert "slash_ref" in props and "slash_ref" in schema["inputSchema"]["required"], schema["inputSchema"]
    assert props["slash_ref"].get("minLength") == 7 and props["slash_ref"].get("maxLength") == 300, props["slash_ref"]
