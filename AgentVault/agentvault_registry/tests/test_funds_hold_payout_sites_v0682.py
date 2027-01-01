"""V0682 82-FH (D4b, F21): the census of the registry's payout sites. A payout of value an account set aside (a Guild
bounty, a contract's escrow, an A2A payment, a bond paid to another account, a template's price) waits while a hold on
that account's funds stands, and an account's deletion waits while its agents are held (services/funds_hold).

Every function in the registry that calls a payout rail (the escrow payout and the helpers over it, the gateway credit
of a cross-registry payout, the A2A settlement, the deletion's anonymizing and draining) is listed here: GATED, where
the hold's check is asked before the first money call and before the first status claim (so a wait changes nothing),
or EXEMPT, with the reason it pays nobody but the account that set the value aside, or pays only through a gated caller.
A function that is in neither list fails the census, and so does an entry whose function no longer calls a rail.

Out of this census (named in services/funds_hold): the exchange's own mover. A held buyer's resting buy orders are
cancelled when the hold is placed; a trade matched before the hold settles, and a distribution declared before a hold on
a listing's treasury is paid.

RED on v0682/cut (1e06f3f1c): no site asks the hold (every GATED entry is reported).
"""
from __future__ import annotations

import ast
import pathlib
from typing import Dict, List

import agentvault_registry

ROOT = pathlib.Path(agentvault_registry.__file__).resolve().parent

RAILS = {"escrow_payout", "_payout_with_royalty", "drive_release", "resolve_split", "pay_legs", "_pay_legs", "_pay_end", "_pay_split",
         "_add_gateway_credit", "pay_signed",
         "_process_settlement_async", "anonymize_developer", "_drain", "payout"}
GATES = {"payout_wait", "payout_gate", "deletion_wait", "_deletion_waits_for_holds", "_wait_while_funds_held",
         "waits_in"}   # V0683 83-FE: a sweep reads the holds once (waiting_purses) and asks each row by that read
# not scanned: the API tester's flows (api_tests/: a fixture helper named _drain) and the console's sources (static/)
SKIP_DIRS = ("api_tests", "static")

GATED = {
    "background_tasks/account_deletion_worker.py::AccountDeletionWorker._scan_and_anonymize": "F21: the deletion",
    "background_tasks/contract_reaper.py::_sweep_stuck_releasing": "a contract release the reaper re-drives",
    "background_tasks/contract_reaper.py::_sweep_owed_payouts": "a split the reaper finishes (a refund goes back to the client)",
    "background_tasks/contract_reaper.py::finish_paid": "90-HS: a release to another network, learned to be paid, is finished",
    "background_tasks/forfeiture_retry.py::ForfeitureRetry._cycle_once": "F21: a deleted account's drain",
    "background_tasks/guild_order_reaper.py::_sweep_stuck_money_states": "a Guild payout the reaper re-drives",
    "background_tasks/guild_order_reaper.py::_sweep_owed_splits": "a split the reaper finishes (the bounty, and a stake slashed to the poster)",
    "routers/a2a_payment.py::start_settlement": "the A2A settlement: the payer's settle, and its answer to a claim",
    "routers/admin_developers.py::anonymize_on_request": "92-CN: an account anonymized at once on the person's request",
    "services/a2a_collect.py::_pay_one": "V0691 91-PC: a claimed payment that the payer's silence pays",
    "routers/contract_templates.py::purchase_template": "a template's price paid to its author",
    "routers/contracts.py::approve_contract_completion": "a contract's release",
    "routers/contracts_v2.py::_release_part": "a milestone's release, and a delivery paid after all",
    "routers/contracts_v2.py::admin_resolve_contract": "an administrator's split",
    "routers/guild.py::_auto_settle_eval_bounty": "an evaluated bounty's settle",
    "routers/guild.py::_auto_settle_eval_bounty_xreg": "an evaluated bounty's settle, cross-registry worker",
    "routers/guild.py::settle_submitted_order": "a governed code change's settle",
    "routers/guild.py::_verify": "the poster's verify",
    "routers/guild.py::_dispute_payout": "a ruling's payout",
    "routers/guild.py::_sign": "V0691 91-CH2: a split both sides sign, before its claim",
    "routers/guild.py::_finish_signed": "V0691 91-CH2: the same signature again, which finishes what is owed",
    "routers/contracts_v2.py::sign_as": "V0691 91-CH2: a split both sides sign, before its claim",
    "services/contract_ways.py::signed_before": "V0691 91-CH2: the same signature again, which finishes what is owed",
    "routers/guild.py::split_disputed_order": "a ruling's split (the bounty, and the worker's stake slashed to the poster)",
    "services/contract_settlement.py::settle_linked_contract_for_ruling": "a ruling on a linked contract",
    "services/contract_cross_root.py::pay_handed_in": "V0688 87-TC: the administrators' ending `paid` of a contract whose room under a treaty is lost (each milestone is gated before its claim)",
    "services/reputation_bond.py::release": "a bond paid to another account",
    "services/reputation_bond.py::unlock": "a bond paid to another account",
    "services/workflow_templates.py::Library.purchase": "a template's price paid to its author",
}

# a status claim the text puts before the gate, on a branch that pays nothing
OTHER_BRANCH_CLAIMS = {
    "routers/guild.py::_verify": {
        "SET status='disputed'": "the reject branch: it files a dispute and pays nothing (a ruling's payout is gated)"},
    "background_tasks/guild_order_reaper.py::_sweep_stuck_money_states": {
        "WHERE id=:o AND status='resolving'": "the stuck 'resolving' branch: it reverts the state and pays nothing"},
}

EXEMPT = {
    "background_tasks/guild_order_reaper.py::_sweep_once": "an expired cross-registry stake goes back to its bidder",
    "background_tasks/guild_order_reaper.py::_finish_unsent_stakes": "V0690: the collateral of a cross-registry bid that was never "
                                                                     "sent goes back to its bidder",
    "routers/guild.py::_resolve_worker_stake": "the worker's stake goes back to the worker; its slash to the poster runs "
                                               "only from _pay_split, whose callers are gated",
    "routers/guild.py::_pay_split": "the split helper: every caller is gated",
    "services/contract_change.py::finish_returned": "V0691 91-CH3: what a change of terms owes goes back to the client, who set it aside",
    "services/contract_ways.py::pay_signed": "V0691 91-CH2: the payment of a signed split: both its callers ask the hold (sign_as, signed_before)",
    "services/contract_settlement.py::_pay_signed": "V0691 91-CH2: the legs of a signed split, reached through resolve_split alone: "
                                                    "pay_signed's callers and the reaper's owed splits, which are gated",
    "routers/guild.py::finish_returned_stake": "91-BD: the collateral of a bid that was taken back goes back to its bidder",
    "routers/guild.py::finish_returned_raise": "91-BD: the units of a raise that was not added go back to the poster who put them in",
    "routers/guild.py::_give_back_remote_stake": "91-BD: the collateral held here for a bid on another registry that no longer stands goes "
                                                 "back to its bidder",
    "routers/guild.py::_payout_with_royalty": "the payout helper: every caller is gated",
    "routers/guild.py::return_order_bounty": "the bounty goes back to the poster that set it aside",
    "routers/guild.py::finish_owed_refund": "V0688 87-TC: the bounty of a cancelled or expired order goes back to the poster that set it aside, each stake to its bidder",
    "routers/guild.py::finish_price_rest": "V0690 90-GP: what an award left of the posted amount goes back to the poster that set it aside",
    "routers/guild.py::_cancel": "the bounty goes back to the poster, the stakes to their bidders",
    "background_tasks/open_transfer_sweeper.py::_one_deposit": "91-SI: a deposit nothing counts goes back to the account that made it",
    "routers/guild.py::federated_stake_action": "a remote bid's stake held here: a release pays the bidder that staked "
                                                "it, a slash moves nothing out",
    "routers/guild.py::guild_cross_registry_proxy._unwind_stake": "a failed remote bid's stake goes back to its bidder",
    "services/contract_cross_root.py::finish_return": "V0688 87-TC: a part of a contract that ends with its treaty goes back to the client that set it aside",
    "services/contract_cross_root.py::return_all": "V0688 87-TC: the administrators' ending `returned`: everything goes back to the client that set it aside "
                                                   "(a disputed contract is split with the provider's part 0)",
    "services/contract_settlement.py::_pay_legs": "the legs of a release, a split and a refund: each of the three is listed here",
    "services/contract_settlement.py::_pay_end": "the legs of a split and of a refund: both are listed here",
    "services/contract_settlement.py::_go_on": "V0691 91-CH2: the releases of a dismissed ruling: it asks the hold itself before it claims",
    "services/contract_settlement.py::drive_release": "the release helper: every caller is gated",
    "services/contract_settlement.py::resolve_split": "the split helper: every caller is gated",
    "services/contract_settlement.py::refund_remainder": "the remainder goes back to the client that set it aside",
    "services/held_release.py::_paid": "what a held release still owes others: end() asks the hold before it writes this ending",
    "services/held_payout.py::_rest_goes_out": "the poster's own part of the bounty goes back to the poster, and the worker's stake to the worker",
    "services/exchange_passport.py::book_unfunded": "units that arrived for a passport order that never opened go back to the buyer that sent them",
    "services/exchange_passport.py::book_surplus": "units that arrived for a passport order beyond its escrow go back to the account that sent them",
    "services/exchange_service.py::settle_pending_trades": "a matched trade (shares for units): out of this census",
    "services/exchange_service.py::refund_terminal_buys": "a terminal buy's escrow goes back to the buyer",
    "services/exchange_service.py::process_dividends": "a declared distribution: out of this census",
    "services/guild_escrow.py::escrow_payout": "the escrow rail itself",
    "services/escrow_end.py::pay_legs": "the legs of a contract's or an order's end: the functions that call it are listed here",
    "services/workflow_templates.py::DbStore.payout": "the store's rail: Library.purchase is gated",
}


def _name(f) -> str:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _claim_sql(call: ast.Call) -> str:
    """The statement of a status claim (an UPDATE ... SET status the call runs), or ''."""
    for sub in ast.walk(call):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            v = " ".join(sub.value.split())
            if v.upper().startswith("UPDATE ") and " SET STATUS" in v.upper():
                return v
    return ""


def scan(source: str, rel: str) -> Dict[str, Dict[str, list]]:
    """{"rel::Qual.name": {"rails": [lines], "gates": [lines], "claims": [(line, statement)]}} for every function
    calling a rail directly (calls inside a nested function count for the nested one)."""
    out: Dict[str, Dict[str, list]] = {}
    stack: List[ast.AST] = []

    def calls_of(fn) -> List[ast.Call]:
        found: List[ast.Call] = []

        def walk(n):
            for c in ast.iter_child_nodes(n):
                if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    continue
                if isinstance(c, ast.Call):
                    found.append(c)
                walk(c)
        walk(fn)
        return found

    class Visitor(ast.NodeVisitor):
        def _fn(self, node):
            stack.append(node)
            calls = calls_of(node)
            rails = sorted(c.lineno for c in calls if _name(c.func) in RAILS)
            if rails:
                out[f"{rel}::{'.'.join(getattr(s, 'name', '?') for s in stack)}"] = {
                    "rails": rails,
                    "gates": sorted(c.lineno for c in calls if _name(c.func) in GATES),
                    "claims": sorted({(c.lineno, _claim_sql(c)) for c in calls if _claim_sql(c)}),
                }
            self.generic_visit(node)
            stack.pop()

        visit_FunctionDef = _fn
        visit_AsyncFunctionDef = _fn

        def visit_ClassDef(self, node):
            stack.append(node)
            self.generic_visit(node)
            stack.pop()

    Visitor().visit(ast.parse(source))
    return out


def census(sites: Dict[str, Dict[str, list]], gated: Dict[str, str], exempt: Dict[str, str],
           other_branch: Dict[str, Dict[str, str]] = OTHER_BRANCH_CLAIMS) -> List[str]:
    """What is wrong with the sites against the lists, in words (empty when the census holds)."""
    problems: List[str] = []
    for site, at in sorted(sites.items()):
        if site in gated:
            if not at["gates"]:
                problems.append(f"{site}: pays out (line {at['rails'][0]}) and never asks the hold")
                continue
            first_gate = at["gates"][0]
            if first_gate > at["rails"][0]:
                problems.append(f"{site}: pays out at line {at['rails'][0]} before it asks the hold (line {first_gate})")
            allowed = other_branch.get(site, {})
            claims = [line for line, sql in at["claims"] if not any(frag in sql for frag in allowed)]
            if claims and first_gate > claims[0]:
                problems.append(f"{site}: claims a status at line {claims[0]} before it asks the hold "
                                f"(line {first_gate}): a wait would leave the claim behind")
        elif site not in exempt:
            problems.append(f"{site}: pays out (line {at['rails'][0]}) and is in neither list: ask the hold before the "
                            f"money, or name why it pays only the account that set the value aside")
    for site in sorted(set(gated) | set(exempt)):
        if site not in sites:
            problems.append(f"{site}: listed, but calls no payout rail any more (or moved): update the list")
    return problems


def _tree_sites() -> Dict[str, Dict[str, List[int]]]:
    sites: Dict[str, Dict[str, List[int]]] = {}
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.split("/", 1)[0] in SKIP_DIRS:
            continue
        sites.update(scan(path.read_text(encoding="utf-8"), rel))
    return sites


def test_every_payout_site_asks_the_hold_or_names_why_it_need_not():
    sites = _tree_sites()
    assert len(sites) >= len(GATED) + len(EXEMPT), "the scan found fewer sites than the lists name"
    problems = census(sites, GATED, EXEMPT)
    assert problems == [], "\n".join(problems)


def test_the_lists_do_not_overlap_and_every_exemption_says_why():
    assert not set(GATED) & set(EXEMPT)
    assert all(len(why) >= 20 for why in EXEMPT.values())
    assert set(OTHER_BRANCH_CLAIMS) <= set(GATED)
    sites = _tree_sites()
    for site, frags in OTHER_BRANCH_CLAIMS.items():     # each named claim is still there, before the gate
        for frag, why in frags.items():
            lines = [line for line, sql in sites[site]["claims"] if frag in sql]
            assert len(lines) == 1 and lines[0] < sites[site]["gates"][0] and len(why) >= 20, (site, frag)


PLANTED = '''
async def pays_without_asking(db, did):
    await escrow.escrow_payout(db, did, 5, "ref")

async def asks_after_it_pays(db, payer, payee):
    await escrow.escrow_payout(db, payee, 5, "ref")
    await funds_hold.payout_gate(db, payer, payee, "x")

async def claims_before_it_asks(db, payer, payee):
    await db.execute(text("UPDATE guild_work_orders SET status='settling' WHERE id=:o"), {"o": 1})
    await funds_hold.payout_gate(db, payer, payee, "x")
    await _payout_with_royalty(db, payee, 5, "o")

async def asks_first(db, payer, payee):
    await funds_hold.payout_gate(db, payer, payee, "x")
    await db.execute(text("UPDATE contract_milestones SET status='releasing' WHERE contract_id=:c"), {"c": 1})
    await drive_release(db, payer, payee)

class Store:
    async def helper(self):
        async def inner():
            await escrow_payout(None, "d", 1, "r")
        return inner
'''


def test_the_census_reports_a_planted_site_of_each_kind():
    """The census's own check, both ways, on planted functions."""
    sites = scan(PLANTED, "planted.py")
    assert set(sites) == {"planted.py::pays_without_asking", "planted.py::asks_after_it_pays",
                          "planted.py::claims_before_it_asks", "planted.py::asks_first",
                          "planted.py::Store.helper.inner"}
    gated = {k: "x" for k in ("planted.py::asks_after_it_pays", "planted.py::claims_before_it_asks",
                              "planted.py::asks_first", "planted.py::gone")}
    problems = census(sites, gated, {"planted.py::Store.helper.inner": "the rail itself, for the test"}, {})
    joined = "\n".join(problems)
    assert "pays_without_asking: pays out (line 3) and is in neither list" in joined
    assert "asks_after_it_pays: pays out at line 6 before it asks the hold (line 7)" in joined
    assert "claims_before_it_asks: claims a status at line 10 before it asks the hold (line 11)" in joined
    assert "planted.py::gone: listed, but calls no payout rail any more" in joined
    assert not any(p.startswith("planted.py::asks_first") for p in problems), problems
    assert len(problems) == 4, problems


def test_a_tree_site_with_its_gate_removed_is_reported():
    """The tree's own text, the gate taken out of one gated site: the census names it."""
    rel = "routers/contracts_v2.py"
    src = (ROOT / rel).read_text(encoding="utf-8")
    needle = "await _fh.payout_gate("
    assert src.count(needle) == 2, "the two gated contracts_v2 sites ask through _fh.payout_gate"
    mutated = src.replace(needle, "await _fh.no_gate(", 1)
    sites = {**_tree_sites(), **scan(mutated, rel)}
    problems = census(sites, GATED, EXEMPT)
    assert len(problems) == 1 and problems[0].startswith("routers/contracts_v2.py::_release_part: pays out (line ") \
        and problems[0].endswith("and never asks the hold"), problems
