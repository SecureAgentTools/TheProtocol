"""V0691 91-CP: a dispute the two sides ended without a ruling is closed as DISMISSED with no ruler (DESIGN_91CH section 6). There is
no ruling to correct, and the pages name what the sides did instead of "Dismissed"."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import agentvault_registry
from agentvault_registry.services import dispute_correction as dc
from agentvault_registry.services import dispute_rules as rules

PACKAGE = Path(agentvault_registry.__file__).parent
CONSOLE = PACKAGE / "static/new_registry_frontend/src/services/disputes/endedBySides.ts"


def record(kind, ruled_by=None):
    return SimpleNamespace(id=7, status="CLOSED", ruling="DISMISSED", ruled_by=ruled_by, outcome={"money": {"kind": kind}},
                           filed_by="party", reason="rejected_by_poster", complainant_did="did:a", defendant_did="did:b",
                           payment_token_id=None)


class Reached(Exception):
    pass


class Database:
    """The correction's next step after its refusals: the first question it asks the database."""
    async def execute(self, *a, **k):
        raise Reached


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", rules.ENDED_BY_SIDES)
async def test_there_is_no_ruling_to_correct_where_the_sides_ended_it(kind):
    with pytest.raises(dc.CorrectionRefused, match="without a ruling"):
        await dc.plan(Database(), record(kind), "IN_FAVOR_OF_COMPLAINANT")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,ruled_by", [("guild_split", None), ("contract_split", 3), ("let_go", 3)])
async def test_CONTROL_a_ruled_record_goes_on_to_the_correction(kind, ruled_by):
    with pytest.raises(Reached):
        await dc.plan(Database(), record(kind, ruled_by), "IN_FAVOR_OF_COMPLAINANT")


def _written_kinds():
    """Every kind the ways close a record with, read from their sources."""
    found = set()
    for path in [*(PACKAGE / "services").rglob("*.py"), *(PACKAGE / "routers").rglob("*.py")]:
        text = path.read_text(encoding="utf-8")
        found |= set(re.findall(r'(?:close_records|\b_close)\([^\n]*?kind="([a-z_]+)"', text))
        for constant in re.findall(r'(?:close_records|_close)\([^\n]*?kind=([A-Z_]+)\b', text):
            found |= set(re.findall(rf'^{constant} = "([a-z_]+)"', text, re.M))
        for mapping in re.findall(r"^_LEFT_BY = \{(.*)\}", text, re.M):
            found |= set(re.findall(r': "([a-z_]+)"', mapping)) | {"left"}
    return found


def test_every_kind_the_ways_write_is_known_here_and_to_the_console():
    written = _written_kinds()
    assert len(written) >= 5, f"the reader found {written}: it is wrong, not the code"
    assert written <= set(rules.ENDED_BY_SIDES), written - set(rules.ENDED_BY_SIDES)
    console = CONSOLE.read_text(encoding="utf-8")
    assert [k for k in rules.ENDED_BY_SIDES if f"case '{k}'" not in console] == []
