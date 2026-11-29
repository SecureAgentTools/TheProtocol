/**
 * V0677 77-KC: any registry card as ordered sections (sessionlogs2026/DESIGN_2026-11-25_REGISTRY_CARD.md, Console).
 *
 * One pure module for every surface that shows a card. Each leaf of the card lands in exactly one place: the first
 * section whose prefix claims it, or "Other fields" when no section knows it, so the display is complete by construction
 * and a field a newer registry adds shows without a console release. Each field carries its origin: derived by the
 * registry, set by its operator in the card editor, or part of the signature.
 *
 * The 0.7 card follows K1 and K5 as built (AgentVault v0677/registry-card-07 962670e5b and v0677/teg-states-gates eb089336f,
 * not merged here): identity.environment, the posture block (services/registry_card_posture.POSTURE_KEYS: the public
 * configuration's eleven keys and the TEG's three gate keys), the derived links, status, residency and agent count, and the
 * unsigned auditor block. __fixtures__/card_v07_double.json is that shape with placeholder values. A key neither names
 * still shows, under "Other fields".
 */

export type FieldOrigin = 'derived' | 'operator' | 'signature'
export type FieldKind = 'text' | 'mono' | 'link' | 'date' | 'yesno' | 'empty'

export interface CardField {
  path: string
  labelKey: string
  label: string
  value: string
  /** the full text where `value` is shortened for display */
  full?: string
  kind: FieldKind
  origin: FieldOrigin
}

export interface CardSection {
  key: string
  titleKey: string
  title: string
  open: boolean
  fields: CardField[]
}

export interface CardSections {
  /** the card's own version (registry_card_version), never a version written into the console */
  cardVersion: string | null
  softwareVersion: string | null
  sections: CardSection[]
  other: CardField[]
  leafCount: number
}

interface SectionDef { key: string, title: string, open: boolean, prefixes: string[] }

/** Order, titles and fold state follow the design: identity, operator, regulated by, money and federation open; the rest folded. */
export const SECTION_DEFS: SectionDef[] = [
  { key: 'identity', title: 'Identity', open: true, prefixes: ['registry_card_version', 'identity'] },
  { key: 'operator', title: 'Operator', open: true, prefixes: ['operator', 'description', 'tags'] },
  { key: 'regulatedBy', title: 'Regulated by', open: true, prefixes: ['compliance'] },
  { key: 'money', title: 'Money', open: true, prefixes: ['fees.settlement_currency', 'fees.intra_registry', 'fees.cross_registry', 'fees.hosting', 'fees.fee_collector_address', 'fees.fee_waterfall_policy', 'fees.economic_disclosure', 'economic', 'auditor'] },
  { key: 'federation', title: 'Federation', open: true, prefixes: ['federation'] },
  { key: 'posture', title: 'Posture', open: false, prefixes: ['posture'] },
  { key: 'policy', title: 'Policy', open: false, prefixes: ['policy'] },
  { key: 'endpoints', title: 'Endpoints', open: false, prefixes: ['endpoints'] },
  { key: 'links', title: 'Links', open: false, prefixes: ['links'] },
  { key: 'exchange', title: 'Exchange and FX', open: false, prefixes: ['fees.exchange', 'fees.fx'] },
  { key: 'quantum', title: 'Quantum workloads', open: false, prefixes: ['quantum_workloads'] },
  { key: 'capabilities', title: 'Capabilities', open: false, prefixes: ['capabilities'] },
  { key: 'commitments', title: 'Commitments', open: false, prefixes: ['commitments'] },
  { key: 'stats', title: 'Stats', open: false, prefixes: ['stats'] },
  { key: 'lifecycle', title: 'Lifecycle', open: false, prefixes: ['lifecycle'] },
  { key: 'appearance', title: 'Appearance', open: false, prefixes: ['visual'] },
  { key: 'signature', title: 'Signature', open: false, prefixes: ['signature'] },
]

/** What the card editor lets an operator type (PUT /admin/registry-card); everything else the registry derives. */
const OPERATOR_SET = ['identity.display_name', 'description', 'tags', 'operator', 'visual', 'links', 'commitments']

/** The fields whose label is worth a word of its own; the rest read their key. Values never come from here. */
const LABELS: Record<string, string> = {
  'registry_card_version': 'Card version',
  'identity.software_version': 'Software version',
  'identity.environment': 'Environment',
  'identity.registry_name': 'Registry',
  'identity.display_name': 'Display name',
  'identity.trust_domain': 'Trust domain',
  'identity.spiffe_id': 'SPIFFE ID',
  'identity.public_url': 'Public address',
  'identity.federation_base_url': 'Federation address',
  'identity.did_namespace': 'DID namespace',
  'identity.founded_at': 'Founded',
  'identity.tier': 'Tier',
  'fees.settlement_currency': 'Unit',
  'fees.intra_registry.base_rate_percent': 'Fee inside the registry (%)',
  'fees.intra_registry.max_rate_percent': 'Fee inside the registry, at most (%)',
  'fees.cross_registry.base_rate_percent': 'Fee across registries (%)',
  'fees.cross_registry.fee_recipient': 'Cross-registry fee goes to',
  'economic.supply_invariant_status': 'Supply check',
  'economic.supply_invariant_delta': 'Supply difference',
  'economic.supply_last_audited_at': 'Supply last checked',
  'economic.total_circulating': 'Units in circulation',
  'economic.tokens_issued': 'Units issued',
  'economic.tokens_destroyed': 'Units removed',
  'economic.tokens_fees_collected': 'Fees collected',
  'federation.active_peer_count': 'Active peers',
  'federation.protocol_version': 'Protocol',
  'federation.is_genesis_registry': 'Issuing authority',
  'federation.is_sovereign_frame': 'Sovereign frame',
  // V0678 78-KC: the licence before the network licence (federation.licence.*), so the two read apart
  'federation.license_status': 'Legacy licence',
  'lifecycle.status': 'Status',
  'signature.alg': 'Algorithm',
  'signature.kid': 'Key ID',
  'signature.signed_at': 'Signed',
  'signature.expires_at': 'Signature expires',
  'stats.native_agent_count': 'Native agents',
  'stats.federated_agent_count': 'Mirrored agents',
  'stats.agent_count': 'Agents',
  'commitments.data_residency': 'Data residency',
  'links.terms_of_service': 'Terms',
  'links.privacy_policy': 'Privacy',
  'auditor.url': 'Auditor',
  'auditor.frame': 'Auditor files this frame as',
  'auditor.last_status': 'Auditor last verdict',
  'auditor.last_verdict_at': 'Auditor last verdict at',
  'posture.environment': 'Environment',
  'posture.is_federated_operator': 'Operator under a frame',
  'posture.governance_weight_mode': 'What weighs a vote',
  'posture.governance_presence_mode': 'Vote confirmed on a device',
  'posture.commons_enabled': 'Commons',
  'posture.federation_ballot_mode': 'Federation ballots',
  'posture.liability_mode': 'Liability mandates',
  'posture.code_distributions_enabled': 'Release lines',
  'posture.regulator_role_enabled': 'Holds the regulator role',
  'posture.audit_grants_enabled': 'Audit grants',
  'posture.compliance_packs_mode': 'Compliance packs',
  'posture.ledger_gate_mode': 'Ledger gate',
  'posture.ledger_gate_inert': 'Ledger gate has nothing to act on',
  'posture.partner_rule_mode': 'Cross-ledger partner rule',
  'compliance.regulatory_certificates': 'Regulatory certificates',
}

const LONG = 72

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === 'object' && !Array.isArray(v)
}

/** Every leaf of the card as [path, value]: objects recurse, an array of scalars is one leaf, an array of objects
 *  recurses per element (`list[0].key`), an empty object or array is a leaf of its own. */
export function cardLeaves(card: unknown, prefix = ''): [string, unknown][] {
  if (!isPlainObject(card)) return prefix ? [[prefix, card]] : []
  const out: [string, unknown][] = []
  const keys = Object.keys(card)
  if (!keys.length && prefix) return [[prefix, card]]
  for (const k of keys) {
    const v = card[k]
    const p = prefix ? `${prefix}.${k}` : k
    if (isPlainObject(v)) {
      out.push(...cardLeaves(v, p))
    } else if (Array.isArray(v) && v.some(x => isPlainObject(x) || Array.isArray(x))) {
      v.forEach((x, i) => {
        const pi = `${p}[${i}]`
        if (isPlainObject(x)) out.push(...(Object.keys(x).length ? cardLeaves(x, pi) : [[pi, x] as [string, unknown]]))
        else out.push([pi, x])
      })
      if (!v.length) out.push([p, v])
    } else {
      out.push([p, v])
    }
  }
  return out
}

function claims(prefix: string, path: string): boolean {
  return path === prefix || path.startsWith(prefix + '.') || path.startsWith(prefix + '[')
}

export function fieldOrigin(path: string): FieldOrigin {
  if (claims('signature', path)) return 'signature'
  return OPERATOR_SET.some(p => claims(p, path)) ? 'operator' : 'derived'
}

function humanize(path: string): string {
  const last = path.replace(/\[(\d+)\]/g, ' $1').split('.').pop() || path
  const words = last.replace(/_/g, ' ').trim()
  return words ? words[0].toUpperCase() + words.slice(1) : path
}

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/

export interface Formatters {
  yes: string
  no: string
  empty: string
  date: (iso: string) => string
}

export const PLAIN_FORMATTERS: Formatters = {
  yes: 'Yes', no: 'No', empty: '—',
  date: (iso: string) => iso,
}

/** Leaves shown as a count, never as their text: a regulator's certificate is read and checked where it is drawn (the plate),
 *  and a certificate this page cannot read is counted, never drawn (V0674 74-RF2). */
const COUNTED = new Set(['compliance.regulatory_certificates'])

function format(path: string, v: unknown, f: Formatters): { value: string, full?: string, kind: FieldKind } {
  if (COUNTED.has(path) && Array.isArray(v)) return { value: String(v.length), kind: 'text' }
  if (v === null || v === undefined || v === '') return { value: f.empty, kind: 'empty' }
  if (typeof v === 'boolean') return { value: v ? f.yes : f.no, kind: 'yesno' }
  if (Array.isArray(v)) {
    const parts = v.filter(x => x !== null && x !== undefined && x !== '').map(x => String(x))
    return parts.length ? { value: parts.join(', '), kind: 'text' } : { value: f.empty, kind: 'empty' }
  }
  if (isPlainObject(v)) return { value: f.empty, kind: 'empty' }
  const s = String(v)
  if (/^https?:\/\//i.test(s)) return { value: s, kind: 'link' }
  if (ISO.test(s)) return { value: f.date(s), full: s, kind: 'date' }
  if (s.length > LONG) return { value: s.slice(0, LONG - 1) + '…', full: s, kind: 'mono' }
  const mono = /(_id|hash|kid|etag|spiffe|did|domain|digest|value|key)/i.test(path) || /^[0-9a-f:]{16,}$/i.test(s)
  return { value: s, kind: mono ? 'mono' : 'text' }
}

export function fieldLabelKey(path: string): string {
  return 'registryCardView.fields.' + path.replace(/\[\d+\]/g, '').replace(/\./g, '_')
}

/**
 * The card as sections. `translate` resolves a key with its English fallback (the console's t()); a plain call returns
 * the fallback. Every leaf lands once: in the first section that claims it, else under "Other fields".
 */
export function cardSections(
  card: unknown,
  translate: (key: string, fallback: string) => string = (_k, fb) => fb,
  fmt: Formatters = PLAIN_FORMATTERS,
): CardSections {
  const c = isPlainObject(card) ? card : {}
  const leaves = cardLeaves(c)
  const sections: CardSection[] = SECTION_DEFS.map(d => ({
    key: d.key,
    titleKey: `registryCardView.sections.${d.key}`,
    title: translate(`registryCardView.sections.${d.key}`, d.title),
    open: d.open,
    fields: [],
  }))
  const other: CardField[] = []
  for (const [path, v] of leaves) {
    const labelKey = fieldLabelKey(path)
    const indexed = /\[(\d+)\]/.exec(path)
    const base = LABELS[path.replace(/\[\d+\]/g, '')] ?? humanize(path)
    const label = translate(labelKey, base) + (indexed ? ` ${Number(indexed[1]) + 1}` : '')
    const field: CardField = { path, labelKey, label, ...format(path, v, fmt), origin: fieldOrigin(path) }
    const at = SECTION_DEFS.findIndex(d => d.prefixes.some(p => claims(p, path)))
    if (at >= 0) sections[at].fields.push(field)
    else other.push(field)
  }
  const ident = isPlainObject(c.identity) ? c.identity : {}
  return {
    cardVersion: typeof c.registry_card_version === 'string' ? c.registry_card_version : null,
    softwareVersion: typeof ident.software_version === 'string' ? ident.software_version : null,
    sections: sections.filter(s => s.fields.length),
    other,
    leafCount: leaves.length,
  }
}
