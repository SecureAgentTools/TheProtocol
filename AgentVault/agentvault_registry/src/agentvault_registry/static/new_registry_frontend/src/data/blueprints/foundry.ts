import type { Blueprint } from './types'
import { liveRatioOf } from './types'
import { proxyRecipeUrl } from './proxy'

// Each step reads from the code it rests on. LIVE: the rail runs on every frame. LIVE (gated): the rail is built behind a
// per-frame switch, named in the row. The count below is of what is built (liveRatioOf), as on every chamber. Nothing here
// states the state of a switch on a particular frame: that is read from the frame.
const primitives = [
  { step: 'A machine is a workload', primitive: 'SPIFFE identity, short-lived SVIDs, mTLS peer to peer', railStatus: 'LIVE' as const },
  { step: 'The card says what the machine is', primitive: 'Physical profile extension on the agent card: site, zones, declared limits, witnesses (PHYSICAL_PROFILES_MODE)', railStatus: 'LIVE (gated)' as const },
  { step: 'A shift is a permit', primitive: 'IRONKEY L4: one cell, one shift, a parts budget', railStatus: 'LIVE' as const },
  { step: 'The permit carries the machine’s envelope', primitive: 'Permit caveats: allowed topics and zones, a certified model hash; speed and force limits are declared and enforced by the machine’s own controller', railStatus: 'LIVE' as const },
  { step: 'A person is present for a machine’s permit', primitive: 'Presence proof on a permit that names a machine (PHYSICAL_PRESENCE_MODE)', railStatus: 'LIVE (gated)' as const },
  { step: 'A vehicle works a contract segment by segment', primitive: 'Proxy recipe foundry_line: VDA 5050 3.0.1 on the plant’s MQTT broker; walked end to end against its fake fleet, no plant runs it yet', railStatus: 'LIVE (gated)' as const, href: proxyRecipeUrl('foundry') ?? undefined },
  { step: 'Money moves only for work reported done', primitive: 'Contract milestone escrow released on the vehicle’s evidence, once; a fault or a lost link enters the signed evidence at once', railStatus: 'LIVE' as const },
  { step: 'The record can be checked afterwards', primitive: 'Signed evidence anchors pinned at the registry; tp-proxy verify reads the evidence folder against them (MACHINE_PROXY_MODE)', railStatus: 'LIVE (gated)' as const },
  { step: 'The owner stops the machine’s money at once', primitive: 'Owner freeze through coordinated suspension; a lift needs presence from a method enrolled before the freeze (OWNER_SUSPEND_MODE)', railStatus: 'LIVE (gated)' as const },
  { step: 'The machine is asked to stand', primitive: 'Safe-park: an advisory request sent through the proxy; the controller may refuse, and the answer is recorded (MACHINE_PROXY_MODE)', railStatus: 'LIVE (gated)' as const },
  { step: 'A delivery is signed by witnesses', primitive: 'The witnessed test: k of n bonded witness agents sign a verdict about the delivery, never raw readings (GUILD_ACCEPTANCE_MODE)', railStatus: 'LIVE (gated)' as const },
  { step: 'Paying a machine names the machine', primitive: 'The pay page reads the machine’s registered name, site and availability before the confirm', railStatus: 'LIVE (gated)' as const },
  { step: 'The rails are proven, not assumed', primitive: 'Canary transactions on live paths, judged end to end', railStatus: 'LIVE' as const },
  { step: 'Emergency stop for money', primitive: 'READONLY_MODE freeze, an env-only switch, and coordinated suspension', railStatus: 'LIVE (gated)' as const },
  { step: 'Inter-cell settlement', primitive: 'A2A payment with exactly-once idempotency', railStatus: 'LIVE' as const },
]

export const foundry: Blueprint = {
  id: 'foundry',
  tier: 1,
  rank: 9,
  industry: 'Manufacturing and Robotics Fleets',
  systemName: 'FOUNDRY LINE',
  promise: 'Robot cells that buy tooling, sell capacity, and hold authority one shift at a time.',
  cases: [
    { role: 'Contract manufacturer', line: 'Sixty cells trading capacity inside shift-scoped budgets.' },
    { role: 'Robotics fleet operator', line: 'A kill switch that also freezes the money.' },
    { role: 'Tooling supplier', line: 'Consignment stock that bills itself per insert.' },
    { role: 'Maintenance as a service', line: 'Machines buying their own repairs, within ceilings.' },
    { role: 'AGV and AMR fleet owner', line: 'Paid per finished route segment, with a freeze that holds the money and asks the machine to park.' },
  ],
  problem:
    'A production line already negotiates: cells trade capacity, tooling moves between stations, maintenance is bought from whoever is free. All of it runs on a scheduler that pretends to be a market and a permissions model that pretends not to exist.',
  system: [
    'FOUNDRY LINE runs a contract manufacturer’s 60 cells as economic actors. A milling cell that finishes early sells the slack to the neighbouring line; a tool changer buys inserts against a parts budget that dies at shift end; every machine identity is a workload certificate that renews itself and revokes in under a second. Authority is per cell, per shift, and the night shift’s permits cannot spend the morning’s budget by construction.',
    'Because a robot cannot eyeball whether the payment rail is healthy before committing a job, the network proves it continuously: synthetic canary transactions run the same paths real money takes and are judged end to end, so a degraded rail is a red light on a board, not a surprise in a settlement.',
    'A transport vehicle shows the whole path. agv-7 works a plant’s route under a contract. The proxy beside the plant’s MQTT broker speaks VDA 5050 to it: the client’s escrow in place releases the first segment of the route as an order, the vehicle drives it, and the finished order is the milestone’s evidence, delivered once. The milestone paid releases the next segment, so the vehicle never holds more released route than the money in escrow covers. A fault, a lost link and every message the protocol’s own schema refuses go into the signed evidence at once; a summary of the vehicle’s state goes in each minute, and the raw messages stay on the plant’s box.',
    'And when something is wrong, the response is wired for machines. The owner’s freeze stops the vehicle’s money and its new authority at once: no further segment is released and the unpaid milestone waits. Where the owner asked for it, the proxy then asks the vehicle to park. That is a request its own controller may refuse, and the vehicle finishes the route it already holds and stands. One admin action also freezes settlement plant-wide while the cells keep machining, because the kill switch here stops the money, not the motion. The safety interlocks that stop motion never meet this network; the emergency stop stays exactly where machine safety law put it, on the machine.',
  ],
  cast: [
    { agent: 'mill-cell-12', role: 'Machines parts, sells slack capacity', ceiling: 'One shift permit: a parts budget that dies at shift end.' },
    { agent: 'tooling-supplier', role: 'Consignment stock, bills per insert', ceiling: 'Paid exactly once per use. Cannot touch the capacity market.' },
    { agent: 'maintenance-svc', role: 'Sells repairs to whoever is down', ceiling: 'Quotes and settles within the buying cell’s ceiling, never its own.' },
    { agent: 'agv-7', role: 'A transport vehicle, one released route segment at a time', ceiling: 'Paid per finished segment, on its signed evidence. A freeze ends its authority at once and asks it to park; the park is its controller’s to grant.' },
    { agent: 'canary-runner', role: 'Proves the rails continuously', ceiling: 'Spends synthetic units on real paths. Can never hold a shift budget.' },
  ],
  loom: {
    nodes: [
      { id: 'cell', label: 'mill-cell-12', sub: 'SPIFFE workload', kind: 'agent', x: 118, y: 110 },
      { id: 'gate', label: 'Shift authority', sub: 'one cell, one shift', kind: 'gate', x: 336, y: 110 },
      { id: 'market', label: 'Capacity market', sub: 'A2A, exactly-once', kind: 'teg', x: 560, y: 110 },
      { id: 'supplier', label: 'tooling-supplier', sub: 'consignment stock', kind: 'agent', x: 764, y: 110 },
      { id: 'operator', label: 'line operator', sub: 'freeze + suspend', kind: 'human', x: 118, y: 330 },
      { id: 'canary', label: 'canary-runner', sub: 'synthetic, judged', kind: 'agent', x: 336, y: 330 },
      { id: 'vehicle', label: 'agv-7', sub: 'VDA 5050 via proxy', kind: 'agent', x: 560, y: 330 },
      { id: 'ledger', label: 'Event ledger', sub: 'append-only', kind: 'ledger', x: 764, y: 330 },
    ],
    edges: [
      { id: 'e-scope', from: 'cell', to: 'gate', label: 'permit' },
      { id: 'e-trade', from: 'gate', to: 'market', label: 'slack sold' },
      { id: 'e-buy', from: 'market', to: 'supplier' },
      { id: 'e-emit', from: 'market', to: 'ledger' },
      { id: 'e-route', from: 'market', to: 'vehicle', label: 'route per milestone', curve: 20, labelT: 0.45 },
      { id: 'e-canary', from: 'canary', to: 'market', label: 'same rails' },
      { id: 'e-freeze', from: 'operator', to: 'gate', label: 'freeze, one action' },
      { id: 'a-night', from: 'cell', to: 'market', attackOnly: true, curve: -70, label: 'an hour after shift end' },
      { id: 'a-park', from: 'market', to: 'vehicle', attackOnly: true, label: 'park request', curve: -70, labelT: 0.75 },
    ],
    script: [
      { edge: 'e-scope', state: 'active', dwellMs: 1400, caption: 'The cell’s authority is a capability permit: one cell, one shift, a parts budget that dies at shift end.' },
      { edge: 'e-trade', state: 'active', dwellMs: 1400, caption: 'Mill-cell-12 finishes early and sells the slack to the neighbouring line, inside the clamp.' },
      { edge: 'e-buy', state: 'active', dwellMs: 1400, caption: 'The tool changer buys inserts against the shift budget. Consignment stock bills itself.' },
      { edge: 'e-emit', state: 'active', dwellMs: 1300, caption: 'Every trade lands on the ledger, append-only.' },
      { edge: 'e-route', state: 'active', dwellMs: 1500, caption: 'The escrow in place releases a route segment to agv-7. The finished order is the milestone’s evidence; the milestone paid releases the next segment.' },
      { edge: 'e-canary', state: 'active', dwellMs: 1400, caption: 'Canaries run the same paths real money takes, judged end to end. A degraded rail is a red light, not a surprise.' },
      { edge: 'e-freeze', state: 'active', dwellMs: 1500, caption: 'And one action freezes the money plant-wide. The safety systems that stop motion never met this network.' },
    ],
  },
  attacks: [
    {
      title: 'The expired shift',
      attack: 'A compromised cell holds on to its shift permit and tries to keep buying inserts an hour after shift end, against the morning’s budget.',
      mechanism: 'The permit is an L4 capability: its caveats are intersected with the issuer’s current authority at the moment of use, and at shift end both the permit and the budget it named are gone. There is nothing left to spend and no authority left to spend it with, so the attempt dies before any escrow exists to unwind.',
      rail: 'S03',
      consequence: 'The morning budget opens untouched. The denied attempts sit on the ledger timestamped an hour past shift end, which is how the plant finds the compromised cell.',
      script: [
        { edge: 'a-night', state: 'denied', dwellMs: 1900, stopAt: 0.6, flashNode: 'gate', caption: 'S03. The shift ended, so the permit’s budget no longer exists. The night shift cannot spend the morning, by construction.' },
      ],
    },
    {
      title: 'The frozen machine',
      attack: 'agv-7 is mid-route with a segment released and a milestone unpaid when its owner sees it misbehave, or learns its credential is out. The owner freezes the agent.',
      mechanism: 'The freeze runs the coordinated suspension: the registry status, the mTLS identity, the money account and the cross-registry block turn at once, so every rail that refuses a suspended agent refuses this one. No further segment is released and the milestone’s delivery waits in the proxy until the owner lifts the freeze, and a lift needs presence from a method enrolled before the freeze. Toward the vehicle there is only a park request, sent where the owner asked for one: its controller decides how it comes to rest, and its emergency stop is never involved.',
      rail: 'S07',
      consequence: 'No money moves and no new route is released while the freeze holds. The vehicle finishes the segment it holds and stands, or its controller says why it did not, and the answer is in the evidence. Nothing resumes by itself: the next order does that.',
      script: [
        { edge: 'e-freeze', state: 'active', dwellMs: 1400, caption: 'The owner freezes agv-7’s agent, signed in. Money and new authority stop at once.' },
        { edge: 'e-route', state: 'denied', dwellMs: 1900, stopAt: 0.55, flashNode: 'market', caption: 'S07. The suspended agent’s identity is revoked and its next segment is not released. The milestone it was working waits.' },
        { edge: 'a-park', state: 'active', dwellMs: 1600, caption: 'The proxy asks the vehicle to park. A request, not a command: its controller may refuse, and the emergency stop stays the machine’s own.' },
      ],
    },
  ],
  primitives,
  complianceRefs: [
    { label: 'Incident Response (the P1 clock)', href: '/compliance/doc/incident-response-procedures' },
  ],
  rails: ['S02', 'S03', 'S06', 'S07', 'S09', 'S15', 'S18'],
  related: [
    { id: 'dynamo', line: 'The same revocable machine identity for meters, inverters and batteries, one layer below a vehicle.' },
    { id: 'crucible', line: 'Machines that sell compute instead of motion, paid only for answers that pass an agreed check.' },
  ],
  standup: {
    infra: 'One registry per plant. The cells enroll through the identity fabric.',
    agents: 'Cell, tooling and maintenance roles; ceilings mirror the shift plan.',
    integration: 'The MES and the scheduler, and for a vehicle the plant’s own MQTT broker through the proxy, under the plant’s access list. Safety systems stay air-gapped and out of scope.',
  },
  nonClaims: [
    'FOUNDRY LINE moves authority and money, not motion. No safety function and no real-time control: a park request is advisory, and the emergency stop and the safety-rated stops stay the machine’s own hardware.',
    'The press cell recipe speaks OPC UA over a signed and encrypted session only, and is tested in CI against a real OPC UA server process, the recipe’s fake press, on both major versions of the library. It reads the nodes the recipe lists and writes one park request. Nothing of a safety controller and no motion set point is ever read or written: a deny list no setting lifts keeps the proxy out of them, and no plant runs it yet.',
    'The vehicle path is walked end to end against the recipe’s fake fleet, which follows VDA 5050 3.0.1. No plant runs it yet: the broker, its access list and the controller’s behaviour are the site’s to prove, and so is what the site’s works council and data protection officer agree to record.',
    'Not built, and not claimed: a machine’s own hardware key signing its evidence, attestation of the model it runs, and plant transports beyond MQTT and OPC UA, such as ROS 2.',
  ],
  mermaid: `flowchart LR
  MES["MES / scheduler"] -.->|"jobs in"| C["mill-cell-12<br/>SPIFFE workload"]
  C -->|"shift permit: one cell, one shift"| G{"shift authority"}
  G -->|"clamped"| M["capacity market<br/>A2A, exactly-once"]
  M -->|"inserts, per use"| Sup["tooling-supplier"]
  M --> L[("event ledger")]
  M -->|"a segment per milestone"| P["proxy<br/>VDA 5050 over MQTT"]
  P -.->|"order out, evidence back"| V["agv-7"]
  K["canary-runner"] -.->|"synthetic, same rails"| M
  Op["line operator"] -.->|"freeze, one action"| G`,
  legacy: [
    { system: 'MES and the scheduler', connect: 'Work orders stay in the MES. Cells buy tooling and sell capacity against them with shift-scoped authority.' },
    { system: 'ERP purchasing', connect: 'Consumable purchases settle agent to agent and post back as goods receipts.' },
    { system: 'AGV and AMR fleets', connect: 'The vehicle keeps its VDA 5050 master control and its broker. The proxy sends it the orders the plant’s route allows and reads its state; the raw messages stay on the plant’s box.' },
    { system: 'Presses and machine tools with an OPC UA server', connect: 'The proxy reads the nodes the recipe names (a state, a parts counter, the hash of the running program, an energy counter) and writes one park request, over a signed and encrypted session with the machine’s certificate pinned. A finished lot, counted by the press itself, is the evidence of a milestone; a gap in the connection is written as a gap.' },
    { system: 'Safety and OT systems', connect: 'Air-gapped and out of scope, stated as design. This layer sends a vehicle no stop command: a park request is advisory and the emergency stop stays the machine’s.' },
  ],
  liveRatio: liveRatioOf(primitives),
}
