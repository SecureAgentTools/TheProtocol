# TheProtocol Proxy

A small process beside a legacy system that gives the system an agent identity on TheProtocol and translates in both
directions. It runs where the system runs (on premises, a VM, a Raspberry Pi), dials out only (unless you turn on its
webhook receiver), and sends only what its mapping names. The legacy system stays the operational truth; the ledger
becomes the shared record.

```
legacy system ──source──▶ [ mapping ] ──action──▶ TheProtocol      (inbound: attest, ask, pay, deliver)
legacy system ◀──sink──── [ mapping ] ◀──events── TheProtocol      (outbound: evidence, settlement, cards)
                  durable outbox · exactly-once keys · dry-run · replay · metrics
```

## Start

The proxy is an agent: create one in the console (Agent Forge's starter) and download it. The download's `.env` names
the agent and its registry; its `.env.secret` holds the agent's credentials.

```
pip install "theprotocol-sdk[proxy]"
tp-proxy init --from ./my-agent        # writes ./my-agent/proxy.yaml, then asks the registry about the agent
tp-proxy validate my-agent/proxy.yaml
tp-proxy run my-agent/proxy.yaml --dry-run    # maps and prints what it would send; sends nothing
tp-proxy run my-agent/proxy.yaml
```

`init` reports what the registry says: whether the credentials work, the agent's card, its bond, and the permissions
the spec's actions need. The attestation action needs `reputation.signal`; the owner grants the `attestor` role, which
carries that and nothing else.

## The spec

One file per proxy (`proxy.yaml`; see `proxy.example.yaml`): its sources, mappings, actions, sinks and limits. A secret
is never written in it. Where the spec holds a credential it takes a reference: `env:NAME`, `file:/path` or
`file:/path#KEY` (one key of the file: a JSON object's key, or one line of a dotenv file such as the starter's `.env.secret`;
the file's own form decides). A literal secret is refused at load,
with its path.

## What the core guarantees

- **Exactly once.** Each record's key is a hash of the source, the record's id, the mapping's name and its version. A
  record read twice is kept once. A record is in the outbox (SQLite, WAL) before its source's cursor moves. Every call
  carries the key as its `Idempotency-Key`, so a call whose answer was lost is sent again with the same key and the
  registry answers it as a repeat.
- **Dead letters and replay.** A refusal (an answer a retry will not change) moves the record to the dead letters with
  the registry's answer. `tp-proxy dead` lists them; `tp-proxy replay --all` (or `--mapping M`, `--key K`) sends them
  again after a fix. A record its mapping cannot map is dead from the start, and a replay maps it with the fixed spec.
  `tp-proxy run --replay SOURCE=POINT` makes a source read again from a point it understands.
- **A breaker per mapping.** Repeated refusals stop a mapping until `tp-proxy resume MAPPING`, and `tp-proxy status`
  says why. Repeated transient failures (the registry down) cool it down, and it tries again by itself.
- **Limits.** Each action and sink has a calls-per-minute limit (`limits: {per_minute: N}`). `tp-proxy pause [MAPPING]`
  stops sending while records are still taken in.
- **Run it like a service.** `/health` and `/metrics` (Prometheus) on `service.listen`, JSON logs with no secret in
  them, and an optional IRONHAND mTLS identity (`identity.mtls.enabled`), renewed before it expires.
- **An outbox that does not grow for years.** `outbox: {prune_done_after_s: 2592000}` deletes delivered rows older than
  that age (at start, then every `prune_every_s`, an hour by default; `tp_proxy_outbox_pruned_total` counts them). Rows
  still waiting and dead letters are never pruned. A pruned key is forgotten, so choose an age longer than any source
  can hand the same record back; without `outbox` nothing is pruned.
- **Fast data stays on the box.** A mapping from a high-rate source names `summarize`: a window (`window_s`) and/or a
  change filter (`change: {field: deadband}`) over the fields it tracks (`fields: {name: $.path}`). Its raw messages go
  to the ring, a table of the proxy's own file capped in rows and age (`ring: {rows, age_s}`, 100,000 and a day by
  default, oldest dropped first and counted), never to the outbox; the mapping sends one record per window and one at
  once when a change field moves past its deadband: `{payload: {summary: {from, to, count, first, last, min, max, root,
  why}}}`, `root` the RFC 6962 Merkle root over the window's message hashes. `tp-proxy ring proxy.yaml --mapping M
  --summary ID` reads a window back from the ring and proves it against its root.
- **Fields about people are named.** Only the fields a mapping names leave the box. A field that identifies a person
  (a badge, a name, a face crop, a voice) is marked with the purpose it leaves for, `personal: {by: "who signed the
  hand-over, for the shift record"}` beside the mapping's `fields`; a mark without a purpose, or naming no field, is
  refused at load. `tp-proxy personal proxy.yaml` lists every marked field with what it reads and why, for the site to
  show its works council or data protection officer.
- **The evidence records what the proxy refused.** `evidence: {sink: <an evidence sink>, record: [...]}` names the
  classes written beside the deliveries mapped to it: `source_refused` (a webhook body not signed with its secret or
  not readable, named by its SHA-256, never its content; an MQTT message on a topic no filter names),
  `registry_refused`, `dead_letter`, `control_dropped`, `breaker`, `dispatch_refused` and `spec` (the spec file's
  SHA-256 at each start). `record` always holds `delivered`; a class writes at most 120 lines a minute (the next line
  says how many were not). A spec without `evidence` writes the deliveries alone, as before.
- **No evidence, no new work.** While the evidence sink cannot be written (its folder, or fewer than `min_free_mb`
  free, 16 by default), every mapping waits, `/health` says `degraded` with `evidence.down`, and
  `tp_proxy_evidence_ok` reads 0. The sources are still read, and a park request still goes; the work goes out again
  once a check passes (`evidence.hold_work: false` reports without holding).
- **Work only to the certified model.** A mapping names `dispatch: {weights_sha256, reported: {source, path}}`: a row
  goes only once the source's newest record reports those weights at `path` (the vda5050 source reports
  `hashes.weights`); otherwise the row goes to the dead letters and a `dispatch_refused` line to the evidence. A
  reported hash is the machine's word, not an attestation.

## In a container

```
docker compose up -d                   # compose.yaml: proxy.yaml, and the starter's .env and .env.secret beside it
docker compose exec proxy tp-proxy status
```

The image is built for amd64 and arm64 from `theprotocol-sdk/`:
`docker buildx build --platform linux/amd64,linux/arm64 -f proxy/Dockerfile -t theprotocol-proxy:dev .`

## Connectors

Sources, actions and sinks are plugins (Python entry points in the groups `theprotocol.proxy.sources`,
`theprotocol.proxy.actions` and `theprotocol.proxy.sinks`). The interface and its rules are in
`theprotocol.proxy.plugins`, and every plugin passes the contract tests in `theprotocol.proxy.testing`. The built-ins:

| kind | type | what it does |
|---|---|---|
| source | `webhook` | an HTTP receiver for anything that can POST JSON (HMAC-signed; 202 once the record is kept) |
| source | `theprotocol_events` | the registry's webhooks: TheProtocol's events, each delivery's signature checked |
| source | `a2a` | paid A2A work (`message/send`) for the machine, taken only while it can do it (extra `proxy-inbound`) |
| action | `attestation` | one signed fact per record (needs `reputation.signal`: the `attestor` role) |
| action | `a2a_task` | a task to a named agent (A2A `message/send`), free agents only |
| action | `payment` | a payment authorization and its settle, only under a Cockpit mandate |
| action | `milestone_evidence` | a contract milestone delivered with the record as its evidence |
| action | `chat_message` | a message or a card into a chat thread or room |
| sink | `webhook` | each event POSTed to a system's API, the record's key as its `Idempotency-Key` |
| sink | `evidence` | hash-chained JSONL and a signed manifest (optionally mirrored to SFTP or S3) |
| sink | `journal` | accounting lines: a CSV journal, or an ISO 20022 camt.053 statement, per day |
| sink | `calendar` | an ICS calendar, one event per delivery |
| sink | `email_digest` | a digest mail of the events every interval |

## Paid work for a machine, taken only while it can do it

An `a2a` source takes A2A `message/send` requests that carry a payment token (`X-Payment-Token`) for the proxy's own
agent, and makes each paid request one record for a mapping (the machine's job). It needs `service.park`: the machine
reading the park loop keeps is how it knows whether the machine can do the work. The checks run in this order:

1. The machine. Ready means the proxy runs, the agent's registry does not hold it, no park is required, the evidence can
   be written (where work waits on it), the proxy is not paused, and the machine's last reading (at most
   `ready.max_age_s` old, 60 s by default) says idle or working, with its charge at `ready.min_charge` or above when one
   is set (map `charge` in `service.park.machine`), and no fatal error where one is mapped (`fault` in
   `service.park.machine`: a vehicle stopped on a drive fault still reads idle). While it is not ready the caller gets HTTP 503 with `Retry-After`
   (`ready.retry_after_s`) and "the machine is not available now"; the reason stays in the proxy's log and its
   `tp_proxy_inbound_total` counter. The payment token is not shown to the registry, so nothing is taken.
2. The payment, at the registry: issued for this agent, at least `min_amount`; a refused payment answers 402.
3. The work: one record, its id the payment's token id (with the message's parts, the caller, the amount and the
   contract; never the token itself), answered once it is in the outbox.

The same token again gets the first answer back and nothing new goes out, also after a restart: the proxy keeps the
SHA-256 of each token id it took in its state file. The receiver listens on a loopback address only; the site's TLS
front (a reverse proxy) stands before it. Install `theprotocol-sdk[proxy-inbound]`.

```yaml
sources:
  jobs:
    type: a2a
    config:
      listen: 127.0.0.1:8712
      path: /a2a
      min_amount: "2"
      ready: {max_age_s: 60, min_charge: 30, retry_after_s: 30}
```

An agent served by `create_a2a_router` gets the same order with `ready=`: a hook that answers whether the agent can take
work now, asked before the payment (see the SDK's README).

## Paying, only under a mandate

A `payment` action names a Cockpit mandate (`mandate: lm_...`) and its own limits (`max_amount`, optionally
`per_day`). It does not start unless the registry answers that the mandate underwrites this agent and covers payments,
the action's `max_amount` is at or under the mandate's `max_per_tx`, and the agent has an IRONKEY spend cap that sits
at or under the mandate's limits (its owner sets one in the console). Every authorization names the mandate
(`X-Liability-Mandate`), so the registry checks that mandate for the call, its standing consents and step-ups
included, wherever it runs. Authorize and settle carry the record's key: a payment is made once.

## A quantum backend

`pip install "theprotocol-sdk[proxy-quantum]"`, then `proxy/proxy.quantum.example.yaml`. OpenQASM 3 arrives
as an event, the circuit runs, the shots are metered as they run, and each finished job is reported with its
counts.

It is **asynchronous**, and that is not a simplification. A real QPU queues — the quantum card extension
carries `queue.status` and `estimated_wait_seconds` — so there is no "circuit in, counts out" call: the
`quantum_submit` sink submits, the `quantum_results` source reads what finished, and the `quantum_report`
action reports it. A job id is the stable record id, so the core's exactly-once keys cover the whole path
and a replayed event never re-runs paid work.

```
tp-proxy quantum-card proxy.quantum.example.yaml \
    --receipt-schema-version 1.0 --receipt-signing-algorithm Ed25519
```

generates the card's quantum workload extension **from the backend's own facts**, so a provider publishes a
card it did not type and cannot forget to update. It refuses rather than inventing: a stub cloud adapter
states no device facts, and a missing receipt block names the module those constants belong to.

**What the meter proves, and what it does not.** `accurateResourceUsagePolicy/v2.0.0` binds a reported shot
count to a committed meter log. Its own limits note says a verifier compares the commitment with one the
meter *published*, and the reason is worth knowing: a provider free to choose the logged units after seeing
its own report can always satisfy the tolerance rule. So the commitment is made when the work runs, and a
job that was never metered cannot be reported at all. The claim's `log_commitment` reads `NOT_COMPUTED`
until `nargo` and `bb` are installed — the pre-image is carried so a prover can compute it, and nothing is
written under the circuit's name that this recipe did not compute itself.

**Simulators, and your own hardware.** The built-in simulator is a small pure-python state-vector
simulator: it exists so the recipe runs with nothing installed, and it is not fast. There is deliberately
no accelerated-simulator extra, because an accelerated path that cannot be tested here is one we will not
claim; `kind` takes a `"module:Class"` path to your own `Backend` instead, and the `qpu` adapters are stubs
that refuse to run. The reader refuses a gate it does not implement by name, rather than running the
circuit approximately and returning counts that look like a result.

## Evidence, checked offline

```
tp-proxy keygen /run/secrets/evidence.pem       # the export's signing key; prints its public key
tp-proxy verify /data/evidence --key <public key> --webhook-secret env:TP_WEBHOOK_SECRET
```

Each event is one line whose hash covers its content and the line before, across the day files; `manifest.json`
names every file and the chain's head, embeds the registry's signed card when asked, and is signed by the proxy's
key. `verify` needs no network. It names a changed, removed or moved line, a file the manifest does not list, a
manifest signed by another key than the one you name with `--key`, and, with the webhook's secret, any delivery the
registry did not sign. Without `--key` it checks the manifest with the key the manifest itself carries, so an export
re-signed with any key holds: pin the key, and keep its public key apart from the export.

**Anchored at the registry.** With `service.anchors`, the proxy sends the chain's head (its seq and hash, the
manifest's SHA-256, the key's id, the clock offset) to the registry every `every_s` seconds (default 3600) and at
shutdown, signed with the export's key. The registry keeps each one with its own receive time and pins the key at the
first. While a key is pinned, an anchor under another key is not taken (`key_in_force`): a new key is pinned by an
anchor sent with the agent's token only after the owner or an administrator retired the old one. While the registry
issues the agent no token (a suspended or revoked agent) the anchor still goes, signed, to the route that takes it
under the pinned key only, and only then (`agent_can_report` otherwise). A registry with `MACHINE_PROXY_MODE` off takes
no anchor (`off`). Each outcome is counted in `tp_proxy_anchors_total` and logged with the registry's word.

```yaml
service:
  report_every_s: 300
  anchors: {sink: export, every_s: 3600}
```

```
tp-proxy verify /data/evidence --anchors anchors.json        # what GET /api/v1/agents/me/evidence-anchors answers
tp-proxy verify /data/evidence --anchors-from proxy.yaml     # the same, read from the registry as the spec's agent
```

With anchors, `verify` requires every anchored head at its seq in the chain (a line changed or removed before an
anchor fails it, even with the chain and the manifest written anew with the export's own key), and the manifest signed
by a key an anchor pinned and not retired since. `--key` names the key you expect, and is the stronger check, also beside
`--anchors`.

**The clock.** Every token answer's `Date` header measures the proxy's clock against the registry's (to about half a
second). Above `service.clock_max_offset_ms` (default 2000) `/health` says `degraded`, and an MQTT sink's control lane
judges no instruction made on the registry's clock; the offset rides each anchor and `/metrics`
(`tp_proxy_clock_offset_ms`). The evidence keeps the proxy's own timestamps.

**Park requests.** An owner can choose, per agent, that a freeze also asks the agent's machine to come to rest. With
`service.park`, the proxy follows that at the registry and asks the machine's controller on an MQTT sink's control lane.
The request is advisory: the controller decides how the machine comes to rest, and its emergency stop is never involved.

```yaml
service:
  park:
    sink: fleet                    # an mqtt sink; topic is one of its control-lane topics
    topic: instant
    vars: {manufacturer: acme, serial_number: agv-7}
    payload: {actions: [{actionType: startPause, actionId: "{park_id}"}]}   # the action the site names
    max_age_ms: 2000               # the control lane's age limit for the request
    repeat_s: 30
    evidence: export               # default: the anchors' sink
    machine:                       # how the machine's state is read from one source's records
      source: fleet_state
      state: $.payload.state                                        # idle | working | park_requested | parked | offline
      read_at: {path: $.payload.read_at, required: false}           # default: when the record was read
      answer: {path: $.payload.answer, required: false}             # acknowledged | declined
      answer_for: {path: $.payload.answer_for, required: false}     # the id of the request it answers
      order: {path: $.payload.order, required: false}               # a new order while working is an order's start
```

Whether park is required comes from the registry, the newest reading winning: the answer to the status report (the
agent's state, with the owner's choice), a refusal the registry typed `agent_suspended` or `agent_revoked` at the report
or at the token endpoint, a signed anchor's answer, and the signed `agent.safe_park_requested` event from a
`theprotocol_events` source (it makes the proxy read the state at once; a source that lists its `events` must list this
one). Any other refusal, and no answer, change nothing. A typed refusal reads as park required unless the newest state
answer named the owner's choice as freeze only. The registry's refusal does not stop the proxy: it keeps running, keeps
reporting at its interval (30 s with `service.park` unless `report_every_s` says otherwise) and anchors its evidence
signed, and `/health` says `degraded`.

While park is required and the machine does not read `parked`, a fresh request goes (its id in place of `{park_id}`,
made now, with the age limit): when park becomes required, at each reconnect to the broker or to the registry, when the
machine starts moving under an order, and every `repeat_s`. The machine back from `offline` on the same order is a
reconnect, and one reconnect seen twice (the lane's and the machine's link back, within 2 s of a request the lane took)
makes one request. After the controller declines, the next one goes only at a
reconnect or an order's start, so the loop never fights a site's own control. When park is no longer required nothing
is sent: no resume; the machine stays at rest until new work is released. The proxy checks the request against the
sink's topic and schema when it starts, so a request the sink would refuse stops the start, not the first park.

Each outcome of the newest request (requested, acknowledged, declined, unreachable, parked) is a line of the evidence
(`proxy.park_request`) and rides the next status report and signed anchor as `park: {outcome, at}`, with the machine's
state as `machine: {state, read_at}`, and `fault: true` beside them while the machine's last reading carries a fatal error
(`fault` mapped; the error itself stays on the box), so the registry reads the machine as not available until a reading
without one. `/metrics` counts the readings, the requests (by reason) and the outcomes, and
`tp_proxy_park_required` is 1 while the newest reading says park.
