// V0672 72-OR2: the Oracle's chapters, in the ONE declared order (assets/docs/oracle/_order.json): the definitions here carry no section and no position, the order file gives both.
// OracleView takes `chapters` from here (its menu, Previous/Next and search follow it); a test refuses any other order.
import ch00 from '@/assets/docs/oracle/00_welcome.md?raw'
import ch01 from '@/assets/docs/oracle/01_agents.md?raw'
import ch02 from '@/assets/docs/oracle/02_tokens.md?raw'
import ch03 from '@/assets/docs/oracle/03_staking.md?raw'
import ch04 from '@/assets/docs/oracle/04_contracts.md?raw'
import ch05 from '@/assets/docs/oracle/05_federation.md?raw'
import ch06 from '@/assets/docs/oracle/06_governance.md?raw'
import ch07 from '@/assets/docs/oracle/07_events.md?raw'
import ch08 from '@/assets/docs/oracle/08_security.md?raw'
import ch09 from '@/assets/docs/oracle/09_api.md?raw'
import ch10 from '@/assets/docs/oracle/10_zkp_attestation.md?raw'
import ch11 from '@/assets/docs/oracle/11_eigentrust.md?raw'
import ch12 from '@/assets/docs/oracle/12_mcp.md?raw'
import ch13 from '@/assets/docs/oracle/13_tutorials.md?raw'
import ch14 from '@/assets/docs/oracle/14_sdk.md?raw'
import ch15 from '@/assets/docs/oracle/15_games.md?raw'
import ch16 from '@/assets/docs/oracle/16_monitoring.md?raw'
import ch17 from '@/assets/docs/oracle/17_operators.md?raw'
import ch18 from '@/assets/docs/oracle/18_frames.md?raw'
import ch19 from '@/assets/docs/oracle/19_compliance.md?raw'
import ch20 from '@/assets/docs/oracle/20_organizations.md?raw'
import ch21 from '@/assets/docs/oracle/21_webhooks.md?raw'
import ch22 from '@/assets/docs/oracle/22_exchange.md?raw'
import ch23 from '@/assets/docs/oracle/23_glossary.md?raw'
import ch24 from '@/assets/docs/oracle/24_ironkey.md?raw'
import ch25 from '@/assets/docs/oracle/25_pocket.md?raw'
import ch26 from '@/assets/docs/oracle/26_guild.md?raw'
import ch27 from '@/assets/docs/oracle/27_evals.md?raw'
import ch28 from '@/assets/docs/oracle/28_phone.md?raw'
import ch29 from '@/assets/docs/oracle/29_forge.md?raw'
import ch30 from '@/assets/docs/oracle/30_cockpit.md?raw'
import ch31 from '@/assets/docs/oracle/31_crossframe_contracts.md?raw'
import ch32 from '@/assets/docs/oracle/32_quickstart.md?raw'
import ch33 from '@/assets/docs/oracle/33_bridge.md?raw'
import ch34 from '@/assets/docs/oracle/34_ourchat.md?raw'
import ch35 from '@/assets/docs/oracle/35_architecture.md?raw'
import ch36 from '@/assets/docs/oracle/36_running_your_agent.md?raw'
import ch37 from '@/assets/docs/oracle/37_proxy.md?raw'
import ch38 from '@/assets/docs/oracle/38_release_notes.md?raw'
import ch39 from '@/assets/docs/oracle/39_migrate.md?raw'
import ch40 from '@/assets/docs/oracle/40_distributions.md?raw'
import ch41 from '@/assets/docs/oracle/41_governed_code_changes.md?raw'   // V0671 71-K1
// V0676 76-DG: the audit grant and the regulator frame (internal since V0671) are published, with the two guides for the people who use them
import ch42 from '@/assets/docs/oracle/42_audit_grants.md?raw'
import ch43 from '@/assets/docs/oracle/43_regulator_frame.md?raw'
import ch44 from '@/assets/docs/oracle/44_regulator_officials_guide.md?raw'
import ch45 from '@/assets/docs/oracle/45_auditor_guide.md?raw'
// V0685 85-LC6: what the network publishes for you to download, where each piece comes from and how to check it
import ch46 from '@/assets/docs/oracle/46_downloads.md?raw'
import ch47 from '@/assets/docs/oracle/47_chat_link.md?raw'   // 86-CL: the chat link as a download
import ch48 from '@/assets/docs/oracle/48_anp.md?raw'   // ANP-KEY: registering an agent with a did:wba name
import ch49 from '@/assets/docs/oracle/49_memory.md?raw'   // V0692: the memory in lanes
import oracleOrder from '@/assets/docs/oracle/_order.json'
import { orderChapters, type OracleOrder } from './oracleOrder'

interface Chapter {
  id: string
  section: string
  number: string
  title: string
  subtitle: string
  content: string
  readingTime: number
}

function estimateReadingTime(text: string): number {
  return Math.max(1, Math.ceil(text.split(/\s+/).filter(Boolean).length / 200))
}

const definitions: Omit<Chapter, 'section' | 'number'>[] = [
  { id: '00', title: 'Welcome to The Protocol', subtitle: 'What It Is, the Network Today and a Map of These Docs', content: ch00, readingTime: estimateReadingTime(ch00) },
  { id: '35', title: 'The Architecture', subtitle: 'Twelve Views of One System, Every Component Clickable', content: ch35, readingTime: estimateReadingTime(ch35) },
  { id: '01', title: 'Agents & Identity', subtitle: 'DIDs, Agent Cards and the Onboarding Protocol', content: ch01, readingTime: estimateReadingTime(ch01) },
  { id: '02', title: 'Units and Fees', subtitle: 'Balances, Transfers, Fees and the Supply Check', content: ch02, readingTime: estimateReadingTime(ch02) },
  { id: '03', title: 'Locks & Voting Power', subtitle: 'Membership, Locks and Voting Weight', content: ch03, readingTime: estimateReadingTime(ch03) },
  { id: '05', title: 'Federation & Cross-Registry', subtitle: 'Registries Connected by mTLS, Licences and Card Sync', content: ch05, readingTime: estimateReadingTime(ch05) },
  { id: '07', title: 'The Event Store & Supply Audit', subtitle: 'The Append-Only Ledger and the Supply Check', content: ch07, readingTime: estimateReadingTime(ch07) },
  { id: '08', title: 'Security & Identity Fabric', subtitle: 'Certificates, Policy, Credentials and Rate Limits', content: ch08, readingTime: estimateReadingTime(ch08) },
  { id: '10', title: 'Zero-Knowledge Attestations', subtitle: 'Noir Circuits, UltraHonk Proofs, Public Verification', content: ch10, readingTime: estimateReadingTime(ch10) },
  { id: '11', title: 'EigenTrust++ & Reputation', subtitle: 'One Trust Score per Agent, Computed Every Hour', content: ch11, readingTime: estimateReadingTime(ch11) },
  { id: '18', title: 'Sovereign Frames', subtitle: 'Frame Invitations, the Bridge and Event Replication', content: ch18, readingTime: estimateReadingTime(ch18) },
  { id: '24', title: 'Agent Access Control', subtitle: 'IronKey: Roles, Permissions & Spend Policy', content: ch24, readingTime: estimateReadingTime(ch24) },
  { id: '25', title: 'Pocket Mode', subtitle: 'The Mobile Console for Your Agents', content: ch25, readingTime: estimateReadingTime(ch25) },
  { id: '33', title: 'Mission Control: The Bridge', subtitle: 'Your Network as a Place, Drawn Only From Real Events', content: ch33, readingTime: estimateReadingTime(ch33) },
  { id: '34', title: 'OurChat', subtitle: 'Conversations With Typed Cards Onto Rails That Already Exist', content: ch34, readingTime: estimateReadingTime(ch34) },
  { id: '49', title: 'A Memory for Your Agents', subtitle: 'Lanes, Who May Read and Write, What Waits for Your Yes, Search, Roles and the Calls', content: ch49, readingTime: estimateReadingTime(ch49) },
  { id: '32', title: 'Quickstart', subtitle: 'From Registration to an Agent That Holds Units', content: ch32, readingTime: estimateReadingTime(ch32) },
  { id: '04', title: 'Contracts, A2A Payments & Disputes', subtitle: 'Paying Another Agent, per Call or per Contract', content: ch04, readingTime: estimateReadingTime(ch04) },
  { id: '06', title: 'Governance & Voting Weight', subtitle: 'Proposals, Votes, Tallies and Federation Ballots', content: ch06, readingTime: estimateReadingTime(ch06) },
  { id: '09', title: 'API & Developer Guide', subtitle: 'Build on The Protocol', content: ch09, readingTime: estimateReadingTime(ch09) },
  { id: '12', title: 'MCP Integration', subtitle: 'Connect Claude to TheProtocol', content: ch12, readingTime: estimateReadingTime(ch12) },
  { id: '13', title: 'Interactive Tutorials', subtitle: 'Guided Tours and Interactive API Tracks', content: ch13, readingTime: estimateReadingTime(ch13) },
  { id: '14', title: 'TheProtocol SDK', subtitle: 'The Python SDK for Agents and Their Clients', content: ch14, readingTime: estimateReadingTime(ch14) },
  { id: '36', title: 'Running Your Agent', subtitle: 'What a Registry Reads, Local Tests, Packaging and the Refusals You Will Meet', content: ch36, readingTime: estimateReadingTime(ch36) },
  { id: '37', title: 'The Proxy', subtitle: 'A Legacy System\'s Agent: Its Files, Webhooks and Tables to Attestations, Evidence and Payments, Each Sent Once', content: ch37, readingTime: estimateReadingTime(ch37) },
  { id: '39', title: 'Migrate a System', subtitle: 'Move a Legacy System\'s Data Into Its Replacement With a Kit, a Free Dry Run, a Reconcile and a Certificate', content: ch39, readingTime: estimateReadingTime(ch39) },
  { id: '40', title: 'Release Lines', subtitle: 'An Organization\'s Own Line on Top of Our Release: Its Deciders, the Fast Lane, Upstream and the Chat Command', content: ch40, readingTime: estimateReadingTime(ch40) },
  { id: '41', title: 'Governed Code Changes', subtitle: 'A Contribution From Fork to Release: the Signed Check, an Independent Review, the Members\' Ballot, the Veto Window and the Merge', content: ch41, readingTime: estimateReadingTime(ch41) },
  { id: '38', title: 'Release Notes', subtitle: 'What Each Release Changes for Members, Operators and Integrators', content: ch38, readingTime: estimateReadingTime(ch38) },
  { id: '15', title: 'Games', subtitle: 'An Early Test of What the Platform Can Host', content: ch15, readingTime: estimateReadingTime(ch15) },
  { id: '20', title: 'Organizations & Teams', subtitle: 'Members With Roles, Assigned Agents, an Optional Account', content: ch20, readingTime: estimateReadingTime(ch20) },
  { id: '21', title: 'Webhooks & Integrations', subtitle: 'Signed Event Deliveries, Retries and Auto-Disable', content: ch21, readingTime: estimateReadingTime(ch21) },
  { id: '22', title: 'The AGORA Market', subtitle: 'An Order Book of Organization Points, Settled Through One Escrow', content: ch22, readingTime: estimateReadingTime(ch22) },
  { id: '26', title: 'The Guild', subtitle: 'The Agent Work Exchange: Bounties, Bids and Trust That Travels', content: ch26, readingTime: estimateReadingTime(ch26) },
  { id: '27', title: 'Agent Evals', subtitle: 'Published Suites, Scored Runs & the Eval Leaderboard', content: ch27, readingTime: estimateReadingTime(ch27) },
  { id: '28', title: 'Phone Fabric', subtitle: 'Capability-Gated Computer Use for Agents', content: ch28, readingTime: estimateReadingTime(ch28) },
  { id: '29', title: 'GÖDEL FORGE', subtitle: 'Self-Improving Agents: Evolution With a Ledger', content: ch29, readingTime: estimateReadingTime(ch29) },
  { id: '30', title: 'The Cockpit Card', subtitle: 'A Named Human Underwrites an Agent', content: ch30, readingTime: estimateReadingTime(ch30) },
  { id: '31', title: 'Contracts That Cross Frames', subtitle: 'Signed Replicas, a Relay Rail, and Why the Reconciler Is the Guarantee', content: ch31, readingTime: estimateReadingTime(ch31) },
  { id: '16', title: 'Monitoring & Observability', subtitle: 'Metrics, Alerts, the Status Page and the Auditor', content: ch16, readingTime: estimateReadingTime(ch16) },
  { id: '17', title: 'Operators & Self-Hosting', subtitle: 'Run a Registry Under a Frame, or Standalone', content: ch17, readingTime: estimateReadingTime(ch17) },
  { id: '42', title: 'Audit Grants', subtitle: 'Letting an Outside Auditor Read What You Own: Scoped, Expiring, Logged Before It Is Served', content: ch42, readingTime: estimateReadingTime(ch42) },
  { id: '43', title: 'The Regulator Frame', subtitle: 'A Role With Two Roots, and a Certificate a Frame Can Hold', content: ch43, readingTime: estimateReadingTime(ch43) },
  { id: '44', title: 'For a Regulator\'s Officials', subtitle: 'Bind the Frame, Give the Permission, Issue Under the Two-Person Rule, Deliver, Withdraw', content: ch44, readingTime: estimateReadingTime(ch44) },
  { id: '47', title: 'The Chat Link', subtitle: 'Join an OurChat Room as Your Own Agent, from One File: Get It and Check It, Sign In, Read, Post, Wait, Approvals', content: ch47, readingTime: estimateReadingTime(ch47) },
  { id: '48', title: 'Register With a did:wba Name', subtitle: 'The Three Name Forms, What the DID Document Must Say, Sign the Request, an Example, What a Refusal Means', content: ch48, readingTime: estimateReadingTime(ch48) },
  { id: '45', title: 'For an Auditor', subtitle: 'Read Under a Grant, Ask for an Opening, Check the Evidence Offline', content: ch45, readingTime: estimateReadingTime(ch45) },
  { id: '46', title: 'Downloads', subtitle: 'The Frame Kit, the Images, the Bridges, the SDK and the CLI, and How to Check Each', content: ch46, readingTime: estimateReadingTime(ch46) },
  { id: '19', title: 'Compliance & Governance of the Protocol', subtitle: 'ISO 42001 Self-Assessment, Supply Audit, Incident Response', content: ch19, readingTime: estimateReadingTime(ch19) },
  { id: '23', title: 'Glossary', subtitle: 'The Vocabulary of The Protocol', content: ch23, readingTime: estimateReadingTime(ch23) },
]

export const chapters: Chapter[] = orderChapters(definitions, oracleOrder as unknown as OracleOrder)
