"""92-UK part C: every writing route whose code can reach a ledger door that moves units either reads an
Idempotency-Key or stands in NO_KEY with the reason why a second identical call moves nothing.

The routes are found from the source, by name: a function reaches a door when it holds the address of one, or calls or
hands on a function that does. A new money route that does neither turns this file red. A dividend is paid by a worker,
which no call walk sees, so those routes are named by hand (PAID_BY_A_WORKER).
"""
import ast
import collections
import functools
import pathlib
import re

import agentvault_registry

SRC = pathlib.Path(agentvault_registry.__file__).parent

# the ledger's doors that move units, and the registry's own money routes, which some routes call over HTTP
DOORS = re.compile(
    r"(cross-teg/(transfer|treasury-fund|commit|prepare|abort|lock-async|credit-async|refund-async|reverse-async|record|accept)"
    r"|admin/token/(issue|burn)|/token/(issue|burn)\b|bridge/(lock|unlock|mint|burn)|/exchange/move|staking/(stake|unstake|delegate|undelegate|trigger)"
    r"|/transfer(?!/outcome)(/to-system|/bulk)?$|token/transfer(?!/outcome)|testing/faucet|tokenomics/(lock|unlock|rewards/claim|stake|unstake)"
    r"|admin/treasury/(transfer|receive|external-debit|external-credit|cross-teg-fund-send)|fee-collector/distribute|admin/reward-fund$|admin/fx/move(?!/outcome)"
    r"|agent/(initialize-teg-account|initialize|bulk-initialize)"
    r"|api/v1/(a2a-payment/(authorize|settle|buy)|teg/(send|transfer|cross-registry-transfer|treasury/(mint|fund-agent)))$)")
BUILT_IN_PARTS = ("services/exchange_service.py::move",)       # its address is put together from two halves
UNMOUNTED = ("routers/staking.py", "routers/teg_integration_jwt_svid.py", "routers/teg_integration_mtls.py",
             "routers/teg_integration_oauth.py")
COMMON = {"get", "post", "put", "delete", "add", "update", "create", "run", "execute", "commit", "send", "close"}

PAID_BY_A_WORKER = ("routers/exchange.py::declare_dividend", "routers/exchange.py::treasury_dividend")

NO_KEY = {
    "the act claims the state of its own row before units move: a second call finds it done (409, or the same answer)": (
        "routers/admin.py::update_dispute_ruling_endpoint",
        "routers/admin_developers.py::anonymize_on_request",
        "routers/contracts_v2.py::admin_end_held_release",
        "routers/guild.py::admin_end_held_payout",
        "routers/cloud_operators.py::provision_cloud",
        "routers/cloud_operators.py::teardown_cloud",
        "routers/code_changes.py::merged",
        "routers/contract_federation.py::contract_command",
        "routers/contracts.py::accept_contract",
        "routers/contracts.py::approve_contract_completion",
        "routers/contracts.py::mark_contract_failed",
        "routers/contracts.py::proxy_contract_action",
        "routers/contracts_v2.py::accept_contract_v2",
        "routers/contracts_v2.py::admin_resolve_contract",
        "routers/contracts_v2.py::cancel_contract_v2",
        "routers/contracts_v2.py::give_back_contract",
        "routers/contracts_v2.py::pay_after_dispute",
        "routers/contracts_v2.py::release_milestone",
        "routers/contracts_v2.py::sign_contract_proposal",
        "routers/enforcement_admin.py::approve_pending_action",
        "routers/federation_disputes.py::approve_settlement",
        "routers/federation_disputes.py::receive_slash_confirmation",
        "routers/federation_disputes.py::receive_slash_request",
        "routers/funding_requests.py::approve_funding_request",
        "routers/guild.py::admin_resolve",
        "routers/guild.py::award",
        "routers/guild.py::cancel",
        "routers/guild.py::dispute_payout",
        "routers/guild.py::federated_stake_action",
        "routers/guild.py::give_back",
        "routers/guild.py::give_back_federated",
        "routers/guild.py::pay_after_all",
        "routers/guild.py::raise_order",
        "routers/guild.py::sign_federated",
        "routers/guild.py::sign_proposal",
        "routers/guild.py::submit",
        "routers/guild.py::verify",
        "routers/org_commission.py::award_org_order",
        "routers/org_commission.py::cancel_org_order",
        "routers/org_commission.py::dispute_payout_org_order",
        "routers/org_commission.py::end_held_payout",
        "routers/org_commission.py::pay_org_order_after_dispute",
        "routers/org_commission.py::raise_org_order",
        "routers/org_commission.py::sign_org_order_proposal",
        "routers/org_commission.py::verify_org_order",
        "routers/organizations.py::award_org_work_order",
        "routers/organizations.py::cancel_org_work_order",
        "routers/organizations.py::pay_org_work_order_after_dispute",
        "routers/organizations.py::raise_org_work_order",
        "routers/organizations.py::sign_org_work_order_proposal",
        "routers/organizations.py::verify_org_work_order",
        "routers/operator_self_service.py::self_provision_cloud_operator",
        "routers/workflows.py::advance_workflow",
        "routers/workflows.py::post_step_again",
        "routers/workflows.py::skip_step",
    ),
    "one record for the thing and who takes it: a finished one answers as done, a pending one asks the ledger's rows before it pays": (
        "routers/agent_cicd.py::purchase_template",
        "routers/achievements.py::claim_pending_payouts",
        "routers/fiat_onramp.py::admin_replay_purchase",
        "routers/achievements.py::record_achievement",
        "routers/backlog.py::schedule",
        "routers/commons.py::pay_season",
        "routers/contract_templates.py::purchase_template",
        "routers/developers.py::redrive_reward",
        "routers/enforcement_agent.py::deposit_reputation_bond",
        "routers/enforcement_agent.py::release_reputation_bond",
        "routers/enforcement_agent.py::unlock_reputation_bond",
        "routers/flare_shop.py::purchase_flare",
        "routers/reputation_bond.py::bond_from_wallet",
        "routers/reputation_bond.py::unlock_my_agent_bond",
        "routers/staking_rewards.py::trigger_distribution",
        "routers/teg_integration.py::claim_rewards_proxy",
        "routers/teg_integration.py::open_transfer_return",
        "routers/workflow_templates.py::purchase_template",
    ),
    "the move's key or id comes from the thing itself (an event, a claim, a token, a client_ref, a day), not from the call": (
        "routers/a2a_collect.py::answer_claims",
        "routers/a2a_payment.py::settle_payment",
        "routers/chat.py::service_call",
        "routers/exchange_federation.py::federated_order",
        "routers/fiat_onramp.py::provider_webhook",
        "routers/fiat_onramp.py::stripe_webhook",
        "routers/fiat_onramp.py::routed_settle_callback",
        "routers/forge.py::trigger_eval",
        "routers/teg_integration.py::fx_route_hop",
        "routers/tutorial_sessions.py::operator_act",
        "routers/onboarding.py::create_agent",
    ),
    "a version and one open row: a second identical call finds its own row and changes nothing": (
        "routers/guild.py::change_bid",
        "routers/guild.py::change_bid_federated",
        "routers/guild.py::place_bid",
        "routers/guild.py::place_bid_federated",
        "routers/guild.py::withdraw_bid",
        "routers/guild.py::guild_cross_registry_proxy",
    ),
    "the call reads what is there first (a test already run, a balance above its floor, a drift already mended)": (
        "routers/federation_sync.py::federation_canary_fire",
        "routers/federation_sync.py::federation_canary_refill",
        "routers/staking_rewards.py::reconcile_teg_locks",
    ),
    "moves no units itself: it stores what another network sent, or runs the reconcilers that read the state": (
        "routers/public_reach_probe.py::reach_probe",
        "routers/guild.py::receive_work_credential",
        "routers/guild.py::submit_federated",
        "routers/federation_licence.py::partner_withdraw",
        "routers/federation_licence.py::refresh_now",
    ),
    "meant as a new act every time: a probe or a demo call on the platform's own units, behind a limit or a switch": (
        "main.py::showcase_call",
        "main.py::showcase_onboard",
        "routers/agent_mtls.py::ironhand_probe",
        "routers/agent_mtls.py::ironhand_probe_remote",
        "routers/federation_sync.py::federation_ironhand_probe",
        "routers/admin_evals.py::run_now",
        "routers/admin_api_test.py::test_category",
        "routers/admin_api_test.py::test_endpoint",
        "routers/admin_api_test.py::test_federation",
        "routers/admin_api_test.py::test_flow",
        "routers/admin_simulation.py::mint_frame_b",
        "routers/admin_simulation.py::mint_frame_c",
    ),
}


def _module_file(dotted):
    for candidate in (dotted.replace(".", "/") + ".py", dotted.replace(".", "/") + "/__init__.py"):
        if (SRC / candidate).exists():
            return candidate
    return None


@functools.lru_cache(maxsize=1)
def _source():
    """(functions, routes, imports) of the whole package, the API test runners left out"""
    funcs, routes, imports = {}, [], collections.defaultdict(dict)
    for path in sorted(SRC.rglob("*.py")):
        rel = str(path.relative_to(SRC))
        if rel.startswith("api_tests"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parts = rel[:-3].split("/")
        prefix = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") == "APIRouter":
                for word in node.value.keywords:
                    if word.arg == "prefix" and isinstance(word.value, ast.Constant):
                        prefix[node.targets[0].id] = word.value.value
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    base, module = parts[:len(parts) - node.level], node.module or ""
                elif (node.module or "").startswith("agentvault_registry"):
                    base, module = [], node.module[len("agentvault_registry"):].lstrip(".")
                else:
                    continue
                full = ".".join(x for x in base + ([module] if module else []) if x)
                for alias in node.names:
                    sub = _module_file((full + "." if full else "") + alias.name)
                    if sub:
                        imports[rel][alias.asname or alias.name] = (sub, None)
                    elif _module_file(full):
                        imports[rel][alias.asname or alias.name] = (_module_file(full), alias.name)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            calls, door, header = set(), False, False
            args = {a.arg for a in node.args.args + node.args.kwonlyargs}
            inside = [m for part in (node.args, *node.body) for m in ast.walk(part)]     # not the route's own address
            loaded = {m.id for m in inside if isinstance(m, ast.Name) and isinstance(m.ctx, ast.Load)}
            calls.update(("name", None, name) for name in loaded - args)    # named is handed on: picked, stored, called later
            for m in inside:
                if isinstance(m, ast.Call):
                    for x in [m.func, *m.args, *(k.value for k in m.keywords)]:          # called, or handed on
                        if isinstance(x, ast.Name):
                            calls.add(("name", None, x.id))
                        elif isinstance(x, ast.Attribute):
                            calls.add(("attr", x.value.id if isinstance(x.value, ast.Name) else None, x.attr))
                    if (getattr(m.func, "attr", "") == "get" and getattr(getattr(m.func, "value", None), "attr", "") == "headers"
                            and m.args and isinstance(m.args[0], ast.Constant) and str(m.args[0].value).lower() == "idempotency-key"):
                        header = True
                elif isinstance(m, (ast.Constant, ast.JoinedStr)):
                    text = m.value if isinstance(m, ast.Constant) else "".join(
                        p.value if isinstance(p, ast.Constant) else "{}" for p in m.values)
                    if isinstance(text, str) and len(text) < 160 and "/" in text and not set(" \n") & set(text) and DOORS.search(text):
                        door = True
            fid = f"{rel}::{node.name}"
            funcs[fid] = {"name": node.name, "calls": calls, "door": door,
                          "key": header or any("idempotency_key" in a and a in loaded for a in args)}
            for d in node.decorator_list:
                if (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ("post", "put", "delete", "patch")
                        and d.args and isinstance(d.args[0], ast.Constant)):
                    routes.append((d.func.attr.upper(), prefix.get(getattr(d.func.value, "id", ""), "") + str(d.args[0].value), fid))
    return funcs, routes, imports


def money_routes():
    """{function id: (methods and paths, reads a key)} of the writing routes that reach a door"""
    funcs, routes, imports = _source()
    by_name = collections.defaultdict(list)
    for fid, v in funcs.items():
        by_name[v["name"]].append(fid)

    def lookup(file, name, depth=0):
        if f"{file}::{name}" in funcs:
            return [f"{file}::{name}"]
        if name in imports[file] and depth < 4:
            other, symbol = imports[file][name]
            return lookup(other, symbol, depth + 1) if symbol else []
        return []

    def targets(file, call):
        kind, base, name = call
        if kind == "name" or base in ("self", "cls"):
            return lookup(file, name)
        if base and base in imports[file]:
            found = lookup(imports[file][base][0], name)
            if found:
                return found
        if base and base.endswith("teg_client"):
            return lookup("teg_client.py", name)
        if name in COMMON:
            return []
        if base and f"{file}::{name}" in funcs:
            return [f"{file}::{name}"]
        return by_name[name] if len(by_name.get(name, [])) == 1 else []

    reach = {fid for fid, v in funcs.items() if v["door"]} | set(BUILT_IN_PARTS)
    grew = True
    while grew:
        grew = False
        for fid, v in funcs.items():
            if fid not in reach and any(t in reach and t != fid for c in v["calls"] for t in targets(fid.split("::")[0], c)):
                reach.add(fid)
                grew = True
    found = {}
    for method, path, fid in routes:
        if fid in reach and fid.split("::")[0] not in UNMOUNTED:
            found.setdefault(fid, ([], funcs[fid]["key"]))[0].append(f"{method} {path}")
    return found


def test_the_walk_finds_what_it_must():
    funcs, _, _ = _source()
    found = money_routes()
    for fid in BUILT_IN_PARTS:
        assert fid in funcs, fid
    for fid in ("routers/exchange.py::passport_place_order",
                "routers/exchange.py::place_order", "routers/enforcement_admin.py::record_offense",
                "routers/a2a_payment.py::buy_service", "routers/guild.py::award",
                "routers/fiat_onramp.py::admin_replay_purchase"):      # picks its handler in a conditional expression
        assert fid in found, fid
    assert len(found) > 120, len(found)


def test_the_unmounted_routers_are_not_mounted():
    funcs, _, imports = _source()
    tree = ast.parse((SRC / "main.py").read_text(encoding="utf-8"))
    mounted = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "include_router" and node.args:
            first = node.args[0]
            name = first.value.id if isinstance(first, ast.Attribute) and isinstance(first.value, ast.Name) else getattr(first, "id", "")
            mounted.add(imports["main.py"].get(name, (name,))[0])
    assert "routers/teg_integration.py" in mounted, sorted(mounted)[:20]
    assert not mounted & set(UNMOUNTED)


def test_a_money_route_reads_a_key_or_says_why_not():
    found = money_routes()
    listed = [fid for routes in NO_KEY.values() for fid in routes]
    unkeyed = {fid for fid, (_, key) in found.items() if not key}
    new = sorted(f"{fid} {found[fid][0]}" for fid in unkeyed - set(listed))
    assert not new, "a route that can move units reads no Idempotency-Key and gives no reason:\n" + "\n".join(new)
    assert not sorted(set(listed) - unkeyed), "listed, but it reads a key now or reaches the ledger no more"
    assert len(listed) == len(set(listed))


def test_a_dividend_declaration_reads_a_key():
    funcs, routes, _ = _source()
    for fid in PAID_BY_A_WORKER:
        assert fid in {r[2] for r in routes}, fid
        assert funcs[fid]["key"], fid
