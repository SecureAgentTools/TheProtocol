"""V0669 T1 (order gwo_1932a19a; DESIGN_2026-11-20_B_GUILD_ROOM_FIXES.md fix 2, "invariant idea"): every function that moves an agent's own units into escrow passes
`enforce_agent_spend` first, or is NAMED here with the reason it does not.

`enforce_agent_spend` (security.py) ran at eight money sites and not at the Guild post: an agent whose owner capped it at 10 escrowed 1,000 through it. A census by AST
over routers/, services/ and mcp/: every function that calls `escrow_deposit` either calls `enforce_agent_spend` in its own body, or is in EXEMPT (a reason: collateral that
comes back, a payout leg, a system sweep, or a check made earlier in the same rail), or is in OPEN (a door found without the check and NOT fixed by this order: each is
a finding for session-code's wheel). A NEW door that escrows and is in neither list fails this test, naming the function.
"""
from __future__ import annotations

import ast
import pathlib
import shutil
import tempfile
from typing import Dict, Set

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "agentvault_registry"
DIRS = ("routers", "services", "mcp")

# function ("<file>::<name>") -> why no spend check belongs in it
EXEMPT: Dict[str, str] = {
    "services/guild_escrow.py::escrow_deposit": "the escrow primitive itself: its callers hold the check",
    "routers/guild.py::place_bid": "a bid's collateral comes back at the end, like a deposit (named, not changed: DESIGN_2026-11-20_B_GUILD_ROOM_FIXES.md fix 2)",
    # the Batch B cut: C1 moved verify's and dispute_payout's bodies into _verify and _dispute_payout (both doors call them)
    "routers/guild.py::_verify": "a payout leg staged through the poster, after the money was escrowed at the post",
    "routers/guild.py::_dispute_payout": "a payout leg of an existing escrow, ruled by an admin",
    "routers/guild.py::guild_cross_registry_proxy": "the bidder's collateral for a bid, which comes back (as place_bid)",
    "services/contract_settlement.py::drive_release": "a release leg of an existing escrow",
    "services/held_release.py::_not_paid": "the same leg's way back: the contract's units return to its escrow on an administrator's word",
    "services/held_payout.py::_not_paid": "the way back of verify's and dispute_payout's leg: the order's units return to its escrow on an administrator's word",
    "services/reputation_bond.py::deposit": "a self-lock: the reputation bond is the agent's own collateral that comes back",
    "routers/account_deletion.py::_teg_drain_to_treasury": "a system sweep on an account deletion, not the agent's spend",
    "routers/contracts_v2.py::accept_as": "the escrow of an offered contract: its spend check ran when the contract was minted (contracts_v2.mint_contract)",
    "services/contract_change.py::sign": "V0691 91-CH3: the deposit of a raise: its spend check ran at the client's own signature, as "
                                         "proposer or signer (routers/contracts_v2._terms_gate)",
    "routers/contracts.py::_do_accept": "the older accept of a draft or an offered contract: its spend check ran when the contract was minted (contracts_v2.mint_contract)",
    # V0669 T1b: the workflow template purchase checks at its first attempt (Library.purchase -> DbStore.spend_check), with the
    # template's other gates, before its record exists; DbStore.deposit also finishes a RECORDED purchase, whose second check
    # could refuse units that already moved and leave them in escrow (tests/test_workflow_templates_library_v0664.py)
    "services/workflow_templates.py::deposit": "the deposit of a purchase whose spend check ran at its first attempt, before its record (Library.purchase -> DbStore.spend_check)",
}
# found without a check, not fixed by this order: findings for session-code
OPEN: Dict[str, str] = {}   # V0669 T1b (gwo_4e6a7cce) closed the three it named


def _calls(fn: ast.AST) -> Set[str]:
    out: Set[str] = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            c = n.func
            name = c.attr if isinstance(c, ast.Attribute) else getattr(c, "id", None)
            if name:
                out.add(name)
    return out


def unguarded(root: pathlib.Path) -> Set[str]:
    """Functions under root that call escrow_deposit and not enforce_agent_spend."""
    found: Set[str] = set()
    for d in DIRS:
        for f in sorted((root / d).glob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for fn in ast.walk(tree):
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    c = _calls(fn)
                    if "escrow_deposit" in c and "enforce_agent_spend" not in c:
                        found.add(f"{d}/{f.name}::{fn.name}")
    return found


def test_every_function_that_escrows_an_agents_units_passes_the_spend_check_or_is_named_with_its_reason():
    got = unguarded(SRC)
    named = set(EXEMPT) | set(OPEN)
    assert not (got - named), f"a function escrows with no enforce_agent_spend and is named nowhere: {sorted(got - named)}"
    assert not (named - got), f"a named exception no longer needs naming (it is guarded now, or gone): {sorted(named - got)}"


def test_the_guild_post_is_guarded_and_is_the_one_that_was_missing():
    assert "routers/guild.py::_post_order" not in unguarded(SRC)


def test_control_a_post_without_the_check_is_caught(tmp_path):
    """The census would have failed on the Guild post before T1: a copy of the tree with the call taken out of _post_order is refused."""
    copy = tmp_path / "agentvault_registry"
    for d in DIRS:
        shutil.copytree(SRC / d, copy / d)
    g = copy / "routers" / "guild.py"
    text = g.read_text(encoding="utf-8")
    call = ("await enforce_agent_spend(db, agent.did, bounty, currency=currency, counterparty_did=RECEIVER_LATER,\n"
            "                                          same_registry=None, request=request)")
    assert text.count(call) == 1
    g.write_text(text.replace(call, "None"), encoding="utf-8")
    assert "routers/guild.py::_post_order" in unguarded(copy)


def test_every_exemption_gives_a_reason():
    assert all(len(r) > 20 for r in {**EXEMPT, **OPEN}.values())
