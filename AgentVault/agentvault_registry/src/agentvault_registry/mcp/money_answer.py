"""V0689 89-MW: what a tool that moves or commits units says when the act did not go through.

An agent reads the `error` of a failed tool and nothing beside it (mcp/tool_result.py), so the registry's sentence stands in it. Each
such tool gives one of three texts, and services/payout_outcome says which:
  refused                      the tool's refusal as it always read, with the registry's sentence; "nothing moved" added only where
                               that sentence or its status proves it and it does not say so itself
  not known, or on its way     the sentence, and not to send it again
  not sent                     the sentence, and that it can be sent again, under the same key where one was given

The tool modules' shared request helpers ask moves_units() for the route they call, so a tool that uses one of them needs nothing of
its own. No tool module is imported here, so every one of them can import this.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

from ..services import payout_outcome as po
from .refusal import said_beside

# A write under these paths moves or commits units, or is an act of the Guild or of a contract. It counts by where it is, so that a
# route added under one of them is held to the three texts until it is named below.
_UNITS = re.compile(
    r"^/api/v1/("
    r"teg/|staking/|a2a-payment/|agora/|guild/orders|org-orders/|contracts/|agents/reputation-bond/"
    r"|(workflow|pipeline)-templates/[^/]+/purchase"
    r"|admin/enforcement/agents/[^/]+/(slash-stake|record-offense))"
    r"|^/api/v1/contracts/v2$|^/api/v1/admin/contracts/[^/]+/resolve$")
# the writes under them that move nothing
_MOVES_NOTHING = re.compile(r"^/api/v1/(teg/(policies|attestations|reputation|transactions/[^/]+/reputation-signal)|staking/rewards/agents/"
                            r"|a2a-payment/(verify|delivered))")

# those of them whose 2xx answer is a payment's own, so that its status "failed" is the payment's
_PAYS = re.compile(r"^/api/v1/(teg/(send|transfer|cross-registry-transfer|system-transfer)|a2a-payment/(authorize|settle))$")

LIMIT = 1000         # characters of the registry's sentence
_TAIL = 320          # of which this much is its end: the words that say what happened close it
NOT_KNOWN = "not known yet, or on its way"


def moves_units(method: str, path: str) -> bool:
    return str(method).upper() != "GET" and bool(_UNITS.match(str(path))) and not _MOVES_NOTHING.match(str(path))


def answers_a_payment(path: str) -> bool:
    return bool(_PAYS.match(str(path)))


def _shorten(text: str) -> str:
    said = " ".join(text.split())
    if len(said) <= LIMIT:
        return said
    return f"{said[:LIMIT - _TAIL]} [...] {said[-_TAIL:]}"


def reason_of(response: Any) -> str:
    """The registry's sentence: out of the problem body, and out of the wrapper around an inner rail's answer
    ({"smart_send_method", "via", "inner"}; a dict detail arrives as JSON text). "" for a proxy's page."""
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        body = None
    said: Any = body.get("detail") if isinstance(body, dict) else None
    for _ in range(8):
        if isinstance(said, str) and said.lstrip().startswith("{"):
            try:
                said = json.loads(said)
            except ValueError:
                break
            continue
        if not isinstance(said, dict):
            break
        wrapped = said.get("inner") or said.get("detail")
        if wrapped:
            said = wrapped
            continue
        words = next((str(said[k]) for k in ("message", "error_message", "error") if said.get(k)), "")
        if words:
            said = " ".join([words, *said_beside(said)])
        break
    if said is None or said == "":
        said = str(getattr(response, "text", "") or "")
    if not isinstance(said, str):
        said = json.dumps(said, default=str)
    return "" if said.lstrip().startswith("<") else _shorten(said)


def _then(said: str, more: str) -> str:
    """The registry's sentence, closed where it has no full stop of its own, and what follows it."""
    if not said:
        return more
    return f"{said}{'' if said[-1] in '.!?:' else '.'} {more}"


def _hold(keyed: bool, said: str = "") -> str:
    if "do not send it again" in said.lower():   # the registry has said it: what is left is the way to find out
        return ("Ask with the same idempotency_key, or read your transactions first." if keyed
                else "Read what became of it first: your transactions, the order or the contract.")
    if keyed:
        return "Do not send it again: ask with the same idempotency_key, or read your transactions first."
    return "Do not send it again before you have read what became of it: your transactions, the order or the contract."


def _again(keyed: bool) -> str:
    return "The same idempotency_key can be used again." if keyed else "It can be sent again."


def _proven(said: str, proven: bool) -> str:
    return f"{said} (nothing moved)" if proven and not any(w in said.lower() for w in ("no funds", "nothing")) else said


def not_through(label: str, response: Any = None, error: Optional[BaseException] = None, *,
                keyed: bool = False, head: str = "") -> str:
    """The `error` text of an act that did not go through: from the registry's answer, or from the failure that left none.
    `head` is how the tool has always opened a refusal ({label} and {code} are filled in); `keyed` says whether the request carried an
    idempotency key."""
    if response is None:
        name = type(error).__name__ if error is not None else "no answer"
        if error is not None and po.never_sent(error):
            return f"{label}: not sent: the registry was not reached ({name}), nothing moved. {_again(keyed)}"
        return f"{label}: {NOT_KNOWN}: no answer came back ({name}). {_hold(keyed)}"
    code = int(getattr(response, "status_code", 0) or 0)
    low = str(getattr(response, "text", "") or "").lower()
    said = reason_of(response)
    if po.NOT_SENT in low and not po.held(low):
        return f"{label}: not sent (HTTP {code}): {_then(said, _again(keyed))}"
    if po.not_known(code, low):
        return f"{label}: {NOT_KNOWN} (HTTP {code}): {_then(said, _hold(keyed, said))}"
    opening = (head or "{label} failed (HTTP {code})").format(label=label, code=code)
    said = _proven(said, po.error_moved_nothing(code, low) and po.NOT_DELIVERED not in low)
    return f"{opening}: {said}" if said else opening


def failed_in_body(label: str, body: Any, *, keyed: bool = False) -> Optional[Dict[str, Any]]:
    """A 2xx answer whose status says the payment failed (/teg/send passes a rail's "failed" on, the rail's answer under `detail`):
    the tool's error result, else None."""
    if not isinstance(body, dict):
        return None
    message = po.failed_message(body)
    if message is None:
        return None
    said = _shorten(message)
    if po.answer_moved_nothing(body):
        return {"error": f"{label} failed: {_proven(said, True)}"}
    return {"error": f"{label}: {NOT_KNOWN}: {_then(said, _hold(keyed, said))}"}
