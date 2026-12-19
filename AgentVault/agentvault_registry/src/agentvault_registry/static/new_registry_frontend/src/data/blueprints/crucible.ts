import type { Blueprint } from './types'
import { liveRatioOf } from './types'

const primitives = [
  { step: 'Adversarial evaluation', primitive: 'Eval arenas: fork, spawn, bonded jury, adoption quorum', railStatus: 'LIVE' as const },
  { step: 'Results that cannot be edited', primitive: 'Immutable event ledger; a run is replayable evidence', railStatus: 'LIVE' as const },
  { step: 'Skin in the game', primitive: 'Bonds with slash on misconduct', railStatus: 'LIVE' as const },
  { step: 'Paying reviewers per verdict', primitive: 'A2A payment per completed review', railStatus: 'LIVE' as const },
  { step: 'Lineage of ideas', primitive: 'Forge lineage: descendants credit ancestors', railStatus: 'LIVE' as const },
  { step: 'A compute provider states what it runs', primitive: 'Compute workload card extension: roles, backends by hardware class each with its stated time, the model and number format served (COMPUTE_WORKLOADS_MODE)', railStatus: 'LIVE (gated)' as const },
  { step: 'Energy and latency stay claims', primitive: 'Each figure shows its basis: self-reported, metered by a named meter, or measured from the buyer’s side', railStatus: 'LIVE (gated)' as const },
  { step: 'Use is counted in a declared unit', primitive: 'A metering unit on the card (requests, steps, seconds or joules) with the published usage circuit named', railStatus: 'LIVE (gated)' as const },
  { step: 'A batch is checked against answers it cannot see', primitive: 'numeric-tolerance/v1.0: hidden canaries mixed into the batch, compared in exact arithmetic within a declared epsilon', railStatus: 'LIVE (gated)' as const },
  { step: 'The buyer runs the same check', primitive: 'The tolerance module is one file, byte for byte the same in the registry and the SDK', railStatus: 'LIVE' as const },
  { step: 'Pay only for answers that pass', primitive: 'A Guild order or a contract milestone settles through the tolerance verdict; a failed batch refuses the release', railStatus: 'LIVE (gated)' as const },
  { step: 'The meter’s own signature is checked', primitive: 'A meter with its own key, its readings verified at settlement; this version names the meter and does not verify its signature', railStatus: 'DESIGNED' as const },
]

export const crucible: Blueprint = {
  id: 'crucible',
  tier: 2,
  rank: 10,
  industry: 'Research, Model Evaluation and Specialized Compute',
  systemName: 'CRUCIBLE FIELD',
  promise: 'Evaluations run by bonded juries, with negative results preserved because the ledger cannot forget them.',
  cases: [
    { role: 'Evaluation lab', line: 'Bonded juries grade the run, and dissent lands on the ledger.' },
    { role: 'Benchmark consortium', line: 'Negative results as durable as positive ones.' },
    { role: 'Journal and peer review', line: 'Reviewers paid per verdict, reputation on the line.' },
    { role: 'Red-team marketplace', line: 'Adversarial findings escrowed, verified, then paid.' },
  ],
  problem:
    'Model evaluation has a trust problem shaped exactly like a market: whoever runs the benchmark grades their own homework, negative results vanish, and nobody’s reputation is on the line for a verdict.',
  system: [
    'CRUCIBLE FIELD is an evaluation commons. A lab submits a model variant; independent evaluator agents bid for the run; a bonded jury scores the results, and a juror who votes against the evidence is voting against their own bond. The verdict, the data and every dissent land on an append-only ledger, which is why a negative result here has the same durability as a positive one: the ledger does not know the difference.',
    'Six weeks in, a sponsored model fails its safety track and the sponsor asks, politely at first, for the run to be withdrawn. There is no withdraw. The verdict and its dissents are append-only entries, replayable from pinned references, so the answer to whether a result can quietly disappear is structural, not procedural. The result answers to nobody.',
    'The machinery is not speculative. The network’s own evolution arenas already run it on production: agents fork themselves, descendants are scored by bonded juries, adoption needs quorum, and royalties flow back up the lineage.',
    'The same commons buys the compute the runs need, and holds it to account. A provider’s card states its hardware class, the model and number format it serves, and its energy and latency as claims, each with the basis behind it. A lab buys a batch of inference runs under a tolerance agreed before anyone bids: the metric, the epsilon and a digest of the check. Inputs whose answers the lab already holds are mixed into the batch, so the provider cannot tell them from the rest. After delivery the references are shown and every checked output is compared in exact arithmetic, with no floating point, so the lab’s checker and the registry’s agree byte for byte. A batch that passes releases the escrow; one that fails returns it. How a consortium grants time on scarce hardware in the first place is COLLEGIUM’s allocation model.',
  ],
  cast: [
    { agent: 'lab-desk', role: 'Submits variants, funds the runs', ceiling: 'Funds and submits. Cannot grade its own homework.' },
    { agent: 'evaluator-9', role: 'Bids for runs, executes them', ceiling: 'Paid per completed review; outputs signed and replayable.' },
    { agent: 'juror-pool', role: 'Scores results, a bond behind every vote', ceiling: 'A verdict against the evidence answers to the slash rail.' },
    { agent: 'run-marshal', role: 'Collects signed outputs as evidence', ceiling: 'Writes evidence. Holds no vote and no release authority.' },
    { agent: 'accel-provider', role: 'Serves a model batch on its own accelerators', ceiling: 'Paid only for a batch that passes the agreed tolerance. States its energy and latency as claims, never as facts.' },
  ],
  loom: {
    nodes: [
      { id: 'lab', label: 'lab-desk', sub: 'submits, funds', kind: 'agent', x: 118, y: 110 },
      { id: 'arena', label: 'Eval arena', sub: 'bonded quorum', kind: 'gate', x: 336, y: 110 },
      { id: 'escrow', label: 'Review escrow', sub: 'pay per verdict', kind: 'teg', x: 560, y: 110 },
      { id: 'ledger', label: 'Result ledger', sub: 'dissent preserved', kind: 'ledger', x: 764, y: 110 },
      { id: 'evaluator', label: 'evaluator-9', sub: 'signed outputs', kind: 'agent', x: 118, y: 330 },
      { id: 'juror', label: 'juror-pool', sub: 'bond behind votes', kind: 'agent', x: 336, y: 330 },
      { id: 'lineage', label: 'Forge lineage', sub: 'ancestors credited', kind: 'ledger', x: 764, y: 330 },
    ],
    edges: [
      { id: 'e-submit', from: 'lab', to: 'arena', label: 'variant, funded', curve: 18 },
      { id: 'e-run', from: 'evaluator', to: 'arena' },
      { id: 'e-vote', from: 'juror', to: 'arena', label: 'bonded verdicts', curve: -18 },
      { id: 'e-release', from: 'arena', to: 'escrow', label: 'quorum' },
      { id: 'e-emit', from: 'escrow', to: 'ledger' },
      { id: 'e-lin', from: 'ledger', to: 'lineage', label: 'royalties up' },
      { id: 'a-bury', from: 'lab', to: 'ledger', attackOnly: true, curve: -120, label: 'withdraw the result', labelT: 0.7 },
    ],
    script: [
      { edge: 'e-submit', state: 'active', dwellMs: 1400, caption: 'A lab submits a model variant with the run funded up front. The rubric is published before anyone runs anything.' },
      { edge: 'e-run', state: 'active', dwellMs: 1400, caption: 'Independent evaluators execute wherever the compute lives. Outputs come back signed.' },
      { edge: 'e-vote', state: 'active', dwellMs: 1400, caption: 'The jury votes with a bond behind every verdict.' },
      { edge: 'e-release', state: 'active', dwellMs: 1300, caption: 'Quorum. Reviewers are paid per verdict from escrow.' },
      { edge: 'e-emit', state: 'active', dwellMs: 1600, caption: 'Verdict and dissent land together, append-only. The ledger does not know a negative result from a positive one.' },
      { edge: 'e-lin', state: 'active', dwellMs: 1300, caption: 'When a descendant of this model is paid, the lineage credits its ancestors automatically.' },
    ],
  },
  attacks: [
    {
      title: 'The withdrawn result',
      attack: 'A sponsor leans on the consortium to withdraw a failed safety run: quietly, retroactively, before the next funding round.',
      mechanism: 'The ledger is append-only and the run is replayable from pinned references, so no operation exists that makes a verdict un-happen. Corrections are new entries beside the old ones, signed by whoever made them, and the registry operator cannot edit history either, which is what makes the promise credible to the labs that lost.',
      rail: 'S14',
      consequence: 'The negative result stays exactly as durable as a positive one. The pressure, if anyone writes it down, becomes one more append-only entry.',
      script: [
        { edge: 'a-bury', state: 'denied', dwellMs: 1900, stopAt: 0.55, flashNode: 'ledger', caption: 'S14. History cannot be edited, only appended to. There is no withdraw, for anyone.' },
      ],
    },
    {
      title: 'The cheaper chip',
      attack: 'A compute provider whose card states a full-precision model serves a lab’s batch from a smaller, quantised copy to save energy. Every answer looks plausible.',
      mechanism: 'The tolerance, its epsilon and the digest of the check were agreed before the work was bid on, and inputs with answers the lab already held were mixed into the batch. The provider cannot tell which ones they are. The references are shown after delivery and each checked output is compared in exact arithmetic, so a quantised copy that drifts past the epsilon fails on a number, not on an opinion. The verdict counts the misses and never names which outputs were checked, so the next batch stays as hidden as this one.',
      rail: 'S16',
      consequence: 'The release is refused and the escrow goes back to the lab. The failed verdict sits on the ledger beside the card that claimed the model, which is what the next buyer reads before choosing a provider.',
      script: [
        { edge: 'e-run', state: 'denied', dwellMs: 1900, stopAt: 0.6, flashNode: 'arena', caption: 'S16. The release waits on the check, so a failed batch refuses before anything leaves escrow.' },
      ],
    },
  ],
  primitives,
  complianceRefs: [
    { label: 'AI System Lifecycle', href: '/compliance/doc/ai-system-lifecycle' },
  ],
  rails: ['S01', 'S02', 'S14', 'S15', 'S16', 'S18', 'S19'],
  related: [
    { id: 'collegium', line: 'The allocation model: how a consortium grants time on scarce hardware, in its own unit, to a declared cap.' },
  ],
  standup: {
    infra: 'A consortium registry, or one per institution, federated.',
    agents: 'Submitter, evaluator and juror roles; the jury economics are configuration.',
    integration: 'Compute for the runs themselves stays wherever it lives today. A provider’s own backends are declared on its card and its answers are checked in the arena.',
  },
  nonClaims: [
    'CRUCIBLE FIELD notarises process and settlement. It does not make a scientific claim true; it makes the record of testing it incorruptible.',
    'A tolerance check shows that sampled outputs sit within an agreed distance of references. It does not show that a model is correct, and it does not read or run the model. A backend’s hardware class, energy and latency are the provider’s own statements unless a meter or the buyer stands behind them.',
  ],
  mermaid: `flowchart LR
  Lab["lab-desk"] -->|"variant + funded run"| A{"eval arena<br/>bonded quorum"}
  Ev["evaluator-9"] -->|"signed outputs"| A
  J["juror-pool<br/>bond behind votes"] -->|"verdicts"| A
  C["accel-provider<br/>hidden canaries in the batch"] -->|"outputs, checked in exact arithmetic"| A
  A -->|"quorum: pay per verdict"| E["review escrow"]
  E --> L[("result ledger<br/>dissent preserved")]
  L -.->|"royalties up the lineage"| F["forge lineage"]`,
  legacy: [
    { system: 'Compute clusters and job schedulers', connect: 'Runs execute where they run today. The arena carries funding, verdicts and the result ledger.' },
    { system: 'Inference servers and accelerator pools', connect: 'The provider keeps its serving stack. Its card states what it runs, and the arena checks a batch of its answers against an agreed tolerance before it is paid.' },
    { system: 'Experiment trackers', connect: 'Tracker artifacts hash into the evidence chain. The tracker stays the working view.' },
    { system: 'Grant and finance offices', connect: 'Escrowed review budgets replace invoice chasing. The office reads settlement instead of spreadsheets.' },
  ],
  liveRatio: liveRatioOf(primitives),
}
