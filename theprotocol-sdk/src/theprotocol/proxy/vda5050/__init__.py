"""VDA 5050 3.0.1 for the proxy (V0683 83-PH, M2): the official JSON schemas, pinned, and what a vehicle's `state` and
`connection` messages say in the words the proxy acts on.

The schemas in `schemas/` are VDA 5050's own (github.com/VDA5050/VDA5050, tag 3.0.1, commit 903a7ef7962d, the folder
json_schemas), under the MIT licence in `schemas/LICENSE.txt`, byte for byte; SCHEMA_SHA256 pins each file, so a
changed file is refused when it is loaded.

derive(levels, data) reads one message of a vehicle's topic `<interface>/<major>/<manufacturer>/<serialNumber>/<topic>`:

* `connection`: {kind: connection, vehicle, connection_state, at}, and for OFFLINE, CONNECTION_BROKEN and HIBERNATING
  the machine's state `offline` (ONLINE says nothing of the machine: its next `state` message does).
* `state`: {kind: state, vehicle, machine, motion, order_finished?, fatal?}.
  - machine: {state, read_at, order, answer?, answer_for?}, the state word the proxy's park loop reads:
    park_requested while the newest park instant action (its actionId starts with the park prefix, `tp-park-` by
    default) is not done; parked when it is done and the vehicle is not driving and (for cancelOrder, or any action
    but startPause) holds no nodes or edges, or (for startPause) is paused; working while it drives, holds nodes or
    edges, or runs an order action; idle otherwise (VDA 5050's idle: no node or edge states and every action FINISHED
    or FAILED). A cancelOrder the vehicle refused because it had no order to cancel (FAILED, with the error
    NO_ORDER_TO_CANCEL naming the action) leaves it idle with nothing to stop: that reads parked too. answer:
    acknowledged once the park action is INITIALIZING, RUNNING or done, declined when it FAILED otherwise; answer_for
    the park request's own id (the actionId after the prefix). A vehicle keeps its instant actions' states until the
    fleet clears them, so a park action it finished is history once the vehicle works again after it: the source keeps
    those ids (`history`, see retired_park) and the state reads past them.
  - motion: {last_node, driving, paused, charge}: the vehicle's fast data (its last node, whether it drives or is
    paused, its battery's state of charge in percent), what a mapping's summarizer keeps one summary a window of
    (V0683 83-PH); null where the vehicle did not say.
  - order_finished: an order is finished when it has an id, no node or edge states are left, and each of its actions
    FINISHED (none FAILED): {id, order_id, order_update_id, last_node_id, at}, `id` naming the vehicle, the order and
    its update, so a mapping keyed on it delivers one finish however many state messages show it.
  - fatal: the errors of level FATAL, each {error_type, references, description}.
  - hashes: what the vehicle reports of its software and its model weights ({software, weights}, each a sha256), from
    its `information` entries of type tp.software_sha256 and tp.weights_sha256 (information is for display in VDA
    5050: the proxy keeps it as evidence and acts on nothing in it).
* a message its topic's schema refuses, or that is not a JSON object: {kind: refused, topic, why}; any other topic:
  {kind: other, topic}.

The vehicle is {manufacturer, serial_number}, from the topic's levels.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence

VERSION = "3.0.1"
SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
SCHEMA_SHA256 = {
    "state": "add8c1652e68a92b7cf90cc4b80e6345a2da0a4a21cb87b8456c364cd98e81da",
    "connection": "a9910c66c786de2cfc175a17db614cef2700e68d9cf7efc45a29abf96b9caea3",
    "order": "c7a042e69d2c0f1d0bd2f9b99725dc3ee319d061a82dea728cf003df4822ea16",
    "instantActions": "f2c47de974ae9f829f824b561d22d317473a2b80abca8150b2173301ee1426e8",
}
PARK_PREFIX = "tp-park-"
ACTION_DONE = ("FINISHED", "FAILED")
ACTION_ACCEPTED = ("INITIALIZING", "RUNNING", "FINISHED")
OFFLINE = ("OFFLINE", "CONNECTION_BROKEN", "HIBERNATING")
NO_ORDER_TO_CANCEL = "NO_ORDER_TO_CANCEL"
HASH_TYPES = {"tp.software_sha256": "software", "tp.weights_sha256": "weights"}


class SchemaError(ValueError):
    """A schema file is not the pinned one."""


def schema_path(topic: str) -> Path:
    return SCHEMA_DIR / f"{topic}.schema"


@lru_cache(maxsize=None)
def schema(topic: str) -> Dict[str, Any]:
    """The pinned schema of `topic` (state, connection, order, instantActions); SchemaError for another file."""
    want = SCHEMA_SHA256.get(topic)
    if want is None:
        raise SchemaError(f"vda5050: no pinned schema for the topic {topic!r}")
    raw = schema_path(topic).read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != want:
        raise SchemaError(f"vda5050: {schema_path(topic).name} is not the pinned file (sha256 {got}, pinned {want})")
    return json.loads(raw)


@lru_cache(maxsize=None)
def validator(topic: str) -> Any:
    try:
        from jsonschema import Draft202012Validator
    except ImportError as e:  # pragma: no cover - jsonschema comes with the proxy extra
        raise SchemaError("vda5050: the schemas are checked with jsonschema (pip install 'theprotocol-sdk[proxy]')") from e
    return Draft202012Validator(schema(topic))


def problems(topic: str, doc: Any) -> List[str]:
    """What the topic's pinned schema refuses in `doc`, first by path (an empty list when it keeps it)."""
    errors = sorted(validator(topic).iter_errors(doc), key=lambda e: list(e.absolute_path))
    out = []
    for e in errors:
        where = "$" + "".join(f"[{p!r}]" if isinstance(p, int) else f".{p}" for p in e.absolute_path)
        out.append(f"{where}: {str(e.message)[:200]}")
    return out


def _vehicle(levels: Sequence[str]) -> Dict[str, str]:
    return {"manufacturer": levels[2], "serial_number": levels[3]}


def _park_action(states: Any, prefix: str, history: Collection[str] = ()) -> Optional[Mapping[str, Any]]:
    """The newest park instant action the vehicle reports: the last one in its list whose actionId has the prefix and
    is not history."""
    found = None
    for a in states if isinstance(states, list) else []:
        if (isinstance(a, Mapping) and str(a.get("actionId") or "").startswith(prefix)
                and str(a.get("actionId")) not in history):
            found = a
    return found


def _busy(data: Mapping[str, Any]) -> bool:
    """The vehicle drives or holds a route."""
    return data.get("driving") is True or bool(data.get("nodeStates")) or bool(data.get("edgeStates"))


def retired_park(data: Mapping[str, Any], *, prefix: str = PARK_PREFIX, history: Collection[str] = ()) -> Optional[str]:
    """The actionId of the newest park action that this `state` message makes history (it is done and the vehicle
    drives or holds a route again), or None."""
    park = _park_action(data.get("instantActionStates"), prefix, history)
    if park is not None and park.get("actionStatus") in ACTION_DONE and _busy(data):
        return str(park.get("actionId"))
    return None


def _no_order_to_cancel(errors: Any, action_id: str) -> bool:
    for e in errors if isinstance(errors, list) else []:
        if not isinstance(e, Mapping) or e.get("errorType") != NO_ORDER_TO_CANCEL:
            continue
        for r in e.get("errorReferences") or []:
            if isinstance(r, Mapping) and r.get("referenceValue") == action_id:
                return True
    return False


def machine(data: Mapping[str, Any], *, prefix: str = PARK_PREFIX, history: Collection[str] = ()) -> Dict[str, Any]:
    """The machine's state word and the park request's answer, from one `state` message (see the module)."""
    driving = data.get("driving") is True
    holds_route = bool(data.get("nodeStates")) or bool(data.get("edgeStates"))
    order_running = any(isinstance(a, Mapping) and a.get("actionStatus") not in ACTION_DONE
                        for a in data.get("actionStates") or [])
    out: Dict[str, Any] = {"read_at": data.get("timestamp"), "order": data.get("orderId") or None}
    park = _park_action(data.get("instantActionStates"), prefix, history)
    state = None
    if park is not None:
        status, kind, aid = park.get("actionStatus"), park.get("actionType"), str(park.get("actionId"))
        out["answer_for"] = aid[len(prefix):]
        nothing_to_cancel = (status == "FAILED" and kind == "cancelOrder"
                             and _no_order_to_cancel(data.get("errors"), aid))
        if status in ACTION_ACCEPTED or nothing_to_cancel:
            out["answer"] = "acknowledged"
        elif status == "FAILED":
            out["answer"] = "declined"
        if status not in ACTION_DONE:
            state = "park_requested"
        elif (status == "FINISHED" or nothing_to_cancel) and not driving:
            if kind == "startPause":
                state = "parked" if data.get("paused") is True else None
            elif not holds_route:
                state = "parked"
    if state is None:
        state = "working" if (driving or holds_route or order_running) else "idle"
    out["state"] = state
    return out


def order_finished(levels: Sequence[str], data: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    order_id = data.get("orderId")
    if not order_id or data.get("nodeStates") or data.get("edgeStates") or data.get("driving") is True:
        return None
    actions = [a for a in data.get("actionStates") or [] if isinstance(a, Mapping)]
    if any(a.get("actionStatus") != "FINISHED" for a in actions):
        return None
    update = data.get("orderUpdateId")
    return {"id": f"{levels[2]}/{levels[3]}/{order_id}/{update}", "order_id": order_id, "order_update_id": update,
            "last_node_id": data.get("lastNodeId"), "at": data.get("timestamp")}


def fatal(data: Mapping[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for e in data.get("errors") or []:
        if isinstance(e, Mapping) and e.get("errorLevel") == "FATAL":
            out.append({"error_type": e.get("errorType"), "references": list(e.get("errorReferences") or []),
                        "description": e.get("errorDescription")})
    return out


def hashes(data: Mapping[str, Any]) -> Dict[str, str]:
    out = {}
    for i in data.get("information") or []:
        if isinstance(i, Mapping) and i.get("infoType") in HASH_TYPES:
            out[HASH_TYPES[i["infoType"]]] = str(i.get("infoDescriptor") or "")
    return out


def derive(levels: Sequence[str], data: Any, *, prefix: str = PARK_PREFIX,
           history: Collection[str] = ()) -> Dict[str, Any]:
    """What one message of a vehicle's topic says (see the module); `levels` are the topic's levels."""
    topic = levels[4] if len(levels) == 5 else "/".join(levels)
    if len(levels) != 5 or topic not in ("state", "connection"):
        return {"kind": "other", "topic": topic}
    if not isinstance(data, Mapping):
        return {"kind": "refused", "topic": topic, "why": "the message is not a JSON object"}
    found = problems(topic, data)
    if found:
        return {"kind": "refused", "topic": topic,
                "why": found[0] + (f" (and {len(found) - 1} more)" if len(found) > 1 else "")}
    vehicle = _vehicle(levels)
    if (data.get("manufacturer"), data.get("serialNumber")) != (vehicle["manufacturer"], vehicle["serial_number"]):
        return {"kind": "refused", "topic": topic, "why": "the message names another vehicle than its topic"}
    if topic == "connection":
        out = {"kind": "connection", "vehicle": vehicle, "connection_state": data["connectionState"],
               "at": data.get("timestamp")}
        if data["connectionState"] in OFFLINE:
            out["machine"] = {"state": "offline", "read_at": data.get("timestamp"), "order": None}
        return out
    power = data.get("powerSupply") if isinstance(data.get("powerSupply"), Mapping) else {}
    charge = power.get("stateOfCharge")
    out = {"kind": "state", "vehicle": vehicle, "machine": machine(data, prefix=prefix, history=history),
           "motion": {"last_node": data.get("lastNodeId") or None, "driving": data.get("driving") is True,
                      "paused": data.get("paused") is True,
                      "charge": charge if isinstance(charge, (int, float)) and not isinstance(charge, bool) else None}}
    done = order_finished(levels, data)
    if done is not None:
        out["order_finished"] = done
    errors = fatal(data)
    if errors:
        out["fatal"] = errors
    reported = hashes(data)
    if reported:
        out["hashes"] = reported
    return out
