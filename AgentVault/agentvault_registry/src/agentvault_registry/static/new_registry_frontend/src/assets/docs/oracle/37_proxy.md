# The Proxy

**Checked against the source** on 2026-11-09: the SDK's `theprotocol/proxy/` (the spec, the runtime, the outbox, the
built-in sources, actions and sinks, the command line) and its ten recipes in `proxy/recipes/`. Every command below
was run as printed against the SDK source, and each of the first nine recipes was driven end to end on the sandbox with its
own fake of the system it connects (2026-11-08); the tenth, PRESS CELL, is tested in CI against its fake press and has not run
on the sandbox yet. The part on keys in a chip was run on 2026-12-20, with both kinds of chip in software. The proxy ships in the SDK from 0.8.0 on PyPI (`pip install "theprotocol-sdk[proxy]"`,
checked in a clean environment on 2026-11-14).

::: tip Replacing a system rather than bridging it?
The proxy also moves the data of an old system into its replacement: read the old system, map each field, write the new
one, check both sides match and get a certificate. That is a migration, and it has its own chapter: Migrate a system.
:::

::: tip The proxy console
The console has a page for the proxy: the connectors with their fields, the ten recipes with their commands, and a spec builder that checks a spec in your browser as `tp-proxy validate` would and hands you proxy.yaml, nothing sent anywhere ([the proxy console](/ui#/proxy)). Signed in, **My proxies** there shows the proxies of your agents that report their status.
:::

## Why It Matters

Most of what a business would prove or settle on TheProtocol already happens in a system that knows nothing about it:
an order system that releases orders, a terminal that gates containers out, a meter that reads every quarter hour, a
mediation system that rates calls. Rewriting those systems is not an option. The proxy sits beside one: it gives the
system an agent identity on TheProtocol, reads what the system already writes (a file, a webhook, a database table, an
MQTT topic, an SFTP folder) and turns each record into a call on TheProtocol: a signed attestation, a contract
milestone's evidence, a payment under a mandate. In the other direction it hands TheProtocol's own events (a payment
received, a payment settled) to the legacy system: a signed webhook, an accounting journal, an evidence export.

You write no code. You write one file, `proxy.yaml`, and the proxy keeps three promises about it: each record is sent
once (a crash, a restart or a repeat delivery does not send it twice), a secret is never written in it, and the agent
holds only the authority its mappings need.

## Install

From PyPI (the `proxy` extra; `proxy-mqtt`, `proxy-opcua`, `proxy-sftp`, `proxy-sql` and its per-database variants add the
parts that need a client library):

```bash
pip install "theprotocol-sdk[proxy]"
tp-proxy --help
```

The proxy runs as its own agent. Create the agent in the console (or with Agent Forge's starter) and keep its
`client_id` and `client_secret` where the spec can name them: an environment variable or a file.

## The Spec

A spec names the registry, the agent, where the proxy keeps its state, and four kinds of parts: **sources** (where
records come from), **actions** (calls on TheProtocol), **sinks** (deliveries to a legacy system) and **mappings**
(which records go where, and how their fields are built). This one attests each released order a file drop holds:

```yaml
version: 1
name: orders-to-attestations
registry: https://api.theprotocol.cloud
identity:
  agent_did: env:AGENT_DID
  client_id: env:CLIENT_ID
  client_secret: env:CLIENT_SECRET
state: ./orders-state.db
sources:
  oms:
    type: filedrop
    config: {path: ./oms-out, format: json, suffix: .json, id_field: intent_id, poll_seconds: 30}
actions:
  attest:
    type: attestation
    config: {attestation_type: example.order_released}
    limits: {per_minute: 60}
sinks: {}
mappings:
  - name: released
    version: 1
    from: oms
    to: attest
    when: {path: $.payload.data.status, equals: RELEASED}
    fields:
      order: $.payload.data.order_id
      sku: $.payload.data.sku
      quantity: $.payload.data.quantity
      plant: PLANT-NORTH
```

```bash
tp-proxy validate proxy.yaml
```

`validate` checks the spec against the core's schema and every part's configuration against its own, and names the
first thing it refuses by its path in the file.

**References, never secrets.** A credential is written as `env:NAME` (an environment variable), `file:/path` (a file's
content) or `file:/path#KEY` (one `KEY=value` line of a dotenv file, such as the starter's `.env.secret`). A literal
value where a secret belongs is refused when the spec loads.

**Mappings.** `from` names a source; `to` names an action (inbound) or a sink (outbound). `when` takes one condition on
the record: `{path, equals}`, `{path, in}` or `{path, exists}`. Each field is a JSONPath into the record
(`$.payload...`), a literal, or `{path, default}` for a field a record may lack. A mapping's `version` is part of every
record's key: raise it when a mapping changes what it sends, and a record read again (a `run --replay` of a source
from an earlier point) is sent under the new meaning instead of being taken for the one already sent.

**What a source hands a mapping.** A file drop and an SFTP folder: `{file, row, data}` (SFTP adds the file's `sha256`),
the row under `data`, every CSV value a string. A webhook: the posted body. MQTT: `{topic, levels, data, encoding}`. An
SQL poll: the row itself. TheProtocol's own events: the event's data.

## Exactly Once

Every record a mapping takes becomes one row in the proxy's outbox (SQLite, in `state`) under a key built from the
source, the record's id, the mapping and its version. The row is written before anything is sent, and it is sent with
its key as the `Idempotency-Key`. A record read twice (a file read again after a restart, a webhook retried by its
sender, an MQTT message delivered again) finds its key already there and is not sent twice. A crash between the send and
the outbox's "done" sends the row again on the next start; the registry answers a repeated key with its first answer, so
it is still once. Measured on the sandbox: a proxy stopped between sending an attestation and marking it done sent it
again on restart, and the registry held the same eight attestations, not nine.

What could not be sent stays in the outbox and is retried with backoff (`retry`); what the other side refuses outright,
or what is still failing after the last attempt, becomes a dead letter:

```bash
tp-proxy status proxy.yaml          # the outbox, the switches, each mapping's breaker
tp-proxy dead proxy.yaml            # the dead letters, each with its reason
tp-proxy replay proxy.yaml --key <key>   # send one dead letter again (or --mapping NAME, or --all)
tp-proxy pause proxy.yaml released  # stop sending one mapping's rows (resume undoes it); without a name: all
```

A mapping whose calls keep failing is stopped by its **breaker** (`breaker: {refusals, failures, cooldown_s}`) and
says why in `status`, instead of turning a whole backlog into dead letters.

## Running It

```bash
tp-proxy run proxy.yaml --dry-run --once   # map and print what it would send, send nothing
tp-proxy run proxy.yaml                    # for real, as a service (/health and /metrics on service.listen)
```

`--once` stops when every source has finished and nothing is due. A file drop, an SFTP folder and an SQL table finish only
with `poll_seconds: 0` (read what is there once); with a positive `poll_seconds` they keep listing, so a file dropped
while the proxy runs is read too (the example above lists its folder every 30 seconds, so give a `--once` try
`poll_seconds: 0`; a file drop takes `poll_seconds` from SDK 0.9.0, and 0.8.0 refuses it and reads the folder once); a
receiver (a webhook, MQTT, TheProtocol's events) never finishes, so a spec with one runs until stopped, dry or not. A file is read once it has
not changed for `settle_seconds` (2 by default) or once its marker file exists (`require_marker`): a `--once` run started
while an export is still being written passes over it, and the next run reads it.

## Least Authority

The proxy's agent holds only the permissions its mappings need. `tp-proxy init` writes a spec from the agent's
starter folder and asks the registry about the agent: that it issues the agent its access credential, the agent's card and bond, and
the permissions each action needs, which the owner grants in the console (the agent's access panel). An attestation
needs `reputation.signal` (the `attestor` role carries it and nothing else); a call the agent may not make is refused
by the registry and becomes a dead letter that names the refusal. A milestone's evidence is delivered as the
contract's provider.

A **payment** needs three things the owner sets in the console, and the proxy refuses to start without them: a Cockpit
mandate for `a2a.pay` named in the action's `mandate:`, the agent's spend cap at or under that mandate's limits, and
the action's own `max_amount` (and optionally `per_day`). A record over `max_amount` is never paid: it becomes a dead
letter. Each payment is authorized under the mandate (`X-Liability-Mandate`) and settled with the record's key as its
task id, so the registry's `payment.settled` notice names the record it paid.

## Evidence You Can Check Without Us

The `evidence` sink writes each record it receives as a line of a hash chain (each line names the hash of the one
before) and signs a manifest of the files with a key you hold. Anyone with the folder and your public key
checks it offline:

```bash
tp-proxy keygen ./evidence.pem      # prints the public key
tp-proxy verify ./erp-in --key <public key>
```

`verify` answers `holds: true` with the line count and the chain's head, or `holds: false` naming each problem, with
exit code 1: a line that was changed (its own hash no longer matches, nor the manifest's hash of its file), an evidence file
(`evidence-*.jsonl`) missing or one the manifest does not name, a file with more or fewer lines than the manifest says, or a manifest signed
by a key other than the one you named.

Pin the signer with `--key`, and keep its public key apart from the export. Without `--key`, `verify` checks the manifest with the key the manifest itself carries, so an export re-signed with any key holds: it then proves that nothing changed since the export was signed, not who signed it.

A proxy with `service.anchors` also sends the chain's head to its registry at an interval, and the registry keeps each one with its own receive time. `verify` takes those beside the export, from a file (`--anchors`) or read as the spec's agent:

```bash
tp-proxy verify ./erp-in --anchors-from proxy.yaml --key <public key>
```

Every anchored head then has to be in the chain at its place, so a line changed or removed before an anchor fails even when the whole chain was written and signed anew. `--key` names the key you expect and is the stronger check, also beside `--anchors`.

## A Key in a Chip

The proxy's private keys are files, unless you want them in a chip: the box's TPM 2.0 or a PKCS#11 device (a smart card, a USB key, a security module). That goes for the agent's own key for its certificate, the key that signs the evidence, and the key of an MQTT or OPC UA connection. Such a key is made in the chip, is used there and never comes out. It takes the SDK from 0.14.0 on.

```bash
tp-proxy keygen ./agent.pem --in tpm2          # a P-256 key, made in the TPM
tp-proxy keygen ./evidence.pem --in tpm2       # prints the public key, as for a key in a file
```

The files this writes hold no key. Each says which key of the chip is meant, and beside another chip it opens nothing. A spec names them like any key file:

```yaml
identity:
  agent_did: env:AGENT_DID
  client_id: env:CLIENT_ID
  client_secret: env:CLIENT_SECRET
  mtls: {enabled: true, dir: ./certs, private_key: "file:./agent.pem"}
```

- **The agent's certificate.** With `private_key` the proxy sends its registry a certificate request, and the registry signs the agent's name for that key without ever seeing the private half ([chapter 08](/docs/08)). It takes a registry from V0688 on; with an older one the proxy says so at its start.
- **The evidence.** A key in a chip signs with ECDSA P-256, a key in a file with Ed25519 as before. The manifest and the anchors name the algorithm (`ES256`), and `verify` checks each export with the one its key has.
- **There is no copy.** A chip that is lost takes its keys with it. Make new ones; for the evidence, the owner retires the old key at the registry, which then takes the next one.
- **What it does not protect.** The agent's client secret is a password, not a key: whoever copies the file that holds it can still sign in as the agent, without the chip, unless the agent signs in with its key and its owner has switched the secret off ([below](#signing-in-with-the-agents-own-key)). And nothing the proxy sends proves that a key is in a chip: the registry knows the public key, not where the private one is kept.

What a box needs for this (Debian 13 and two packages, or the proxy's image), a PKCS#11 device's options and PIN, what OPC UA asks of a key, how many keys of a TPM work at a time and how to seal the client secret are in the SDK's `proxy/README.md`, under "A key in a chip".

## Signing In With the Agent's Own Key

An agent signs in with a client id and a client secret, and so does everyone who holds a copy of the two. An agent that has a key of its own (P-256, in a file or in a chip) can sign in with the key: for each sign-in the key signs a short request that is good for this registry only, for two minutes, and is accepted once. The key itself is never sent. When the key has signed the agent in once, the agent's owner can switch the client secret off. It takes a registry from V0688 on and the SDK from 0.14.0.

```bash
tp-proxy keygen ./agent.pem --in tpm2      # the key, made in the chip (or any P-256 key file, mode 600)
tp-proxy register-key proxy.yaml           # the registry takes the key, with the agent's client secret
```

```yaml
identity:
  agent_did: env:AGENT_DID
  client_id: env:CLIENT_ID           # both go once the owner has switched the secret off
  client_secret: env:CLIENT_SECRET
  sign_in: key
  private_key: "file:./agent.pem"
```

1. **Make the key** and name it in the spec as `private_key`, with `sign_in: key`.
2. **Hand it over.** `tp-proxy register-key` sends the key with the agent's client secret and a proof that the agent holds it, and signs in with it once. The registry takes a key only on the client secret and the proof together, so that an access token somebody else holds for a while cannot replace the key. The agent's owner is told at once and sees the key, its id and its date on the agent's page, under Access.
3. **Start the proxy again.** `/health` says `"sign_in": "key"` under `identity`.
4. **Switch the secret off.** The owner does this on the agent's page, under Access, with their password (and their second factor, where the account has one), once the key has signed the agent in. From then on the secret signs nobody in and an administrator's rotation of the credentials is refused with the reason. Delete the file that holds the client id and secret and take both out of the spec.
5. **Releasing the key.** The owner's other act on that page. The key, the agent's certificate enrollment and the agent's access tokens end together; a released key is never taken again for this agent.

- **What it protects.** With the key in a chip and the secret off, a copy of the box's disk signs nobody in. A key in a file has to be guarded as the secret was; what is gained is that it is never sent.
- **One key for both.** While the registry holds this key it is the only key that gets a certificate for the agent (`mtls: {enabled: true}`, [chapter 08](/docs/08)). Releasing it ends both.
- **The registry's address.** The key signs for `registry` as the spec writes it. A registry that answers at several names takes the ones its own settings name; the refusal says the right one.
- **The box's clock.** A request whose time is not the registry's is refused, and the answer says the registry's time; the proxy then signs for that time. `/health` shows by how much the clock is off, and it still has to be put right.
- **The chip is lost or broken.** The key is gone with it and only the agent's owner can help: on the agent's page they release the key and reset the agent's credentials, which gives a new client id and secret and switches the secret on again. On the repaired box make a new key, hand it over with the new credentials (`tp-proxy register-key proxy.yaml --client-id ID --client-secret file:/run/secrets/new_secret`), start the proxy and let the owner switch the secret off again. Until then the agent signs in with the new secret.
- **Switching the secret on again** is the same act as resetting the credentials: a new secret, the old one stays dead, and a machine that signs in with its key goes on working.
- **Every act is in the audit log:** the key taken, the secret switched off, the key released. A sign-in with a key that does not work is refused with a plain reason and writes nothing.

## The Built-In Parts

| kind | type | what it does |
|---|---|---|
| source | `filedrop` | rows of CSV, JSON, JSON Lines or XML files in a folder |
| source | `sftp` | the same from an SFTP server: key login, the host key pinned in `known_hosts`, each file moved or marked once read |
| source | `sqlpoll` | new rows of a table past a cursor column (SQLite; PostgreSQL, MySQL and SQL Server with the `proxy-sql` extras) |
| source | `mqtt` | messages on topic filters (QoS 1, a kept session) |
| source | `opcua` | the nodes of a machine's OPC UA server that a recipe names, by subscription, over a signed and encrypted session (SDK 0.14.0, the `proxy-opcua` extra) |
| source | `webhook` | JSON posted to a path, checked against an HMAC-SHA256 signature |
| source | `logtail` | new lines of a log file, across rotation |
| source | `theprotocol_events` | the registry's own webhooks (`payment.received`, `payment.settled` and the rest), checked against the webhook's secret |
| action | `attestation` | a signed fact, its data hashed onto the ledger |
| action | `milestone_evidence` | a contract milestone's delivery, as its provider |
| action | `payment` | a payment under a mandate, never above `max_amount` |
| action | `a2a_task` | an A2A call to another agent |
| action | `chat_message` | a message in a chat room |
| sink | `webhook` | a signed POST to the legacy system (`X-Signature-256`, the record's key as `Idempotency-Key`) |
| sink | `journal` | accounting lines as CSV, or camt.053 for accounting systems that import account statements |
| sink | `evidence` | the signed hash chain above |
| sink | `calendar`, `email_digest` | an ICS calendar file, one event per delivery; a digest of the deliveries by mail at an interval |
| sink | `opcua` | one park request to a machine's OPC UA server: one node written or one method called, and nothing else (SDK 0.14.0) |

## A Machine That Speaks OPC UA

From SDK 0.14.0 (`pip install "theprotocol-sdk[proxy-opcua]"`, which brings the asyncua library, 1.1.8 or later: version 1
runs on Python 3.10, version 2 needs 3.11). The library is imported only when a spec names `opcua`; without it the
proxy says how to install it and starts nothing. A press, a mill or a packaging line often has an OPC UA server in its
controller. The proxy reads the few nodes a recipe names there, as the machine's own evidence of work, and writes one
request when TheProtocol says the machine must come to rest.

::: warn The boundary
The proxy is **no control loop and no safety function.** It reads at seconds, not at the rate of a control cycle, and
nothing in the machine waits for it. The machine's controllers, its safety controller and its emergency stop run on the
machine and stay its own. Nothing of a safety controller and no motion set point is ever read or written, whatever a
spec says. The park request is a request: the machine's own controller decides how it comes to rest, and may decline.
:::

**The connection is signed and encrypted, always.** A spec names the server's address, one of three policies
(`Basic256Sha256`, `Aes128_Sha256_RsaOaep` or `Aes256_Sha256_RsaPss`), the client certificate and our key, the server's
certificate (pinned: the file it must be), and a user. There is no setting for the policy `None`, for an older policy
such as `Basic128Rsa15`, for an anonymous session or for accepting any certificate, and a spec that asks for one does
not start. The key is RSA of 2048 to 4096 bits, held as something that signs and decrypts and never as text: a file
(`file:/path`), or a key provider registered with `theprotocol.proxy.opcua.keys.register_key_provider` (the seam for a
key kept in a chip). It is never read from the environment.

**The source** subscribes to the nodes the recipe lists, each with the sampling interval and the dead band the recipe
sets. A record carries the node, the value, its status and status code, the machine's own time (`source_time`), the server's
(`server_time`) and ours (`received_at`), and the same value read twice is one record. A milestone is delivered once because the
recipe keys it on the counter's node and not on the reading: a counter stamped anew after a reconnect is no new lot, and a
counter that went to 2 while the proxy was away delivers both milestones with its first reading afterwards. Only a
reading with status Good counts. A lost connection, a restart of the server, a lost
subscription, a queue that overflowed on the server or the proxy's own stop is never a silence: the source writes a
**gap**, a record that names the reason, the nodes and the time it covers (`from` and `to`), before the values that
follow it. A gap says that the values in between are not in the record; it never says that nothing changed. A node the server does not
know yet (a controller that restarts answers before its program is loaded) is not a refusal: the source keeps the session,
asks for it again, at most a minute apart, and writes a gap (`node_unavailable`) that names it when it comes. A node the
server will not monitor or show is named in the log and in the evidence with the server's own word, and the others carry on. A fast
value, such as an energy counter, takes the same summary and local ring as a fast MQTT topic (`summarize`), and a field
about a person, such as an operator's badge, needs its mark and its purpose in the mapping, as everywhere.

**Two gates keep the proxy away from what it must not touch.** The recipe's list of nodes is the first: a node the list
does not name is never read. The deny list is the second, and no setting lifts it: by name (an emergency stop, a safety
controller or function, an override, a jog or move command, a motion set point), by namespace (the OPC UA Safety
namespaces), by type (the types of OPC UA Safety) and by every parent of a node, up the whole way (at most 64 nodes), which the proxy asks the server for. Where a
parent or a type cannot be read, a node that is read goes on and this is said once in the log and in the evidence, and a
write target is not written until it was read. A
site adds to the list with `deny:` (regular expressions); it can never take from it. A node on the list is refused when
the spec is checked, or, if the server shows it to be one only on connecting, then: it is named in the log and in the
evidence (`source_refused`), and the others carry on. A write target is checked the same way.

**The sink** writes the park request and nothing else: one node (`park.write`, a node and a value) or one method
(`park.call`), as the recipe names it. It is off unless a recipe names it. A park request is a flag, a code or a text: a target
the server calls a `Float` or a `Double`, or whose name is a speed, a feed rate, a torque or a force, is refused. It takes the control lane's rules: the
request is never queued, the newest wins, and an old one is dropped and recorded (`control.max_age_ms`, 2 seconds by
default, 10 at most). The park loop (`service.park`) repeats it while the machine does not read parked. Give the proxy two users
on the machine, one that may read the listed nodes and one that may write the park node, so that the machine's own
permissions hold even if the proxy's do not.

The PRESS CELL recipe below is the whole thing in one spec. Its fake press is an OPC UA server process, and its tests
run against it in CI, on both major versions of the library.

## Ten Recipes

The SDK's `proxy/recipes/` holds a ready spec for each of nine blueprints, and a second for the foundry, a fake of the
legacy system each connects and a README. Each of the first nine was driven on the sandbox with its fake; the two that move
units kept the ledgers' supply delta at 0. The tenth, PRESS CELL, is tested against its fake press in CI and has not run on the sandbox yet.

| recipe | the legacy system | on TheProtocol |
|---|---|---|
| MERIDIAN | an order system's nightly JSON export | released orders attested; each exported as signed evidence for the ERP |
| HANSA | a terminal's gate events (webhook) | gate-outs attested and sent, signed, to the ERP; gate-ins left |
| DYNAMO | smart meters over MQTT | every reading attested, its meter taken from the topic |
| BAZAAR | a shop's inventory events, and TheProtocol's `payment.received` | inventory attested; the warehouse told to fulfil only once the shop agent's payment has arrived |
| SCRIVENER | a practice-management system's matter events | a matter's life attested (a filing with its document's SHA-256) and exported as evidence |
| LYCEUM | a student-record system's CSV of awards | each awarded credential attested; a revoked one left for the console |
| KEYSTONE | a site test logger's runs on SFTP | a passed acceptance test delivered as a contract milestone's evidence; a failed run delivers nothing |
| TRUNK | a mediation system's settlement table | each rated event paid to the partner's agent under a mandate; the journal booked from `payment.settled`, so only what settled |
| FOUNDRY LINE | a plant's transport vehicle, on the plant's MQTT broker (VDA 5050) | a milestone's evidence for each finished route segment; the vehicle asked to park when the owner freezes the money |
| PRESS CELL | a stamping press's OPC UA server | a finished lot (the press's counter of lots) as a milestone's evidence, the program's hash and the parts and energy counters in the signed evidence, gaps recorded as gaps; the press asked to stand when its agent is suspended |

Try one without a registry: LYCEUM's fake writes an export and the dry run shows what would be sent.

```bash
cd theprotocol-sdk/proxy/recipes/lyceum
python fake/fake_sis.py ./sis-out --count 5 --run T1
sleep 3     # the export settles (settle_seconds is 2): a fresh file is passed over
sed -e 's#/data/sis-out#./sis-out#' -e 's#/data/lyceum-state.db#./lyceum-state.db#' proxy.yaml > local.yaml
AGENT_DID=did:theprotocol:example CLIENT_ID=example CLIENT_SECRET=example-secret-of-32-characters-x \
  tp-proxy run local.yaml --dry-run --once --no-service
```

Four of the five rows are awarded and four attestations would be sent; the revoked row is left out.

**Two things the recipes taught.** TheProtocol's webhooks are the owner's, not the agent's: an owner with several
agents receives every agent's payments, so a mapping that acts on `payment.received` or `payment.settled` names its own
agent in its `when` (BAZAAR, TRUNK). And a journal books what settled, never what was only asked for: TRUNK's first
version booked every rated row, and the sandbox drive showed a payment the proxy had refused (over `max_amount`) booked
as a debit all the same. It now books from `payment.settled`.
