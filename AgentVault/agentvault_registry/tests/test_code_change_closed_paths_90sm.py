"""90-SM: the build files and the code that decides a vote are closed to a vote however wide the open set is, and recording a
merge asks the closed lists again."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import pytest

from agentvault_registry.services import code_changes as cc
from tests.test_code_changes_flow_v0663 import (ADMIN, PROPOSER, SHA, T0, FakeStore, _accept, _deliver, _flow, _maintainer_and_release_line,  # noqa: F401
                                                _mb, _propose, _refused, _review, run)

SRC = Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
R = "agentvault_registry/"
P = R + "src/agentvault_registry/"
BUILD = [R + "pyproject.toml", R + "requirements.txt", R + "requirements-dev.txt", R + "constraints-dist.txt", R + "poetry.lock",
         R + "docker-compose.local.yml", "scripts/frame/docker-compose.yaml", R + "alembic/versions/0364_x.py", R + "alembic.ini",
         R + "alembic", ".forgejo/workflows/ci.yml", ".forgejo/checks/compose_validate.sh"]
# every file that decides how a vote goes or who may cast it
VOTE = ["routers/governance.py", "routers/content_changes.py", "crud/crud_governance.py", "background_tasks/auto_tally.py",
        "services/governance_presence.py", "services/governance_notices.py", "services/content_changes.py",
        "services/org_policy.py", "services/related_party.py", "services/membership.py", "services/vetoken_calculator.py",
        "services/frame_policy.py", "services/federation_ballot.py", "services/code_authority.py"]
# they read proposals or votes and decide nothing about them
ONLY_READ = {"mcp/tools_discovery.py", "routers/websocket.py"}
TOUCHES = re.compile(r"\bimport\b.*\b(GovernanceProposal|Vote)\b|models\.(GovernanceProposal|Vote)\b")


@pytest.fixture(autouse=True)
def _wide(monkeypatch):
    monkeypatch.setenv("CODE_CHANGE_OPEN_PATHS", json.dumps({cc.REPOSITORY: ["agentvault_registry/", "scripts/", ".forgejo/"]}))


@pytest.mark.parametrize("path", BUILD + [P + p for p in VOTE] + [P + "services/proposals.py", P + "services/governance_new.py"])
def test_a_wide_open_set_opens_none_of_them(path):
    pc = cc.check_paths(cc.REPOSITORY, [path])
    assert not pc.ok and pc.reason.startswith(f"a forbidden path: {path} ("), (path, pc.reason)


def test_the_rest_stays_open():
    for path in (P + "routers/exchange.py", P + "services/guild_reputation.py", R + "docs/alembic_notes.md"):
        assert cc.check_paths(cc.REPOSITORY, [path]).ok, path


def test_every_file_that_touches_the_vote_tables_is_classified_and_the_list_is_on_disk():
    on_disk = [p for p in VOTE if (SRC / p).is_file()]
    assert on_disk == VOTE, sorted(set(VOTE) - set(on_disk))
    touching = {f.relative_to(SRC).as_posix() for f in SRC.rglob("*.py") if TOUCHES.search(f.read_text(encoding="utf-8"))}
    assert "crud/crud_governance.py" in touching
    loose = sorted(f for f in touching - ONLY_READ if not cc.is_backstop(P + f))
    assert not loose, f"these touch proposals or votes: close each to a vote in services/code_changes.py, or name it as a reader here: {loose}"


@pytest.mark.parametrize("touched", [False, True])
def test_a_path_closed_since_the_vote_stops_the_merge(monkeypatch, touched):
    """The change was voted while its file was open; at the merge the open set is narrower (`touched`: only a file inside its
    declared folder has been closed)."""
    folder, name = P + "static/new_registry_frontend/src/views", "/GuildBoard.vue"
    monkeypatch.delenv("CODE_CHANGE_OPEN_PATHS")
    s = FakeStore()
    view = _propose(s, paths=[folder])
    cid = view["id"]
    _deliver(s, view["order_id"])
    _accept(s, cid, touched=[folder + name])
    _review(s, cid, 7)
    run(_flow(s).open_ballot(PROPOSER, cid))
    s.repo.contained.add(("v0663/cut", SHA))
    s.proposals[1].update(status="PASSED", tallied_at=T0)
    s.clock = T0 + dt.timedelta(hours=25)
    if touched:
        monkeypatch.setattr(cc, "_FORBIDDEN", re.compile(re.escape(name)))
    else:
        monkeypatch.setenv("CODE_CHANGE_OPEN_PATHS", json.dumps({cc.REPOSITORY: [P + "static/new_registry_frontend/src/assets/"]}))
    why = _refused(_flow(s).record_merge(ADMIN, cid, _mb(s, cid, SHA, "v0663/cut")), 409, "path_refused")
    assert "at the merge" in why.sentence, why.sentence
    assert s.rows[cid]["state"] != "merged"
