/**
 * V0674 74-RF1b: where the browser reads the network's genesis from, for services/regulator/licenceChain.
 *
 * It is the SAME source the registry's own verifier uses (services/federation_licence.refresh_frame_cycle):
 *   - which genesis, and the pin: FEDERATION_GENESIS_TRUST_DOMAIN and FEDERATION_GENESIS_CERT_HASH, which the serving registry publishes in its public config
 *     (`federation_genesis_trust_domain`, `federation_genesis_cert_pin`);
 *   - the genesis certificate: the genesis registry's OWN licence document (`GET /.well-known/federation-licence.json`, state `genesis`);
 *   - the genesis's signed list of the licences it issued (`GET /.well-known/federation-licences.json`, the revocation source).
 * Both documents are read from the GENESIS REGISTRY'S origin (the frame manifest's public origin for that trust domain, else `https://<trust domain>`), never from the
 * regulator's own origin; where the regulator IS the genesis, from this registry. A read that fails (a refusal, a network or CORS failure, an answer that is no genesis)
 * leaves that part "not checked" with its reason: it is never read as a pass.
 */
import { loadRegistryConfig } from '@/composables/useRegistryConfig'
import { whenFrameManifest } from '@/composables/useFrameManifest'
import { checkLicenceChain, type GenesisAnchor, type LicenceChain } from './licenceChain'
import type { LicenceDoc } from './regulator'

export const GENESIS_LICENCE_PATH = '/.well-known/federation-licence.json'
export const GENESIS_LIST_PATH = '/.well-known/federation-licences.json'
const TIMEOUT_MS = 8000

export interface AnchorSources {
  /** the serving registry's public config: the genesis its own verifier is configured with */
  config: { federation_genesis_trust_domain?: string | null; federation_genesis_cert_pin?: string | null }
  /** the frames the serving registry knows (itself and its peers), for the genesis's public origin */
  frames: { trust_domain: string | null; public_url: string | null }[]
  /** one GET of a public document, without credentials; rejects on a network or CORS failure */
  fetchJson: (url: string) => Promise<{ status: number; body: any }>
}

const normTd = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')
const originOf = (u: string): string => { try { return new URL(u).origin } catch { return u.replace(/\/+$/, '') } }

async function read(src: AnchorSources, origin: string, path: string): Promise<{ ok: true; body: any } | { ok: false; why: string }> {
  const url = `${origin}${path}`
  const where = origin || 'this registry'
  try {
    const r = await src.fetchJson(url)
    if (r.status === 200) return { ok: true, body: r.body }
    return { ok: false, why: `${where} answered ${r.status} for ${path}` }
  } catch (e: any) {
    return { ok: false, why: `${where} could not be reached for ${path} (${String(e?.message || e)}): the network failed or the browser refused the cross-origin read` }
  }
}

export async function readGenesisAnchor(licence: LicenceDoc | null, src: AnchorSources): Promise<GenesisAnchor> {
  const td = normTd(src.config?.federation_genesis_trust_domain)
  const pin = String(src.config?.federation_genesis_cert_pin || '').trim().toLowerCase() || null
  if (!td) return { trustDomain: null, pin, certificate: null, list: null }
  const self = !!licence && normTd(licence.trust_domain) === td                            // the regulator is the genesis: there is no other origin to ask
  const known = src.frames.find((f) => normTd(f.trust_domain) === td && f.public_url)
  const origin = self ? '' : known ? originOf(known.public_url as string) : `https://${td}`
  const [c, l] = await Promise.all([read(src, origin, GENESIS_LICENCE_PATH), read(src, origin, GENESIS_LIST_PATH)])
  const out: GenesisAnchor = { trustDomain: td, pin, certificate: null, list: null }
  if (!c.ok) out.certificateError = c.why
  else if (c.body?.state === 'genesis' && typeof c.body.certificate === 'string' && c.body.certificate) out.certificate = c.body.certificate
  else out.certificateError = `${origin || 'this registry'} answered, but holds no genesis certificate (its licence state is ${JSON.stringify(c.body?.state ?? null)})`
  if (!l.ok) out.listError = l.why
  else if (typeof l.body?.jws === 'string' && l.body.jws) out.list = l.body.jws
  else out.listError = `${origin || 'the genesis'} publishes no list of its licences${l.body?.note ? ` (${String(l.body.note)})` : ''}`
  return out
}

/** The whole check on the given sources. Never throws: a source that fails is "not checked" with its reason. */
export async function loadLicenceChainFrom(licence: LicenceDoc | null, src: AnchorSources, now: Date = new Date()): Promise<LicenceChain> {
  let anchor: GenesisAnchor
  try {
    anchor = await readGenesisAnchor(licence, src)
  } catch (e: any) {
    anchor = { trustDomain: normTd(src.config?.federation_genesis_trust_domain) || null, pin: null, certificate: null, list: null,
      certificateError: `the genesis could not be read (${String(e?.message || e)})`, listError: `the genesis could not be read (${String(e?.message || e)})` }
  }
  return checkLicenceChain(licence, anchor, now)
}

/** one GET of a public document, without credentials, with a timeout (also the registry card's plate: services/registryCard/usePlate.ts) */
export async function fetchJson(url: string): Promise<{ status: number; body: any }> {
  const ctl = new AbortController()
  const t = setTimeout(() => ctl.abort(), TIMEOUT_MS)
  try {
    const r = await fetch(url, { headers: { Accept: 'application/json' }, credentials: 'omit', signal: ctl.signal })
    let body: any = null
    try { body = await r.json() } catch { body = null }
    return { status: r.status, body }
  } finally { clearTimeout(t) }
}

/** The check against the real sources: this registry's config, its frame manifest, and the genesis registry's own documents. */
export async function loadLicenceChain(licence: LicenceDoc | null,
  fetcher?: (frames: AnchorSources['frames']) => AnchorSources['fetchJson']): Promise<LicenceChain> {
  const [config, manifest] = await Promise.all([loadRegistryConfig().catch(() => ({} as any)), whenFrameManifest().catch(() => null)])
  const frames = [manifest?.self, ...(manifest?.peers ?? [])].filter(Boolean).map((f: any) => ({ trust_domain: f.trust_domain ?? null, public_url: f.public_url ?? null }))
  // V0677 77-KH: the plate reads the genesis's documents through this registry (services/registryCard/frameDocuments.ts)
  return loadLicenceChainFrom(licence, { config: config as any, frames, fetchJson: fetcher ? fetcher(frames) : fetchJson })
}
