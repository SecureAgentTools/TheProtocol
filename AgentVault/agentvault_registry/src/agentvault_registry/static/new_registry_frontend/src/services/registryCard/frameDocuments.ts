/**
 * V0677 77-KH: a known frame's public documents, read through THIS registry (GET /api/v1/public/frame-documents), so the
 * plate never depends on another host's CORS. A drop-in for the plate's and the licence chain's `fetchJson`: a URL on a
 * frame of the manifest, for one of the three documents the route serves, goes to the route; this page's own origin and
 * anything else are fetched as before.
 */
import { fetchJson as directFetch } from '@/services/regulator/licenceAnchor'

export type FetchJson = (url: string) => Promise<{ status: number; body: any }>

const DOCS: Record<string, string> = {
  '/.well-known/federation-licence.json': 'licence',
  '/.well-known/regulatory-certificates.json': 'regulatory_certificates',
  '/.well-known/federation-licences.json': 'licences',
}
const ROUTE = '/api/v1/public/frame-documents'

const normTd = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')
const originOf = (u: string | null | undefined): string | null => {
  if (!u) return null
  try { return new URL(u).origin } catch { return null }
}

export function viaRegistry(frames: { trust_domain: string | null; public_url: string | null }[],
  opts: { fetch?: FetchJson, pageOrigin?: string | null } = {}): FetchJson {
  const fetchJson = opts.fetch ?? directFetch
  const page = opts.pageOrigin !== undefined ? opts.pageOrigin : (typeof window !== 'undefined' ? window.location.origin : null)
  return async (url: string) => {
    let u: URL
    try { u = new URL(url, page || undefined) } catch { return fetchJson(url) }
    const doc = DOCS[u.pathname]
    const frame = frames.find((f) => originOf(f.public_url) === u.origin && normTd(f.trust_domain))
    if (!doc || !frame || u.origin === page) return fetchJson(url)
    const r = await fetchJson(`${ROUTE}?trust_domain=${encodeURIComponent(normTd(frame.trust_domain))}&doc=${doc}`)
    if (r.status !== 200 || !r.body || typeof r.body !== 'object') return { status: r.status === 200 ? 502 : r.status, body: null }
    // the registry's copy: the frame's own answer, or why it could not be read
    return { status: typeof r.body.status === 'number' ? r.body.status : 502, body: r.body.body ?? null }
  }
}
