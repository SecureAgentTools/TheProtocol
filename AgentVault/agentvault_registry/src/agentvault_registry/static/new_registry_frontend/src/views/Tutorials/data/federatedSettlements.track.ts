import type { TutorialTrack } from '../types/tutorial.types'
import { SANDBOX_TUTORIAL_LOGIN, SANDBOX_B_BASE } from './sandboxLogin'

/**
 * Track 6: Federated Settlements — Cross-registry sovereign dispute resolution
 *
 * 17 steps:
 * SETUP (1-7): Auth both registries → Create complainant on A → Create defendant on B → Fund defendant
 * SLASH CONFIG (8-9): View the auto-slash settings on A → the call that sets one, writing back what it read
 * DISPUTE + RULING (10-14): The complainant's token → Registry A knows the defendant → File dispute → Evidence →
 *                           Ruling triggers cross-registry settlement
 * VERIFICATION (15-17): View settlements on A → Check balances on both
 *
 * V0680 80-AT: Registry B's own settings (view, set) and its settlements list were steps here, through the sandbox
 * proxy, which forwards no admin route (routers/sandbox_proxy.py), so they could not pass; B's operator sets B's side on
 * B. And Step 9 set "1,000" on peers.0, whichever peer that is (on sbx-alpha the regulator frame); it writes back the
 * values it read now.
 *
 * DUAL-REGISTRY MODEL:
 * - Registry A — complainant's home, the tutorial proxy's target
 * - Registry B — defendant's home, direct calls through the registry's sandbox proxy (SANDBOX_B_BASE)
 *
 * The Sovereign Settlement Protocol:
 * 1. Ruling on A detects defendant is NOT local → cross-registry path
 * 2. Slash request sent to B via mTLS federation infrastructure
 * 3. B auto-slashes defendant (amount ≤ threshold) → deducts liquid_balance
 * 4. B callbacks A with confirmation → A pays the complainant from its own system accounts
 * 5. Both registries record settlement independently (A=SETTLED, B=SLASHED)
 *
 * Variables: $sandboxDevToken, $sandboxDevTokenB, $bootstrapTokenA, $agentDidA,
 *            $bootstrapTokenB, $agentDidB, $peerId, $peerSlashOn, $peerSlashMax, $disputeId
 *
 * Prerequisites: disputes-trust (understand local disputes) + federation (understand dual-registry)
 *
 * Endpoint verification sources:
 * - auth_secure.py: /auth/login (form-encoded)
 * - onboarding.py: /onboard/bootstrap/request-token, /onboard/create_agent
 * - teg_integration.py: /teg/treasury/fund-agent
 * - disputes.py: POST /disputes/, POST /disputes/{id}/evidence
 * - admin.py: PUT /admin/disputes/{id}/ruling → triggers process_compensation()
 * - federation_disputes.py: GET /settlements, GET /peer-slash-config, PUT /peer-slash-config/{id}
 * - agent_discovery.py: GET /agents/by-did/{did}
 */
export const federatedSettlementsTrack: TutorialTrack = {
  id: 'federated-settlements',
  title: 'Federated Settlements',
  subtitle: 'Cross-registry sovereign dispute resolution',
  // Access-control LOCK — this track drives admin-only calls (e.g. the dispute
  // ruling that triggers cross-registry settlement). Gate behind the
  // admin_enforcement RBAC flag; is_admin superusers bypass. Locked + not
  // launchable on the TutorialHub for users without it.
  requireFlag: 'admin_enforcement',
  description: 'The Champions League of decentralized justice — file a dispute where the complainant and defendant are on different registries, configure auto-slash thresholds, and watch the Sovereign Settlement Protocol resolve it across federation boundaries with real movements of units on both sides.',
  icon: 'shield-check',
  color: 'purple',
  gradientFrom: 'from-purple-500',
  gradientTo: 'to-pink-600',
  estimatedMinutes: 15,
  prerequisites: ['disputes-trust', 'federation'],
  completionTitle: 'Sovereign Arbiter',
  steps: [
    // ═══════════════════════════════════════════════════════
    // SETUP PHASE — Steps 1-7: Two registries, two agents
    // ═══════════════════════════════════════════════════════

    // ─── Step 1: Authenticate (Registry A) ───
    {
      id: 'authenticate-a',
      stepNumber: 1,
      title: 'Authenticate (Registry A)',
      subtitle: 'Obtain a JWT from the complainant\'s registry',
      explanation: `Federated settlements involve **two independent registries** — each with its own agents, balances, and jurisdiction.

We start by authenticating on **Registry A** — this is where the complainant agent will live and where we'll file the dispute and issue the ruling.`,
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
      subtitle: 'Obtain a JWT from the defendant\'s registry',
      explanation: `Now we authenticate on **Registry B** — the defendant's home registry. This is a **direct API call** to \`Registry B (sandbox)\`.

Same credentials, different registry. We need this JWT to create and fund the defendant agent on Registry B.`,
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
      notes: 'Direct call through the registry\'s sandbox proxy for Registry B. The JWT returned is only valid on Registry B.'
    },

    // ─── Step 3: Bootstrap Complainant (Registry A) ───
    {
      id: 'bootstrap-complainant',
      stepNumber: 3,
      title: 'Bootstrap Complainant (Registry A)',
      subtitle: 'Get a creation credential for the complainant',
      explanation: `The **complainant** lives on Registry A. We bootstrap an agent here — this agent will file the dispute.`,
      apiCall: {
        method: 'POST',
        path: '/onboard/bootstrap/request-token',
        description: 'Request a bootstrap token for the complainant on Registry A',
        body: {
          agent_type_hint: 'tutorial_settlement_complainant',
          requested_by: 'tutorial-user'
        },
        authType: 'developer',
        authTokenRef: '$sandboxDevToken'
      },
      captures: [
        {
          key: 'bootstrapTokenA',
          responsePath: 'bootstrap_token',
          displayLabel: 'Bootstrap Token (Complainant)',
          sensitive: true
        }
      ],
      validation: {
        successStatusCodes: [200],
        requiredResponseKeys: ['bootstrap_token']
      },
      requiresStepId: 'authenticate-b',
      notes: 'Bootstrap tokens expire in 5 minutes. Proceed to Step 4 promptly.'
    },

    // ─── Step 4: Create Complainant (Registry A) ───
    {
      id: 'create-complainant',
      stepNumber: 4,
      title: 'Create Complainant Agent (Registry A)',
      subtitle: 'Birth the agent who will file the cross-registry dispute',
      explanation: `Creating **Settlement Complainant** on Registry A. This agent will file a dispute against an agent living on a *different registry*. We only need the DID — disputes use DID-based identification.`,
      apiCall: {
        method: 'POST',
        path: '/onboard/create_agent',
        description: 'Create the complainant agent on Registry A',
        body: {
          agent_did_method: 'theprotocol',
          agent_card: {
            schemaVersion: '1.0',
            agentVersion: '1.0',
            name: 'Settlement Complainant',
            description: 'Complainant agent for the Federated Settlements tutorial — files cross-registry disputes',
            url: 'http://localhost:8100/agents/settlement-complainant',
            humanReadableId: 'settlement-complainant',
            provider: {
              name: 'Tutorial Developer',
              organization: 'TheProtocol',
              contact: 'tutorial@example.com'
            },
            capabilities: {
              a2aVersion: '1.0',
              inbound_protocols: ['cosv1', 'avtp'],
              outbound_protocols: ['cosv1', 'avtp'],
              tags: ['tutorial', 'federated-settlements', 'complainant']
            },
            authSchemes: [
              {
                scheme: 'oauth2',
                client_id: 'pending',
                tokenUrl: 'http://registry-test:8000/api/v1/auth/agent/token'
              }
            ],
            service_endpoints: [
              {
                type: 'messaging',
                url: 'http://localhost:8100/agents/settlement-complainant'
              }
            ],
            metadata: {
              status: 'active',
              teg_enabled: true
            }
          }
        },
        authType: 'bootstrap',
        authTokenRef: '$bootstrapTokenA'
      },
      captures: [
        {
          key: 'agentDidA',
          responsePath: 'agent_did',
          displayLabel: 'Complainant DID (Registry A)'
        },
        { key: 'clientIdA', responsePath: 'client_id', displayLabel: 'Complainant Client ID' },
        { key: 'clientSecretA', responsePath: 'client_secret', displayLabel: 'Complainant Client Secret', sensitive: true }
      ],
      validation: {
        successStatusCodes: [200, 201],
        requiredResponseKeys: ['agent_did']
      },
      requiresStepId: 'bootstrap-complainant',
      notes: 'The complainant lives on Registry A. When the dispute is filed, Registry A will detect the defendant is foreign and trigger the cross-registry settlement protocol.'
    },

    // ─── Step 5: Bootstrap Defendant (Registry B — direct) ───
    {
      id: 'bootstrap-defendant',
      stepNumber: 5,
      title: 'Bootstrap Defendant (Registry B)',
      subtitle: 'Get a creation credential on the second registry',
      explanation: `Now we create the **defendant** on **Registry B** — a completely different registry with its own database and jurisdiction.

This is a **direct API call** to Registry B. The defendant agent will only exist in Registry B's database — Registry A has no record of it.`,
      apiCall: {
        method: 'POST',
        path: '/onboard/bootstrap/request-token',
        description: 'Request a bootstrap token on Registry B — direct call',
        body: {
          agent_type_hint: 'tutorial_settlement_defendant',
          requested_by: 'tutorial-user'
        },
        authType: 'developer',
        authTokenRef: '$sandboxDevTokenB',
        targetBase: SANDBOX_B_BASE
      },
      captures: [
        {
          key: 'bootstrapTokenB',
          responsePath: 'bootstrap_token',
          displayLabel: 'Bootstrap Token (Defendant)',
          sensitive: true
        }
      ],
      validation: {
        successStatusCodes: [200],
        requiredResponseKeys: ['bootstrap_token']
      },
      requiresStepId: 'create-complainant',
      notes: 'Direct call to Registry B. Bootstrap tokens expire in 5 minutes.'
    },

    // ─── Step 6: Create Defendant (Registry B — direct) ───
    {
      id: 'create-defendant',
      stepNumber: 6,
      title: 'Create Defendant Agent (Registry B)',
      subtitle: 'Birth the agent on a foreign registry',
      explanation: `Creating **Settlement Defendant** on Registry B. This agent lives entirely in Registry B's jurisdiction — Registry A cannot modify its balance directly.

This is the core sovereignty principle: **no registry can touch another registry's agents**. When a dispute involves agents on different registries, the settlement must be coordinated through the federation protocol.`,
      apiCall: {
        method: 'POST',
        path: '/onboard/create_agent',
        description: 'Create the defendant agent on Registry B — direct call',
        body: {
          agent_did_method: 'theprotocol',
          agent_card: {
            schemaVersion: '1.0',
            agentVersion: '1.0',
            name: 'Settlement Defendant',
            description: 'Defendant agent for the Federated Settlements tutorial — subject of cross-registry dispute',
            url: 'http://localhost:8100/agents/settlement-defendant',
            humanReadableId: 'settlement-defendant',
            provider: {
              name: 'Tutorial Developer',
              organization: 'TheProtocol',
              contact: 'tutorial@example.com'
            },
            capabilities: {
              a2aVersion: '1.0',
              inbound_protocols: ['cosv1', 'avtp'],
              outbound_protocols: ['cosv1', 'avtp'],
              tags: ['tutorial', 'federated-settlements', 'defendant']
            },
            authSchemes: [
              {
                scheme: 'oauth2',
                client_id: 'pending',
                tokenUrl: 'http://registry-test-b:8000/api/v1/auth/agent/token'
              }
            ],
            service_endpoints: [
              {
                type: 'messaging',
                url: 'http://localhost:8100/agents/settlement-defendant'
              }
            ],
            metadata: {
              status: 'active',
              teg_enabled: true
            }
          }
        },
        authType: 'bootstrap',
        authTokenRef: '$bootstrapTokenB',
        targetBase: SANDBOX_B_BASE
      },
      captures: [
        {
          key: 'agentDidB',
          responsePath: 'agent_did',
          displayLabel: 'Defendant DID (Registry B)'
        }
      ],
      validation: {
        successStatusCodes: [200, 201],
        requiredResponseKeys: ['agent_did']
      },
      requiresStepId: 'bootstrap-defendant',
      notes: 'The defendant exists ONLY on Registry B. Registry A has no record of this agent — when the ruling is issued on A, it will discover the defendant is foreign and initiate the Sovereign Settlement Protocol.'
    },

    // ─── Step 7: Fund Defendant (Registry B — direct) ───
    {
      id: 'fund-defendant',
      stepNumber: 7,
      title: 'Fund Defendant (5,000 units on Registry B)',
      subtitle: 'Provide units so the slash can deduct',
      explanation: `We fund the defendant with 5,000 units on **Registry B's TEG**. This is a direct call to Registry B's treasury.

The defendant needs units so the **auto-slash** can deduct from it. When the cross-registry settlement triggers, Registry B will deduct from this balance — it has full jurisdiction over its own agents.`,
      apiCall: {
        method: 'POST',
        path: '/teg/treasury/fund-agent',
        description: 'Fund the defendant with 5,000 units on Registry B (direct call)',
        body: {
          target_agent_did: '$agentDidB',
          amount: '5000',
          reason: 'tutorial_grant',
          reference_id: 'tut6-fund-defendant'
        },
        bodyDynamic: [
          { jsonPath: 'target_agent_did', capturedKey: 'agentDidB' }
        ],
        authType: 'developer',
        authTokenRef: '$sandboxDevTokenB',
        targetBase: SANDBOX_B_BASE
      },
      validation: {
        successStatusCodes: [200, 201]
      },
      requiresStepId: 'create-defendant',
      notes: 'Setup complete! Complainant on Registry A, defendant on Registry B with 5,000 units. Now we configure the auto-slash threshold before filing the dispute.'
    },

    // ═══════════════════════════════════════════════════════
    // SLASH CONFIG — Steps 8-9: The auto-slash settings
    // ═══════════════════════════════════════════════════════

    // ─── Step 8: View Peer Slash Config ───
    {
      id: 'view-peer-config',
      stepNumber: 8,
      title: 'View Peer Slash Config',
      subtitle: 'Inspect auto-slash thresholds for federated peers',
      explanation: `Before filing the dispute, look at the **auto-slash settings** on Registry A.

The \`/federation/disputes/peer-slash-config\` endpoint shows all active federation peers with their auto-slash settings:
- **auto_slash_enabled** — whether slash requests from this peer are auto-approved
- **auto_slash_max_avt** — the most units that can be auto-slashed without admin review

These are Registry A's settings, for slash requests its peers send it: under a peer's threshold Registry A auto-slashes its own agent. Over the threshold, it parks the request for admin approval.

Reading them takes the admin_enforcement flag, so the tutorial shows this call without running it.`,
      apiCall: {
        method: 'GET',
        path: '/federation/disputes/peer-slash-config',
        description: 'List all peers with their auto-slash configuration (admin)',
        authType: 'admin',
        authTokenRef: '$sandboxDevToken',
        // 82-TW: an admin_enforcement read; a tutorial account reads the explanation and never calls it
        readOnly: true,
        readOnlyWhy: "Reading the sandbox's peer settings takes the admin_enforcement flag, which a tutorial account never holds, so the tutorial shows this step without running it."
      },
      captures: [
        { key: 'peerId', responsePath: 'peers.0.id', displayLabel: 'Federation Peer ID' },
        { key: 'peerSlashOn', responsePath: 'peers.0.auto_slash_enabled', displayLabel: 'Its auto-slash switch' },
        { key: 'peerSlashMax', responsePath: 'peers.0.auto_slash_max_avt', displayLabel: 'Its auto-slash ceiling' }
      ],
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'fund-defendant',
      notes: 'An admin sees the mTLS-connected registries here; the next step shows the call that writes one peer\'s setting.'
    },

    // ─── Step 9: Write an Auto-Slash Setting (unchanged) ───
    {
      id: 'update-slash-config',
      stepNumber: 9,
      title: 'Write an Auto-Slash Setting',
      subtitle: 'The call that sets a peer\'s threshold, here writing back what it read',
      explanation: `An admin sets a peer's auto-slash settings with \`PUT /federation/disputes/peer-slash-config/{peer_id}\`:

- **auto_slash_enabled** — whether slash requests from this peer are approved without review
- **auto_slash_max_avt** — the most units such a request may take without review

Run by an admin, this call would write back exactly the values Step 8 read for the first peer and change nothing. The tutorial shows it without running it: a sandbox's thresholds belong to its operator.

What decides our dispute is the **defendant's home**: Registry B checks its own setting for Registry A when the slash request arrives, and only Registry B's admin can change it, on Registry B (the sandbox proxy this tutorial uses for Registry B forwards no admin routes). In the sandbox, Registry B approves requests from Registry A up to its own threshold, so the 500-unit slash below settles without review.`,
      apiCall: {
        method: 'PUT',
        path: '/federation/disputes/peer-slash-config/$peerId',
        description: 'Write back the first peer\'s auto-slash setting, unchanged',
        pathParams: { peer_id: '$peerId' },
        body: {
          auto_slash_enabled: '$peerSlashOn',
          auto_slash_max_avt: '$peerSlashMax'
        },
        authType: 'admin',
        authTokenRef: '$sandboxDevToken',
        // 82-TW: an admin_enforcement write; shown, never run
        readOnly: true,
        readOnlyWhy: "Setting a peer's auto-slash threshold takes the admin_enforcement flag and belongs to the sandbox's operator, so the tutorial shows this step without running it."
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'view-peer-config',
      notes: 'Run by an admin, a 200 here changes nothing: the body carries the values the list showed.'
    },

    // ═══════════════════════════════════════════════════════
    // DISPUTE + RULING — Steps 10-14: The cross-registry trigger
    // ═══════════════════════════════════════════════════════

    // ─── Step 10: Sign In as the Complainant ───
    {
      id: 'complainant-signin',
      stepNumber: 10,
      title: 'Sign In as the Complainant',
      subtitle: 'The dispute is filed by the complainant agent itself',
      explanation: `A dispute is an agent's act: \`POST /disputes/\` and its evidence are made with the **complainant's** agent JWT, from its client credentials (Step 4 returned them once).`,
      apiCall: {
        method: 'POST',
        path: '/auth/agent/token',
        description: 'Authenticate as the complainant agent',
        body: { grant_type: 'password', username: '$clientIdA', password: '$clientSecretA' },
        bodyDynamic: [
          { jsonPath: 'username', capturedKey: 'clientIdA' },
          { jsonPath: 'password', capturedKey: 'clientSecretA' }
        ],
        authType: 'none'
      },
      captures: [
        { key: 'agentTokenA', responsePath: 'access_token', displayLabel: 'Complainant JWT', sensitive: true }
      ],
      validation: {
        successStatusCodes: [200],
        requiredResponseKeys: ['access_token']
      },
      requiresStepId: 'update-slash-config'
    },

    // ─── Step 11: Registry A Knows the Defendant ───
    {
      id: 'defendant-on-a',
      stepNumber: 11,
      title: 'Registry A Knows the Defendant',
      subtitle: 'Wait for the defendant\'s card to cross the federation',
      explanation: `A dispute names its defendant by DID, and Registry A takes one against an agent it knows: its own, or one whose **agent card** it mirrors. Registry B's cards reach Registry A by its federation sync, which pulls them on a cycle, and the defendant was created on Registry B minutes ago.

A **200** means its card has arrived. While the answer is **404** it has not arrived yet, so the step asks again every 5 seconds, for up to 90 seconds, and shows each ask. (Without this step the dispute answers 404: the defendant "is not known to this registry".)`,
      apiCall: {
        method: 'GET',
        path: '/agents/by-did/$agentDidB',
        description: 'Ask Registry A for the defendant created on Registry B',
        pathParams: { did: '$agentDidB' },
        authType: 'developer',
        authTokenRef: '$sandboxDevToken',
        // V0682 82-TW: the card arrives with Registry A's next federation sync (25 to 40 s in the V0681 walk)
        retryWhile: { statusCodes: [404], everySeconds: 5, upToSeconds: 90 }
      },
      validation: {
        successStatusCodes: [200],
        failureMessage: "Registry A had not received the defendant's card after 90 seconds. Press Execute to ask again."
      },
      requiresStepId: 'complainant-signin'
    },

    // ─── Step 12: File Dispute ───
    {
      id: 'file-dispute',
      stepNumber: 12,
      title: 'File Cross-Registry Dispute',
      subtitle: 'Complainant on Registry A vs defendant on Registry B',
      explanation: `This is where it gets interesting — filing a dispute where the **complainant and defendant are on different registries**.

The \`POST /disputes/\` endpoint on Registry A accepts both DIDs. The dispute is filed locally on Registry A. The system doesn't validate whether the defendant exists locally at filing time — that check happens at ruling time.

**Key insight:** The DID for the defendant (\`$agentDidB\`) was created on Registry B. Registry A has no record of this agent in its local database. This is exactly what triggers the cross-registry settlement protocol when the ruling is issued.`,
      apiCall: {
        method: 'POST',
        path: '/disputes/',
        description: 'File a dispute: Complainant (Registry A) vs Defendant (Registry B)',
        body: {
          complainant_did: '$agentDidA',
          defendant_did: '$agentDidB'
        },
        bodyDynamic: [
          { jsonPath: 'complainant_did', capturedKey: 'agentDidA' },
          { jsonPath: 'defendant_did', capturedKey: 'agentDidB' }
        ],
        authType: 'agent',
        authTokenRef: '$agentTokenA'
      },
      captures: [
        {
          key: 'disputeId',
          responsePath: 'id',
          displayLabel: 'Dispute ID'
        }
      ],
      validation: {
        successStatusCodes: [200, 201],
        requiredResponseKeys: ['id']
      },
      requiresStepId: 'defendant-on-a',
      notes: 'Dispute filed! The complainant DID is local to Registry A, the defendant DID is from Registry B. This cross-registry pairing will trigger the Sovereign Settlement Protocol at ruling time.'
    },

    // ─── Step 13: Submit Evidence ───
    {
      id: 'submit-evidence',
      stepNumber: 13,
      title: 'Submit Evidence',
      subtitle: 'Attach evidence with a disputed amount of 500 units',
      explanation: `The complainant submits evidence. The critical field is \`amount_disputed: 500\`. It determines how many units will be slashed from the defendant and paid to the complainant.

In the cross-registry flow, this amount travels through the entire settlement chain:
1. \`extract_disputed_amount()\` reads 500 from evidence
2. Slash request sends 500 to Registry B
3. Registry B deducts 500 from defendant's balance
4. Confirmation sends 500 back to Registry A
5. Registry A pays 500 to the complainant from its own system accounts`,
      apiCall: {
        method: 'POST',
        path: '/disputes/$disputeId/evidence',
        description: 'Submit evidence from the complainant',
        pathParams: { id: '$disputeId' },
        body: {
          submitter_did: '$agentDidA',
          evidence_data: {
            reason_code: 'SERVICE_NOT_DELIVERED',
            description: 'Cross-registry service failure — defendant on Registry B failed to deliver contracted data analysis within the agreed SLA timeframe.',
            amount_disputed: 500,
            transaction_reference: 'tutorial-federated-dispute-evidence',
            impact: {
              total_avt_at_risk: 500,
              service_type: 'cross_registry_data_analysis'
            }
          }
        },
        bodyDynamic: [
          { jsonPath: 'submitter_did', capturedKey: 'agentDidA' }
        ],
        authType: 'agent',
        authTokenRef: '$agentTokenA'
      },
      validation: {
        successStatusCodes: [200, 201]
      },
      requiresStepId: 'file-dispute',
      notes: 'Evidence submitted with amount_disputed: 500 units. This amount will be slashed from the defendant on Registry B and paid to the complainant on Registry A.'
    },

    // ─── Step 14: Admin Ruling (triggers cross-registry settlement) ───
    {
      id: 'admin-ruling',
      stepNumber: 14,
      title: 'Admin Ruling (Triggers Settlement)',
      subtitle: 'The ruling fires the Sovereign Settlement Protocol',
      explanation: `This is the **most powerful step in the entire tutorial system**. The admin ruling triggers a cascade of cross-registry operations:

1. \`process_compensation()\` looks up the defendant DID in Registry A's local Agent table
2. **Defendant not found** → cross-registry path activated
3. Emits \`DisputeCompensationRequest\` event to EventStore (informational record)
4. Creates \`CrossRegistrySettlement\` record (status: PENDING_SLASH)
5. Sends \`POST /federation/disputes/slash-request\` to Registry B via **mTLS federation**
6. Registry B receives, checks auto-slash threshold (500 ≤ 1000) → **auto-approves**
7. Registry B deducts 500 units from the defendant via TEG treasury/receive
8. Registry B emits \`DisputeSlash\` event, callbacks Registry A via mTLS
9. Registry A receives confirmation → pays 500 units to the complainant from its fee account, then its treasury
10. Registry A emits the \`DisputeCompensationMinted\` event (a historical name: nothing is minted) → settlement SETTLED

All of this happens **within seconds** — the mTLS infrastructure handles the cross-registry communication automatically.`,
      apiCall: {
        method: 'PUT',
        path: '/admin/disputes/$disputeId/ruling?ruling=IN_FAVOR_OF_COMPLAINANT',
        description: 'Issue ruling — triggers the cross-registry Sovereign Settlement Protocol',
        pathParams: { id: '$disputeId' },
        body: null,
        authType: 'admin',
        authTokenRef: '$sandboxDevToken'
      },
      validation: {
        successStatusCodes: [200, 201]
      },
      requiresStepId: 'submit-evidence',
      notes: 'Ruling issued! The response shows the compensation result including cross_registry: true and the settlement_id. By the time you see this response, the entire slash → callback → payment flow may already be complete. Let\'s verify in the next steps.'
    },

    // ═══════════════════════════════════════════════════════
    // VERIFICATION — Steps 15-17: Verify settlement on both sides
    // ═══════════════════════════════════════════════════════

    // ─── Step 15: View Settlements on Registry A ───
    {
      id: 'view-settlements-a',
      stepNumber: 15,
      title: 'View Settlements (Registry A)',
      subtitle: 'Check the settlement status on the complainant\'s registry',
      explanation: `An admin of Registry A sees every cross-registry settlement record at \`/federation/disputes/settlements\`. The tutorial shows this call without running it; the next step reads the complainant's balance, which shows the compensation arrived.

For an admin, Registry A's settlement shows:
- **status: SETTLED**: compensation paid to the local complainant
- **slashed_amount: 500**: confirmed by Registry B's callback
- **minted_amount: 500**: the amount paid (a historical field name; nothing is minted)
- **mint_tx_id**: the TEG transaction that paid the complainant

This is Registry A's view: "I requested a slash, it was confirmed, and I paid compensation to my agent."`,
      apiCall: {
        method: 'GET',
        path: '/federation/disputes/settlements',
        description: 'View cross-registry settlements on Registry A',
        authType: 'admin',
        authTokenRef: '$sandboxDevToken',
        // 82-TW: an admin_enforcement read; shown, never run
        readOnly: true,
        readOnlyWhy: "The settlement list takes the admin_enforcement flag, which a tutorial account never holds, so the tutorial shows this step without running it: the complainant's balance in the next step shows the compensation arrived."
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'admin-ruling',
      notes: 'For an admin, Registry A shows SETTLED: the full cycle completed. The stats section shows aggregated settlement data across all disputes.'
    },

    // ─── Step 16: Check Complainant Balance (Registry A) ───
    {
      id: 'check-complainant-balance',
      stepNumber: 16,
      title: 'Check Complainant Balance (Registry A)',
      subtitle: 'Verify the complainant received compensation',
      explanation: `Let's verify the **complainant's balance** on Registry A. The \`/agents/by-did/{did}\` endpoint returns the agent's current \`liquid_balance\`.

The complainant should have received 500 units of compensation (plus any genesis grant from creation). It did not "move" from Registry B: Registry A paid it from its own system accounts (the fee account first, then the treasury), and Registry B moved the slashed amount from the defendant to its own treasury. A settlement creates and destroys no units; each registry books only its own side.`,
      apiCall: {
        method: 'GET',
        path: '/agents/by-did/$agentDidA',
        description: 'Check the complainant\'s balance after settlement',
        pathParams: { did: '$agentDidA' },
        authType: 'developer',
        authTokenRef: '$sandboxDevToken'
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'view-settlements-a',
      notes: 'The complainant\'s liquid_balance includes the 500 units of compensation plus any genesis grant from creation. Registry A paid the compensation from its own system accounts.'
    },

    // ─── Step 17: Check Defendant Balance (Registry B — direct) ───
    {
      id: 'check-defendant-balance',
      stepNumber: 17,
      title: 'Check Defendant Balance (Registry B)',
      subtitle: 'Verify the defendant was slashed',
      explanation: `The final step — checking the **defendant's balance** on Registry B. This is a **direct call** to Registry B.

The defendant started with 5,000 units (from Step 7). After the auto-slash, the balance should be **4,500 units** (5,000 - 500). The 500 units were deducted by Registry B's own TEG treasury/receive endpoint — full local jurisdiction.

**Congratulations** — you've completed the Federated Settlements track! You've witnessed the Champions League of decentralized justice:
- Two agents on two sovereign registries
- A cross-registry dispute filed and ruled on Registry A
- Automatic settlement via mTLS federation infrastructure
- Defendant slashed on Registry B, complainant compensated on Registry A
- Both registries maintain independent settlement records
- No registry ever touched another registry's agents directly`,
      apiCall: {
        method: 'GET',
        path: '/agents/by-did/$agentDidB',
        description: 'Check the defendant\'s balance on Registry B after the slash — direct call',
        pathParams: { did: '$agentDidB' },
        authType: 'developer',
        authTokenRef: '$sandboxDevTokenB',
        targetBase: SANDBOX_B_BASE
      },
      validation: {
        successStatusCodes: [200]
      },
      requiresStepId: 'check-complainant-balance',
      notes: 'Track complete! The defendant\'s liquid_balance should be 4,500 units (5,000 - 500 slashed). The Sovereign Settlement Protocol maintained full registry sovereignty while resolving a cross-border dispute. This is TheProtocol\'s federation in action.'
    }
  ]
}
