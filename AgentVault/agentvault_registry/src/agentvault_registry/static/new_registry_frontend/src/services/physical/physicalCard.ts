/**
 * V0683 83-PB: the console's reading of the physical profile extension (a machine agent's card: what kind of machine,
 * where it works, its declared limits) and of the registry's answer about it (GET /api/v1/physical/agents/{did}).
 *
 * Every value on a physical card is the owner's declaration: the registry checks the extension's FORM against its spec
 * and never a value, so nothing here marks a value as checked. What the registry itself holds is named as such (the
 * evidence key's last anchor, the witnesses' verdicts and bonds), and the machine's availability names its source (the
 * proxy's status report) and when it was read.
 */
import { secondsSince, type FacetCount } from '@/services/quantum/quantumCard'

export const PHYSICAL_EXTENSION_URI = 'https://theprotocol.cloud/extensions/v1/physical/profile'

/** The registry-config's physical_profiles block, present only while PHYSICAL_PROFILES_MODE is shadow or on. */
export interface PhysicalProfilesBlock {
  status?: 'shadow' | 'on' | string
  extension_uri?: string
  schema_sha256?: string
  machine_fresh_seconds?: number
  witnesses?: { max?: number; dispute_window_days?: number }
  safety?: string
}

export function extensionServed(block: unknown): boolean {
  const s = block && typeof block === 'object' ? (block as any).status : null
  return s === 'shadow' || s === 'on'
}

const isObj = (v: unknown): v is Record<string, any> => !!v && typeof v === 'object' && !Array.isArray(v)
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)

/** The card's own physical profile params (top-level extensions[], one entry), or null. */
export function physicalParams(cardData: unknown): Record<string, any> | null {
  const exts = isObj(cardData) && Array.isArray(cardData.extensions) ? cardData.extensions : []
  const found = exts.filter((e: any) => isObj(e) && e.uri === PHYSICAL_EXTENSION_URI)
  return found.length === 1 && isObj(found[0].params) ? found[0].params : null
}

// ── the index (a discover item's facets) ─────────────────────────────────────

export interface PhysicalFacets {
  version: string | null
  kinematic_class: string | null
  site_id: string | null
  zones: string[]
  jurisdiction: string | null
  payload_max_kg: string | null
  safe_park: boolean | null
  source: 'declared'
}

export function asPhysicalFacets(raw: unknown): PhysicalFacets | null {
  if (!isObj(raw)) return null
  return {
    version: str(raw.version),
    kinematic_class: str(raw.kinematic_class),
    site_id: str(raw.site_id),
    zones: Array.isArray(raw.zones) ? raw.zones.filter((z: unknown) => typeof z === 'string') : [],
    jurisdiction: str(raw.jurisdiction),
    payload_max_kg: str(raw.payload_max_kg),
    safe_park: typeof raw.safe_park === 'boolean' ? raw.safe_park : null,
    source: 'declared',
  }
}

export interface PhysicalDiscoverFacets {
  total: number
  safe_park: number
  max_payload_kg: string | null
  kinematic_classes: FacetCount[]
  sites: FacetCount[]
  zones: FacetCount[]
  jurisdictions: FacetCount[]
}

const counts = (rows: unknown): FacetCount[] => (Array.isArray(rows) ? rows : [])
  .filter((r: any) => isObj(r) && typeof r.name === 'string')
  .map((r: any) => ({ name: r.name, count: Number(r.count) || 0 }))

export function asPhysicalDiscoverFacets(raw: unknown): PhysicalDiscoverFacets | null {
  if (!isObj(raw)) return null
  return {
    total: Number(raw.total) || 0,
    safe_park: Number(raw.safe_park) || 0,
    max_payload_kg: str(raw.max_payload_kg),
    kinematic_classes: counts(raw.kinematic_classes),
    sites: counts(raw.sites),
    zones: counts(raw.zones),
    jurisdictions: counts(raw.jurisdictions),
  }
}

// ── the filters ───────────────────────────────────────────────────────────────

export interface PhysicalFilters {
  only: boolean
  kinematic_class: string
  site: string
  zone: string
  jurisdiction: string
  /** as typed: kilograms such as 600 or 12.5, or '' */
  min_payload_kg: string
  safe_park: boolean
  anchored: boolean
}

export function emptyPhysicalFilters(): PhysicalFilters {
  return { only: false, kinematic_class: '', site: '', zone: '', jurisdiction: '', min_payload_kg: '', safe_park: false, anchored: false }
}

/** The discover query parameters the filters ask for; {} when none is set (the request is then what it was). */
export function physicalQuery(f: PhysicalFilters | null | undefined): Record<string, string> {
  const q: Record<string, string> = {}
  if (!f) return q
  if (f.only) q.physical_only = 'true'
  const put = (k: string, v: string) => { const s = (v || '').trim(); if (s) q[k] = s }
  put('physical_kinematic_class', f.kinematic_class)
  put('physical_site', f.site)
  put('physical_zone', f.zone)
  put('physical_jurisdiction', (f.jurisdiction || '').toUpperCase())
  const kg = (f.min_payload_kg || '').trim()
  if (/^(0|[1-9][0-9]{0,17})(\.[0-9]{1,18})?$/.test(kg)) q.physical_min_payload_kg = kg
  if (f.safe_park) q.physical_safe_park = 'true'
  if (f.anchored) q.physical_anchored = 'true'
  return q
}

// ── the registry's answer ────────────────────────────────────────────────────

export interface DeclaredRow { field: string; value: unknown; source: 'declared' | string }

export interface MachineView {
  available: boolean
  /** 'state' where the reader is the owner or a party to an agreement with the machine; 'available' for anyone else */
  visible: 'state' | 'available' | string
  state?: string | null
  read_at?: string | null
  age_seconds?: number | null
  source?: string | null
  /** V0685 85-PH: true, to the same readers as the state, while the machine's last reading carries a fatal error (the
   * registry says only that one holds, never what it is); absent otherwise */
  fault?: boolean
}

export interface WitnessRow {
  witness: string
  name?: string | null
  verdicts: number
  passed: number
  last_at?: string | null
  bond_counts_now?: boolean
}

export interface PhysicalRead {
  agent_did: string
  name?: string | null
  is_local?: boolean
  origin?: string | null
  version?: string | null
  check?: { valid?: boolean; problems?: string[]; mode?: string } | null
  declared?: { source?: string; as_of?: string | null; age_seconds?: number | null; rows?: DeclaredRow[] } | null
  evidence?: {
    source?: string
    /** the evidence key id this registry holds in force for the machine, or null */
    key_in_force?: string | null
    declared_key_id?: string | null
    declared_key_matches?: boolean | null
    last_anchor_at?: string | null
    last_anchor_age_seconds?: number | null
  } | null
  machine?: MachineView | null
  witnessing?: { source?: string; days?: number; witnesses?: WitnessRow[] } | null
  index?: Record<string, any> | null
  safety?: string | null
}

/** The machine's word for a header: its state where the reader may see it, else available or not; and, to the readers
 * who see the state, whether a fatal error holds the machine (V0685 85-PH). Available or not is the registry's word. */
export function machineWord(m: MachineView | null | undefined): {
  kind: 'available' | 'unavailable' | 'unknown'; state: string | null; fault: boolean
} {
  if (!m || typeof m.available !== 'boolean') return { kind: 'unknown', state: null, fault: false }
  const sees = m.visible === 'state'
  const state = sees && typeof m.state === 'string' && m.state ? m.state : null
  return { kind: m.available ? 'available' : 'unavailable', state, fault: sees && m.fault === true }
}

/** The declaration's age: the route's when it gave one, else from the card's own as_of. */
export function declaredAge(read: PhysicalRead | null, params: Record<string, any> | null): number | null {
  const a = read?.declared?.age_seconds
  if (typeof a === 'number') return a
  return secondsSince(params?.as_of)
}

/** Rows to show: the route's (each with its source), or the card's own params where the route was not read. */
export function declaredRows(read: PhysicalRead | null, params: Record<string, any> | null): DeclaredRow[] {
  if (read?.declared?.rows && Array.isArray(read.declared.rows)) return read.declared.rows
  if (!params) return []
  const order = ['kinematic_class', 'site_id', 'zone_ids', 'jurisdiction', 'payload_max_kg', 'max_speed_mps', 'max_force_n',
    'controller', 'control_protocol', 'safety_standards_declared', 'safe_park', 'compute_card_ref', 'evidence_key_id', 'personal_fields']
  return order.filter((k) => k in params || k === 'personal_fields')
    .map((k) => ({ field: k, value: k in params ? params[k] : [], source: 'declared' }))
}

/** A declared value as text. Objects the schema closes are worded field by field; anything else is shown as stated. */
export function valueText(field: string, value: unknown): string {
  if (value === null || value === undefined) return ''
  if (Array.isArray(value)) return value.map((v) => (typeof v === 'string' ? v : JSON.stringify(v))).join(', ')
  if (isObj(value)) {
    if (field === 'controller') return [value.vendor, value.model, value.software_version].filter((x) => typeof x === 'string' && x).join(' · ')
    if (field === 'control_protocol') return [value.name, value.version].filter((x) => typeof x === 'string' && x).join(' ')
    return Object.entries(value).map(([k, v]) => `${k} ${typeof v === 'string' ? v : JSON.stringify(v)}`).join(' · ')
  }
  return String(value)
}

/** The site schematic: the zones the card declares, laid out as cells of the site (as declared, not a floor plan). */
export interface SiteCell { zone: string; x: number; y: number; w: number; h: number }
export function siteCells(zones: unknown, width = 180, height = 96, cap = 12): { cells: SiteCell[]; more: number } {
  const list = (Array.isArray(zones) ? zones : []).filter((z): z is string => typeof z === 'string' && !!z)
  const shown = list.slice(0, cap)
  const n = shown.length
  if (!n) return { cells: [], more: 0 }
  const cols = Math.min(n, n <= 2 ? n : n <= 4 ? 2 : n <= 9 ? 3 : 4)
  const rows = Math.ceil(n / cols)
  const pad = 6
  const w = (width - pad * (cols + 1)) / cols
  const h = (height - pad * (rows + 1)) / rows
  return {
    cells: shown.map((zone, i) => ({ zone, x: pad + (i % cols) * (w + pad), y: pad + Math.floor(i / cols) * (h + pad), w, h })),
    more: list.length - shown.length,
  }
}
