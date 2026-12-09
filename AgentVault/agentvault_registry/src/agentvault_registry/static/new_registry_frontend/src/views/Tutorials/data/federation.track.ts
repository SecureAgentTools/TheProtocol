import type { TutorialTrack } from '../types/tutorial.types'
import { SANDBOX_TUTORIAL_LOGIN, SANDBOX_ADMIN_LOGIN, SANDBOX_B_BASE } from './sandboxLogin'

/**
 * Track 4: Federation — Exploring the bilateral mTLS federation network
 *
 * 11 steps:
 * AUTH (1-3): Tutorial JWT on A + Tutorial JWT on B + Sandbox Admin JWT on A
 * DISCOVERY (4-5): Federation info → Health check
 * FEDERATION SETUP (6-8): List active peers → Register the listed peer again (400) → Approve it again (400)
 * NETWORK (9-11): Peer details → Network stats A → Network stats B (through the registry's sandbox proxy)
 *
 * DUAL-REGISTRY MODEL:
 * - Registry A: the tutorial proxy's target (API_TEST_TARGET_URL), most steps
 * - Registry B: Steps 2 and 11, through the registry's own sandbox proxy (SANDBOX_B_BASE)
 *
 * CREDENTIAL MODEL:
 * - V0681 80-LC: every sign-in is the person's own sandbox session, made on the console's server; registering and approving
 *   a peer change the sandbox's federation for everyone, so those steps are shown, not run
 * Both passwords are the sandbox operator's (./sandboxLogin.ts); the bodies carry a placeholder.
 *
 * V0680 80-AT: Steps 6-8 name a peer the list has just returned, so the register and approve calls answer 400 and change
 * nothing. Until then the register step named https://nginx-test-b:8443, the retired Frame A sandbox, and would have
 * created a new peer request on every sandbox (a new name and address), which the approve step did not even reach.
 *
 * Variables: $sandboxDevToken, $sandboxDevTokenB, $sandboxAdminToken, $peerId, $peerName, $peerBaseUrl
 *
 * Endpoint verification sources:
 * - auth_secure.py: /auth/login (form-encoded)
 * - federation_public.py: /federation/info, /federation/health-check, /federation/network-stats
 * - federation_peers.py: POST /federation/peers/, GET /federation/peers/, GET /federation/peers/{id}
 * - admin_federation.py: GET /admin/federation/peers/pending, POST /admin/federation/peers/{id}/approve
 */
export const federationTrack: TutorialTrack = {
  id: 'federation',
  title: 'Federation',
  subtitle: 'Exploring the bilateral mTLS federation network',
  description: 'Explore the real bilateral mTLS federation between two sovereign registries — discover federation identity, verify health, inspect active peers, and view the federated network from both sides.',
  icon: 'globe',
  color: 'blue',
  gradientFrom: 'from-blue-500',
  gradientTo: 'to-indigo-600',
  estimatedMinutes: 10,
  prerequisites: ['agent-lifecycle'],
  completionTitle: 'Network Explorer',
  steps: [
    // ═══════════════════════════════════════════════════════
    // AUTH PHASE — Steps 1-3: Authenticate on both registries
    // ═══════════════════════════════════════════════════════

    // ─── Step 1: Authenticate (Registry A — tutorial account) ───
    {
      id: 'authenticate-a',
      stepNumber: 1,
      title: 'Authenticate (Registry A)',
      subtitle: 'Obtain a JWT from the primary registry',
      explanation: `Federation involves **two independent registries** — each with its own database, JWT secrets, and admin accounts.

We start by authenticating on **Registry A** (the default sandbox). This JWT will be used for exploration — viewing federation info, peers, and network stats.`,
      apiCall: {
        method: 'POST',
        path: '/auth/login',
        description: 'Authenticate with Registry A',
        body: {
          ...SANDBOX_TUTORIAL_LOGIN
        },
        authType: 'none'
      },
      captures: [
        {
          key: 'sandboxDevToken',
          responsePath: 'access_token',
          displayLabel: 'Registry A Developer JWT',
          sensitive: true
        }
      ],
      validation: {
        successStatusCodes: [200],
        requiredResponseKeys: ['access_token']
      },
      notes: 'This JWT is signed by Registry A. It cannot be used on Registry B: each registry accepts only the JWTs it signed itself.'
    },

    // ─── Step 2: Authenticate (Registry B — direct call) ───
    {
      id: 'authenticate-b',
      stepNumber: 2,
      title: 'Authenticate (Registry B)',
      subtitle: 'Obtain a JWT from the second registry',
      explanation: `Now we authenticate on **Registry B** — the second registry in our federation. This is a **direct API call** to \`Registry B (sandbox)\`, bypassing the tutorial proxy entirely.

Same credentials, different registry. Each registry issues its own JWT signed with its own secret. This JWT will be used to view Registry B's perspective of the federation.`,
      apiCall: {
        method: 'POST',
        path: '/auth/login',
        description: 'Authenticate with Registry B — direct call',
        body: {
          ...SANDBOX_TUTORIAL_LOGIN
        },
        authType: 'none',
        targetBase: SANDBOX_B_BASE,
        formEncoded: true
      },
      captures: [
        {
          key: 'sandboxDevTokenB',
          responsePath: 'access_token',
          displayLabel: 'Registry B Developer JWT',
          sensitive: true
        }
      ],
      validation: {
        successStatusCodes: [200],
        requiredResponseKeys: ['access_token']
      },
      requiresStepId: 'authenticate-a',
      notes: 'Direct call through the registry\'s sandbox proxy for Registry B. The JWT returned here is only valid on Registry B.'
    },

    // ─── Step 3: Authenticate (Registry A — sandbox admin) ───
    {
      id: 'authenticate-sandbox-admin',
      stepNumber: 3,
      title: 'Your sandbox session (federation)',
      subtitle: 'The same session of your own; peer changes are shown, not run',
      explanation: `The bilateral mTLS federation belongs to the **sandbox's operator**: it registered and approved the real peer registries. Your own sandbox session reads the federation in the steps that follow; registering and approving a peer change the federation for everyone, so the tutorial shows those two steps without running them.`,
      apiCall: {
        method: 'POST',
        path: '/auth/login',
        description: 'Your own sandbox session on Registry A, started for you by this console',
        body: {
          ...SANDBOX_ADMIN_LOGIN
        },
        authType: 'none'
      },
      captures: [
        {
          key: 'sandboxAdminToken',
          responsePath: 'access_token',
          displayLabel: 'Sandbox Admin JWT',
          sensitive: true
        }
      ],
      validation: {
        successStatusCodes: [200],
        requiredResponseKeys: ['access_token']
      },
      requiresStepId: 'authenticate-b',
      notes: 'The sandbox admin owns the federation configuration. This credential is only used for peer management — never for agent operations or dispute handling.'
    },

    // ═══════════════════════════════════════════════════════
    // DISCOVERY — Steps 4-5: Federation identity and health
    // ═══════════════════════════════════════════════════════

    // ─── Step 4: Federation Info ───
    {
      id: 'federation-info',
      stepNumber: 4,
      title: 'Federation Info',
      subtitle: 'View this registry\'s federation identity',
      explanation: `Every registry in the federation publishes its **federation info** — a public endpoint that describes who it is and how to connect.

The \`/federation/info\` endpoint returns:
- **Registry name** — the human-readable identity
- **API version** — which protocol version it speaks
- **Federation protocol version** — compatibility level
- **Supported auth methods** — how peers authenticate (mTLS via SPIRE SVIDs)
- **Health check endpoint** — where to verify availability
- **SPIFFE trust domain** — the identity fabric namespace

This is the "business card" of the registry — other registries read this to understand how to federate.`,
      apiCall: {
        method: 'GET',
        path: '/federation/info',
        description: 'Get Registry A\'s federation identity and capabilities',
        authType: 'none'
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'authenticate-sandbox-admin',
      notes: 'This is a public endpoint — no authentication required. Any registry can discover another\'s federation capabilities.'
    },

    // ─── Step 5: Federation Health Check ───
    {
      id: 'federation-health',
      stepNumber: 5,
      title: 'Federation Health Check',
      subtitle: 'Verify the registry\'s federation readiness',
      explanation: `Before federating, registries check each other's **health status**. The \`/federation/health-check\` endpoint reports:

- **Overall status** — whether the registry is operational
- **Registry name** — identity confirmation
- **Timestamp** — server time (for clock sync verification)
- **Component health** — database connectivity, identity fabric status

In production, this endpoint supports mTLS authentication for peer-verified health checks. In the sandbox, we use the unauthenticated public mode.`,
      apiCall: {
        method: 'GET',
        path: '/federation/health-check',
        description: 'Check Registry A\'s federation health status',
        authType: 'none'
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'federation-info',
      notes: 'A healthy registry reports all components as operational. If a component is degraded, the registry may still accept federation requests but with reduced functionality.'
    },

    // ═══════════════════════════════════════════════════════
    // FEDERATION SETUP — Steps 6-8: Validate or restore federation
    // ═══════════════════════════════════════════════════════

    // ─── Step 6: List Active Peers ───
    {
      id: 'list-active-peers',
      stepNumber: 6,
      title: 'List Active Peers',
      subtitle: 'View the live federation network',
      explanation: `The \`GET /federation/peers/\` endpoint returns every **ACTIVE** peer registry. It is public: anyone can see which registries this one federates with.

In the sandbox you will see the registries Registry A already peers with: Registry B, its operators, and the sandbox regulator frame. Each has a name, a \`base_url\` (its federation address, mTLS on 8443) and a status.

We capture the first peer's **ID**, **name** and **address**: the next two steps use them.`,
      apiCall: {
        method: 'GET',
        path: '/federation/peers/',
        description: 'List all active peer registries on Registry A',
        authType: 'none'
      },
      captures: [
        { key: 'peerId', responsePath: 'items.0.id', displayLabel: 'Active Peer ID' },
        { key: 'peerName', responsePath: 'items.0.name', displayLabel: 'Active Peer Name' },
        { key: 'peerBaseUrl', responsePath: 'items.0.base_url', displayLabel: 'Active Peer Address' }
      ],
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'federation-health',
      notes: 'If the list is empty, this sandbox has no federation yet, and the next steps have no peer to name.'
    },

    // ─── Step 7: Register a Peer (idempotent) ───
    {
      id: 'register-peer',
      stepNumber: 7,
      title: 'Register a Peer',
      subtitle: 'Ask to federate, with the peer you just listed',
      explanation: `A registry asks to federate with \`POST /federation/peers/\`: its name, its federation address, a contact and how to authenticate discovery. A new request arrives as **PENDING_APPROVAL**, and nothing is federated until an admin approves it.

This step sends the request for the peer the list just showed, so it changes nothing: a name or an address can be registered only once, and the registry answers **400**. That is the expected answer here and counts as a pass. A **201** would mean this registry had no such peer yet, and the request now waits for approval.

The request is made with the **sandbox admin** JWT, the account that owns the sandbox's federation.`,
      apiCall: {
        method: 'POST',
        path: '/federation/peers/',
        description: 'Ask to register the listed peer again (it already exists)',
        body: {
          name: '$peerName',
          description: 'Sandbox peer, registered again by the Federation tutorial',
          base_url: '$peerBaseUrl',
          admin_contact_email: 'operator@example.com',
          discovery_auth_info: {
            type: 'api_key',
            description: 'mTLS via SPIRE handles authentication; this header is for API-level discovery',
            api_key_header_name: 'X-Registry-Key'
          }
        },
        authType: 'developer',
        readOnly: true,
        readOnlyWhy: "Registering or approving a federation peer changes this sandbox's federation for everyone, so the tutorial shows this step without running it.",
        authTokenRef: '$sandboxAdminToken'
      },
      validation: {
        successStatusCodes: [200, 201, 400]
      },
      requiresStepId: 'list-active-peers',
      notes: 'A 400 means the peer is already registered: the federation is intact. Its body says only "An internal error occurred"; the reason is the duplicate name or address.'
    },

    // ─── Step 8: Approve Peer (idempotent safety net) ───
    {
      id: 'approve-peer',
      stepNumber: 8,
      title: 'Approve Peer (Admin)',
      subtitle: 'Approve the peer — or confirm it\'s already active',
      explanation: `The \`POST /admin/federation/peers/{id}/approve\` endpoint changes a peer's status from **PENDING_APPROVAL** to **ACTIVE**. This is the admin governance gate — no registry can join the federation without explicit approval.

The peer from the list is already ACTIVE, so this step returns a **400** ("Cannot approve peer registry with status 'ACTIVE'"): that is expected, counts as a pass, and changes nothing.

Had Step 7 created a new request, the same call would approve it.

The sandbox admin JWT is required because peer approval is a privileged operation — only the registry operator decides which external registries to trust.`,
      apiCall: {
        method: 'POST',
        path: '/admin/federation/peers/$peerId/approve',
        description: 'Approve the peer registration (or confirm already active)',
        pathParams: { id: '$peerId' },
        authType: 'admin',
        readOnly: true,
        readOnlyWhy: "Registering or approving a federation peer changes this sandbox's federation for everyone, so the tutorial shows this step without running it.",
        authTokenRef: '$sandboxAdminToken'
      },
      validation: {
        successStatusCodes: [200, 201, 400]
      },
      requiresStepId: 'register-peer',
      notes: 'A 400 response means the peer is already active — the federation is working as expected. A 200 means the peer was just activated. Both outcomes are valid.'
    },

    // ═══════════════════════════════════════════════════════
    // NETWORK — Steps 9-11: Explore the federation from both sides
    // ═══════════════════════════════════════════════════════

    // ─── Step 9: View Peer Details ───
    {
      id: 'view-peer-details',
      stepNumber: 9,
      title: 'View Peer Details',
      subtitle: 'Inspect the full peer registry profile',
      explanation: `Drill into the peer's full profile. The \`GET /federation/peers/{id}\` endpoint returns all details about a registered peer:

- **Identity** — name, description, base URL (its federation address)
- **Status** — ACTIVE (required for federation operations)
- **Auth info** — how to authenticate when querying this peer's agents
- **Timestamps** — registered_at, approved_at
- **Admin info** — who approved the peer

The address is the peer's federation gateway: an Nginx sidecar that terminates mTLS with SPIRE-issued X.509 SVIDs and forwards to the peer's registry.`,
      apiCall: {
        method: 'GET',
        path: '/federation/peers/$peerId',
        description: 'Get full details of the active mTLS peer',
        pathParams: { id: '$peerId' },
        authType: 'none',
        readOnly: true,
        readOnlyWhy: "Registering or approving a federation peer changes this sandbox's federation for everyone, so the tutorial shows this step without running it."
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'approve-peer',
      notes: 'The peer details show the real mTLS infrastructure — Nginx TLS termination, SPIRE SVID authentication, and the internal container network that connects the two registries.'
    },

    // ─── Step 10: Network Stats (Registry A) ───
    {
      id: 'network-stats-a',
      stepNumber: 10,
      title: 'Network Stats (Registry A)',
      subtitle: 'View Registry A\'s federation overview',
      explanation: `The \`/federation/network-stats\` endpoint gives a bird's-eye view of the entire federation from this registry's perspective:

- **Total registries** — how many peers are known
- **Active registries** — how many are currently active
- **Total agents** — aggregate agent count across the federation
- **Network health** — overall federation status
- **Last global sync** — when data was last exchanged

This is the network dashboard — a single API call that summarizes the federated ecosystem.`,
      apiCall: {
        method: 'GET',
        path: '/federation/network-stats',
        description: 'Get federation network statistics from Registry A\'s perspective',
        authType: 'none'
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'view-peer-details',
      notes: 'Registry A\'s view of the federation. The agent count reflects what Registry A knows about — its local agents plus any synced remote agents from Registry B.'
    },

    // ─── Step 11: Network Stats (Registry B — direct call) ───
    {
      id: 'network-stats-b',
      stepNumber: 11,
      title: 'Network Stats (Registry B)',
      subtitle: 'See the federation from the other side',
      explanation: `The same endpoint, but called on **Registry B** — showing the federation from the other registry's perspective. This is a **direct call** to \`Registry B (sandbox)\`.

Comparing both views demonstrates that federation is **bilateral** — each registry maintains its own view of the network, and they may differ slightly depending on sync timing and local agent counts.

**Congratulations** — you've completed the Federation track! You've explored the real bilateral mTLS federation between two sovereign registries, verified the peer infrastructure, and seen the network from both sides.`,
      apiCall: {
        method: 'GET',
        path: '/federation/network-stats',
        description: 'Get federation network statistics from Registry B\'s perspective — direct call',
        authType: 'none',
        targetBase: SANDBOX_B_BASE
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'network-stats-a',
      notes: 'Track complete! Compare Registry B\'s stats with Registry A\'s from Step 10 — the federation is the same network seen from two sovereign perspectives. The bilateral mTLS infrastructure handles all cross-registry communication automatically via SPIRE SVIDs.\n\n*Note: The sandbox mTLS federation is persistent infrastructure that cannot be destroyed by this tutorial. If federation appears broken, run scripts/00setup_test_federation.py to restore it. In a production environment, federation peers would be registered and approved through a formal governance process with identity verification.*'
    }
  ]
}
