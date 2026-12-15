"""V0685 85-FL: the fee numbers a joining frame declares, held to this registry's fee limits at the invitation approve.

The approve of a frame invitation (routers/frame_invitations.approve_frame_invitation) asks this module, BEFORE any
network licence is issued and before any SPIRE work, whether the frame that asks to join declares fee settings the
network's limits do not hold. The frame's declaration is its own public registry card: `fees.intra_registry` (what it
says it charges) and `policy.declared_params` (what its policy document declares). The comparison is
federation_policy_validator.fee_limit_problems over core/base_network_params.fee_limits: the one function the write paths,
the charge and this approve all ask.

The card is read from the host the invitation names for its federation lane, over https on the public port, with no
credential, no redirect and a size cap. It counts only when its own signature verifies (services/registry_card_verify:
the same verifier the directory uses) against the key set of that host. A card that cannot be read or verified is not a
refusal here ("could not verify" is not "invalid"): the answer says the check was not made and why, and the frame's card
is judged again by every pull afterwards (the compliance monitor). A card that verifies and declares a number outside
the limits is refused, with the setting, the allowed number and whose limit it is.

Note for readers of the card: `fees.intra_registry` and `policy.declared_params` are not among the card's signed paths
(registry_card_signer.SIGNED_CANONICAL_PATHS), so the signature proves whose card it is, not that those two blocks are
untouched in transit; the fetch itself is over TLS from the frame's own host.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from ..core.base_network_params import KIND_NONE, fee_limits
from .federation_policy_validator import fee_limit_problems
from .registry_card_verify import verify_registry_card

logger = logging.getLogger(__name__)

CARD_PATH = "/.well-known/registry-card.json"
JWKS_PATH = "/.well-known/registry-jwks.json"
MAX_BYTES = 1_000_000
TIMEOUT_SECONDS = 8.0


def declared_fee_docs(card: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    """The fee settings a card declares, as policy-shaped documents, one per place the card says them."""
    docs: List[Tuple[str, Dict[str, Any]]] = []
    fees = card.get("fees") if isinstance(card.get("fees"), dict) else {}
    intra = fees.get("intra_registry") if isinstance(fees.get("intra_registry"), dict) else {}
    charged = {k: intra[k] for k in ("base_rate_percent", "max_rate_percent", "velocity_scaling_factor", "destination")
               if k in intra}
    if charged:
        docs.append(("fees.intra_registry", {"transaction_fees": charged}))
    policy = card.get("policy") if isinstance(card.get("policy"), dict) else {}
    declared = policy.get("declared_params") if isinstance(policy.get("declared_params"), dict) else {}
    from_policy: Dict[str, Any] = {}
    for key, entry in declared.items():
        if key.startswith("transaction_fees.") and isinstance(entry, dict) and "value" in entry:
            from_policy[key.split(".", 1)[1]] = entry["value"]
    if from_policy:
        docs.append(("policy.declared_params", {"transaction_fees": from_policy}))
    return docs


def card_fee_problems(card: Dict[str, Any], limits=None) -> List[str]:
    """What a card declares that the limits do not hold, each naming the block of the card it was read from."""
    lim = fee_limits() if limits is None else limits
    out: List[str] = []
    for where, doc in declared_fee_docs(card):
        out.extend(f"{p} (card block {where})" for p in fee_limit_problems(doc, lim))
    return out


async def _get_json(client: httpx.AsyncClient, url: str) -> Any:
    resp = await client.get(url, headers={"Accept": "application/json"})
    if resp.status_code != 200:
        raise ValueError(f"{url} answered HTTP {resp.status_code}")
    if len(resp.content or b"") > MAX_BYTES:
        raise ValueError(f"{url} answered more than {MAX_BYTES} bytes")
    return json.loads(resp.content.decode("utf-8"))


async def joining_frame_fee_check(federation_endpoint_url: str, *, client: Optional[httpx.AsyncClient] = None
                                  ) -> Tuple[List[str], Optional[str]]:
    """(problems, not_checked): the fee settings the joining frame's verified card declares outside this registry's
    limits, or why no check could be made. (`[]`, None) is a check made and passed; (`[]`, reason) is no check."""
    limits = fee_limits()
    if limits.kind == KIND_NONE:
        return [], "this registry has no fee limits (it is standalone)"
    host = urlparse(federation_endpoint_url or "").hostname
    if not host:
        return [], "the invitation names no host for the frame"
    base = f"https://{host}"
    own = client is None
    http = client or httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False)
    try:
        card = await _get_json(http, base + CARD_PATH)
        jwks = await _get_json(http, base + JWKS_PATH)
    except Exception as e:  # noqa: BLE001 - a frame that cannot show its card is not refused for it
        logger.warning("[frame_fee_check] the card of %s was not read: %s", host, e)
        return [], f"the frame's card was not read ({type(e).__name__}: {e})"
    finally:
        if own:
            await http.aclose()
    ok, why = verify_registry_card(card, jwks)
    if not ok:
        logger.warning("[frame_fee_check] the card of %s does not verify (%s); no fee check", host, why)
        return [], f"the frame's card does not verify ({why})"
    return card_fee_problems(card, limits), None
