"""89-LH: the registry tells the ledger's refusal of a suspended account from its other refusals, so an accept can keep the
reason from the other side."""
from decimal import Decimal

import ast
from pathlib import Path

import pytest

import agentvault_registry
from agentvault_registry.services import escrow, guild_escrow


# the ledger's own form (V0691 90-SM): the sentence in `detail`
@pytest.mark.parametrize("status,body,stopped", [
    (403, {"type": "x", "title": "Forbidden", "status": 403,
           "detail": "agent_suspended: the account is suspended and cannot move units; nothing was moved"}, True),
    (403, {"type": "x", "title": "Forbidden", "status": 403, "detail": "not allowed"}, False),
    (403, {"detail": {"message": "agent_suspended: named by an object", "code": "x"}}, True),
    (402, {"type": "x", "title": "Error", "status": 402, "detail": "agent_suspended: under another status"}, False),
    (403, "not a body", False),
])
async def test_only_the_ledgers_suspension_refusal_marks_the_error(monkeypatch, status, body, stopped):
    class _Answer:
        status_code = status
        text = str(body)
        headers: dict = {}

        def json(self):
            if not isinstance(body, dict):
                raise ValueError("no json")
            return body

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            return _Answer()
    monkeypatch.setattr(escrow, "_teg", lambda: ("https://ledger", "/api/v1", "k", lambda: True))
    monkeypatch.setattr(escrow.httpx, "AsyncClient", _Client)
    with pytest.raises(escrow.EscrowError) as e:
        await escrow.escrow_deposit("did:theprotocol:someone", Decimal("1"), "ref-1")
    assert (e.value.status_code, e.value.payer_stopped) == (status, stopped), e.value.message


async def test_staged_units_that_go_back_are_marked_on_the_wire(monkeypatch):
    sent = []

    class _Answer:
        status_code = 200

        def json(self):
            return {}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, json=None, **k):
            sent.append(json)
            return _Answer()
    monkeypatch.setattr(escrow, "_teg", lambda: ("https://ledger", "/api/v1", "k", lambda: True))
    monkeypatch.setattr(escrow.httpx, "AsyncClient", _Client)
    await escrow.escrow_deposit("did:theprotocol:someone", Decimal("1"), "ref-1")
    await escrow.escrow_deposit("did:theprotocol:someone", Decimal("1"), "ref-2", returns_stage=True)
    await guild_escrow.escrow_deposit("did:theprotocol:someone", Decimal("1"), "gwo-1", "xf", returns_stage=True)
    await guild_escrow.escrow_deposit("did:theprotocol:someone", Decimal("1"), "gwo-1")
    assert [b.get("returns_stage") for b in sent] == [None, True, True, None], sent


def test_every_return_of_a_stage_says_so_and_no_other_deposit_does():
    """A suspended account keeps none of what was only staged on it: the five places that take a stage back."""
    root = Path(agentvault_registry.__file__).resolve().parent
    found: dict = {}
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name != "escrow_deposit":
                continue
            if any(k.arg == "returns_stage" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords):
                key = path.relative_to(root).as_posix()
                found[key] = found.get(key, 0) + 1
    assert found == {"routers/guild.py": 2, "services/contract_settlement.py": 1, "services/held_payout.py": 1,
                     "services/held_release.py": 1}, found
