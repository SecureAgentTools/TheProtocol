"""V0670 70-C4 (order gwo_cc1d97a0): the console reads which repositories are open to code changes.

No read exposed CODE_CHANGE_OPEN_PATHS, so the code-change form keyed its repository choice on repository accounts (T13's
note). GET /api/v1/code-changes-open-paths answers, publicly as the other code-change reads, the repositories this registry
opens and the path prefixes each opens: exactly what services/code_changes.check_paths checks a proposal against, and nothing
more, the empty case included. RED before: the route did not exist (404).
"""
from __future__ import annotations

import json

import httpx
import pytest

from agentvault_registry.services import code_changes as cc

PUBLIC = "public:theprotocol/TheProtocol"
TWO = {cc.REPOSITORY: [cc.CONSOLE_PREFIX], PUBLIC: ["AgentVault/" + cc.CONSOLE_PREFIX]}


async def _read():
    from fastapi import FastAPI
    from agentvault_registry.routers import code_changes as route
    app = FastAPI()
    app.include_router(route.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg.test") as c:
        return await c.get("/api/v1/code-changes-open-paths")


def _agrees_with_the_rule(open_paths):
    """Every repository the read names takes a file under each of its prefixes; a repository it does not name is refused."""
    for repo, prefixes in open_paths.items():
        for prefix in prefixes:
            assert cc.check_paths(repo, [prefix + "views/GuildBoard.vue"]).ok, (repo, prefix)
    assert not cc.check_paths("someone/else", [cc.CONSOLE_PREFIX + "views/GuildBoard.vue"]).ok


@pytest.mark.parametrize("raw, want", [
    (None, {cc.REPOSITORY: [cc.CONSOLE_PREFIX]}),                       # unset: the console's source in the private repository
    (json.dumps(TWO), TWO),                                              # what EU sets: both repositories
    ("{}", {}),                                                          # none open
    ("not json", {cc.REPOSITORY: [cc.CONSOLE_PREFIX]}),                  # a value the rail cannot read: the default it applies
    (json.dumps({cc.REPOSITORY: "not a list"}), {cc.REPOSITORY: [cc.CONSOLE_PREFIX]}),
], ids=["unset", "two repositories", "none open", "not json", "not a map of lists"])
async def test_the_read_answers_exactly_the_open_paths_the_proposal_is_checked_against(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("CODE_CHANGE_OPEN_PATHS", raising=False)
    else:
        monkeypatch.setenv("CODE_CHANGE_OPEN_PATHS", raw)
    r = await _read()
    assert r.status_code == 200, r.text
    assert r.json() == {"open_paths": want}                              # nothing more
    assert r.json()["open_paths"] == cc.open_paths()
    _agrees_with_the_rule(want)


async def test_the_read_needs_no_sign_in_and_is_not_taken_for_a_change_id(monkeypatch):
    monkeypatch.setenv("CODE_CHANGE_OPEN_PATHS", json.dumps(TWO))
    r = await _read()
    assert r.status_code == 200 and list(r.json()) == ["open_paths"], r.text
