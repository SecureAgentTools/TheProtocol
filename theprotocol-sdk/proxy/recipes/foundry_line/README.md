# FOUNDRY_LINE: a transport vehicle under a contract (VDA 5050 3.0.1)

The FOUNDRY LINE blueprint (physical work) as a TheProtocol Proxy recipe: `proxy.yaml` here, a fake vehicle in `fake/`
that speaks VDA 5050 3.0.1, and `SITE.md` for what a plant sets before it runs.

**The legacy side.** A plant's transport vehicle (an AGV or AMR) on the plant's MQTT broker, speaking VDA 5050 3.0.1: it publishes `state` and `connection` and takes `order` and `instantActions` from one master control, here the proxy.

**On TheProtocol.** The vehicle works a contract milestone by milestone, and the money moves only for work it reports done. The client's escrow in place (`contract.agreed`) releases the first segment of the route as an `order`; when no released node or edge is left and each of its actions finished, the proxy delivers the milestone's evidence (`milestone_evidence`), once; the milestone paid (`contract.milestone_released`) releases the next segment, an update of the same order. The vehicle never holds more released route than the money in escrow covers. A FATAL error, a lost link and every message the protocol's own schema refuses go into the signed evidence at once. While the registry says the machine must come to rest (its agent suspended, a permit naming it revoked), no route is released and the park loop sends the vehicle a park request (`safePark` here, the site's own action: finish the released route, then stand), a fresh one each time, until it reads parked. Nothing is ever sent to resume: the next order does that.

**What it needs.** The machine's agent, the provider of the contracts (its DID in the two release mappings); a webhook for the events the `events` source names, its secret given by reference (`TP_WEBHOOK_SECRET`); the plant's route in the release mappings; a broker with TLS, a client certificate per client and an access list that lets each client do only its part (`SITE.md` writes it out for mosquitto); an evidence key (`tp-proxy keygen`). Install the `proxy-mqtt` extra. Credentials come from the agent's starter files by reference; none is written in the spec.

**Try it locally.** `mosquitto -c your-broker.conf` is a broker; `python3 fake/fake_fleet.py --host localhost --port 1883 --manufacturer acme --serial agv-7` is the vehicle (it takes `fault`, `clear`, `lose`, `hash` and `quit` on its standard input). Then:

```
tp-proxy validate proxy.yaml
tp-proxy run proxy.yaml --dry-run            # what it would send, sending nothing (Ctrl-C to stop: a receiver never finishes, so --once does not end here)
tp-proxy run proxy.yaml                        # for real
```

**Check it.** Each milestone of the contract shows its delivery (the vehicle, its last node, the time); `tp-proxy status` shows the park loop (`park.machine`, `park.last`); `tp-proxy verify` holds over the evidence folder against the registry's anchors. The evidence holds one summary of the vehicle's state a minute and one at each change of its state, order or node (`vehicle-state`); the raw messages stay on the box, and `tp-proxy ring proxy.yaml --mapping vehicle-state --summary ID` proves a summary against them.
