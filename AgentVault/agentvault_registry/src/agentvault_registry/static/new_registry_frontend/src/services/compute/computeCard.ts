/**
 * V0683 83-PB: the console's reading of the compute workload extension (an agent that runs a model on GPUs, photonic,
 * analog or other hardware) and of the registry's answer about it (GET /api/v1/compute/agents/{did}).
 *
 * Every value is the owner's declaration; energy and latency are claims unless a meter or a measuring party stands
 * behind them, and then the card names that party. The registry checks the extension's form, never a value.
 */
import { secondsSince, type FacetCount } from '@/services/quantum/quantumCard'

export const COMPUTE_EXTENSION_URI = 'https://theprotocol.cloud/extensions/v1/compute/workload'

/** The registry-config's compute_workloads block, present only while COMPUTE_WORKLOADS_MODE is shadow or on. */
export interface ComputeWorkloadsBlock { status?: 'shadow' | 'on' | string; extension_uri?: string; schema_sha256?: string }

const isObj = (v: unknown): v is Record<string, any> => !!v && typeof v === 'object' && !Array.isArray(v)
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)

export function computeParams(cardData: unknown): Record<string, any> | null {
  const exts = isObj(cardData) && Array.isArray(cardData.extensions) ? cardData.extensions : []
  const found = exts.filter((e: any) => isObj(e) && e.uri === COMPUTE_EXTENSION_URI)
  return found.length === 1 && isObj(found[0].params) ? found[0].params : null
}

export interface ClaimShown { value: string | number; basis: 'self_reported' | 'metered' | 'measured' | string; claim: boolean; by?: string }

export interface ComputeFacets {
  version: string | null
  roles: string[]
  hardware_classes: string[]
  backends: number
  format: string | null
  model: string | null
  claims: Record<string, ClaimShown>
}

export function asComputeFacets(raw: unknown): ComputeFacets | null {
  if (!isObj(raw)) return null
  const strings = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [])
  return {
    version: str(raw.version),
    roles: strings(raw.roles),
    hardware_classes: strings(raw.hardware_classes),
    backends: Number(raw.backends) || 0,
    format: str(raw.format),
    model: str(raw.model),
    claims: isObj(raw.claims) ? (raw.claims as Record<string, ClaimShown>) : {},
  }
}

export interface ComputeDiscoverFacets { total: number; roles: FacetCount[]; hardware_classes: FacetCount[]; formats: FacetCount[] }

const counts = (rows: unknown): FacetCount[] => (Array.isArray(rows) ? rows : [])
  .filter((r: any) => isObj(r) && typeof r.name === 'string')
  .map((r: any) => ({ name: r.name, count: Number(r.count) || 0 }))

export function asComputeDiscoverFacets(raw: unknown): ComputeDiscoverFacets | null {
  if (!isObj(raw)) return null
  return { total: Number(raw.total) || 0, roles: counts(raw.roles), hardware_classes: counts(raw.hardware_classes), formats: counts(raw.formats) }
}

export interface ComputeFilters { only: boolean; role: string; hardware_class: string; format: string }

export function emptyComputeFilters(): ComputeFilters {
  return { only: false, role: '', hardware_class: '', format: '' }
}

export function computeQuery(f: ComputeFilters | null | undefined): Record<string, string> {
  const q: Record<string, string> = {}
  if (!f) return q
  if (f.only) q.compute_only = 'true'
  const put = (k: string, v: string) => { const s = (v || '').trim(); if (s) q[k] = s }
  put('compute_role', f.role)
  put('compute_hardware_class', f.hardware_class)
  put('compute_format', f.format)
  return q
}

export interface ComputeBackendShown { id?: string; name?: string | null; hardware_class?: string; as_of?: string | null; age_seconds?: number | null; source?: string }

export interface ComputeRead {
  agent_did: string
  name?: string | null
  is_local?: boolean
  origin?: string | null
  version?: string | null
  check?: { valid?: boolean; problems?: string[]; mode?: string } | null
  declared?: {
    source?: string
    roles?: string[]
    backends?: ComputeBackendShown[]
    rows?: Array<{ field: string; value: unknown; source: string }>
    claims?: Record<string, ClaimShown>
    rungs?: number[]
    acceptance_tests?: Array<string | Record<string, any>>
  } | null
  index?: Record<string, any> | null
}

/** The backends to show: the route's (each with its age), or the card's own where the route was not read. */
export function computeBackends(read: ComputeRead | null, params: Record<string, any> | null): ComputeBackendShown[] {
  if (read?.declared?.backends && Array.isArray(read.declared.backends)) return read.declared.backends
  const list = params && Array.isArray(params.backends) ? params.backends.filter(isObj) : []
  return list.map((b: Record<string, any>) => ({ id: str(b.id) || undefined, name: str(b.name), hardware_class: str(b.hardware_class) || undefined,
    as_of: str(b.as_of), age_seconds: secondsSince(b.as_of), source: 'declared' }))
}

/** A claim as the reader shows it: the card's own block read the registry's way when the route was not read. */
export function computeClaims(read: ComputeRead | null, params: Record<string, any> | null): Record<string, ClaimShown> {
  if (read?.declared?.claims && isObj(read.declared.claims)) return read.declared.claims
  const out: Record<string, ClaimShown> = {}
  const block = params && isObj(params.claims) ? params.claims : {}
  for (const name of ['energy_per_unit_j', 'p99_latency_ms']) {
    const c = block[name]
    if (!isObj(c) || !('value' in c)) continue
    const backed = (c.basis === 'metered' || c.basis === 'measured') && typeof c.by === 'string'
    out[name] = backed ? { value: c.value, basis: c.basis, claim: false, by: c.by } : { value: c.value, basis: 'self_reported', claim: true }
  }
  return out
}
