"""89-MT5: the rows a list probe needs, made by the run on a torn-down target before the probe asks.

Three lists are empty on a pair: discoverQuantumAgents (no agent offers a quantum workload), listWorkflowTemplates (no
public template) and getAdminFiatPurchases (nobody buys anything), so their filter or page rows were measured by nobody.
On a target torn down after its run
(MCP_TESTER_EPHEMERAL_TARGET) the run makes the rows and leaves them there; on any other target it makes nothing and the
rows stay as they were. Each list is filled once per run, whichever probe asks first, and nothing depends on which
lifecycle ran before: the probes run beside the others.

Two more lists are empty only until a lifecycle makes its own subject (the funds holds, the collusion rings): that
lifecycle measures its list's filter row itself, while the subject is there (measure_own_filter).
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
from typing import Any, Dict, Iterable, Optional

from agentvault_registry.api_tests.contracts import earned_template_library as templates
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ephemeral_target
from agentvault_registry.api_tests.contracts.earned_agent_public import _d, _rest, _tag
from agentvault_registry.api_tests.contracts.earned_fixtures import Throwaways, lc, said

logger = logging.getLogger(__name__)

QUANTUM = "theprotocol_discoverQuantumAgents"
TEMPLATES = "theprotocol_listWorkflowTemplates"
QUANTUM_AGENTS = 6        # the page probe reads two pages of three
FIAT = "theprotocol_getAdminFiatPurchases"
FIAT_ROWS = 6
NO_PROVIDER = "phase-none"   # the route writes the purchase and marks it failed before any payment provider is reached


def quantum_extension() -> Dict[str, Any]:
    """The specification's own first example, without its price: a card that prices nothing is not a paid card and needs
    no reputation bond (the pricing block points at the payment extension, which is what makes a card paid)."""
    from agentvault_registry.services import quantum_agent_card as Q
    entry = copy.deepcopy(Q.schema()["examples"][0])
    entry["params"].pop("pricing", None)
    return entry


def quantum_card(card_data: Dict[str, Any]) -> Dict[str, Any]:
    """The agent's own card with one quantum workload extension."""
    entry = quantum_extension()
    kept = [e for e in (card_data.get("extensions") or []) if _d(e).get("uri") != entry["uri"]]
    return {**card_data, "extensions": kept + [entry]}


async def _quantum_agents(rpc: Any, parse: Any, bag: Any) -> Optional[str]:
    own = Throwaways(rpc, parse, bag, "probe-quantum")       # never closed: the target is torn down with them
    dev = await own.developer("probe-quantum")
    for i in range(QUANTUM_AGENTS):
        agent = await own.agent(dev, f"q{i}")
        if agent.get("why"):
            return agent["why"]
        path = f"/api/v1/agent-cards/{agent['did']}"
        status, read = await _rest(bag, parse, "GET", path, as_jwt=agent["owner_jwt"])
        card = _d(_d(read).get("card_data"))
        if status != 200 or not card:
            return f"the card of agent {i + 1} could not be read (HTTP {status})"
        status, answer = await _rest(bag, parse, "PUT", path, {"card_data": quantum_card(card)}, as_jwt=agent["owner_jwt"])
        if status != 200:
            return f"the quantum card of agent {i + 1} was refused (HTTP {status}: {said(answer)})"
    return None


async def _public_template(rpc: Any, parse: Any, bag: Any) -> Optional[str]:
    staged, why = await templates._sandbox(rpc, parse, bag)
    if not staged:
        return f"templates are written only where the target itself states 'sandbox': {why}"
    tag = _tag()
    seller = await templates._bonded_seller(rpc, parse, bag, tag)
    if not seller.get("agent_jwt"):
        return f"no seller with a reputation bond could be made ({seller.get('why')})"
    kept: Dict[str, dict] = {}                                # the template chain records its own rows; these are not them
    template_id, _hash = await templates._create_and_publish(rpc, parse, bag, kept, seller, f"mcp-probe-{tag}".lower())
    return None if template_id else "the template could not be made and published"


async def _failed_checkouts(rpc: Any, parse: Any, bag: Any) -> str:
    """Purchases that reached no payment provider: a row each in the administrator's list, with no money and no account."""
    http = getattr(bag, "http_in_target", None)
    if http is None:
        return "this flow has no anonymous transport"
    _st, reg = await _rest(bag, parse, "GET", "/api/v1/auth/registration-config")
    for n in range(FIAT_ROWS):
        body = {"eur_amount": "1.00", "customer_email": f"mcp-probe-{_tag()}@throwaway-pl.example.com", "tos_accepted": True,
                "tos_version": str(_d(reg).get("tos_version") or ""), "provider": NO_PROVIDER}
        code, text = await http("POST", "/api/v1/fiat/checkout-session", body=json.dumps(body).encode())
        if str(code) != "503" or NO_PROVIDER not in str(text):
            return f"checkout {n + 1} was not ended for its unknown provider (HTTP {code or 'none'})"
    return ""


SEEDS = {QUANTUM: _quantum_agents, TEMPLATES: _public_template, FIAT: _failed_checkouts}


async def make_rows(tools: Iterable[str], rpc: Any, parse: Any, bag: Any) -> Dict[str, str]:
    """Fill the named lists where the target is torn down. Answers {tool: why its rows could not be made}."""
    if not ephemeral_target():
        return {}
    made = getattr(bag, "probe_rows", None)
    if made is None:
        made = bag.probe_rows = {}
    wanted = list(tools)
    for tool in wanted:
        if tool not in made:
            made[tool] = asyncio.ensure_future(SEEDS[tool](rpc, parse, bag))
    notes: Dict[str, str] = {}
    for tool in wanted:
        try:
            why = await asyncio.shield(made[tool])
        except Exception as e:                                 # noqa: BLE001 - said on the row, the probe still asks
            why = f"{type(e).__name__}: {str(e)[:120]}"
        if why:
            notes[tool] = why
    return notes


async def measure_own_filter(tool: str, bag: Any, outcomes: Dict[str, dict], where: str) -> None:
    """The `filter:` row of a list the calling lifecycle has rows in right now: the sweep's own probe, for this one tool.
    The pass over every list runs beside it and may find the list empty, so the row is marked and that pass leaves it.
    A list this could not judge, and a fault the pass already found, stay as they are."""
    from agentvault_registry.api_tests.contracts import filter_honesty as FH
    raw = getattr(bag, "rpc_raw", None)
    if raw is None:
        return
    name = FH.PREFIX + tool.replace("theprotocol_", "")
    own: Dict[str, dict] = {}
    try:
        await FH.run_filters(raw, bag, own, lc()._make_outcome, todo=[t for t in FH.default_targets() if t[0] == tool])
    except Exception as e:                                        # noqa: BLE001: the caller's own rows come first
        logger.warning(f"the filter row of {tool} was not measured with the run's rows ({type(e).__name__})")
        return
    row, standing = own.get(name), outcomes.get(name) or {}
    if row is None or row.get("skip_reason"):
        return
    if standing and not standing.get("skip_reason") and not standing.get("healthy"):
        return
    row["measured_in"] = where
    outcomes[name] = row


def say_why(outcomes: Dict[str, dict], prefix: str, notes: Dict[str, str]) -> None:
    """A row still not measured says why the run could not make its rows."""
    for tool, why in notes.items():
        row = outcomes.get(prefix + tool.replace("theprotocol_", ""))
        if row is not None and row.get("skip_reason"):
            row["skip_reason"] = f"{row['skip_reason']} (the run could not make rows: {why})"
