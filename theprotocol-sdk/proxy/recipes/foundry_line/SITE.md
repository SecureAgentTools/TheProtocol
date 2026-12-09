# FOUNDRY_LINE on a plant: what a site sets before it runs

The recipe's README is the short form (what the console shows); this page is the long one.

A plant's transport vehicle (an AGV or AMR) works a contract milestone by milestone, and the money moves only for
work the vehicle reports done:

1. The client's escrow is in place (`contract.agreed`): the proxy releases the first segment of the route to the
   vehicle, as a VDA 5050 `order` (a new order, `orderUpdateId` 0, starting on the node the vehicle stands on).
2. The vehicle drives it. When no released node or edge is left and each of the order's actions finished, the proxy
   delivers the milestone's evidence (the vehicle, the last node, the time): once, however many `state` messages show
   the finished order (the mapping's `key` is the vehicle, the order and its update).
3. The client pays the milestone (`contract.milestone_released`): the proxy releases the next segment, an update of
   the same order from the decision point (its first node is the last released node, with the same `sequenceId`).

The vehicle never holds more released route than the money in escrow covers. If the vehicle reports an error of level
FATAL, loses its link to the broker (its Last Will, `CONNECTION_BROKEN`), goes offline, or sends a message the
protocol's own schema refuses, that goes into the signed evidence at once.

While the registry says the machine must come to rest (its agent suspended, a permit naming it revoked), no new route
is released and the park loop sends the vehicle a park request: a fresh one each time, its `actionId`
`tp-park-<the request's id>`, until the vehicle reads parked. The request is advisory; the vehicle's controller decides
how it comes to rest, and the emergency stop is never involved. It is the instant action the site names for "finish
the route you were released, then stand": `safePark` here, which the fake fleet carries out (VDA 5050 6.2.3 lets a
manufacturer define an action no predefined one covers). The vehicle never stops on an edge for it: it reaches the end
of its route, reports the action FINISHED and stands, and that reads parked. Not `cancelOrder`, which stops a vehicle as
soon as possible, on an edge if need be. Nothing is ever sent to resume: the next order does that, after the hold is
lifted.

The `vda5050` source also reads the protocol's own actions as an answer to a park request, if a site names one of
them: `startPause` reads parked once FINISHED with the vehicle paused; `cancelOrder` once FINISHED with the vehicle
standing with no route, or FAILED with the error `NO_ORDER_TO_CANCEL` on an idle vehicle (nothing was moving).

## The pieces

| piece | what it is |
|---|---|
| `proxy.yaml` | the spec: the `vda5050` source, TheProtocol's events, the `milestone_evidence` action, the `mqtt` sink with two topics (`order` on the record lane, `instantActions` on the control lane), the evidence, the park loop |
| `schemas/` | VDA 5050 3.0.1's `order` and `instantActions` schemas (github.com/VDA5050/VDA5050, tag 3.0.1, the folder json_schemas), byte for byte, under their MIT licence (`schemas/LICENSE.txt`); the spec pins each by SHA-256 |
| `fake/fake_fleet.py` | vehicles that speak VDA 5050 3.0.1, for trying the recipe without a plant |

The `vda5050` source checks every `state` and `connection` message against the protocol's schemas, which ship inside
the SDK, pinned (`theprotocol.proxy.vda5050`). The `mqtt` sink fills each message's `headerId` (one counter per topic,
from 0 with each run) and `timestamp` (`stamp: {counter: headerId, time: timestamp}`) and checks it against its pinned
schema before it reaches the broker.

## Before it runs

- **The route.** The two release mappings carry the plant's route, one segment per milestone (`dock`, `press-1`,
  `press-2`, then `qa` and `store` here). Write yours: node and edge ids, `sequenceId` even for nodes and odd for edges,
  each segment starting on the node the previous one ended on. `milestone-done` maps `orderUpdateId` 0 to milestone 1,
  1 to milestone 2; extend both maps with your milestones.
- **The machine's agent.** Replace `did:theprotocol:your-registry:your-machine-agent` with the DID of the agent the
  proxy runs as (the provider of the contracts it works): a contract for another provider releases nothing.
- **The receiver.** Register the `events` source's URL as a webhook in the console (Developer, Webhooks) for the three
  events it names, and give its secret to the spec by reference (`TP_WEBHOOK_SECRET`). The URL must reach the receiver:
  the registry turns a webhook off after ten failed deliveries in a row (Developer, Webhooks shows it and turns it on).
- **Fast data.** `vehicle-state` keeps the vehicle's raw state messages in the proxy's state file (the ring: at most
  100,000 or a day's, oldest dropped first) and sends one summary a minute and one per change. Lower `ring.rows` on a
  small disk; `tp-proxy status` shows the ring's rows and drops.
- **The evidence.** `evidence.record` writes every refusal (a webhook body not signed with the secret, the registry
  refusing an act, a dead letter, a control message dropped, a breaker trip, a route the weights check held back) and
  the spec's SHA-256 at each start, beside the deliveries. Keep the evidence on a disk with room: under `min_free_mb`
  (16 by default) free, or when its folder cannot be written, no new route is released and `/health` says degraded
  (`evidence.down` names why); the proxy goes on reading the vehicle, and a park request still goes.
- **Certified weights.** Where a permit certifies a model (its `certified_weights_sha256`), uncomment `dispatch` on
  both release mappings with that hash: a route goes only to a vehicle whose `state` reports those weights
  (`information` of type `tp.weights_sha256`); any other report, or none, puts the route in the dead letters and a
  `proxy.dispatch_refused` line in the evidence. A reported hash is the vehicle's word, not an attestation.
- **The broker.** Use TLS with a client certificate per client, and an access list that lets each client do only its
  part. With mosquitto (`use_identity_as_username true`, so a certificate's CN is the user):

  ```
  # the proxy (its certificate's CN: tp-proxy-foundry)
  user tp-proxy-foundry
  topic read uagv/v3/acme/agv-7/state
  topic read uagv/v3/acme/agv-7/connection
  topic write uagv/v3/acme/agv-7/order
  topic write uagv/v3/acme/agv-7/instantActions

  # the vehicle (CN: agv-7)
  user agv-7
  topic write uagv/v3/acme/agv-7/state
  topic write uagv/v3/acme/agv-7/connection
  topic read uagv/v3/acme/agv-7/order
  topic read uagv/v3/acme/agv-7/instantActions
  ```

  Uncomment `tls` in the source and the sink and name the files.

## Who is the master control

In VDA 5050 one master control sends a vehicle its orders, and a second publisher of `order` would fight it. In this
recipe the proxy is the master (the fake fleet has no other). Where a fleet manager is the master, the proxy only
observes: drop the two release mappings and the park section, read `state` and `connection` as here, and ask the fleet
manager for orders and a hold through its own interface.

## Trying it with the fake fleet

```
mosquitto -c your-broker.conf
python3 fake/fake_fleet.py --host localhost --port 1883 --manufacturer acme --serial agv-7
tp-proxy run proxy.yaml
```

The fake takes commands on its standard input, one per line: `fault agv-7 FATAL driveFault`, `clear agv-7`,
`lose agv-7` (the link drops without a goodbye; the broker sends the Last Will), `hash agv-7 weights <sha256>`
(reported in `information`, kept in the evidence), `quit` (each vehicle says OFFLINE first).
