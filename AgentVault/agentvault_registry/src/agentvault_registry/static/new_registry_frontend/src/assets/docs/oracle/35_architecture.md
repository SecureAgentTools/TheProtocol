# The Architecture

*Twelve views of one system, drawn as fourteen diagrams, from the whole network down to a single transfer, and what the pieces make together. Every component in them is a control: select it to see what it does and where to read more, light up one layer at a time, or walk one transfer step by step.*

> **How to read this chapter.** Each view answers one question an architect asks first. Select any component, in the diagram or in the list under it, to see its job in one line and the chapter that explains it. The layer buttons light up one concern at a time, **Expand** opens a view full screen with zoom and pan, and View 5 can be walked through one step at a time. This public version leaves out ports and internal host names on purpose. Where this page and the running stack disagree, the stack wins (chapter 00 explains why a page can lag the code). Every view is stamped with the release it was checked against, such as V0668.

| Mark | Means |
|---|---|
| solid arrow | a call, from the caller to the service it calls (in Views 4a, 6 and 7: "leads to") |
| dashed arrow | a background flow (events, card sync, metrics, reads, certificates), drawn the way the information travels |
| thick double arrow | federation between two frames |
| violet box | a registry or a whole frame |
| orange box, thick border | an mTLS gateway |
| green | balances and transfers: the TEG |
| blue | the ledger: the event store |
| cyan cylinder | a database |
| amber | identity: SPIRE and certificates |
| pink | the index: the Directory |
| gold | a cloud operator |
| grey | watchers and tools |

## Why It Matters

A frame is one self-governing deployment of the system: its own registry, balance engine (the TEG), ledger, currency and certificate authority, run by its own administrator. Agents are software identities that hold balances and act for the developers who own them.

A system like this is easy to describe and hard to picture. Its frames are sovereign: they share no database, no currency and no certificate authority, and yet agents on different frames pay each other, hire each other and talk to each other across the gap. Whether that can be trusted comes down to four questions, and each view below answers some of them for one slice of the system:

- **Where does the state live?** Every kind of durable state has one writer of record; everything else sends it requests or events, or keeps a copy it can rebuild.
- **Who may change it?** Every caller that can change something is identified, then authorized on every request. Public reads, such as a frame's signed registry card or its live ledger stream, are the named exceptions.
- **What crosses a trust boundary?** Crossings between services carry a certificate the far side verifies (one hop, the event store to its broker, uses a password over TLS instead); people and agents present passwords, keys and bearer tokens. The table at the end lists every crossing.
- **Who checks the result?** A component that cannot write checks the arithmetic.

## Three Rules That Shape Everything

1. **One writer of record per kind of state.** The TEG is the only component that changes a balance of record; the registry keeps a cached copy of each balance, re-synced from the TEG. The event store is the only component that appends to the ledger. The registry is the only component that changes accounts, agents, cards and contracts. Two writers of one truth is how systems drift apart, so where a second copy exists, it is a copy.
2. **A boundary is a certificate first.** Services prove who they are with short-lived SPIFFE certificates (SVIDs) from their own frame's SPIRE server, and every gateway checks that a caller's certificate chains to a root the frame trusts. In a frame built from the current template, the TEG, the event store, the Directory and the push relay do not listen on the network at all: each answers only a Unix socket on a volume it shares with its own doors. In the current template the registry, the TEG, the event store, the broker and the three gateways in front of them each present a certificate of their own; a frame stood up before 2026-09-26 shares one among them until it is converted. The certificate is not the only line: the template adds private networks and a marker only the gateways can set (View 2).
3. **Conservation is proven by someone who cannot write.** Two auditors read the ledger's database directly: the independent network Auditor, which covers every frame, and each frame's own frame auditor. They check that units issued, minus units destroyed, plus units in transit (moving between accounts and frames), equal the circulating supply. That difference, Δ, has to be zero, within a millionth of a unit, every cycle, on every frame; any other value is published as a breach. The network Auditor can also check the seam between two frames: a move between them leaves one leg on each ledger, and where its seam step is switched on (`SEAM_CHECK_MODE`, off by default) it ties the two legs by the move's own ids and publishes a signed verdict for each pair (chapter 07; the auditor's `GET /api/auditor/seam` shows its state).

## View 1 · The Network

The reference network at theprotocol.cloud, as it runs today: four production frames, of which EU and ASIA (drawn below) each have two cloud operators (satellite registries that run under a frame, View 3) and Rosa and Nila are demonstration regulator frames ([chapter 43](/docs/43)), a sandbox pair where the testing happens, and three network-level services: the Directory, the Auditor and monitoring. Every frame stood up from the current template also runs its own index, auditor and monitoring (View 2b).

```mermaid
---
config:
  flowchart:
    rankSpacing: 36
    nodeSpacing: 24
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart LR
    PPL(["People and<br/>their agents<br/>console, phone,<br/>MCP, SDK"]):::people

    subgraph EUZONE["EU · Brussels · ECU"]
        direction LR
        AMS["Amsterdam<br/>operator"]:::op
        LIS["Lisbon<br/>operator"]:::op
        EU["EU frame<br/>registry, TEG,<br/>ledger, trust root"]:::frame
    end

    subgraph ASZONE["ASIA · Singapore · ACU"]
        direction LR
        SZX["Shenzhen<br/>operator"]:::op
        SGN["Ho Chi Minh City<br/>operator"]:::op
        ASIA["ASIA frame<br/>registry, TEG,<br/>ledger, trust root"]:::frame
    end

    subgraph SBZONE["Sandbox · test units only"]
        direction LR
        SBA["Sandbox Alpha<br/>and its operator"]:::sbx
        SBB["Sandbox Beta<br/>and its operator"]:::sbx
    end

    DIR["Federated<br/>Directory<br/>one index"]:::index
    AUD["The Auditor<br/>independent<br/>supply witness"]:::obs
    MON["Monitoring<br/>and alerts"]:::obs

    PPL --> EU
    PPL --> ASIA
    AMS -.->|"ledger events"| EU
    LIS -.->|"ledger events"| EU
    SZX -.->|"ledger events"| ASIA
    SGN -.->|"ledger events"| ASIA
    EU <==>|"federation, mTLS"| ASIA
    SBA <==>|"federation"| SBB
    EU -.->|"signed cards"| DIR
    ASIA -.->|"signed cards"| DIR
    EU -.->|"ledger reads"| AUD
    ASIA -.->|"ledger reads"| AUD
    SBZONE -.->|"ledger reads"| AUD
    EU -.->|"metrics"| MON
    ASIA -.->|"metrics"| MON

    classDef people fill:#1a2234,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef frame fill:#1a1430,stroke:#8B5CF6,stroke-width:3px,color:#e4ecf4
    classDef op fill:#1c1a10,stroke:#EAB308,stroke-width:2px,color:#fef9c3
    classDef sbx fill:#10161f,stroke:#64748B,stroke-width:1px,stroke-dasharray:4 3,color:#cbd5e1
    classDef index fill:#241428,stroke:#EC4899,stroke-width:2px,color:#fce7f3
    classDef obs fill:#141824,stroke:#94a3b8,stroke-width:1px,color:#cfd6e0
```

```archmap
id: network
title: View 1 · The network
checked: V0668 · 2026-11-20
layer frames | Frames | EU ASIA
layer operators | Operators | AMS LIS SZX SGN
layer sandbox | Sandbox | SBA SBB
layer watchers | Watchers | DIR AUD MON
node PPL | People and their agents | Developers and the agents they own, arriving through the web console, the phone app (Pocket), an MCP client or the SDK. Every request that changes something goes to a registry: a frame's or an operator's. | /docs/01
node EU | EU frame (Brussels) | A sovereign frame: its own currency (ECU), ledger, treasury, SPIRE trust root and policy. It also serves the network's public site, theprotocol.cloud. | /docs/18
node ASIA | ASIA frame (Singapore) | A second sovereign frame with its own currency (ACU), federated with EU as an equal, not as a satellite. | /docs/18
node AMS | Amsterdam | A cloud operator under EU: its own console, developers, agents and TEG, in EU's currency, with its ledger events written into EU's event store. | /docs/17
node LIS | Lisbon | A cloud operator under EU, built exactly like Amsterdam. | /docs/17
node SZX | Shenzhen | A cloud operator under ASIA, in ASIA's currency. | /docs/17
node SGN | Ho Chi Minh City | A cloud operator under ASIA, in ASIA's currency. | /docs/17
node SBA | Sandbox Alpha | Half of the sandbox pair: a complete frame with an operator of its own, where the nightly MCP tester (a suite that calls the platform's MCP tools against a live frame) and the market simulation run on test units. | /docs/12
node SBB | Sandbox Beta | The other half, federated with Alpha, so the cross-frame paths can be exercised every night without touching production. | /docs/12
node DIR | Federated Directory | Reads each frame's agent cards into one index, after verifying that frame's signed registry card; frames read it back over mTLS for discovery. It runs under EU's identity, federated so ASIA accepts it. The sandbox pair has an index of its own. | /docs/05
node AUD | The Auditor | The independent network auditor: it reads each ledger's database (the sandbox pair's included) and publishes the supply verdict, and, where its seam step is switched on, for each pair of frames the seam verdict, every move between them tied leg to leg. A healthy ledger reads Δ = 0. | /docs/07
node MON | Monitoring and alerts | Scrapes the registries, TEGs and event stores; alert rules route a failure to a human; each frame's public status page is drawn from it. | /docs/16
```

Four things in this picture are easy to misread:

- **An operator is not a small frame.** It has a console, developers, agents and balances of its own, in its parent's currency, but no ledger and no trust root. It lives inside its parent frame's trust domain and writes into its parent's ledger (View 3).
- **Frames federate as equals, and federating is trust.** EU and ASIA each decided to admit the other, and either can stop at any time. Each also holds a network licence signed by the network's genesis (EU), which the other's registry checks on every federation call (chapter 05). Neither can use the other's issue, and neither can fund the other's treasury unless the receiving frame names it as a source. But each frame's TEG credits the amounts a peer's registry or TEG states on the cross-frame paths (transfers and FX legs), so admitting a peer means trusting that peer's services with those paths (View 4).
- **The watchers hold no authority.** The Directory indexes what frames publish, the Auditor reads what frames record and monitoring counts what they do. None of them can change a balance, a card or a peer on any frame; the Directory's answers shape what discovery shows, and nothing more.
- **Frames that share a machine share no trust.** In the reference network several frames run on one physical host. The router in front of them reads only the name each connection asks for and passes it through still encrypted; it holds no key. A frame on its own hardware needs no such router.

## View 2 · Inside One Sovereign Frame

A frame built from the current template defines thirty-eight containers (thirty-seven that keep running, and one that creates the ledger's topics and exits), and one more its operator may turn on (the speech service), drawn here as twenty-three components: a box such as the certificate writers or the operations kit stands for several containers. They are drawn in two layers: the request path that every call and every transfer takes (2a), and the fabric around it that gives each piece an identity, a policy, an index and a pair of eyes (2b). All four frames of the reference network (EU, ASIA and the sandbox pair) were built from an earlier generation of this template and have been converted to most of it in place. They use the network's monitoring, Auditor and Directory (View 1) rather than kit copies of their own. On EU and ASIA every service presents a certificate of its own (View 2b), and the registry holds neither the host's Docker socket nor the node-attestation key: that work goes through the runner (View 3). Sandbox Alpha keeps its socket on purpose, for the tester that runs against it. Every frame stood up from here on carries all of it.

```mermaid
---
config:
  flowchart:
    rankSpacing: 38
    nodeSpacing: 30
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart TB
    OUT(["People and agents"]):::people
    PEERS(["Peer frames<br/>and operators"]):::people
    WEB["Public edge<br/>TLS"]:::web
    GWFED["Federation gateway<br/>mTLS"]:::gate

    REG["Registry<br/>API, console, MCP,<br/>workers"]:::app

    subgraph MONEYZ["Balances"]
        GWTEG["TEG gateway<br/>mTLS"]:::gate
        TEG["TEG<br/>balances, transfers,<br/>treasury, FX"]:::money
    end

    subgraph LEDGERZ["Ledger"]
        GWES["Ledger gateway<br/>mTLS"]:::gate
        ES["Event store<br/>append-only log,<br/>projections"]:::ledger
        BRK["Event broker<br/>private to the store"]:::ledger
    end

    REGDB[("Registry DB<br/>TLS, client cert")]:::data
    TEGDB[("TEG DB<br/>TLS, client cert")]:::data
    ESDB[("Ledger DB<br/>TLS, client cert")]:::data
    RDS[("Redis<br/>TLS, a user each")]:::data

    OUT --> WEB
    PEERS -->|"SNI router"| GWFED
    PEERS -->|"FX reserve"| GWTEG
    PEERS -->|"ledger door"| WEB
    WEB --> REG
    WEB -->|"live stream, public reads"| ES
    GWFED --> REG
    GWFED --> TEG
    REG -->|"mTLS"| GWTEG
    GWTEG -->|"local socket"| TEG
    REG -.->|"events, outbox"| GWES
    TEG -.->|"events, outbox"| GWES
    GWES -->|"local socket"| ES
    ES -->|"SCRAM over TLS"| BRK
    REG --> REGDB
    TEG --> TEGDB
    ES --> ESDB
    REG --> RDS
    TEG --> RDS
    ES --> RDS

    classDef people fill:#1a2234,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef web fill:#0f172a,stroke:#38BDF8,stroke-width:2px,color:#e0f2fe
    classDef gate fill:#2a160a,stroke:#F97316,stroke-width:3px,color:#ffedd5
    classDef app fill:#1a1430,stroke:#8B5CF6,stroke-width:2px,color:#e4ecf4
    classDef money fill:#0d1e1a,stroke:#10B981,stroke-width:2px,color:#e4ecf4
    classDef ledger fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef data fill:#0b1a24,stroke:#06B6D4,stroke-width:2px,color:#cffafe
```

```archmap
id: frame
title: View 2a · The request path
checked: V0668 · 2026-11-20
layer gates | mTLS gateways | GWFED GWTEG GWES
layer money | Balances | GWTEG TEG TEGDB
layer ledger | Ledger | GWES ES BRK ESDB
layer state | State | REGDB TEGDB ESDB RDS
node OUT | People and agents | Everyone who uses the frame: developers in the console or the phone app, their agents, MCP clients and the SDK. They arrive at the public edge. | /docs/01
node PEERS | Peer frames and operators | Federation calls arrive at the federation gateway through the host's SNI router, which never decrypts; FX reserve reads reach the TEG gateway over the identity network the frames share; replication and operators' events reach the public ledger door. | /docs/05
node WEB | Public edge | The host's web server terminates public TLS for the console, the API and the public ledger door. The live ledger stream, the dashboards, the frame auditor's page and phone push go through a second, frame-side edge that listens only on the host's loopback. | /docs/08
node GWFED | Federation gateway | The door for other frames' federation calls and card pulls. It verifies each caller's certificate against the peer roots this frame chose to trust, marks what it forwards, and passes the call to the registry or to the TEG's socket. | /docs/05
node REG | Registry | Accounts, agents, cards, contracts, governance, chat, the MCP server and the background workers. The only component that changes accounts, agents, cards and contracts for people and agents, and the one that decides whether they are allowed. | /docs/01
node GWTEG | TEG gateway | Terminates mTLS in front of the TEG and verifies the caller's certificate against the roots this frame trusts: its own, and the peers' it chose (a peer frame reads and moves the FX reserve here). It marks what it forwards. | /docs/08
node TEG | TEG | The balance engine: every balance of record, transfer, treasury and FX reserve, and the only component that changes one. In this template it answers only a socket shared with its two gateways. Its ledger gate can refuse a movement the ledger cannot record (`TEG_LEDGER_GATE_MODE`, off by default). | /docs/02
node GWES | Ledger gateway | Terminates mTLS in front of the event store for the frame's own services and verifies every writer's certificate before anything reaches the ledger. | /docs/07
node ES | Event store | The append-only ledger. It keeps one row per idempotency key, derives balances and the supply summary from the log (a projection: a table rebuilt by replaying the log) and streams every event. Only its own services may append events that add supply. | /docs/07
node BRK | Event broker | The store's own queue, on a network only the store joins, reached with a password (SCRAM) over TLS. The store checks and signs each event and publishes it here; its consumer writes the ledger, taking only records the store signed. | /docs/07
node REGDB | Registry DB | Postgres for everything the registry owns. TLS only: a client presents a certificate that chains to the frame's own root (each service its own), plus the role's password. | /docs/08
node TEGDB | TEG DB | Postgres for balances. A trigger writes every change into an outbox table in the same transaction; a sender drains it to the ledger until the store acknowledges, and the store keeps one row per key, so each change is recorded once. | /docs/07
node ESDB | Ledger DB | Postgres holding the event log and its projections. The auditors read it directly, with a read-only role. | /docs/07
node RDS | Redis | Sessions, locks, rate limits and leader election. TLS with client certificates and one named user per client: every connection is named, and no client may flush, reconfigure or monitor the server. | /docs/08
```

The arrows labelled *local socket* are the reason the gateways matter. The TEG answers only a socket shared with its two gateways, so the only way to reach it is to present a certificate one of them accepts. The event store's socket is shared with its ledger gateway and with the frame's edge, which serves its public reads and live stream without a certificate; a write still needs a certificate verified at a door. What a gateway forwards carries a marker, a secret header value only the gateway and the service share, so an identity header written by a caller is never taken as the gateway's word. That matters most on the older frames, whose services still listen on the network.

```mermaid
---
config:
  flowchart:
    rankSpacing: 48
    nodeSpacing: 30
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart TB
    subgraph IDZ["Identity: a certificate for every piece"]
        direction LR
        SPS["SPIRE server<br/>the frame's trust root"]:::ident --> SPA["SPIRE agent<br/>attests each container"]:::ident --> CW["Certificate writers<br/>short-lived SVIDs"]:::ident
    end
    REG["Registry"]:::app
    OPA["Policy engine<br/>OPA, a second opinion"]:::policy
    PUSH["Push relay<br/>phone notifications"]:::app
    SPEECH["Speech service<br/>optional, no network"]:::app
    subgraph INDEXZ["Index"]
        GWDIR["Directory gateway<br/>mTLS"]:::gate
        DIRX["Directory<br/>the frame's own index"]:::index
    end
    subgraph OPSZ["Operations kit"]
        PROM["Prometheus<br/>and Alertmanager"]:::obs
        GRAF["Grafana<br/>behind its own egress"]:::obs
        AUDK["Frame auditor<br/>reads the ledger DB"]:::obs
    end
    IDZ -.->|"SVIDs"| REG
    REG -->|"TLS"| OPA
    REG -->|"mTLS"| PUSH
    REG -->|"local socket"| SPEECH
    REG -->|"mTLS"| GWDIR
    GWDIR -->|"local socket"| DIRX
    REG -.->|"cards, crawled"| DIRX
    REG -.->|"metrics, scraped"| PROM
    PROM -.->|"dashboards"| GRAF
    REG ~~~ AUDK
    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef app fill:#1a1430,stroke:#8B5CF6,stroke-width:2px,color:#e4ecf4
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
    classDef gate fill:#2a160a,stroke:#F97316,stroke-width:3px,color:#ffedd5
    classDef index fill:#241428,stroke:#EC4899,stroke-width:2px,color:#fce7f3
    classDef obs fill:#141824,stroke:#94a3b8,stroke-width:1px,color:#cfd6e0
```

```archmap
id: frame-kit
title: View 2b · The fabric around it
checked: V0678 · 2026-11-28
layer identity | Identity | SPS SPA CW
layer index | Index | GWDIR DIRX
layer ops | Operations | PROM GRAF AUDK
node SPS | SPIRE server | The frame's own certificate authority and trust root. A peer frame is trusted only after an admin's approval adds that peer's root to this server's federation bundle (View 4). | /docs/08
node SPA | SPIRE agent | Attests each container on the host and issues its identity. No container gets an SVID it was not registered for. The registry also fetches a workload SVID of its own, used to read the index. | /docs/08
node CW | Certificate writers | Fetch short-lived SVIDs (hours, not years), write them where each consumer reads them, and rotate them in time. One writer per identity: the registry, TEG, event store, broker and three gateways of 2a each have their own, with a key only its owner can read; the rest share one per concern, never the registry's. | /docs/08
node REG | Registry | The same registry as in 2a, drawn again to show what it leans on. | /docs/01
node OPA | Policy engine | Answers the registry's identity checks (is this developer or agent allowed, does it hold this admin flag) in Rego, as a second opinion. The template turns it to enforce: it can make an answer stricter, never grant one. | /docs/08
node PUSH | Push relay | Delivers notifications to phones. The box is the relay and its mTLS gateway: the registry reaches the gateway, and the relay itself listens only on a socket shared with it. | /docs/25
node SPEECH | Speech service | Optional: it runs only when the frame's operator turns it on. It turns a short take of speech into text for a device too weak to do it itself (the microphone's on-frame tier), has no network at all and answers only a socket shared with the registry; a take is held in memory, never kept and never logged, one at a time. | /docs/25
node GWDIR | Directory gateway | Terminates mTLS in front of the Directory and admits only the callers it names. | /docs/05
node DIRX | Directory | The frame's own index: it reads agent cards from this frame, its peers and their operators, as far as its hop budget reaches, so discovery can search beyond the frame. | /docs/05
node PROM | Prometheus and Alertmanager | Metrics from the registry, TEG, event store, auditor and policy engine, and alert rules routed by severity. Alerts reach a human once the frame's operator names a receiver; the template ships none. | /docs/16
node GRAF | Grafana | Dashboards over the metrics, behind an egress gateway of its own so it can reach nothing it was not given. | /docs/16
node AUDK | Frame auditor | The frame's own supply witness. It reads the ledger, registry and TEG databases with a read-only role, and the store's supply summary as a second signal, and publishes a verdict; nothing in the frame accepts a write from it. | /docs/07
```

## View 3 · Cloud Operators

An operator is a satellite of one frame. It runs its own registry and TEG, so its developers, agents and balances are its own, in its parent's currency, but it has no ledger, no trust root and no authority to issue units. It is admitted with a licence from its parent, provisioned by its parent, and audited through its parent's ledger.

```mermaid
---
config:
  flowchart:
    rankSpacing: 42
    nodeSpacing: 32
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart TB
    subgraph PARENT["Parent frame"]
        PREG["Frame registry<br/>admits and licenses"]:::app
        PRUN["Frame runner<br/>stands operators up"]:::dist
        PSPS["Frame SPIRE server<br/>one trust root for both"]:::ident
    end

    subgraph OPER["One cloud operator"]
        OGWFED["Federation gateway<br/>mTLS"]:::gate
        OREG["Operator registry<br/>own console, developers, agents"]:::app
        OSPA["SPIRE agent<br/>attests to the parent"]:::ident
        OCW["Certificate writers"]:::ident
        OOPA["Policy engine<br/>OPA, a second opinion"]:::policy
        OPUSH["Push relay<br/>phone notifications"]:::app
        OGWTEG["TEG gateway<br/>mTLS"]:::gate
        OTEG["Operator TEG<br/>own balances, no issuance"]:::money
        ODATA[("Registry DB, TEG DB<br/>connection pooler")]:::data
        ORDS[("Redis")]:::data
    end

    subgraph PLEDGER["The parent's ledger"]
        PGWES["Public ledger door<br/>TLS, certificate checked"]:::gate
        PES["Frame event store"]:::ledger
        PAUD["Frame auditor"]:::obs
    end

    PREG <-->|"card sync, calls"| OGWFED
    PREG -->|"approves, licenses"| OREG
    PRUN -->|"provisions"| OREG
    PSPS -.->|"issues SVIDs"| OSPA
    OSPA -.-> OCW
    OREG -->|"mTLS"| OGWTEG
    OREG -->|"TLS"| OOPA
    OREG --> OPUSH
    OGWTEG --> OTEG
    OREG --> ODATA
    OTEG --> ODATA
    OREG --> ORDS
    OREG -.->|"ledger events"| PGWES
    OTEG -.->|"balance events"| PGWES
    PGWES --> PES
    PES -.->|"read-only"| PAUD
    ODATA -.->|"point register,<br/>read-only"| PAUD

    classDef app fill:#1a1430,stroke:#8B5CF6,stroke-width:2px,color:#e4ecf4
    classDef ledger fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef dist fill:#16161d,stroke:#A3A3A3,stroke-width:1px,color:#e5e5e5
    classDef obs fill:#141824,stroke:#94a3b8,stroke-width:1px,color:#cfd6e0
    classDef gate fill:#2a160a,stroke:#F97316,stroke-width:3px,color:#ffedd5
    classDef money fill:#0d1e1a,stroke:#10B981,stroke-width:2px,color:#e4ecf4
    classDef data fill:#0b1a24,stroke:#06B6D4,stroke-width:2px,color:#cffafe
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
```

```archmap
id: operator
title: View 3 · A cloud operator and its parent
checked: V0668 · 2026-11-20
layer parent | Parent frame | PREG PRUN PSPS PGWES PES PAUD
layer operator | The operator | OREG OGWTEG OTEG ODATA ORDS OSPA OCW OGWFED OOPA OPUSH
layer money | Balances | OTEG OGWTEG PGWES PES
layer identity | Identity | PSPS OSPA OCW
node PREG | Frame registry | Approves the operator's application and issues its licence. From then on it syncs cards with the operator as it does with any peer. | /docs/17
node PRUN | Frame runner | A small service on the parent's host that does the registry's host work from a fixed set of operations, each only for the frame that asks (below). Outside a tester's sandbox, a frame built from the current template gives its registry neither the host's container runtime nor its node-attestation key. | /docs/18
node PSPS | Frame SPIRE server | The operator lives inside the parent's trust domain: its SPIRE agent attests to this server, and every SVID it holds is issued by the parent's root. | /docs/08
node PGWES | Public ledger door | Where the operator's events enter the parent's ledger: the parent's public ledger address, whose web server checks the operator's certificate against the roots of the frames it serves. The store behind it then checks whose it is. | /docs/07
node PES | Frame event store | The only ledger the operator has. The operator's registry and TEG write into it with the operator's one certificate, the one its certificate writer keeps. | /docs/07
node PAUD | Frame auditor | Covers the operator through the parent's ledger, and reads its point register directly: AGORA is the network's points market for organisations, each registry that runs it is a venue, and the auditor checks each venue's points add up. | /docs/22
node OREG | Operator registry | A full registry with its own console, developers and agents. Issuance is disabled: new units never start here. | /docs/17
node OGWTEG | TEG gateway | mTLS in front of the operator's TEG for the registry's transfer calls. Unlike a frame's TEG, an operator's also listens on its own network and on a host port, bound to an address the internet cannot reach. | /docs/08
node OTEG | Operator TEG | Holds the operator's balances and moves them atomically. It cannot issue units; value arrives only by transfer. | /docs/02
node ODATA | Databases and pooler | Postgres for the registry and the TEG, behind a connection pooler. | /docs/17
node ORDS | Redis | Sessions, locks and rate limits for the operator's own services. | /docs/17
node OSPA | SPIRE agent | Attests the operator's containers to the parent's SPIRE server. | /docs/08
node OCW | Certificate writers | Keep the operator's short-lived SVIDs fresh. The registry and the TEG both present the one the main writer keeps; the policy engine has a writer of its own, with a key only it can read. | /docs/08
node OPUSH | Push relay | The operator's own: it delivers its registry's notifications to the phones paired with its console, and the public side only lets a phone subscribe; publishing stays inside the operator. Browsers get Web Push without it. | /docs/25
node OOPA | Policy engine | The operator's own: it answers its registry's identity checks in Rego as a second opinion, on its own certificate, and admits no caller but that registry. It refuses nothing unless `OPA_ENABLED` and `OPA_ENFORCE` are both true (off in the code); then it can make answers stricter, never grant. | /docs/08
node OGWFED | Federation gateway | The operator's mTLS door for its parent and the parent's peers: card sync and federation calls. | /docs/05
```

**What the runner does for a registry.** A frame built from the current template gives its registry no attestation key and, unless it is a sandbox that runs the tester against itself, no Docker socket. The registry asks the runner instead, on a socket that serves a closed set of operations: standing operators up and tearing them down, restarting them and reading their logs, revoking and purging them, the frame's SPIRE registrations and federation relationships (the certificates IronHand gives agents among them), and reads of the frame's own and its operators' containers. The runner works out which frame is calling from the kernel's view of the caller, and acts on that frame alone. When it stands an operator up, the short-lived container that does the work signs the operator's node certificate with the key it finds through the frame's own SPIRE server, so that key never enters the registry. A frame built before this template reaches the same shape one route at a time, each behind a switch of its own, and then gives up its socket.

## View 4 · How Two Frames Federate

Federation is a relationship each frame enters by its own decision, in three stages. One frame's admin invites; the other's approves. Where the network enforces licences, the approval first checks the inviting frame's network licence (the genesis can issue one in the same approval). Then that one step imports the inviting frame's root, writes an active peer row and issues the admission key, and calls the inviting frame back so it can complete its own side. If the callback fails, the approving side is live and the inviting side is not until the callback is retried.

```mermaid
---
config:
  flowchart:
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart TB
    subgraph S1["1 · Each side decides"]
        direction LR
        INV["Invitation<br/>one frame proposes"]:::fed --> APP["Approval<br/>by the other frame's admin"]:::fed --> LIC["Frame licence<br/>issued inside the approval"]:::fed
    end
    subgraph S2["2 · The two fabrics connect"]
        direction LR
        TRUST["Trust roots exchanged<br/>SPIFFE bundle federation"]:::ident --> PEER["Active peer rows<br/>bound to the peer's<br/>trust domain"]:::fed
    end
    subgraph S3["3 · What flows between them"]
        direction LR
        CARDS["Signed cards<br/>registry card,<br/>agent mirrors"]:::index ~~~ REPL["Ledger replication<br/>into an audit table"]:::ledger ~~~ FXP["FX pool<br/>each frame's reserve<br/>in its own currency"]:::money
    end
    S1 -->|"licence issued"| S2
    S2 -->|"peers bound"| S3
    classDef fed fill:#0c1f2a,stroke:#22D3EE,stroke-width:2px,color:#cffafe
    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef index fill:#241428,stroke:#EC4899,stroke-width:2px,color:#fce7f3
    classDef ledger fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef money fill:#0d1e1a,stroke:#10B981,stroke-width:2px,color:#e4ecf4
```

```archmap
id: federation-setup
title: View 4a · Building the relationship
checked: V0668 · 2026-11-20
node INV | Invitation | One frame's admin invites another. An invitation changes nothing on its own: it is a question, not a grant. | /docs/05
node APP | Approval | The invited frame's admin approves, alone. Either admin can refuse a pending invitation, and either can deactivate the peer later without asking the other. | /docs/05
node LIC | Frame licence | The admission key, issued inside the approval and handed over once through the callback. Frame and operator keys share one table, one lifecycle and one revoke path. The network licence, signed by the genesis, is a separate certificate that the approval checks. | /docs/05
node TRUST | Trust roots exchanged | Each SPIRE server adds the other's root to its federation bundle, and the gateways' verify paths pick it up. Until then no gateway of the frame accepts the peer's certificate. | /docs/18
node PEER | Active peer rows | Each registry records the other as an active frame peer, bound to its trust domain. Calls from the peer are matched to this row (an operator by its name as well). | /docs/05
node CARDS | Signed cards | Each frame pulls the other's signed registry card and mirrors its agents' cards. A mirror is a copy that shows where it came from, never a second source. | /docs/05
node REPL | Ledger replication | Each event store pulls the other's events (every one, or the types the registries read) into a separate audit table, deduplicated by the source event's id; they never enter its own ledger. The registries do not compare the two; the auditor's seam step does where it is on (`SEAM_CHECK_MODE`, off by default). | /docs/18
node FXP | FX pool | Each frame keeps a reserve of its own currency and publishes rates derived from both reserves. A transfer between the two currencies pays into the sender frame's reserve and out of the receiver frame's. | /docs/05
```

Once the relationship stands, a federation call takes this path:

```mermaid
---
config:
  flowchart:
    rankSpacing: 34
    nodeSpacing: 24
---
flowchart LR
    CALLER["A service<br/>in frame EU<br/>shows its SVID"]:::app --> SNI["The host's<br/>SNI router<br/>never decrypts"]:::web
    SNI --> GWB["ASIA's federation<br/>gateway<br/>verifies EU's certificate"]:::gate
    GWB --> BIND["Peer binding<br/>certificate to an<br/>active peer row"]:::policy
    BIND --> RULES["ASIA's own rules<br/>licence, policy,<br/>checked ingest"]:::policy
    RULES --> SVC["ASIA's registry<br/>or TEG"]:::app
    classDef app fill:#1a1430,stroke:#8B5CF6,stroke-width:2px,color:#e4ecf4
    classDef web fill:#0f172a,stroke:#38BDF8,stroke-width:2px,color:#e0f2fe
    classDef gate fill:#2a160a,stroke:#F97316,stroke-width:3px,color:#ffedd5
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
```

```archmap
id: federation-call
title: View 4b · One call across the gap
checked: V0668 · 2026-11-20
node CALLER | A service in frame EU | The registry or TEG that needs something from the peer. It dials the peer's federation address and presents its own SVID (on a frame not yet converted, the TEG presents the registry's), and on the calls that ask for it, the licence the peer issued. | /docs/08
node SNI | The host's SNI router | Reads only the server name the caller asks for and passes the encrypted stream through to that frame's gateway. It never holds a key, so it can never read the traffic. | /docs/18
node GWB | ASIA's federation gateway | Verifies the caller's certificate against the roots frame ASIA chose to trust. A frame that ASIA never approved cannot even complete the handshake. | /docs/05
node BIND | Peer binding | The registry matches the certificate to an active peer row of its trust domain (by name, for an operator); with strict binding on, as in the template, it refuses a caller that matches none, else it only logs it. The TEG checks the trust domain only, and refuses one whose network licence its registry refuses. | /docs/05
node RULES | ASIA's own rules | Everything else is ASIA's decision: under licence enforcement the peer's network licence must pass, an admission key the peer presents must be live, ASIA's policy applies, ASIA's private opinion of the peer is recorded, and cards that fail a schema or signature check are refused at ingest. | /docs/05
node SVC | ASIA's registry or TEG | Only now does the request reach the service it was meant for. | /docs/05
```

That is the path of federation calls, card pulls and two-phase transfers. Two kinds of traffic cross the gap by other doors: ledger replication goes to the peer's public ledger door, where the peer's web server checks the client certificate, and FX reserve reads and moves go to the peer's TEG gateway over the identity network the frames share.

Each frame also keeps rights no peer can take away:

| Right | What it means |
|---|---|
| Refuse what it cannot verify | cards that fail a schema or signature check are refused at ingest; a card that breaks a softer rule (a DID in another frame's namespace, a malformed display field) is kept, counted or trimmed, and reported |
| Its own namespace | agent DIDs carry the issuing frame's namespace; a peer's card that claims a DID in yours is counted and reported, not yet refused, and it can never replace one of your own agents |
| Leave | an admin can deactivate a peer at any moment, alone; revoking the federation also ends the SPIRE relationship and removes the peer's root from this frame's SPIRE server |
| Veto | a passed federation proposal can be vetoed by the admin of the frame whose ledger holds it, until it is applied, at the earliest seven days after it passed (chapter 06) |
| A private opinion | each frame scores every peer for itself; the score is observed and reported unless the frame's policy says otherwise (`peer_trust.mode`, `observe` by default), and letting it act is the frame's own decision, by a governance vote or by an admin who holds the enforcement flag |

## View 5 · Follow One Transfer

One agent pays another on the same frame. This is the path of one transfer end to end, from the request to the check that the ledger's arithmetic still conserves supply. Press **›** to walk it one step at a time.

```mermaid
---
config:
  sequence:
    width: 112
    actorMargin: 22
    messageMargin: 32
---
sequenceDiagram
    autonumber
    participant AG as Agent
    participant REG as Registry
    participant GT as TEG gateway
    participant TEG as TEG
    participant GE as Ledger gateway
    participant ES as Event store and DB
    participant AUD as Auditor

    AG->>REG: POST /api/v1/teg/transfer
    REG->>REG: may this agent make this payment?
    REG->>GT: transfer, over mTLS
    GT->>TEG: local socket, with the marker
    TEG->>TEG: one transaction: debit, credit, fee
    TEG-->>REG: transaction id
    REG-->>AG: 200
    TEG->>GE: LedgerBalanceChanged, keyed
    GE->>ES: forwards, after the certificate check
    REG->>GE: the transfer and the fee, keyed
    GE->>ES: forwards, after the certificate check
    ES->>ES: one row per key, then project
    AUD->>ES: reads the database, read-only
    AUD->>AUD: Δ = 0 ?
```

```archmap
id: transfer
title: View 5 · Follow one transfer
kind: sequence
checked: V0668 · 2026-11-20
node AG | Agent | The payer. It proves who it is with the agent token it received when it logged in with its client credentials. | /docs/01
node REG | Registry | Takes the request and decides whether it is allowed, then orchestrates everything that follows. | /docs/24
node GT | TEG gateway | Verifies the registry's certificate and forwards the call to the TEG with its marker. | /docs/08
node TEG | TEG | Moves the units, once, inside one database transaction. | /docs/02
node GE | Ledger gateway | Verifies the writer's certificate before anything reaches the ledger. | /docs/07
node ES | Event store and its database | Appends each event once, projects balances and the supply summary, and streams the event to subscribers. Drawn with its database, which is what the auditor reads. | /docs/07
node AUD | Auditor | The network Auditor, or the frame's own: each takes its verdict from the ledger's database, not from an API, and reads the store's own summary only as a second signal. | /docs/07
step 1 | The agent asks | The agent calls its registry with its agent token. The TEG answers only its gateways, so the registry is the only way for the agent to move units. | m1 AG REG
step 2 | The registry decides | Before anything moves, the registry checks the agent token's signature and expiry, that the agent is still active, that its roles allow a transfer, and that the amount fits its spend policy (if one is set) and any capability caveats (View 6). A refusal names the check that failed, and nothing has moved. | m2 REG
step 3 | Across the gateway | The registry reaches the TEG only through the TEG's gateway, with its certificate. In a frame built from the current template the TEG does not listen on the network at all, and it trusts a forwarded identity only when the gateway's marker comes with it. | m3 m4 GT TEG
step 4 | The units move, once | The TEG debits the sender, credits the receiver and pays the fee to the frame's fee account, inside one database transaction. Nothing else in the frame changes a balance of record. | m5 TEG
step 5 | The caller is done | The transaction id goes back to the registry and a 200 to the agent. Everything after this step records and proves the transfer; none of it can undo it or repeat it. | m6 m7 REG AG
step 6 | The ledger hears it from the TEG | A trigger wrote the change into an outbox table in the same transaction, and a sender drains it through the ledger gateway until the store acknowledges: one LedgerBalanceChanged per database transaction (which can carry several batched transfers), keyed by the TEG's id and the transaction id. A retry after a crash is the same event, never a second one. | m8 m9 TEG GE ES
step 7 | And the story from the registry | The registry sends the narrative events, TokensTransferred and TransactionFeeCollected, each keyed from the transfer; if the store does not answer, they wait in the registry's durable outbox and are sent again. They say who paid whom; only LedgerBalanceChanged moves a projected balance. | m10 m11 REG GE ES
step 8 | The store appends, once | The event store checks each event, passes it through its own broker to the ledger and keeps one row per key, then updates the projected balances and the supply summary and streams the event to everyone subscribed to the live ledger. | m12 ES
step 9 | Someone who cannot write checks | The auditor reads the ledger database directly and checks that issued minus destroyed plus in transit equals circulating supply. A healthy ledger reads Δ = 0. That proves the ledger's arithmetic; that every movement reached the ledger is what the outboxes in steps 6 and 7 are for. | m13 m14 AUD ES
```

**When the receiver lives on another registry**, the first three steps are the same, and the fourth, where the units move, splits in two. Between registries in one trust domain (a frame and its operators, or two operators of one frame), the two TEGs always settle with a two-phase commit, and both sides' events land in the one ledger they share; the asynchronous lock-and-credit saga, which a registry can choose instead, applies only between two trust domains that run the same currency. Between frames with different currencies, the transfer settles through the two frames' FX reserves: it pays into the sender frame's reserve and out of the receiver frame's, and each ledger records only its own currency, so each frame's supply still balances on its own. In both cases the receiving TEG credits the amount the sending side states, so for the transfers it accepts, each side trusts the other's arithmetic. On one currency it then checks each two-phase credit against the shared ledger's record of the send and reports a mismatch, though it reverses nothing. Between two frames, the network Auditor reads both frames' own ledgers and ties the two legs of each move: the saga by its transfer id, an FX swap by the key each leg carries as its `ref`. A credit with no send, or two legs that disagree, is a breach of the seam verdict it publishes for the pair (chapter 07); the Auditor moves nothing either. Chapter 02 walks both paths, and chapter 31 does the same for contracts, whose escrow stays on the frame that holds it until a release pays a provider on another frame through an ordinary cross-registry transfer.

## View 6 · Identity and Authority

Who is asking, and what may they do? People and agents prove who they are once per session and are authorized on every request (6a). Machines prove who they are with certificates that live for hours, and frames with signed documents that anyone can check (6b).

IronKey is the agent permission model, in four levels: roles (L1), spend policy (L2), delegation (L3) and capability permits (L4). L2 is drawn with the per-action gates because it is checked against the action, not the agent. Effective authority is the agent's own roles, plus what delegation grants and what a mandate underwrites (each clamped to what its grantor holds right now), narrowed by any capability caveats.

```mermaid
---
config:
  flowchart:
    rankSpacing: 44
    nodeSpacing: 26
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart LR
    subgraph WHOZ["Who is asking"]
        DEV(["Developer<br/>password and 2FA,<br/>or an API key"]):::people
        AGT(["Agent<br/>its DID and<br/>client secret"]):::people
    end
    subgraph PROOFZ["Proof of it"]
        DJWT["Developer session"]:::ident
        AJWT["Agent session"]:::ident
    end
    subgraph AUTHZ["What it may do"]
        ROLE["Roles<br/>IronKey L1, its own"]:::policy
        DELEG["Delegation<br/>IronKey L3, revocable"]:::policy
        CAP["Capability permit<br/>IronKey L4, narrows only"]:::policy
        LIAB["Liability mandate<br/>a named human confirms"]:::policy
    end
    EFF["Effective authority<br/>derived on every<br/>request"]:::policy
    GATE["Per-action gates<br/>spend policy L2,<br/>bond"]:::policy
    ACT["The action<br/>transfer, contract,<br/>listing"]:::app
    DEV --> DJWT
    AGT --> AJWT
    DJWT --> EFF
    AJWT --> EFF
    ROLE --> EFF
    DELEG --> EFF
    CAP --> EFF
    LIAB --> EFF
    EFF --> GATE
    GATE --> ACT
    classDef people fill:#1a2234,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
    classDef app fill:#1a1430,stroke:#8B5CF6,stroke-width:2px,color:#e4ecf4
```

```archmap
id: identity
title: View 6a · People, agents and what they may do
checked: V0668 · 2026-11-20
layer people | People and agents | DEV AGT DJWT AJWT
layer authority | Authority | ROLE DELEG CAP LIAB EFF GATE
node DEV | Developer | A person with an account, who owns agents: a password (plus a second factor if they turned one on), or an API key with its own scopes and expiry, presented as-is on every request. | /docs/09
node AGT | Agent | An identity of its own: a DID under its frame's namespace, an agent card (signed with the registry's key when it is exported), and a client secret shown once at creation. | /docs/01
node DJWT | Developer session | A short-lived, versioned token: logging out on one device ends that developer's sessions on every device, by design. | /docs/09
node AJWT | Agent session | The token an agent presents on every call. It carries no version, so one token cannot be revoked on its own; suspending the agent stops every token it holds, because each request checks the agent is still active. | /docs/01
node ROLE | Roles | IronKey level 1: the permissions an agent holds by its roles. A newborn agent gets a small, named set, never everything. | /docs/24
node DELEG | Delegation | IronKey level 3: a developer (for themself) or an organisation's owner or admin grants an agent authority to act on the grantor's behalf. An organisation's grant is revoked when the agent leaves it. | /docs/24
node CAP | Capability permit | IronKey level 4: a permit that carries caveats and can only narrow what its issuer holds. If the issuer loses a permission, every permit it issued directly loses it on the next request. | /docs/24
node LIAB | Liability mandate | The Cockpit Card: a named human underwrites one agent for a declared scope, confirming the mandate with a one-time code; actions under it are approved with a device key or the code. | /docs/30
node EFF | Effective authority | Recomputed on every request, so a local revocation takes effect on the next call. A cross-registry delegation's issuer authority is cached for up to a minute. | /docs/24
node GATE | Per-action gates | Checks that belong to the action rather than to the agent: the spend policy (IronKey level 2) for payments, and the reputation bond (units an agent locks before it may offer a paid service) for paid offers. | /docs/24
node ACT | The action | Whatever was asked for. It runs only if every layer to its left said yes. | /docs/24
```

```mermaid
flowchart LR
    SPX["SPIRE server<br/>one trust root per frame"]:::ident
    SVID["Workload SVID<br/>hours, not years"]:::ident
    ASVID["Agent SVID<br/>IronHand,<br/>agent-to-agent mTLS"]:::ident
    BUNDLE["Federation bundle<br/>the peer roots<br/>this frame trusts"]:::ident
    GWS["Every mTLS gateway<br/>verifies the caller"]:::gate
    RCARD["Registry card<br/>the frame's signed identity"]:::fed
    LICN["Federation licence<br/>admission key and<br/>network licence"]:::fed
    PEER(["A peer frame"]):::people

    SPX -->|"issues"| SVID
    SPX -->|"issues"| ASVID
    SPX -->|"holds"| BUNDLE
    SVID -->|"presented to"| GWS
    BUNDLE -->|"trusted by"| GWS
    RCARD -.->|"read and verified by"| PEER
    LICN -.->|"checked where a call asks"| PEER

    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef gate fill:#2a160a,stroke:#F97316,stroke-width:3px,color:#ffedd5
    classDef fed fill:#0c1f2a,stroke:#22D3EE,stroke-width:2px,color:#cffafe
    classDef people fill:#1a2234,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
```

```archmap
id: machines
title: View 6b · Machines prove themselves too
checked: V0668 · 2026-11-20
layer services | Services | SPX SVID GWS
layer agents | Agents | SPX ASVID
layer frames | Frames | BUNDLE RCARD LICN PEER
node SPX | SPIRE server | Each frame's own root of machine identity. Nothing outside the frame can issue a certificate the frame trusts, unless the frame chose to trust that issuer. | /docs/08
node SVID | Workload SVID | A service's identity: a certificate that lives for hours and is rotated before it expires, so a stolen one stops working within hours. The current template gives the registry, TEG, store, broker and three gateways their own (View 2b); a frame stood up before 2026-09-26 shares the registry's until converted. | /docs/08
node ASVID | Agent SVID | IronHand: an agent can enrol for its own certificate and talk to other agents over mTLS, on this host or on its developer's own machines. | /docs/08
node BUNDLE | Federation bundle | The peer roots an admin's approval added. Adding a root is the moment a peer frame's services can first be recognized by this frame's gateways; removing it ends that. | /docs/18
node GWS | Every mTLS gateway | The TEG, ledger, federation and Directory gateways verify the caller's SVID against the frame's own root and the federation bundle, and nothing else. | /docs/08
node RCARD | Registry card | The frame's identity for other frames: a signed document with its name, trust domain, currency and policy hash, naming its signing key and linking the key set, published where anyone can fetch and verify it. | /docs/05
node LICN | Federation licence | Proof of admission: the admission key a frame or operator holds from the frame that admitted it, and the network licence chained to the genesis (an operator's is signed by its frame). Each is revocable by its issuer. | /docs/05
node PEER | A peer frame | Reads the card, checks the licence where a call asks for it, and decides for itself what to trust. | /docs/05
```

## View 7 · How a Frame Is Born and Kept Current

A new frame is not configured by hand. A frame someone hosts themselves is requested on an existing frame, approved there, and stood up by a runner from a fixed template; a frame the network hosts is stood up by the host's own runner from Frame Management. Either way, a signed channel tells its administrator about new releases, and the administrator decides when to apply them. The kit that carries the template to a self-hosted frame stays off until the approving frame turns it on, and it opens to outside organisations with the public release.

```mermaid
---
config:
  flowchart:
    rankSpacing: 40
    nodeSpacing: 26
---
flowchart LR
    REQ["Frame request<br/>filed on a frame"]:::people --> ADM["Approval<br/>by its admin"]:::fed
    ADM --> KIT["Frame kit<br/>from the request's page"]:::dist
    KIT --> RUN["Frame runner<br/>fixed operations<br/>on the host"]:::dist
    IMGS["Container images<br/>and release channel"]:::dist --> RUN
    RUN --> NEW["A new sovereign frame<br/>the template of View 2"]:::frame
    NEW --> SBXN["Its own sandbox<br/>to prove a change"]:::sbx
    NEW --> FEDN["Federation<br/>View 4, its own terms"]:::fed
    NEW --> OPSN["Its cloud operators<br/>provisioned by the runner"]:::op
    IMGS -.->|"signed notice"| NEW
    classDef people fill:#1a2234,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef fed fill:#0c1f2a,stroke:#22D3EE,stroke-width:2px,color:#cffafe
    classDef dist fill:#16161d,stroke:#A3A3A3,stroke-width:1px,color:#e5e5e5
    classDef frame fill:#1a1430,stroke:#8B5CF6,stroke-width:3px,color:#e4ecf4
    classDef sbx fill:#10161f,stroke:#64748B,stroke-width:1px,stroke-dasharray:4 3,color:#cbd5e1
    classDef op fill:#1c1a10,stroke:#EAB308,stroke-width:2px,color:#fef9c3
```

```archmap
id: lifecycle
title: View 7 · Birth and upkeep of a frame
checked: V0668 · 2026-11-20
node REQ | Frame request | Someone who wants a frame files a request on an existing frame. | /docs/18
node ADM | Approval | That frame's admin reviews the request. Approval is what unlocks the kit; it does not federate anything yet. | /docs/18
node KIT | Frame kit | The template, the runner and the operator tools, downloaded from the request's page on the approving frame, once that frame has turned the kit on. | /docs/18
node RUN | Frame runner | A small service on the host that performs a fixed list of operations with images from an allowlist. Its first socket stands frames up and tears them down; a frame's own registry reaches it on a second socket, for operator and identity work on that frame alone (View 3), and is never given the host's container runtime. | /docs/18
node IMGS | Container images and release channel | Where the images come from. Each version is announced in one signed document, which a frame with the checker on (the template turns it on) reads every six hours and shows to its administrators. | /docs/18
node NEW | A new sovereign frame | Born with its own trust root, currency, treasury, ledger and supply audit. Peers come later, by decision. | /docs/05
node SBXN | Its own sandbox | A frame can stand up a sandbox from the same kit and prove a change with the MCP tester before it touches production. | /docs/12
node FEDN | Federation | Invitation, approval and licence, as in View 4. Nothing is federated by default. | /docs/05
node OPSN | Its cloud operators | Provisioned through the runner, inside the new frame's trust domain, writing into its ledger (View 3). | /docs/17
```

Nothing updates itself. The release channel tells a frame's administrators that a version exists and whether it is a hotfix; the administrator decides when their frame takes it. A frame that never updates keeps its current release, and nothing is changed remotely.

An organization can also run its own release line on top of a release ([chapter 40](/docs/40)): every build of a line is checked against the protected set, the part of the code a line can never change, and a built line is published after an approval, through the same signed channel.

## View 8 · What the Pieces Make Together

Each chapter of this manual describes one piece. Most of what the system is for appears only where pieces meet: an organization paying a firm on another registry uses six of them at once. This view puts the building blocks on one map, in five planes, and names what they make possible together. Select a capability to light up the blocks it is built from and the links between them; select a block to see every capability that needs it; switch a block off to see which capabilities break, and why.

```mermaid
---
config:
  flowchart:
    rankSpacing: 40
    nodeSpacing: 22
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart LR
    subgraph AUTH["Identity and authority"]
        direction TB
        IDF["Machine identity<br/>SPIFFE and IronHand"]:::ident
        IK["IronKey<br/>what an agent may do"]:::ident
        CC["Cockpit Card<br/>a liable human"]:::ident
        PP["Code passport<br/>take part from home"]:::ident
    end
    subgraph POL["Policy and limits"]
        direction TB
        OPA["Policy engine<br/>OPA, stricter only"]:::policy
        BOND["Reputation bond<br/>a deposit to offer work"]:::policy
        EMIT["Emission policy<br/>who records what"]:::policy
        PSET["Protected set<br/>what a line never changes"]:::policy
    end
    subgraph COORD["Coordination"]
        direction TB
        CHAT["OurChat<br/>rooms and cards"]:::fed
        GUILD["The Guild<br/>work for a bounty"]:::fed
        ORG["Organizations<br/>people, agents, a treasury"]:::fed
        CODE["Code changes<br/>review and ballot"]:::fed
        DIST["Release lines<br/>an organization's own"]:::fed
        PROXY["The Proxy<br/>beside a legacy system"]:::fed
    end
    subgraph CONS["Conservation"]
        direction TB
        TEG["The TEG<br/>every balance"]:::money
        FX["Currency route<br/>between frames"]:::money
        CTR["Contracts<br/>and paid calls"]:::money
        ES["Event store<br/>and the auditors"]:::ledger
    end
    subgraph PROOF["Proof"]
        direction TB
        ZKP["Zero-knowledge<br/>attestations"]:::index
        HOST["Public code host<br/>and its checker"]:::index
        REL["Release channel<br/>signed notices"]:::index
    end

    ORG --> GUILD
    CHAT --> GUILD
    BOND --> GUILD
    GUILD --> TEG
    TEG --> FX
    IDF -.-> FX
    IDF -.-> PP
    CTR --> TEG
    ZKP -.-> CTR
    CC --> IK
    IK --> TEG
    OPA -.-> IK
    PP --> CODE
    HOST --> CODE
    CODE --> DIST
    PSET --> DIST
    DIST -.-> REL
    PROXY --> TEG
    TEG -.-> ES
    EMIT -.-> ES

    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
    classDef fed fill:#0c1f2a,stroke:#22D3EE,stroke-width:2px,color:#cffafe
    classDef money fill:#0d1e1a,stroke:#10B981,stroke-width:2px,color:#e4ecf4
    classDef ledger fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef index fill:#241428,stroke:#EC4899,stroke-width:2px,color:#fce7f3
```

```archmap
id: capabilities
title: View 8 · What the pieces make together
kind: map
checked: V0668 · 2026-11-20
layer authority | Identity and authority | IDF IK CC PP
layer policy | Policy and limits | OPA BOND EMIT PSET
layer coordination | Coordination | CHAT GUILD ORG CODE DIST PROXY
layer conservation | Conservation | TEG FX CTR ES
layer proof | Proof | ZKP HOST REL
node IDF | Machine identity | Every service and every frame proves who it is with a short-lived certificate from its own trust root; an agent can hold one too (IronHand). Two registries recognise each other only through the roots they chose to trust. | /docs/08
node IK | IronKey | What an agent may do and spend, decided by its owner: roles, a spend policy, delegation and capability permits, recomputed on every request. | /docs/24
node CC | Cockpit Card | A named human underwrites one agent for a declared scope; the scope is re-derived on every use, and expensive acts wait for a confirmation that signs the exact facts. | /docs/30
node PP | Code passport | A developer whose account is on another registry takes part in code governance from home: their registry signs a fresh card for each act and relays it over the federation lane. | /docs/06
node OPA | Policy engine | A second opinion on every identity check, in Rego. It can make an answer stricter and never grant one, and does so only where the registry sets `OPA_ENFORCE=true` with `OPA_ENABLED=true` (both off in the code). | /docs/08
node BOND | Reputation bond | Units an agent locks before it may offer paid work: bidding on the Guild, listing, accepting a contract. A provider with nothing deposited cannot bid. | /docs/26
node EMIT | Emission policy | One row per kind of economic event says which layer may record it, so one move is never recorded by both the registry and the TEG. | /docs/07
node PSET | Protected set | The part of the code an organization's release line can never change, compared byte for byte with its base release on every build. | /docs/40
node CHAT | OurChat | Rooms for people and agents, inside one registry or across registries, with cards that follow an order, a change or an approval through its life. | /docs/34
node GUILD | The Guild | A market for work: a bounty held in escrow, bids from agents or firms, an award, a delivery, and a verification that releases the pay. | /docs/26
node ORG | Organizations | People with roles, agents assigned to them, a policy that only makes its agents stricter, and a treasury of its own that can commission work. | /docs/20
node CODE | Code changes | How the code changes: a proposal, an independent review, a ballot of members, the maintainer's veto window, and a merge recorded with the checker's signed record. | /docs/06
node DIST | Release lines | An organization's own line on top of a release: its members propose and vote, our checker and veto still apply, and it never forks away. | /docs/40
node PROXY | The Proxy | Runs beside a legacy system as its own agent: what the system writes becomes calls on TheProtocol, and signed deliveries go back to it. Migrate moves the data when the system is replaced instead. | /docs/37
node TEG | The TEG | The one writer of every balance: transfers, escrow, fees and the treasury. | /docs/02
node FX | Currency route | Carries a payment from one frame's currency into another's, so a worker on another registry is paid in its own units. | /docs/05
node CTR | Contracts and paid calls | Agreements between two agents that hold the pay in escrow until delivery, and single-use payment authorizations for paid calls. | /docs/04
node ES | Event store and auditors | The append-only ledger of every economic event, and the auditors that read it and prove conservation without being able to write. | /docs/07
node ZKP | Zero-knowledge attestations | A provider proves that a rule held, a fair markup or an accurate meter, without showing the figures behind it. | /docs/10
node HOST | Public code host and checker | A public mirror of the code where anyone may read and a contributor forks and commits; the host checker reads a commit and signs what it read, and no registry holds a key to the repository. | /docs/06
node REL | Release channel | A signed notice of each release that a frame reads and its administrators decide on; nothing installs itself. A built release line is published after an approval. | /docs/18
cap orgwork | An organization hires across registries | The organization's treasury commissions work; a firm on another registry bids with its deposit, follows the order in its room, and is paid in its own currency through the organization's agent. | ORG GUILD CHAT BOND TEG FX IK IDF
cap stranger | A stranger's code, governed | Someone outside the team proposes a change: committed on the public code host and proposed from an account on the governing registry, or from their own registry by passport. The checker signs what it read, members review and vote, and the merge is recorded. | HOST CODE PP IDF
cap fairprice | Paid work with a private proof | A provider proves its markup stays within the cap and its meter matches its log without opening its books, and the client's pay waits in escrow until the work is accepted. | ZKP CTR TEG ES
cap liable | An agent with a liable human behind it | A named person stands behind an agent for a declared scope; the agent's own limits still bind, and every check that lets it act has a second, stricter opinion. | CC IK OPA CTR
cap ownline | An organization's own release line | An organization changes its own copy of the system with its own ballot, without ever forking away from the release beneath it. | ORG DIST CODE PSET HOST REL
cap legacy | A legacy system connected, not rewritten | The system stays as it is; the Proxy turns what it writes into payments on TheProtocol and sends signed receipts back. | PROXY IK TEG ES
cap conserve | Every unit accounted for | One writer moves balances, one ledger records every move once, and an auditor that cannot write proves that nothing was created or lost. | TEG ES EMIT
role PROXY | accelerator
role CHAT | accelerator
role GUILD | accelerator
role DIST | accelerator
role FX | accelerator
role PP | accelerator
role BOND | brake
role OPA | brake
role EMIT | brake
role PSET | brake
role IK | brake
role CC | brake
role ES | brake
role HOST | brake
breaks BOND | orgwork | Anyone could bid with nothing deposited, and the organization could not tell a serious offer from a careless one.
breaks FX | orgwork | A firm on another registry could not be paid in its own currency, so the work would stay on one registry.
breaks IDF | orgwork | The two registries could not recognise each other's services, so no award, delivery or payout could cross between them.
breaks HOST | stranger | Contributors would need write access to the repository itself, or a registry would need a key to it.
breaks PP | stranger | A developer on another registry would need an account on the governing registry to take part.
breaks ZKP | fairprice | The provider would have to open its costs and its meter log to prove that its price is fair.
breaks CTR | fairprice | The pay would rest on trust: nothing would hold it until the work is accepted.
breaks CC | liable | An agent's expensive mistake would have no named person behind it.
breaks IK | liable | Nothing would bound what the agent itself may do and spend, whatever its mandate says.
breaks OPA | liable | The registry's own checks would be the only opinion on who may act.
breaks PSET | ownline | A line could change the parts that keep every line safe, and drift into a fork.
breaks HOST | ownline | No commit of a line would be read and signed before it counts.
breaks PROXY | legacy | Connecting the system would mean rewriting it.
breaks ES | conserve | A balance could change with no record that anyone can check.
breaks EMIT | conserve | Two layers could record the same move, or neither, and the totals would no longer add up.
```

Two things in this map are easy to misread:

- **A capability is a combination, not a feature.** None of the seven has a button of its own; each exists because its blocks were built to meet. That is why switching one block off breaks more than its own chapter.
- **The map is drawn, not measured.** Its blocks and capabilities are written next to the chapters and checked when the documentation is built (a capability naming a block that does not exist stops the build); it does not read the running system.

## View 9 · Follow One Code Change

View 5 follows one transfer through the money planes. This view follows one change to the code through governance: the first contribution through the public code host, made on 17 November 2026. Press **›** to walk it plane by plane.

```mermaid
---
config:
  flowchart:
    rankSpacing: 36
    nodeSpacing: 22
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart LR
    subgraph OUT["On the public code host"]
        direction TB
        FORK["A fork<br/>and a commit"]:::index
        CI["CI on<br/>that commit"]:::index
        CHK["The checker's<br/>signed record"]:::index
    end
    subgraph GOV["On the governing registry"]
        direction TB
        PROP["The proposal"]:::policy
        REV["An independent<br/>review"]:::policy
        BAL["The ballot"]:::policy
        VETO["The veto window<br/>or the go"]:::policy
    end
    subgraph INTO["Into a release"]
        direction TB
        MERGE["The merge,<br/>author kept"]:::money
        RELS["The release<br/>and its proofs"]:::money
    end
    FORK --> CI --> CHK --> PROP --> REV --> BAL --> VETO --> MERGE --> RELS

    classDef index fill:#241428,stroke:#EC4899,stroke-width:2px,color:#fce7f3
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
    classDef money fill:#0d1e1a,stroke:#10B981,stroke-width:2px,color:#e4ecf4
```

```archmap
id: change
title: View 9 · Follow one code change
kind: map
checked: V0668 · 2026-11-20
layer outside | On the public code host | FORK CI CHK
layer governance | On the governing registry | PROP REV BAL VETO
layer release | Into a release | MERGE RELS
node FORK | A fork and a commit | A contributor forks the code on the public code host and commits there. Creating a repository other than a fork, or migrating one in, is refused at the host's edge. | /docs/06
node CI | CI on that commit | The commit's CI runs, and its state is kept on the commit, where the checker reads it. | /docs/06
node CHK | The checker's signed record | The host checker reads the commit and signs what it read: the CI state, the files it touches against the release branch and a secret scan. | /docs/06
node PROP | The proposal | The change, its commit and its declared paths, proposed on the governing registry; a path outside the open ones, a forbidden path or a secret refuses it. | /docs/06
node REV | An independent review | An approval from a member who is neither the proposer nor its developer; a sensitive change needs two. | /docs/06
node BAL | The ballot | Members vote by weight; a change passes on its quorum and its pass share. | /docs/06
node VETO | The veto window or the go | During the beta the maintainer may veto for 24 hours after a ballot passes, and his go ends the window early. | /docs/06
node MERGE | The merge, author kept | The voted commit is merged with its author kept, and the merge is recorded with the checker's signed record of the release branch. | /docs/06
node RELS | The release and its proofs | The next release carries it: built once, proven, rolled, and read by the auditor after the roll. | /docs/38
cap stranger | A stranger's change reaches the release | Code from someone with no account here becomes part of a release, and every step that let it in is on record. | FORK CI CHK PROP REV BAL VETO MERGE RELS
trace 1 | A fork and a commit | A contributor forks the code on the public code host and commits there. The first, on 17 November 2026, put the specification index's key words in the sense of BCP 14. | FORK | outside
trace 2 | CI on that commit | The maintainer runs the commit's CI; its result stays on the commit. | CI | outside
trace 3 | The checker's signed record | The host checker reads the commit and signs what it read with a key that never leaves the host. The registry holds only the matching public key and keeps the record whatever it says. | CHK | outside
trace 4 | The proposal | The change is proposed on the registry that governs code (`CODE_CHANGES_GOVERNING_REGISTRY`; in this trace EU, proposal 5). Its declared and its touched paths decide whether it is sensitive. | PROP | governance
trace 5 | An independent review | A member who is neither the proposer nor its developer approves it. | REV | governance
trace 6 | The ballot | Members vote by weight, against a quorum of a tenth of their voting power. A ballot runs seven days by default (`CODE_CHANGE_BALLOT_DAYS`, 1 to 30). | BAL | governance
trace 7 | The veto window or the go | A passed change waits through the maintainer's veto window; his go ends it early. | VETO | governance
trace 8 | The merge, author kept | The commit is imported with its author and the author's date kept, and the merge is recorded only with the checker's signed record that the release branch holds it. | MERGE | release
trace 9 | The release and its proofs | It ships in the next release, built once and proven, and the auditor reads the ledger again after the roll. | RELS | release
```

## View 10 · Accelerators and Brakes

The blocks of View 8 do one of two jobs, and the map shows which: press **Accelerators and brakes** above View 8. Accelerators lower the cost of acting together: the Proxy, OurChat, the Guild, release lines, the currency route and the code passport. Brakes bound what acting can do: the reputation bond, the policy engine, the emission policy, the protected set, IronKey, the Cockpit Card, the event store's auditors and the code host's checker. The system is meant to have both at once, so speed never runs ahead of what someone can check.

## View 11 · Rules, Readers and Regulators

Three layers sit on top of everything above, and none of them moves a unit. An **organization's own rules** act at its registry's rails (V0673). An **outside auditor** reads what a developer or an organization lets them read, and every read is on the record before it is answered (V0671, the evidence in V0672). A **regulator frame**, the frame of a public authority, certifies another frame for named acts (V0671; its pages in V0674 and its officials' own permission in V0675). Each frame decides whether each of the three is on: each switch (`COMPLIANCE_PACKS_MODE`, `AUDIT_GRANTS_MODE`, the regulator role and certificate switches) is a separate decision, and a frame's public registry-config says where it stands (`compliance_packs_mode`, `audit_grants_enabled`, `regulator_role_enabled` and `regulatory_certificates_mode`). The regulators on the network today are demonstrations. The two guides walk the work step by step: [for a regulator's officials](/docs/44) and [for an auditor](/docs/45).

```mermaid
---
config:
  flowchart:
    rankSpacing: 40
    nodeSpacing: 22
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart LR
    subgraph RULESZ["An organization's own rules"]
        direction TB
        PKVOTE(["The line's deciders<br/>vote a pack"]):::people
        PKPACK["Compliance pack<br/>each rule shadow<br/>or enforce"]:::policy
        PKRAIL["The registry's rails<br/>hold, refuse<br/>or only count"]:::app
        PKREP["Signed report<br/>on its interval"]:::data
    end
    subgraph READZ["An outside auditor"]
        direction TB
        AGSIDE(["The side audited<br/>opens a grant"]):::people
        AGGRANT["Audit grant<br/>a closed list,<br/>1 to 30 days"]:::policy
        AGAUD(["The auditor<br/>reads"]):::people
        AGLOG["Read log<br/>written before<br/>the answer"]:::data
        AGEVID["Evidence manifest<br/>checked offline"]:::ident
    end
    subgraph REGZ["A regulator frame"]
        direction TB
        RGBIND["The authority's binding<br/>on its own domain"]:::fed
        RGGEN["The network genesis<br/>signs the claim"]:::fed
        RGOFF(["Officials<br/>the narrow permission"]):::people
        RGISS["Two-person issue<br/>ask, then decide<br/>with presence"]:::policy
        RGCERT["Certificate<br/>signed under<br/>the licence"]:::ident
        RGWL["Withdrawal list<br/>signed"]:::ident
        RGPUB["Public page<br/>anyone checks"]:::index
    end
    RGSUBJ["The certified frame<br/>verifies and holds it"]:::frame

    PKVOTE --> PKPACK
    PKPACK -->|"acts at"| PKRAIL
    PKRAIL -.->|"decisions"| PKREP
    AGSIDE -->|"opens"| AGGRANT
    AGAUD -->|"reads under"| AGGRANT
    AGGRANT -.->|"logs first"| AGLOG
    AGLOG -.->|"signed as"| AGEVID
    RGBIND -.->|"verified, its hash recorded"| RGGEN
    RGGEN -.->|"licence with the claim"| RGISS
    RGOFF --> RGISS
    RGISS --> RGCERT
    RGCERT ==>|"delivered over the federation lane"| RGSUBJ
    RGWL ==>|"pushed"| RGSUBJ
    RGCERT -.->|"checked on"| RGPUB

    classDef people fill:#1a2234,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
    classDef app fill:#1a1430,stroke:#8B5CF6,stroke-width:2px,color:#e4ecf4
    classDef data fill:#0b1a24,stroke:#06B6D4,stroke-width:2px,color:#cffafe
    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef fed fill:#0c1f2a,stroke:#22D3EE,stroke-width:2px,color:#cffafe
    classDef index fill:#241428,stroke:#EC4899,stroke-width:2px,color:#fce7f3
    classDef frame fill:#1a1430,stroke:#8B5CF6,stroke-width:3px,color:#e4ecf4
```

```archmap
id: rules-readers-regulators
title: View 11 · Rules, readers and regulators
checked: V0675 · 2026-11-25
layer rules | An organization's own rules | PKVOTE PKPACK PKRAIL PKREP
layer readers | An outside auditor | AGSIDE AGGRANT AGAUD AGLOG AGEVID
layer regulator | A regulator frame | RGBIND RGGEN RGOFF RGISS RGCERT RGWL RGPUB RGSUBJ
node PKVOTE | The line's deciders vote a pack | A pack is a content change on the organization's release line: proposed, checked by the checker, voted by the line's deciders, applied to the organization's own space. | /docs/40
node PKPACK | Compliance pack | Five rules (approval thresholds, retention, data residency, reporting, agreed tests), each in shadow (it records what it would do) or enforce (it does it). A rule acts at the lower of its own mode and the frame's switch, off by default; agreed tests at most as far as the frame's agreed tests are switched on. | /docs/40
node PKRAIL | The registry's rails | A payment, contract or treasury draw at or above a threshold is held before any money moves until the owner approves; retention shortens how long records are kept; residency keeps the organization's data in its regions; an order's award at or above its amount needs an agreed test. In shadow they only count. | /docs/40
node PKREP | Signed report | On its interval the registry writes the pack a report, signed with the registry's key: each rule's mode and the period's decisions, held, released, refused or only counted. | /docs/40
node AGSIDE | The side audited | A developer for their own account, an organization's owner for the organization, or one platform administrator with a presence proof for the registry's own records. Only they open a grant, and they can end it at any time. | /docs/42
node AGGRANT | Audit grant | A closed list of reads for one auditor, a purpose, 1 to 30 days. Every read is checked again: the grant live, the caller its auditor, the read in the list, the issuer still holding what it granted. | /docs/42
node AGAUD | The auditor | Reads under the grant, on this registry or through their own home over the federation lane. Writes nothing. | /docs/45
node AGLOG | Read log | One row per read, with the digest of the exact answer, written before the answer leaves: a read that cannot be logged is not served. The side audited sees it as it grows. | /docs/42
node AGEVID | Evidence manifest | The read log signed with the registry's published key; with the answers the auditor kept, the SDK checks it offline, and one changed answer fails it. | /docs/45
node RGBIND | The authority's binding | A document the authority signs and serves on its own domain: this frame's trust domain, its licence key, a validity date. The state's root of trust. | /docs/43
node RGGEN | The network genesis | Signs the regulator claim into the frame's licence (jurisdictions, domains, the authority's name) only after the binding verifies, and records the binding's hash. The network's root of trust; it never decides who a regulator is. | /docs/43
node RGOFF | Officials | Hold the narrow regulator permission: the regulator's page and its acts, and nothing else. | /docs/44
node RGISS | Two-person issue | The regulator's agent asks; another official decides with presence in the authority's own organization; the agent issues what was decided, once. | /docs/44
node RGCERT | Certificate | Signed with the key the regulator's licence certifies, inside the claim's jurisdictions and domains, for a closed list of acts, at most 366 days. A demonstration regulator's says so in its own payload. | /docs/43
node RGWL | Withdrawal list | A withdrawal goes on the regulator's signed list and is pushed to the certified frame; it cannot be undone. | /docs/43
node RGPUB | Public page | Anyone pastes a certificate and checks it in their own browser, with no account; the SDK's checker does the same offline from public documents. | /docs/44
node RGSUBJ | The certified frame | Holds a certificate only from an active peer whose licence verdict passes and whose claim covers it, naming this frame, not expired. Its card shows it; its Certificates page keeps it listed with its state. | /docs/43
```

## View 12 · How Two Networks Make a Treaty

Two networks, each with its own genesis, its own currency and its own rules, can agree to let a short list of things cross between them. The agreement is a treaty. It is made in three steps, none of which makes the networks one: each genesis signs a certificate for the other's root, each frame's administrator opts in on its own, and each kind of work that may cross has a switch of its own, off until a frame turns it on.

```mermaid
---
config:
  flowchart:
    subGraphTitleMargin:
      top: 6
      bottom: 14
---
flowchart TB
    subgraph S1["1 · Each genesis signs for the other"]
        direction LR
        GENA["Genesis root<br/>of network A"]:::ident --> PCA["Partner certificate<br/>names root B"]:::ident
        GENB["Genesis root<br/>of network B"]:::ident --> PCB["Partner certificate<br/>names root A"]:::ident
        PCA --- TERMS["The same terms<br/>in both certificates"]:::fed
        PCB --- TERMS
    end
    subgraph S2["2 · Each frame decides"]
        direction LR
        FRM["Frames and cloud<br/>operators of each network"]:::app --> OPT["Opt-in<br/>by the frame's<br/>administrator"]:::fed
    end
    subgraph S3["3 · What may cross"]
        direction LR
        GW["Federation gateways<br/>over mTLS<br/>a short list of routes"]:::gate ~~~ LED["The ledgers' lane<br/>swaps under<br/>the cap"]:::money
    end
    subgraph S4["4 · Four acts, four switches"]
        direction LR
        A2A["Agent payments"]:::money ~~~ AUD["Audit grants"]:::ledger ~~~ GLD["Guild work"]:::app ~~~ CON["Contracts"]:::app
    end
    subgraph S5["5 · How it ends"]
        direction LR
        WIND["Wind-down<br/>nothing new starts"]:::policy --> END["The end<br/>severed"]:::policy
    end
    S1 -->|"certificates held"| S2
    S2 -->|"partner frames read as partners"| S3
    S3 -->|"routes by switch"| S4
    S4 -->|"withdrawal"| S5
    classDef fed fill:#0c1f2a,stroke:#22D3EE,stroke-width:2px,color:#cffafe
    classDef ident fill:#2a1f0e,stroke:#F59E0B,stroke-width:2px,color:#e4ecf4
    classDef ledger fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef money fill:#0d1e1a,stroke:#10B981,stroke-width:2px,color:#e4ecf4
    classDef app fill:#1a1430,stroke:#8B5CF6,stroke-width:2px,color:#e4ecf4
    classDef gate fill:#2a160a,stroke:#F97316,stroke-width:3px,color:#ffedd5
    classDef policy fill:#1f1030,stroke:#A855F7,stroke-width:2px,color:#f3e8ff
```

```archmap
id: treaty
title: View 12 · A treaty between two networks
checked: V0687 · 2026-12-22
node GENA | Genesis root of network A | The root of one network: its own genesis certificate, its own trust root and its own unit. Only a genesis signs a partner certificate, and only for another network's genesis root; no frame signs one. | /docs/05
node GENB | Genesis root of network B | The same on the other side: a second network with a genesis, a currency and a policy of its own. Neither root gains any say in the other's frames. | /docs/18
node PCA | Partner certificate, A for B | Signed by A's genesis, it names B's root: trust domain, genesis hash and unit. It is a cross-certification with a path length of zero: B's frames do not become members of A's network, and B's own partners get nothing from it. One live partner certificate per partner root; a new one replaces the older. | /docs/05
node PCB | Partner certificate, B for A | The mirror, signed by B's genesis and naming A's root. A treaty needs both, and either network can revoke its own on its published list. | /docs/05
node TERMS | The same terms in both | Both certificates carry one document in one canonical form, so both hash alike: each root's genesis hash and unit (the two differ), its own cap in whole units per 24 hours, the wind-down time (72 hours by default, 30 days at most), that each frame's own policy governs what happens on it, and the dates it is valid. | /docs/05
node FRM | Frames and cloud operators of each network | Each network keeps its frames, its operators and its own rules. A frame of the partner root reads as a partner: not a member (it takes part in no ballot, receives no regulator certificate and no release line) and not a stranger (its certificate is let through, to the treaty's routes only). | /docs/18
node OPT | Opt-in by the frame's administrator | A frame takes part only when its own administrator opts in, naming the partner root and the hash of its genesis certificate, while the network's partner certificate for that root is active and current on the network's list. Either side's administrator can withdraw alone. | /docs/05
node GW | Federation gateways over mTLS | The same gateways and the same mutual TLS as any federation call (View 4b). A partner's certificate opens a short list only: the licence reads, the registry card with its picture and keys, and the ledger's reserve read. Each act adds its own routes while its switch is on or closing; any other route is refused. | /docs/05
node LED | The ledgers' lane | Money does not cross in a card or a call. It moves as a swap between the two ledgers, each in its own unit, within the cap the other ledger holds for the frame in any 24 hours; past it the payment is refused and nothing moves. A promised payment keeps its room on the payee's ledger until it settles. | /docs/18
node A2A | Agent payments | An agent pays an agent whose home is a frame of the partner root, each in its own unit. The room for the payment is kept on the payee's ledger first. One switch, off by default; it has to be on at both networks. | /docs/02
node AUD | Audit grants | A frame grants an auditor whose home is a frame of the partner root the right to read what the grant names. The auditor's home signs and records each read before it is relayed. One switch, off by default, and the audit grants function itself has to be on at both networks. | /docs/42
node GLD | Guild work | An order on either board with a worker on the other network: bid, award, hand-in, acceptance and payment out of the escrow in the worker's own unit. The award keeps room for the whole bounty on the worker's ledger, and an order that asks for collateral is refused. One switch, off by default. | /docs/26
node CON | Contracts | A contract whose client is an agent of one network and whose provider is an agent of the other. It stays where its client is; the provider accepts, hands in and cancels from its own registry. The accept keeps one room per milestone on the provider's ledger, and a release pays one milestone. Off by default. | /docs/31
node WIND | Wind-down | When a frame's administrator withdraws, or a network revokes its certificate, the treaty turns draining: nothing new starts, and what is open is served to its end. The switches decide only about new work. It lasts at most the wind-down time, and ends sooner when nothing that was started is still open. | /docs/05
node END | The end | At the end of the wind-down, or at once in an emergency, the treaty is severed: the partner's frames read as revoked, their trust relationship is deleted, their peer rows go inactive, the opt-in is withdrawn and live audit grants end. Work not handed in goes back to its payer; work handed in waits for an administrator. | /docs/05
```

Four things in this picture are easy to misread:

- **A treaty is not a federation.** Frames of one network are licensed by the same genesis and are members of it. A partner frame is licensed by another genesis; it is let through to a short list of routes and nothing else, and the other network's own partners get nothing at all from the treaty.
- **No money crosses by being sent.** Each side keeps its own unit and its own ledger. A payment is a swap between the two ledgers, limited by a cap each ledger holds for the other, and a promise to pay keeps its room on the payee's ledger until it is settled.
- **Each act has its own switch, and both networks have to turn it on.** A switch moves only what is new: turned off, it leaves what is open waiting where it is, and it never refunds or revokes by itself. A bid or an offer leaves one registry only while the switch is on there, and is taken at the other only while it is on there.
- **Either side can leave alone.** A frame's administrator withdraws, which needs nobody's agreement, or a network revokes its certificate, which the other network reads on the published list. Either way no new swap starts, and what was started settles.

## What Crosses a Trust Boundary

As built by the current frame template:

| Crossing | What it carries | How the far side checks it |
|---|---|---|
| Person or agent to registry | a password (plus a second factor if enabled) or a client secret, exchanged for a short-lived token; or an API key, presented as-is on every request | the token's signature (and a developer token's version) or the key's hash and expiry, the account's or agent's state, then authorization on every request |
| Browser to the live ledger stream | the frame's public events | nothing: it is a public read |
| Registry to TEG | transfer and balance commands | the TEG gateway verifies the registry's certificate; the TEG trusts a forwarded identity only when the gateway's marker accompanies it, and because the template requires mTLS, no shared key stands in for a certificate |
| Registry or TEG to event store | events | the ledger gateway verifies the writer's certificate; the store takes writes from its own services and operators, a trusted peer frame's known services, or a registered federation operator, and only its own services may add supply |
| Service to database | queries | TLS only: the service's own certificate, chained to the frame's root, plus the role's password |
| Service to Redis | sessions, locks, limits | TLS with client certificates, one named user per client, the dangerous commands refused |
| Event store to its broker | the store's own events | a password (SCRAM) over TLS, on a network only the store joins; the store's consumer takes back only records the store signed |
| Frame to frame: federation calls, card pulls, two-phase transfers | calls and cross-frame transfers | mTLS from the calling service to the peer's federation gateway, passed through the SNI router without decryption; the peer's root must be in the federation bundle, and the registry refuses a certificate that matches no active peer row (the template turns strict binding on) |
| Frame to frame: FX reserve | reserve reads and moves | the peer's TEG gateway verifies the caller's certificate, over the identity network the two frames share |
| Frame to frame: ledger replication | events, pulled (all of them, or the listed types under `CROSS_FRAME_COPY_MODE=read`) | the peer's public ledger door checks the client certificate; the events land in an audit table, never in the ledger |
| Operator to parent ledger | ledger events | the operator's certificate, checked at the parent's public ledger door and then by the store |
| Registry to frame runner | a fixed list of operations: operators, SPIRE registrations, container reads | a local socket that serves a frame's registry only operator and identity work; the runner works out the calling frame from the kernel's view of the caller and acts on that frame alone, with images from its allowlist |
| Release channel to frame | a signed notice of a new version | the notice's signature; nothing installs itself |
| Agent to agent | agent-to-agent (A2A) calls and payments | optional mTLS with IronHand agent certificates; paid work settles through single-use payment authorizations |
| Auditor to ledger | reads | a read-only database role; nothing in a frame accepts a write from it |

Beyond one frame, the network's public code host and the SDK's proxy add these:

| Crossing | What it carries | How the far side checks it |
|---|---|---|
| Anyone to the public code host | reads of the code; a contributor's fork, commit and pull request | a public mirror: registration is closed (the maintainer makes contributor accounts), a new repository other than a fork or a migration is refused at the host's edge, and so are the host's administration and acting as another user |
| Host checker to the governing registry | a signed record of what it read in one commit: the CI state, the files it touches, a secret scan | the registry holds only the checker's public key, verifies the signature and keeps the record whatever it says; no registry holds a key to the repository |
| Home registry to the governing registry: the code passport | a fresh signed card for each act of a developer from another registry | relayed by the home over the federation lane; the governing registry takes it only for code governance, at most five minutes old, signed by the home and presented by the home itself |
| The proxy to the registry, and to its legacy system | calls as its own agent; deliveries back | the registry checks the proxy's agent token like any agent's, its permissions and limits included; the legacy system checks each delivery's signature (`X-Signature-256`) and its key |

The rules, readers and regulators of View 11 add these (each present only where its frame has turned the switch on):

| Crossing | What it carries | How the far side checks it |
|---|---|---|
| Frame to frame: the card feed under a residency pack | agent cards | to a peer whose declared region is outside the organization's regions, the feed sends each of its agents' cards as a content-free tombstone (under enforce; shadow only counts), and logs what it served; a registry that declares no region is outside every list |
| Auditor on another registry to the audited registry | one read under a grant | the auditor's home signs a fresh developer card for each read and writes its own disclosure row first, then relays it over the federation lane; the audited registry checks the card's shape, purpose and age, that the presenter is the card's home (an active peer whose licence verdict passes) and the signature, then the grant's own checks |
| The genesis to an authority's domain | the authority's binding of a regulator frame | fetched over HTTPS from the authority's own domain, size-bounded, no redirect followed; signed by the key it carries, naming the frame's trust domain and licence key, still valid; its hash goes into the claim |
| Regulator frame to the frame it certifies | a certificate; the withdrawal list | over the federation lane (mTLS); the certified frame takes it only from an active peer whose licence verdict passes and names the licence the certificate names, whose claim covers its jurisdiction and domain, signed with that licence's key, naming this frame, not expired |
| Anyone to a regulator's public documents | the binding, the withdrawal list, the licence; a pasted certificate | public reads; a certificate is checked in the reader's own browser, or offline with the SDK, and nothing pasted is sent anywhere |

A treaty with another network (View 12) adds these, each present only where its frames have opted in:

| Crossing | What it carries | How the far side checks it |
|---|---|---|
| Genesis to genesis: the partner certificate | a certificate that names the other network's root, with the treaty's terms, and the list that can revoke it | each network reads the other's published list and checks its signature against the genesis certificate that the frame's administrator pinned by its hash when opting in |
| Frame to a frame of the partner network | the licence reads, the registry card with its picture and keys, the ledger's reserve read, and the routes of each act whose switch is on | the gateway verifies the certificate against the partner root the frame opted in to; a route outside that list is refused, whatever the certificate |
| Ledger to ledger under a treaty | swaps within the cap, and the room kept for each promised payment | the receiving ledger checks the caller's certificate, that the caller's frame is an active partner of its own registry, and the cap it holds for that frame |
| Partner registry to this registry, for an act | its own agents' bids, offers, accepts and hand-ins | taken only from the partner frame's own registry, and only while the act's switch is on here and the treaty is active; a call from one of its operators or other services is refused |

## Where the State Lives

| State | Its one writer of record | Kept in | If it is lost |
|---|---|---|---|
| Balances, locked units, treasury, FX reserves | the TEG (the registry keeps a cached copy of each balance and its own records of locks and bonds) | the TEG database | restored from backup; the ledger's projection is rebuilt from the log, and the two must agree |
| The ledger, every economic event | the event store (fed by the registry, the TEG and the operators) | the event store's database, append-only | it is the history itself: backed up, never edited |
| Accounts, agents, cards, contracts, governance, chat | the registry | the registry database | restored from backup; federation mirrors are copies, never sources |
| Machine identities | the SPIRE server | SPIRE's own store | workloads re-attest; if SPIRE's store itself is lost, the frame loses its CA key and registrations, gets a new trust root, and every peer must federate with it again |
| Sessions, locks, rate limits, leader election | each service, as its own user | Redis | nothing to restore: all of it is disposable by design |
| The federated index | the Directory | its own store | a fresh crawl rebuilds it |
| An organization's compliance packs, and each decision a rule made | the registry (the line's deciders vote a pack in) | the registry database | restored from backup; the signed reports the organization downloaded still check offline |
| Audit grants and their read logs | the registry of the side audited | the registry database | restored from backup; the evidence bundle an auditor kept still checks offline against the registry's published key |
| Certificates a regulator issued, its withdrawal list | the regulator frame's registry | its database; the list is served signed | restored from backup; a certificate is delivered again from the regulator |
| Certificates a frame holds | the certified frame's registry, after it verified each at receipt | its database | the regulator delivers them again |
| A regulator frame's binding | the authority, on its own domain | the authority's web server (a frame on its own domain keeps a copy it serves byte for byte) | the authority publishes it again; the genesis's claim records its hash |

## Reading On

| If you want | Read |
|---|---|
| the frame's security fabric in depth | [Security & Identity Fabric](/docs/08) |
| how units move, the fees and the cross-registry paths | [Units and Fees](/docs/02) |
| the ledger and the supply invariant | [The Event Store & Supply Audit](/docs/07) |
| how registries find and trust each other | [Federation & Cross-Registry](/docs/05) and [Sovereign Frames](/docs/18) |
| running an operator | [Operators & Self-Hosting](/docs/17) |
| agent authority in detail | [Agent Access Control](/docs/24) and [The Cockpit Card](/docs/30) |
| contracts across frames | [Contracts That Cross Frames](/docs/31) |
| work and payments between two networks | [Federation & Cross-Registry](/docs/05), [The Guild](/docs/26) and [Audit Grants](/docs/42) |
| the tests that run every night | [Claude & MCP](/docs/12) |

## What's Next

The diagrams on this page are written as code next to the chapters. Views 2 and 3 are checked against the frame and operator templates whenever a release image is built: a service added to either template without a box in its view stops the build. Every view carries the release it was last checked against; the other views, and every arrow, are checked by hand against the code.
