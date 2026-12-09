"""The VDA 5050 source (V0683 83-PH, M2): one vehicle's `state` and `connection` messages from the broker its fleet
uses, each checked against VDA 5050 3.0.1's own schema and read into the words the proxy acts on.

    sources:
      vehicle:
        type: vda5050
        config:
          host: broker.plant.local
          protocol: "5"
          client_id: tp-proxy-agv-7               # the broker keeps this source's session under it
          vehicle: {manufacturer: acme, serial_number: agv-7}
          tls: {ca_file: ..., cert_file: ..., private_key: file:...}

It is the MQTT source (every setting of it, and its exactly-once reading of a broker) subscribed to
`<interface>/<major>/<manufacturer>/<serial_number>/state` and `.../connection` (interface `uagv` and major `v3` unless
named), taking the retained `connection` message a broker sends at subscription. Each record's payload carries, beside
the MQTT source's fields, `vda5050`: what theprotocol.proxy.vda5050.derive reads in the message (the machine's state
word for the park loop, an order finished, the FATAL errors, the connection state, or a refusal with its reason). The
source never acts on a vehicle and never writes to it: the proxy observes, and asks through the fleet's own topics only
where the spec maps it so (the mqtt sink's topics, each with its pinned schema).

A park action the vehicle finished stays in its state until the fleet clears it; once the vehicle drives or holds a
route again after it, the source keeps its id as history (in its state, the newest 64), so a later idle vehicle does not
read as parked by an old request.

A message is never dropped for what it says: one the schema refuses is a record whose `vda5050.kind` is `refused`, so a
mapping can put it into the evidence.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from ..plugins import PluginError
from .. import vda5050 as V
from .mqtt import MqttSource, _Taken, check_filter

_LEVEL_FORBIDDEN = ("/", "+", "#", "\0")


def _level(value: Any, what: str) -> str:
    v = str(value or "")
    if not v or any(ch in v for ch in _LEVEL_FORBIDDEN) or v.startswith("$"):
        raise PluginError(f"vda5050: {what} is one whole topic level (no /, +, # or NUL, not starting with $)")
    return v


class Vda5050Source(MqttSource):
    """One vehicle's VDA 5050 `state` and `connection` messages, read into the proxy's words."""

    name = "vda5050"
    description = ("One vehicle's VDA 5050 3.0.1 state and connection messages (an MQTT broker), each checked against "
                   "the protocol's own schema and read as the machine's state, an order finished, a FATAL error or the "
                   "connection")
    config_schema: Mapping[str, Any] = {
        **MqttSource.config_schema,
        "required": ["host", "client_id", "vehicle"],
        "properties": {
            **{k: v for k, v in MqttSource.config_schema["properties"].items() if k not in ("topics", "retained")},
            "vehicle": {"type": "object", "required": ["manufacturer", "serial_number"], "additionalProperties": False,
                        "properties": {"manufacturer": {"type": "string", "minLength": 1},
                                       "serial_number": {"type": "string", "minLength": 1}},
                        "description": "The one vehicle this source reads (the proxy's agent is this machine)."},
            "interface": {"type": "string", "minLength": 1, "default": "uagv",
                          "description": "The topic's first level (VDA 5050: uagv)."},
            "major": {"type": "string", "minLength": 1, "default": "v3",
                      "description": "The topic's second level, the protocol's major version."},
            "park_prefix": {"type": "string", "minLength": 1, "maxLength": 40, "default": V.PARK_PREFIX,
                            "description": "The actionId prefix of the proxy's own park requests."},
        },
    }

    def __init__(self, config: Mapping[str, Any], ctx: Any) -> None:
        c = dict(config or {})
        vehicle = c.get("vehicle")
        if not isinstance(vehicle, Mapping):
            raise PluginError("vda5050: vehicle names the one vehicle: {manufacturer, serial_number}")
        if "topics" in c or "retained" in c:
            raise PluginError("vda5050: the source names its own topics (the vehicle's state and connection) and takes "
                              "the retained connection message: set vehicle, interface and major instead")
        base = "/".join((_level(c.get("interface") or "uagv", "interface"), _level(c.get("major") or "v3", "major"),
                         _level(vehicle.get("manufacturer"), "vehicle.manufacturer"),
                         _level(vehicle.get("serial_number"), "vehicle.serial_number")))
        self._vda_prefix = str(c.get("park_prefix") or V.PARK_PREFIX)
        self._vda_history: Optional[List[str]] = None     # the park actions that are history (read at the first message)
        topics = [f"{base}/state", f"{base}/connection"]
        for t in topics:
            check_filter(t)
        super().__init__({**c, "topics": topics, "retained": "take", "format": "json"}, ctx)
        self._vda_base = base
        V.schema("state")
        V.schema("connection")

    _HISTORY_KEY = "vda5050.park_history"
    _HISTORY_KEPT = 64

    async def _take(self, d: Any, gen: int, epoch: int) -> Optional[_Taken]:
        taken = await super()._take(d, gen, epoch)
        if taken is None:
            return None
        payload: Dict[str, Any] = taken.record.payload
        if self._vda_history is None:
            self._vda_history = [str(x) for x in (await self.ctx.state.get(self._HISTORY_KEY, None) or [])]
        derived = V.derive(payload["levels"], payload.get("data"), prefix=self._vda_prefix, history=self._vda_history)
        payload["vda5050"] = derived
        if derived.get("kind") == "state":
            done = V.retired_park(payload["data"], prefix=self._vda_prefix, history=self._vda_history)
            if done is not None:
                self._vda_history = (self._vda_history + [done])[-self._HISTORY_KEPT:]
                await self.ctx.state.set(self._HISTORY_KEY, list(self._vda_history))
        return taken
