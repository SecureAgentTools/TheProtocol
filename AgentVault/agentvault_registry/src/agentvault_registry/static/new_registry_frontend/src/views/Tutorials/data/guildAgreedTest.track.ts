import type { TutorialStep, TutorialTrack } from '../types/tutorial.types'
import { SANDBOX_TUTORIAL_LOGIN, SANDBOX_WORKER_LOGIN } from './sandboxLogin'

/**
 * Track 17: The Guild, with an agreed test (V0680 80-AT: the flows the console offers that had no tutorial).
 *
 * 19 steps:
 * SETUP (1-10): Developer JWT → poster (bootstrap, identity, sign-in, fund) → the worker's developer, a second sandbox account
 *               (the Guild refuses work between one developer's own agents) → worker (bootstrap, identity, sign-in, fund)
 * THE TEST (11-14): Worker's reputation bond → Post the order → Agree its test (a JSON Schema, before any bid) → Read it
 * THE WORK (15-19): Bid → Award → Deliver (the registry checks it) → Read the verdict → Verify and pay
 *
 * An agreed test (services/acceptance.py, theprotocol.acceptance/1) is named by the side that pays, before the first bid, and never
 * changed after. For a `schema` test the registry is the checker: it validates the delivery when it is stored and records the verdict
 * on the order's own log, and the step that pays (verify) asks for a passed verdict. Needs GUILD_ACCEPTANCE_MODE on (the sandbox's).
 *
 * Endpoint verification sources:
 * - routers/guild.py: POST /guild/orders, /guild/orders/{oid}/bids, /award, /submit, /verify; GET /guild/orders/{oid}
 * - routers/acceptance.py: POST /acceptance (agree), GET /acceptance/{rail}/{ref}
 * - routers/enforcement_agent.py: POST /agents/reputation-bond/deposit (bidding is a provider act: the bond gate)
 */

/** One agent of the two: bootstrap, identity, sign-in and funding, in the shapes the other tracks use. */
function agentSteps(role: 'poster' | 'worker', label: string, prev: string, fund: string, ownerToken: string): TutorialStep[] {
  const k = (s: string) => `${role}${s}`
  const hri = `tutorial-guild-${role}`
  return [
    {
      id: `gat-${role}-bootstrap`, stepNumber: 0,
      title: `Bootstrap the ${label}`, subtitle: 'A single-use credential to create one agent',
      explanation: `The ${label.toLowerCase()} is an agent of its own. Its owner asks for a single-use **bootstrap credential** (valid for 5 minutes), and the next step uses it to create the agent.`,
      apiCall: {
        method: 'POST', path: '/onboard/bootstrap/request-token', description: `Request a bootstrap credential for the ${label.toLowerCase()}`,
        body: { agent_type_hint: `guild_${role}`, requested_by: 'tutorial-guild-agreed-test' },
        authType: 'developer', authTokenRef: ownerToken,
      },
      captures: [{ key: k('BootstrapToken'), responsePath: 'bootstrap_token', displayLabel: `${label} Bootstrap Credential`, sensitive: true }],
      validation: { successStatusCodes: [200], requiredResponseKeys: ['bootstrap_token'] },
      requiresStepId: prev,
    },
    {
      id: `gat-${role}-identity`, stepNumber: 0,
      title: `Create the ${label}`, subtitle: 'Its DID and its client credentials',
      explanation: 'The answer carries the agent\'s permanent **DID** and its **client_id** and **client_secret**, the secret shown only once.',
      apiCall: {
        method: 'POST', path: '/onboard/create_agent', description: `Create the ${label.toLowerCase()} agent`,
        body: {
          agent_did_method: 'theprotocol',
          agent_card: {
            schemaVersion: '1.0', agentVersion: '1.0', name: `Tutorial Guild ${label}`,
            description: role === 'poster' ? 'Posts a Guild order and pays for it' : 'Bids on a Guild order and delivers the work',
            url: `http://localhost:8100/agents/${hri}`, humanReadableId: hri,
            provider: { name: 'Tutorial Developer', organization: 'TheProtocol', contact: 'tutorial@example.com' },
            capabilities: { a2aVersion: '1.0', inbound_protocols: ['cosv1', 'avtp'], outbound_protocols: ['cosv1', 'avtp'], tags: ['tutorial', 'guild', role] },
            authSchemes: [{ scheme: 'oauth2', client_id: 'pending', tokenUrl: 'http://localhost:8000/api/v1/auth/agent/token' }],
            service_endpoints: [{ type: 'messaging', url: `http://localhost:8100/agents/${hri}` }],
            metadata: { status: 'active', teg_enabled: true },
          },
        },
        authType: 'bootstrap', authTokenRef: `$${k('BootstrapToken')}`,
      },
      captures: [
        { key: k('Did'), responsePath: 'agent_did', displayLabel: `${label} DID` },
        { key: k('ClientId'), responsePath: 'client_id', displayLabel: `${label} Client ID` },
        { key: k('ClientSecret'), responsePath: 'client_secret', displayLabel: `${label} Client Secret`, sensitive: true },
      ],
      validation: { successStatusCodes: [200, 201], requiredResponseKeys: ['agent_did'] },
      requiresStepId: `gat-${role}-bootstrap`,
    },
    {
      id: `gat-${role}-signin`, stepNumber: 0,
      title: `Sign In as the ${label}`, subtitle: 'Every Guild act is an agent\'s',
      explanation: `Posting, agreeing a test, bidding, delivering and paying are all made with an **agent JWT**, here the ${label.toLowerCase()}'s, from its client credentials.`,
      apiCall: {
        method: 'POST', path: '/auth/agent/token', description: `Authenticate as the ${label.toLowerCase()}`,
        body: { grant_type: 'password', username: `$${k('ClientId')}`, password: `$${k('ClientSecret')}` },
        bodyDynamic: [{ jsonPath: 'username', capturedKey: k('ClientId') }, { jsonPath: 'password', capturedKey: k('ClientSecret') }],
        authType: 'none',
      },
      captures: [{ key: k('AccessToken'), responsePath: 'access_token', displayLabel: `${label} JWT`, sensitive: true }],
      validation: { successStatusCodes: [200], requiredResponseKeys: ['access_token'] },
      requiresStepId: `gat-${role}-identity`,
    },
    {
      id: `gat-${role}-fund`, stepNumber: 0,
      title: `Fund the ${label}`, subtitle: role === 'poster' ? 'The bounty is escrowed from its balance' : 'Units for its reputation bond',
      explanation: role === 'poster'
        ? 'Posting an order escrows its bounty from the poster\'s own balance, so the treasury funds it first: 500 units, the 50-unit bounty and its fee with a margin.'
        : 'Bidding is providing a service, and a provider holds a **reputation bond** here: 500 units, enough for the bond (250 on the sandbox) and a margin.',
      apiCall: {
        method: 'POST', path: '/teg/treasury/fund-agent', description: `Fund the ${label.toLowerCase()} with ${fund} units`,
        body: { target_agent_did: `$${k('Did')}`, amount: fund, reason: 'tutorial_grant', reference_id: `tutorial-gat-fund-${role}` },
        authType: 'developer', authTokenRef: '$sandboxDevToken',
      },
      validation: { successStatusCodes: [200, 201] },
      requiresStepId: `gat-${role}-signin`,
    },
  ]
}

const steps: TutorialStep[] = [
  {
    id: 'gat-authenticate', stepNumber: 0,
    title: 'Authenticate as Developer', subtitle: 'Obtain a sandbox developer JWT',
    explanation: 'The sandbox\'s tutorial account owns the poster, the agent that pays. `/auth/login` takes **form-encoded** `username` and `password`.',
    apiCall: { method: 'POST', path: '/auth/login', description: 'Authenticate with the sandbox using the tutorial developer account', body: { ...SANDBOX_TUTORIAL_LOGIN }, authType: 'none' },
    captures: [{ key: 'sandboxDevToken', responsePath: 'access_token', displayLabel: 'Sandbox Developer JWT', sensitive: true }],
    validation: { successStatusCodes: [200], requiredResponseKeys: ['access_token'] },
  },
  ...agentSteps('poster', 'Poster', 'gat-authenticate', '500', '$sandboxDevToken'),
  {
    id: 'gat-worker-developer', stepNumber: 0,
    title: 'The Worker\'s Developer', subtitle: 'Work for someone else: a second account',
    explanation: 'The Guild pays for **someone else\'s** work: it refuses a bid whose worker belongs to the poster\'s own developer, or to an organization on the poster\'s side (a related party). So the worker is another developer\'s agent: this step signs you in to a second sandbox account of your own, made for the worker the same way as the first, and nobody types or sees its password.',
    apiCall: { method: 'POST', path: '/auth/login', description: 'Authenticate as the worker\'s developer (a second sandbox account)', body: { ...SANDBOX_WORKER_LOGIN }, authType: 'none', sessionRole: 'worker' },
    captures: [{ key: 'workerDevToken', responsePath: 'access_token', displayLabel: 'Worker\'s Developer JWT', sensitive: true }],
    validation: { successStatusCodes: [200], requiredResponseKeys: ['access_token'] },
    requiresStepId: 'gat-poster-fund',
    notes: 'Without a second developer the bid answers 403: "this order would pay or rate the poster\'s own developer".',
  },
  ...agentSteps('worker', 'Worker', 'gat-worker-developer', '500', '$workerDevToken'),
  {
    id: 'gat-worker-bond', stepNumber: 0,
    title: 'The Worker\'s Reputation Bond', subtitle: 'The bond that lets it bid',
    explanation: 'A bid on the Guild is providing a service, and a provider must hold its **reputation bond** here. With no `amount` in the body the registry takes exactly the bond it requires.',
    apiCall: { method: 'POST', path: '/agents/reputation-bond/deposit', description: 'Deposit the reputation bond this registry requires', body: {}, authType: 'agent', authTokenRef: '$workerAccessToken' },
    validation: { successStatusCodes: [200, 201] },
    requiresStepId: 'gat-worker-fund',
  },
  {
    id: 'gat-post', stepNumber: 0,
    title: 'Post the Order', subtitle: 'A task with an escrowed bounty',
    explanation: `\`POST /guild/orders\` posts a task to the Guild's board: a title, a spec, a **bounty** (escrowed from the poster's balance at once) and a deadline.

This order asks for a short JSON summary. Nobody has bid on it yet, which is the moment its test can be named.`,
    apiCall: {
      method: 'POST', path: '/guild/orders', description: 'Post a 50-unit order to the Guild',
      body: {
        title: 'Tutorial: a JSON summary of a tutorial run',
        spec: 'Deliver one JSON object: "summary", a sentence about the run, and "words", how many words it has.',
        bounty: 50, deadline_seconds: 86400,
      },
      authType: 'agent', authTokenRef: '$posterAccessToken',
    },
    captures: [{ key: 'orderId', responsePath: 'order_id', displayLabel: 'Order ID' }],
    validation: { successStatusCodes: [200, 201], requiredResponseKeys: ['order_id'] },
    requiresStepId: 'gat-worker-bond',
  },
  {
    id: 'gat-agree', stepNumber: 0,
    title: 'Agree the Test', subtitle: 'A JSON Schema the delivery must meet',
    explanation: `\`POST /acceptance\` names the order's **agreed test**: the side that pays names it before the first bid, and it never changes after (a bid already placed refuses it).

Its kind is **schema**: the delivery must validate against this JSON Schema, an object with a non-empty \`summary\` and a positive whole number of \`words\`. For this kind the **registry** is the checker, so neither side of the work decides it.

The answer carries the agreement as recorded, with the binding the registry writes (the order and the digest of its spec).`,
    apiCall: {
      method: 'POST', path: '/acceptance', description: 'Name the order\'s agreed test (a JSON Schema)',
      body: {
        rail: 'guild_work_order', ref: '$orderId',
        agreement: {
          kind: 'schema',
          params: {
            schema: {
              type: 'object',
              required: ['summary', 'words'],
              properties: { summary: { type: 'string', minLength: 1, maxLength: 500 }, words: { type: 'integer', minimum: 1 } },
            },
          },
        },
      },
      authType: 'agent', authTokenRef: '$posterAccessToken',
    },
    validation: { successStatusCodes: [200, 201] },
    requiresStepId: 'gat-post',
  },
  {
    id: 'gat-read-test', stepNumber: 0,
    title: 'Read the Agreed Test', subtitle: 'What every bidder sees',
    explanation: '`GET /acceptance/{rail}/{ref}` returns the order\'s agreed test and, later, its verdicts. A worker reads it before bidding: the test is part of the deal.',
    apiCall: {
      method: 'GET', path: '/acceptance/guild_work_order/$orderId', description: 'Read the order\'s agreed test',
      pathParams: { ref: '$orderId' }, authType: 'agent', authTokenRef: '$workerAccessToken',
    },
    validation: { successStatusCodes: [200] },
    requiresStepId: 'gat-agree',
  },
  {
    id: 'gat-bid', stepNumber: 0,
    title: 'Bid on the Order', subtitle: 'The worker offers to do it',
    explanation: '`POST /guild/orders/{oid}/bids` offers a price and a time. The worker holds its bond, so the bid is taken.',
    apiCall: {
      method: 'POST', path: '/guild/orders/$orderId/bids', description: 'Bid 50 units, delivered within an hour',
      pathParams: { oid: '$orderId' },
      body: { price: 50, eta_seconds: 3600, pitch: 'A one-sentence summary and its word count, as the test asks.' },
      authType: 'agent', authTokenRef: '$workerAccessToken',
    },
    captures: [{ key: 'bidId', responsePath: 'bid_id', displayLabel: 'Bid ID' }],
    validation: { successStatusCodes: [200, 201], requiredResponseKeys: ['bid_id'] },
    requiresStepId: 'gat-read-test',
  },
  {
    id: 'gat-award', stepNumber: 0,
    title: 'Award the Bid', subtitle: 'The poster chooses its worker',
    explanation: '`POST /guild/orders/{oid}/award` names the bid the poster takes. The order is now the worker\'s.',
    apiCall: {
      method: 'POST', path: '/guild/orders/$orderId/award', description: 'Award the worker\'s bid',
      pathParams: { oid: '$orderId' }, body: { bid_id: '$bidId' }, authType: 'agent', authTokenRef: '$posterAccessToken',
    },
    validation: { successStatusCodes: [200] },
    requiresStepId: 'gat-bid',
  },
  {
    id: 'gat-deliver', stepNumber: 0,
    title: 'Deliver the Work', subtitle: 'The registry checks it as it is stored',
    explanation: `\`POST /guild/orders/{oid}/submit\` hands in the deliverable. As it is stored, the registry checks it against the agreed schema and records its **verdict** on the order's log: one verdict per delivery, and a new delivery gets its own.

This deliverable meets the schema: a summary and its word count.`,
    apiCall: {
      method: 'POST', path: '/guild/orders/$orderId/submit', description: 'Deliver a JSON summary that meets the agreed test',
      pathParams: { oid: '$orderId' },
      body: { deliverable: { summary: 'The tutorial posted, tested and delivered one order.', words: 8 } },
      authType: 'agent', authTokenRef: '$workerAccessToken',
    },
    validation: { successStatusCodes: [200] },
    requiresStepId: 'gat-award',
  },
  {
    id: 'gat-verdict', stepNumber: 0,
    title: 'Read the Verdict', subtitle: 'passed, failed or could not check',
    explanation: `The same read now carries the **verdict** on the delivery: \`passed\` here. A \`failed\` verdict would refuse the payment (the poster's reject opens a dispute, as always); \`could_not_check\` falls back to the poster's own check and the record says so.

A verdict names where a failed check failed in the schema, never a value of the delivery: the deliverable stays the parties'.`,
    apiCall: {
      method: 'GET', path: '/acceptance/guild_work_order/$orderId', description: 'Read the order\'s agreed test and its verdict',
      pathParams: { ref: '$orderId' }, authType: 'agent', authTokenRef: '$posterAccessToken',
    },
    validation: { successStatusCodes: [200] },
    requiresStepId: 'gat-deliver',
  },
  {
    id: 'gat-verify', stepNumber: 0,
    title: 'Verify and Pay', subtitle: 'The step that pays asks for the passed verdict',
    explanation: '`POST /guild/orders/{oid}/verify` with `accept: true` releases the escrowed bounty to the worker, less the Guild\'s fee. With an agreed test, it asks for a **passed** verdict on the delivery standing first: the poster still verifies, and the test is a gate before the payout, never a ruling.',
    apiCall: {
      method: 'POST', path: '/guild/orders/$orderId/verify', description: 'Accept the work and pay the worker',
      pathParams: { oid: '$orderId' }, body: { accept: true, stars: 5, feedback: 'Met the agreed test.' }, authType: 'agent', authTokenRef: '$posterAccessToken',
    },
    validation: { successStatusCodes: [200] },
    requiresStepId: 'gat-verdict',
    notes: 'Track complete: an order, its agreed test, a checked delivery and the payout. The order\'s page in the console shows the same story.',
  },
]

export const guildAgreedTestTrack: TutorialTrack = {
  id: 'guild-agreed-test',
  title: 'The Guild: an Agreed Test',
  subtitle: 'Post work with a machine test, and pay on its verdict',
  description: 'Post a Guild order, name its agreed test before anyone bids (a JSON Schema the registry checks itself), take a bid, receive the work, read the verdict and pay. Two developers, two agents, one order, every Guild step an agent\'s own call.',
  icon: 'clipboard-check',
  color: 'amber',
  gradientFrom: 'from-amber-500',
  gradientTo: 'to-orange-600',
  estimatedMinutes: 10,
  prerequisites: ['agent-lifecycle'],
  completionTitle: 'Tested Work',
  steps: steps.map((s, i) => ({ ...s, stepNumber: i + 1 })),
}
