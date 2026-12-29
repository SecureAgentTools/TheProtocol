"""90-OP: the operator chapter on chat, the Guild and organizations carries a switch table the manifest makes.

The table is written by scripts/gen_operator_switch_table.py from config/switches.json: every switch of the three areas,
its default in the code and the values the manifest names, never a registry's live value. It turns red here when the
manifest changes (a new switch of an area, a new default) and the chapter was not written again, and when a switch
stands in the table but the chapter's text never says what it does.
"""
from __future__ import annotations

import copy
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("gen_operator_switch_table", ROOT / "scripts" / "gen_operator_switch_table.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

VIEW = ROOT / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "views" / "OperatorDocsView.vue"


def _chapter() -> str:
    return gen.CHAPTER.read_text(encoding="utf-8")


def test_the_chapters_table_is_what_the_manifest_makes():
    problems = gen.check(_chapter(), gen.manifest())
    assert problems == [], "write the table again: python scripts/gen_operator_switch_table.py --write\n" + "\n".join(problems)


def test_every_switch_in_the_table_is_explained_in_the_text():
    head, body, tail = gen.split(_chapter())
    text = head.replace(gen.MARKER, "") + tail
    names = [name for _, name, _, _ in gen.rows(gen.manifest())]
    assert len(names) >= 15
    assert [n for n in names if f"`{n}`" not in text] == []


def test_the_table_covers_each_area_and_states_no_live_value():
    areas = {area for area, _, _, _ in gen.rows(gen.manifest())}
    assert areas == {"Chat", "Guild", "Organizations"}
    _, body, _ = gen.split(_chapter())
    assert not re.search(r"\b(EU|ASIA|Rosa|Nila|production frames?|public network)\b", body)


def test_a_new_switch_or_a_new_default_turns_the_check_red():
    switches = gen.manifest()
    text = _chapter()
    more = copy.deepcopy(switches) + [{"name": "CHAT_NEW_THING_90OP", "component": "registry", "default": "false"}]
    assert gen.check(text, more), "a new CHAT_ switch must make the table old"
    moved = copy.deepcopy(switches)
    for s in moved:
        if s["name"] == "GUILD_ENABLED":
            s["default"] = "true"
    assert gen.check(text, moved), "a new default must make the table old"
    assert gen.area_of("ORG_ANYTHING") == "Organizations" and gen.area_of("TREATY_GUILD_MODE") == "Guild"
    assert gen.area_of("STAKING_ENABLED") is None


def test_the_console_lists_the_chapter():
    view = VIEW.read_text(encoding="utf-8")
    assert f"@/assets/docs/operator/{gen.CHAPTER.name}?raw" in view
    assert re.search(r"\{ id: '23', number: '23', title: 'Chat, Guild & Organizations'", view)


# The table reads config/switches.json, so 90-OP also made the entries it lists say what the code does (the switch tree,
# services/switch_tree.py, judges a need "NAME=on" by the named switch's state, read through its parser): the treaty's
# Guild work needs GUILD_ENABLED, which only the word true turns on, and a door permit counts only where
# AGENT_DELEGATION_MODE is enforce and the commission door is on (routers/org_commission.permits_served).
WORDS = (None, "", "true", "TRUE", " true ", "false", "1", "yes", "on", "off", "shadow", "enforce", "zz-garbage")


def _tree(name, env):
    from agentvault_registry.services import switch_manifest as sm
    from agentvault_registry.services import switch_tree as st
    m = sm.read()
    c = st.Context(env={k: v for k, v in env.items() if v is not None}, profile={}, db={}, probes={}, teg={}, manifest=m)
    return st, st.resolve(sm.by_name(m)[name], c)


def test_the_treaty_guild_need_holds_exactly_where_the_guild_is_on(monkeypatch):
    from agentvault_registry.core import network_profile
    from agentvault_registry.routers import guild
    monkeypatch.setattr(network_profile, "load", lambda: {})
    wrong = []
    for w in WORDS:
        if w is None:
            monkeypatch.delenv("GUILD_ENABLED", raising=False)
        else:
            monkeypatch.setenv("GUILD_ENABLED", w)
        st, n = _tree("TREATY_GUILD_MODE", {"TREATY_GUILD_MODE": "on", "GUILD_ENABLED": w})
        tree_on = n["state"] == st.ON
        if tree_on != guild.guild_enabled() or (not tree_on and n["state"] != st.BLOCKED):
            wrong.append(f"GUILD_ENABLED={w!r}: the code says {guild.guild_enabled()}, the tree {n['state']} {n.get('missing')}")
    assert not wrong, "\n".join(wrong)


def test_a_door_permit_counts_in_the_tree_exactly_where_the_door_serves_it(monkeypatch):
    from agentvault_registry.core import network_profile
    from agentvault_registry.routers import org_commission
    monkeypatch.setattr(network_profile, "load", lambda: {})
    wrong = []
    for door in ("true", "false"):
        for deleg in WORDS:
            env = {"ORG_DOOR_PERMITS_ENABLED": "true", "ORG_AGENT_COMMISSION_ENABLED": door, "AGENT_DELEGATION_MODE": deleg}
            for k, v in env.items():
                if v is None:
                    monkeypatch.delenv(k, raising=False)
                else:
                    monkeypatch.setenv(k, v)
            st, n = _tree("ORG_DOOR_PERMITS_ENABLED", env)
            if (n["state"] == st.ON) != org_commission.permits_served():
                wrong.append(f"door={door} AGENT_DELEGATION_MODE={deleg!r}: the code says {org_commission.permits_served()}, "
                             f"the tree {n['state']} {n.get('missing')}")
    assert not wrong, "\n".join(wrong)
