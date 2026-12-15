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

import { cardCertificates } from '@/services/regulatory'
import { actCanonical } from './regulation'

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
  /** V0681 80-RF: the card's leaves this one row shows, where it shows more than its own (a declared act's fields) */
  covers?: string[]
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
  // V0681 80-RF: the card's compliance fields as published; who regulates an act is the jurisdiction section's (and each act's row says it)
  { key: 'regulatedBy', title: 'Compliance fields, as the card publishes them', open: true, prefixes: ['compliance'] },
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
  // V0681 80-RF: the jurisdiction profile's own fields read as the profile's, declared by the operator
  'compliance.jurisdiction_profile.name': 'Jurisdiction profile',
  'compliance.jurisdiction_profile.version': 'Profile version',
  'compliance.jurisdiction_profile.features_denied': 'Features the profile denies',
  'compliance.jurisdiction_profile.declared_at': 'Profile declared',
  'compliance.jurisdiction_profile.declared_by': 'Profile declared by',
  'compliance.jurisdiction_profile.profile_hash': 'Profile hash',
  // V0681 80-RF: compliance.regulators (card 0.8) names each certificate issuer's FRAME (its peer name), never the authority a certificate names
  'compliance.regulators.trust_domain': 'Regulator frame\'s trust domain',
  'compliance.regulators.regulator': 'Regulator frame',
  'compliance.regulators.demonstration': 'Demonstration regulator',
  'compliance.regulators.console_url': 'Regulator frame\'s console',
}

/**
 * V0681 80-RF: a declared regulated act is one row, never its fields bare. The list once printed "Authority: None held", "Scope: registry"
 * and "Mode: enforce" above "Regulatory certificates: 1", whose certificate names that act: at a glance, no authority holds anything. The row
 * names the act in words (its id on hover), says the operator's declaration in the sentences the jurisdiction section uses
 * (services/registryCard/regulation.lineStatements), and counts the live certificates on the card that name the act. Every field of the
 * declaration is in the row, so the list still shows every leaf once (CardField.covers).
 */
const DECLARED = 'compliance.jurisdiction_profile.regulated_actions'
const ACT_KNOWN = new Set(['authority', 'scope', 'mode', 'authority_frame'])

type Translate = (key: string, fallback: string) => string
const fill = (tr: Translate, key: string, fallback: string, params: Record<string, string>) =>
  tr(key, fallback).replace(/\{(\w+)\}/g, (m, n) => (Object.prototype.hasOwnProperty.call(params, n) ? params[n] : m))

function declaredActs(card: Record<string, unknown>): Record<string, Record<string, unknown>> {
  const ra = (card as any)?.compliance?.jurisdiction_profile?.regulated_actions
  const out: Record<string, Record<string, unknown>> = {}
  if (isPlainObject(ra)) for (const [k, v] of Object.entries(ra)) if (isPlainObject(v) && Object.keys(v).length) out[k] = v
  return out
}

/** The declared act a leaf belongs to (the longest act key whose path holds it: an act's id has dots of its own), or null */
function actOf(path: string, acts: string[]): string | null {
  let best: string | null = null
  for (const k of acts) {
    const at = `${DECLARED}.${k}`
    if ((path.startsWith(at + '.') || path.startsWith(at + '[')) && (best === null || k.length > best.length)) best = k
  }
  return best
}

function actRow(id: string, d: Record<string, unknown>, tr: Translate, fmt: Formatters, naming: number): { label: string, value: string, full: string } {
  const str = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)
  const say = (key: string, fallback: string, params: Record<string, string>) => (fmt.tp ? fmt.tp(key, fallback, params) : fill(tr, key, fallback, params))
  const words = fmt.act?.(id) || id
  const label = words === id ? id : words.charAt(0).toUpperCase() + words.slice(1)
  const mode = str(d.mode)
  const scope = str(d.scope)
  const parts: string[] = [mode
    ? say('registryCardView.act.declared', 'Declared regulated by the operator, in {mode} mode.', { mode })
    : tr('registryCardView.act.declaredNoMode', 'Declared regulated by the operator; no mode is stated.')]
  if (scope === 'registry') parts.push(tr('registryCardView.act.wholeRegistry', 'It is declared for the whole registry.'))
  else if (scope === 'per_subject') parts.push(tr('registryCardView.act.perSubject', 'It is declared for each subject.'))
  else if (scope) parts.push(say('registryCardView.act.scope', 'Its declared scope: {scope}.', { scope }))
  const frame = str(d.authority_frame)
  if (frame) parts.push(say('registryCardView.act.frame', 'The declaration names the regulator frame whose certificate may cover it: {frame}.', { frame }))
  const authority = str(d.authority)
  if (authority) parts.push(say('registryCardView.act.authority', 'The operator names the authority as: {authority}. That is the operator\'s own statement.', { authority }))
  else if ('authority' in d) parts.push(tr('registryCardView.act.noAuthority', 'The operator names no authority.'))
  if (naming === 1) parts.push(tr('registryCardView.act.certificateOne', '1 certificate published on this card names this act: see Regulatory certificates.'))
  else if (naming > 1) parts.push(say('registryCardView.act.certificateMany', '{n} certificates published on this card name this act: see Regulatory certificates.', { n: String(naming) }))
  for (const [k, v] of Object.entries(d)) {
    if (ACT_KNOWN.has(k)) continue
    parts.push(`${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
  }
  return { label, value: parts.join(' '), full: `${id}: ${JSON.stringify(d)}` }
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
  /** V0680 80-MP: a regulated act's words for its API id (the console's regulatedAct label map), null for any other text; a value
   *  that is exactly an act's id is drawn in its words, the id kept as its full text (on hover). */
  act?: (id: string) => string | null
  /** V0681 80-RF: a sentence with values, resolved and filled in one pass (the console's tp: vue-i18n renders a {slot} empty when the bundle
   *  holds the key and the params do not ride through t() itself); without it the English fallback is filled in here */
  tp?: (key: string, fallback: string, params: Record<string, string>) => string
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
    if (!parts.length) return { value: f.empty, kind: 'empty' }
    const words = parts.map(x => f.act?.(x) || null)
    if (words.some(Boolean)) return { value: parts.map((x, i) => words[i] || x).join(', '), full: parts.join(', '), kind: 'text' }
    return { value: parts.join(', '), kind: 'text' }
  }
  if (isPlainObject(v)) return { value: f.empty, kind: 'empty' }
  const s = String(v)
  const act = f.act?.(s)
  if (act) return { value: act, full: s, kind: 'text' }
  if (/^https?:\/\//i.test(s)) return { value: s, kind: 'link' }
  if (ISO.test(s)) return { value: f.date(s), full: s, kind: 'date' }
  if (s.length > LONG) return { value: s.slice(0, LONG - 1) + '…', full: s, kind: 'mono' }
  const mono = /(_id|hash|kid|etag|spiffe|did|domain|digest|value|key)/i.test(path) || /^[0-9a-f:]{16,}$/i.test(s)
  return { value: s, kind: mono ? 'mono' : 'text' }
}

export function fieldLabelKey(path: string): string {
  return 'registryCardView.fields.' + path.replace(/\[\d+\]/g, '').replace(/\./g, '_')
}

/** V0685 85-LA4: a place as one reading: "22.54° N, 114.06° E" (two decimals, about a kilometre; the card's own digits are the hover text) */
export function formatCoordinates(lat: number, lng: number): string {
  return `${Math.abs(lat).toFixed(2)}° ${lat < 0 ? 'S' : 'N'}, ${Math.abs(lng).toFixed(2)}° ${lng < 0 ? 'W' : 'E'}`
}

const COORD_PATHS = ['operator.latitude', 'operator.longitude']
const isCoord = (x: unknown): x is number => typeof x === 'number' && Number.isFinite(x)
const isBlank = (x: unknown): boolean => x === null || x === undefined || x === ''

/**
 * V0685 85-LA4: the operator's latitude and longitude are one place, so they are one row. Both read and in range: the formatted place,
 * the card's own digits on hover. Both blank: one empty row (it folds with the other empty fields). Anything else (one missing, a text,
 * out of range) is NOT put together: each leaf keeps its own row and shows what the card says.
 */
function coordinateField(c: Record<string, unknown>, leaves: [string, unknown][], translate: (key: string, fallback: string) => string, fmt: Formatters): CardField | null {
  const paths = new Set(leaves.map(([p]) => p))
  if (!COORD_PATHS.every((p) => paths.has(p))) return null
  const op = isPlainObject(c.operator) ? c.operator : {}
  const lat = op.latitude
  const lng = op.longitude
  const labelKey = fieldLabelKey('operator.coordinates')
  const base = { path: 'operator.coordinates', labelKey, label: translate(labelKey, 'Coordinates'), origin: fieldOrigin(COORD_PATHS[0]), covers: [...COORD_PATHS] }
  if (isCoord(lat) && isCoord(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180) {
    return { ...base, value: formatCoordinates(lat, lng), full: `${lat}, ${lng}`, kind: 'text' }
  }
  if (isBlank(lat) && isBlank(lng)) return { ...base, value: fmt.empty, kind: 'empty' }
  return null
}

/**
 * V0685 85-LA4: what a view draws and what it folds. A field the card leaves empty says nothing, and a dash on its own row is noise
 * above the fields that do: the empty ones are counted and kept behind one fold, so every leaf is still on the page.
 */
export function splitEmpty(fields: CardField[]): { shown: CardField[]; empty: CardField[] } {
  return { shown: fields.filter((f) => f.kind !== 'empty'), empty: fields.filter((f) => f.kind === 'empty') }
}

/**
 * The card as sections. `translate` resolves a key with its English fallback (the console's t()); a plain call returns
 * the fallback. Every leaf lands once: in the first section that claims it, else under "Other fields".
 */
export function cardSections(
  card: unknown,
  translate: (key: string, fallback: string) => string = (_k, fb) => fb,
  fmt: Formatters = PLAIN_FORMATTERS,
  now: number = Date.now(),
): CardSections {
  const c = isPlainObject(card) ? card : {}
  const leaves = cardLeaves(c)
  // V0681 80-RF: a declared act's leaves become its one row, placed where its first leaf stood
  const acts = declaredActs(c)
  const actIds = Object.keys(acts)
  const covers: Record<string, string[]> = {}
  for (const [path] of leaves) {
    const a = actOf(path, actIds)
    if (a !== null) (covers[a] = covers[a] || []).push(path)
  }
  const canon = actCanonical()
  const live = cardCertificates(c, now).certificates.filter((x) => x.state === 'live')
  const emitted = new Set<string>()
  const sections: CardSection[] = SECTION_DEFS.map(d => ({
    key: d.key,
    titleKey: `registryCardView.sections.${d.key}`,
    title: translate(`registryCardView.sections.${d.key}`, d.title),
    open: d.open,
    fields: [],
  }))
  const other: CardField[] = []
  const coords = coordinateField(c, leaves, translate, fmt)
  let coordsDrawn = false
  for (const [path, v] of leaves) {
    if (coords && COORD_PATHS.includes(path)) {
      if (!coordsDrawn) {
        coordsDrawn = true
        sections[SECTION_DEFS.findIndex(d => d.prefixes.some(p => claims(p, COORD_PATHS[0])))].fields.push(coords)
      }
      continue
    }
    const act = actOf(path, actIds)
    if (act !== null) {
      if (emitted.has(act)) continue
      emitted.add(act)
      const at = `${DECLARED}.${act}`
      const naming = live.filter((x) => x.permittedActions.some((y) => canon(y) === canon(act))).length
      const row: CardField = { path: at, labelKey: fieldLabelKey(DECLARED), ...actRow(act, acts[act], translate, fmt, naming),
        kind: 'text', origin: fieldOrigin(at), covers: covers[act] }
      sections[SECTION_DEFS.findIndex(d => d.key === 'regulatedBy')].fields.push(row)
      continue
    }
    const labelKey = fieldLabelKey(path)
    const indexed = /\[(\d+)\]/.exec(path)
    const base = LABELS[path.replace(/\[\d+\]/g, '')] ?? humanize(path)
    const label = translate(labelKey, base) + (indexed ? ` ${Number(indexed[1]) + 1}` : '')
    const field: CardField = { path, labelKey, label, ...format(path, v, fmt), origin: fieldOrigin(path) }
    // V0681 80-RF: who declared the profile, in words (the card says `operator`)
    if (path === 'compliance.jurisdiction_profile.declared_by' && v === 'operator') {
      Object.assign(field, { value: translate('registryCardView.declaredBy.operator', 'The operator'), full: 'operator' })
    }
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
