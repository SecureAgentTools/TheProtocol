/**
 * V0685 85-LC7: the story page's architecture for organizations: the layers an organization runs on its own frame
 * (compute and agents, identity, governance and authority, the ledger and its audit), the audit between organizations
 * (proof bundles, a regulator frame's certificates, scoped audit grants, signed evidence that checks offline) and the
 * network between organizations. Labels and short lines only, for readers who know the field.
 *
 * Only parts that are built: every part names its rails, the public routes and MCP tools it stands for, and the test
 * beside the section holds each rail against the API reference and the MCP tool catalog the release generates
 * (src/assets/docs/reference). A part without a rail is not drawn.
 *
 * The drawing is the blueprints' own canvas (components/blueprints/ArchLoom.vue, 1000 x 760): zones, parts and links
 * with their places, and one trace that tells a single act across the whole drawing and leaves it lit.
 * Every text has its key under landingStory.arch, so the drawing reads in the page's language; the places leave room
 * for the longest translation (the test measures each language).
 */
import type { ArchStep, BlueprintArch, NodeKind } from '@/data/blueprints/types'

export type Translate = (key: string, fallback: string) => string

/** A rail a part stands for: a public route of the registry's API, or a tool of its MCP server. */
export type ArchRail =
  | { kind: 'route'; method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'; path: string }
  | { kind: 'mcp'; tool: string }

export interface ArchPart {
  id: string
  kind: NodeKind
  x: number
  y: number
  labelKey: string
  label: string
  subKey: string
  sub: string
  rails: readonly ArchRail[]
}

export type ArchLayerId = 'compute' | 'identity' | 'governance' | 'ledger' | 'audit' | 'network'

export interface ArchZoneDef {
  labelKey: string
  label: string
  subKey: string
  sub: string
  x: number
  y: number
  w: number
  h: number
  kind: 'frame' | 'fabric' | 'external'
}

export interface ArchLayer extends ArchZoneDef {
  id: ArchLayerId
  parts: readonly ArchPart[]
}

export interface ArchLink {
  id: string
  from: string
  to: string
  labelKey?: string
  label?: string
  labelT?: number
  dashed?: boolean
}

const route = (method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string): ArchRail => ({ kind: 'route', method, path })
const mcp = (tool: string): ArchRail => ({ kind: 'mcp', tool })

/** The organization's own frame: the four layers sit inside it. */
export const ORG_FRAME: ArchZoneDef = {
  labelKey: 'landingStory.arch.zone.frame', label: "YOUR ORGANIZATION'S FRAME",
  subKey: 'landingStory.arch.zone.frameSub', sub: 'your hardware, your keys, your rules',
  x: 20, y: 16, w: 570, h: 568, kind: 'frame',
}

/** The six groups, in the order a reader takes them: the four layers of the frame, the audit between organizations, the network. */
export const ARCH_LAYERS: readonly ArchLayer[] = Object.freeze([
  {
    id: 'compute', kind: 'frame', x: 34, y: 66, w: 542, h: 122,
    labelKey: 'landingStory.arch.layer.compute', label: 'COMPUTE AND AGENTS',
    subKey: 'landingStory.arch.layer.computeSub', sub: 'agents, services, machines',
    parts: [
      { id: 'mcp', kind: 'registry', x: 130, y: 138,
        labelKey: 'landingStory.arch.part.mcp', label: 'MCP server', subKey: 'landingStory.arch.part.mcpSub', sub: 'any MCP client',
        rails: [route('GET', '/api/v1/downloads/mcp-stdio-bridge.js'), mcp('theprotocol_listToolsets')] },
      { id: 'workflows', kind: 'registry', x: 302, y: 138,
        labelKey: 'landingStory.arch.part.workflows', label: 'workflows', subKey: 'landingStory.arch.part.workflowsSub', sub: 'receipt chains',
        rails: [route('POST', '/api/v1/workflows'), route('GET', '/api/v1/workflows/{wid}/chain')] },
      { id: 'agents', kind: 'agent', x: 474, y: 138,
        labelKey: 'landingStory.arch.part.agents', label: 'your agents', subKey: 'landingStory.arch.part.agentsSub', sub: 'scoped sub-agents',
        rails: [route('POST', '/api/v1/onboard/create_agent'), route('POST', '/api/v1/agents/spawn')] },
    ],
  },
  {
    id: 'identity', kind: 'frame', x: 34, y: 196, w: 542, h: 122,
    labelKey: 'landingStory.arch.layer.identity', label: 'IDENTITY',
    subKey: 'landingStory.arch.layer.identitySub', sub: 'every actor provable',
    parts: [
      { id: 'card', kind: 'registry', x: 130, y: 268,
        labelKey: 'landingStory.arch.part.card', label: 'registry card', subKey: 'landingStory.arch.part.cardSub', sub: 'signed, public',
        rails: [route('GET', '/.well-known/registry-card.json')] },
      { id: 'dids', kind: 'agent', x: 302, y: 268,
        labelKey: 'landingStory.arch.part.dids', label: 'agent DIDs', subKey: 'landingStory.arch.part.didsSub', sub: 'W3C DID documents',
        rails: [route('GET', '/api/v1/agents/{agent_did}/did.json')] },
      { id: 'mtls', kind: 'registry', x: 474, y: 268,
        labelKey: 'landingStory.arch.part.mtls', label: 'SPIFFE mTLS', subKey: 'landingStory.arch.part.mtlsSub', sub: 'short-lived SVIDs',
        rails: [route('POST', '/api/v1/agent/enable-mtls'), route('GET', '/api/v1/agent/revoked-identities')] },
    ],
  },
  {
    id: 'governance', kind: 'frame', x: 34, y: 326, w: 542, h: 122,
    labelKey: 'landingStory.arch.layer.governance', label: 'GOVERNANCE AND AUTHORITY',
    subKey: 'landingStory.arch.layer.governanceSub', sub: 'who may act, who answers',
    parts: [
      { id: 'ballots', kind: 'ledger', x: 130, y: 398,
        labelKey: 'landingStory.arch.part.ballots', label: 'ballots', subKey: 'landingStory.arch.part.ballotsSub', sub: 'proposals, votes',
        rails: [route('POST', '/api/v1/governance/proposals'), route('POST', '/api/v1/governance/proposals/{proposal_id}/vote')] },
      { id: 'mandates', kind: 'human', x: 302, y: 398,
        labelKey: 'landingStory.arch.part.mandates', label: 'mandates', subKey: 'landingStory.arch.part.mandatesSub', sub: 'a liable human',
        rails: [route('POST', '/api/v1/liability/mandates'), route('POST', '/api/v1/liability/challenges')] },
      { id: 'roles', kind: 'registry', x: 474, y: 398,
        labelKey: 'landingStory.arch.part.roles', label: 'roles + permits', subKey: 'landingStory.arch.part.rolesSub', sub: 'spend ceilings',
        rails: [route('PUT', '/api/v1/agents/{did}/authz'), route('POST', '/api/v1/agents/capabilities')] },
    ],
  },
  {
    id: 'ledger', kind: 'frame', x: 34, y: 456, w: 542, h: 122,
    labelKey: 'landingStory.arch.layer.ledger', label: 'LEDGER AND AUDIT',
    subKey: 'landingStory.arch.layer.ledgerSub', sub: 'append-only, conserved',
    parts: [
      { id: 'supply', kind: 'ledger', x: 130, y: 528,
        labelKey: 'landingStory.arch.part.supply', label: 'supply audit', subKey: 'landingStory.arch.part.supplySub', sub: 'public invariant',
        rails: [route('GET', '/api/v1/public/supply-invariant')] },
      { id: 'transfers', kind: 'teg', x: 302, y: 528,
        labelKey: 'landingStory.arch.part.transfers', label: 'transfers', subKey: 'landingStory.arch.part.transfersSub', sub: 'idempotent, atomic',
        rails: [route('POST', '/api/v1/teg/transfer')] },
      { id: 'events', kind: 'ledger', x: 474, y: 528,
        labelKey: 'landingStory.arch.part.events', label: 'event ledger', subKey: 'landingStory.arch.part.eventsSub', sub: 'append-only',
        rails: [route('GET', '/api/v1/public/eventstore-stats')] },
    ],
  },
  {
    id: 'audit', kind: 'fabric', x: 640, y: 16, w: 340, h: 568,
    labelKey: 'landingStory.arch.layer.audit', label: 'CROSS-ORGANIZATION AUDIT',
    subKey: 'landingStory.arch.layer.auditSub', sub: 'scoped grants, regulator frames, offline evidence',
    parts: [
      { id: 'bundles', kind: 'ledger', x: 724, y: 138,
        labelKey: 'landingStory.arch.part.bundles', label: 'proof bundles', subKey: 'landingStory.arch.part.bundlesSub', sub: 'verify offline',
        rails: [route('POST', '/api/v1/attestations/submit'), route('GET', '/api/v1/attestations/{attestation_id}/bundle'), route('POST', '/api/v1/public/attestations/verify-bundle')] },
      { id: 'certs', kind: 'gate', x: 724, y: 268,
        labelKey: 'landingStory.arch.part.certs', label: 'certificates', subKey: 'landingStory.arch.part.certsSub', sub: 'public withdrawals',
        rails: [route('POST', '/api/v1/regulator/certificates'), route('GET', '/.well-known/regulatory-certificates.json')] },
      { id: 'grant', kind: 'gate', x: 724, y: 398,
        labelKey: 'landingStory.arch.part.grant', label: 'audit grant', subKey: 'landingStory.arch.part.grantSub', sub: 'scoped, revocable',
        rails: [route('POST', '/api/v1/audit-grants'), route('POST', '/api/v1/audit-grants/{grant_id}/revoke')] },
      { id: 'evidence', kind: 'ledger', x: 724, y: 528,
        labelKey: 'landingStory.arch.part.evidence', label: 'evidence', subKey: 'landingStory.arch.part.evidenceSub', sub: 'signed, offline',
        rails: [route('GET', '/api/v1/audit/{grant_id}/{read_name}'), route('GET', '/api/v1/audit-grants/{grant_id}/evidence')] },
      { id: 'regulator', kind: 'registry', x: 900, y: 268,
        labelKey: 'landingStory.arch.part.regulator', label: 'regulator', subKey: 'landingStory.arch.part.regulatorSub', sub: 'a frame of its own',
        rails: [route('GET', '/.well-known/theprotocol-regulator.json'), route('GET', '/api/v1/jurisdiction/authorizations')] },
      { id: 'auditor', kind: 'external', x: 900, y: 398,
        labelKey: 'landingStory.arch.part.auditor', label: 'auditor', subKey: 'landingStory.arch.part.auditorSub', sub: 'any organization',
        rails: [route('GET', '/api/v1/audit/{grant_id}')] },
    ],
  },
  {
    id: 'network', kind: 'external', x: 20, y: 604, w: 960, h: 140,
    labelKey: 'landingStory.arch.layer.network', label: 'THE NETWORK BETWEEN ORGANIZATIONS',
    subKey: 'landingStory.arch.layer.networkSub', sub: 'federated by licence, over mTLS',
    parts: [
      { id: 'delegation', kind: 'agent', x: 110, y: 680,
        labelKey: 'landingStory.arch.part.delegation', label: 'delegation', subKey: 'landingStory.arch.part.delegationSub', sub: 'bounded, remote',
        rails: [route('POST', '/api/v1/agents/delegate-cross-registry')] },
      { id: 'settlement', kind: 'teg', x: 310, y: 680,
        labelKey: 'landingStory.arch.part.settlement', label: 'settlement', subKey: 'landingStory.arch.part.settlementSub', sub: 'between units',
        rails: [route('POST', '/api/v1/teg/cross-registry-transfer'), route('POST', '/api/v1/teg/fx/quote')] },
      { id: 'licence', kind: 'gate', x: 490, y: 680,
        labelKey: 'landingStory.arch.part.licence', label: 'licence', subKey: 'landingStory.arch.part.licenceSub', sub: 'signed, revocable',
        rails: [route('GET', '/.well-known/federation-licence.json'), route('GET', '/api/v1/federation/licence/verdicts')] },
      { id: 'peers', kind: 'registry', x: 680, y: 680,
        labelKey: 'landingStory.arch.part.peers', label: 'peer registries', subKey: 'landingStory.arch.part.peersSub', sub: 'mTLS, signed cards',
        rails: [route('GET', '/api/v1/federation/peers/'), route('GET', '/api/v1/federation/registries')] },
      { id: 'passport', kind: 'registry', x: 880, y: 680,
        labelKey: 'landingStory.arch.part.passport', label: 'audit passport', subKey: 'landingStory.arch.part.passportSub', sub: 'read via its home',
        rails: [route('POST', '/api/v1/audit-passport/read')] },
    ],
  },
] as ArchLayer[])

/** Solid links carry the act and the money; dashed ones carry authority, attestation and reads. */
export const ARCH_LINKS: readonly ArchLink[] = Object.freeze([
  { id: 'id', from: 'agents', to: 'mtls' },
  { id: 'auth', from: 'mtls', to: 'roles' },
  { id: 'act', from: 'roles', to: 'events' },
  { id: 'attest', from: 'agents', to: 'bundles', dashed: true, labelKey: 'landingStory.arch.link.attest', label: 'attests', labelT: 0.65 },
  { id: 'issue', from: 'regulator', to: 'certs', dashed: true, labelKey: 'landingStory.arch.link.issue', label: 'issues' },
  { id: 'cert', from: 'certs', to: 'mtls', dashed: true },
  { id: 'grant', from: 'roles', to: 'grant', dashed: true, labelKey: 'landingStory.arch.link.grant', label: 'grants', labelT: 0.49 },
  { id: 'scope', from: 'grant', to: 'auditor', dashed: true, labelKey: 'landingStory.arch.link.scope', label: 'scoped read' },
  { id: 'log', from: 'events', to: 'evidence' },
  { id: 'offline', from: 'evidence', to: 'auditor', dashed: true },
  { id: 'home', from: 'auditor', to: 'passport', dashed: true },
  { id: 'settle', from: 'transfers', to: 'settlement' },
  { id: 'admit', from: 'licence', to: 'peers', dashed: true, labelKey: 'landingStory.arch.link.admit', label: 'admits' },
] as ArchLink[])

/** A step of the trace: the links it draws (at the same time) and the parts it lights by themselves, with its caption. */
export interface ArchTraceStep {
  id: string
  links?: readonly string[]
  parts?: readonly string[]
  captionKey: string
  caption: string
}

/**
 * The trace: one act, told across the whole drawing. The regulator's certificate reaches the frame's identity; the act
 * starts in compute, proves who acts, meets the roles and the people who answer for it, lands on the ledger, moves money
 * and settles across registries; then the audit between organizations reads it, offline, and from another registry; the
 * network's licence and delegation come last. Each part lights when the story reaches it, by a link or by a step of its
 * own, so the drawing ends lit whole (the test holds every part and every link to it).
 */
export const ARCH_TRACE: readonly ArchTraceStep[] = Object.freeze([
  { id: 'issue', links: ['issue'], captionKey: 'landingStory.arch.trace.issue', caption: 'a regulator frame issues a certificate' },
  { id: 'cert', links: ['cert'], captionKey: 'landingStory.arch.trace.cert', caption: 'delivered over mTLS, withdrawn in public' },
  { id: 'names', parts: ['card', 'dids'], captionKey: 'landingStory.arch.trace.names', caption: 'a signed card for the frame, a DID for each agent' },
  { id: 'start', parts: ['mcp', 'workflows', 'agents'], captionKey: 'landingStory.arch.trace.start', caption: 'a workflow or an MCP client starts the act' },
  { id: 'id', links: ['id'], captionKey: 'landingStory.arch.trace.id', caption: 'the agent proves who it is' },
  { id: 'auth', links: ['auth'], captionKey: 'landingStory.arch.trace.auth', caption: 'roles, permits and spend ceilings decide' },
  { id: 'answers', parts: ['mandates', 'ballots'], captionKey: 'landingStory.arch.trace.answers', caption: 'a named human is liable; proposals go to a vote' },
  { id: 'act', links: ['act'], captionKey: 'landingStory.arch.trace.act', caption: 'the act lands on an append-only ledger' },
  { id: 'money', parts: ['transfers', 'supply'], captionKey: 'landingStory.arch.trace.money', caption: 'a payment moves once; the supply is audited in public' },
  { id: 'settle', links: ['settle'], captionKey: 'landingStory.arch.trace.settle', caption: 'settled across registries and their units' },
  { id: 'attest', links: ['attest'], captionKey: 'landingStory.arch.trace.attest', caption: 'the work is attested in a bundle anyone can verify' },
  { id: 'grant', links: ['grant'], captionKey: 'landingStory.arch.trace.grant', caption: 'a scoped, revocable audit grant' },
  { id: 'scope', links: ['scope'], captionKey: 'landingStory.arch.trace.scope', caption: 'the auditor reads only what it names' },
  { id: 'log', links: ['log'], captionKey: 'landingStory.arch.trace.log', caption: 'every read is logged before it is served' },
  { id: 'offline', links: ['offline'], captionKey: 'landingStory.arch.trace.offline', caption: 'a signed manifest, checked offline' },
  { id: 'home', links: ['home'], captionKey: 'landingStory.arch.trace.home', caption: 'an auditor elsewhere reads through its own registry' },
  { id: 'network', links: ['admit'], parts: ['delegation'], captionKey: 'landingStory.arch.trace.network', caption: 'a signed licence admits peers; delegation stays bounded' },
] as ArchTraceStep[])

export const ARCH_TRACE_LABEL = { key: 'landingStory.arch.traceLabel', text: 'One act, audited across organizations' }
export const ARCH_ARIA = {
  key: 'landingStory.arch.aria',
  text: "An organization's own frame (compute and agents, identity, governance and authority, ledger and audit), the audit between organizations and the network between them",
}

/** How long a step's caption stays at the least; a long line takes longer (the canvas draws every line at one speed). */
const TRACE_DWELL_MS = 1000

/** Every part, in the groups' order. */
export function archParts(): ArchPart[] {
  return ARCH_LAYERS.flatMap((l) => l.parts)
}

/** The drawing for the blueprints' canvas, in the page's language. */
export function orgArchitecture(t: Translate): BlueprintArch {
  const zone = (id: string, z: ArchZoneDef) => ({ id, label: t(z.labelKey, z.label), sub: t(z.subKey, z.sub), x: z.x, y: z.y, w: z.w, h: z.h, kind: z.kind })
  const script: ArchStep[] = ARCH_TRACE.map((s) => ({
    ...(s.links?.length ? { edge: s.links[0] } : {}),
    ...(s.links && s.links.length > 1 ? { edges: s.links.slice(1) } : {}),
    ...(s.parts?.length ? { nodes: [...s.parts] } : {}),
    dwellMs: TRACE_DWELL_MS,
    caption: t(s.captionKey, s.caption),
  }))
  return {
    zones: [zone('frame', ORG_FRAME), ...ARCH_LAYERS.map((l) => zone(l.id, l))],
    nodes: archParts().map((p) => ({ id: p.id, kind: p.kind, x: p.x, y: p.y, label: t(p.labelKey, p.label), sub: t(p.subKey, p.sub) })),
    edges: ARCH_LINKS.map((e) => ({
      id: e.id, from: e.from, to: e.to,
      ...(e.dashed ? { dashed: true } : {}),
      ...(e.labelKey ? { label: t(e.labelKey, e.label!) } : {}),
      ...(e.labelT !== undefined ? { labelT: e.labelT } : {}),
    })),
    script,
    traceLabel: t(ARCH_TRACE_LABEL.key, ARCH_TRACE_LABEL.text),
  }
}

/** The same groups as a list, for a narrow screen and for a screen reader. */
export function archList(t: Translate): Array<{ id: ArchLayerId; label: string; sub: string; parts: Array<{ id: string; kind: NodeKind; label: string; sub: string }> }> {
  return ARCH_LAYERS.map((l) => ({
    id: l.id,
    label: t(l.labelKey, l.label),
    sub: t(l.subKey, l.sub),
    parts: l.parts.map((p) => ({ id: p.id, kind: p.kind, label: t(p.labelKey, p.label), sub: t(p.subKey, p.sub) })),
  }))
}
