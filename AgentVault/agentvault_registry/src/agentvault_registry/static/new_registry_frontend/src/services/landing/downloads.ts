/**
 * V0685 85-LC8: what the Downloads page reads, and the lines it shows to check each download. Pure, so the page only
 * binds:
 *  - the signed release document (the frame kit and the six release images): this page's own origin first (the apex
 *    serves it beside the console), then the apex's address; a registry whose public configuration says it offers no
 *    frame kit (frame_kit_enabled false) serves no document of its own, so the apex's address is asked at once; a
 *    document that does not parse as one is not used, and the page then says where the numbers are instead of
 *    showing any;
 *  - this registry's downloads manifest (the files it serves, the MCP bridges among them), read as it is, so a file the
 *    registry adds later shows without a change here. An entry the manifest marks unavailable is not a link, and an
 *    entry rendered for each request has no size or SHA-256 of its own.
 * A value someone else wrote (a filename, an address) reaches a command line only when it has the plain shape of one.
 */

export const RELEASE_DOC_PATH = '/downloads/frame-kit/latest.json'
export const RELEASE_DOC_URL = `https://theprotocol.cloud${RELEASE_DOC_PATH}`
export const MANIFEST_PATH = '/api/v1/downloads/manifest'
export const SDK_PACKAGE = 'theprotocol-sdk'

const HEX64 = /^[0-9a-f]{64}$/
const DIGEST = /^sha256:[0-9a-f]{64}$/
const SAFE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/
const SAFE_URL = /^https?:\/\/[A-Za-z0-9.-]+(:\d+)?\/[A-Za-z0-9._~\/-]*$/
const SAFE_IMAGE = /^[a-z0-9.-]+(:\d+)?(\/[a-z0-9._-]+)+$/
const SAFE_VERSION = /^[0-9A-Za-z][0-9A-Za-z.+-]*$/

export interface KitRelease {
  version: string
  releasedAt: string | null
  registryVersion: string | null
  kit: { filename: string; sha256: string; sizeBytes: number; url: string }
  /** null when the document names no image digests it can be held to */
  images: { prefix: string; tag: string; digests: Array<{ name: string; digest: string }> } | null
}

export type ReleaseSource = 'own' | 'apex'

/** Where the page reads the signed release document: its own origin first, then the apex's address (once). `kitOffered`
 *  is the registry's own word on the frame kit (its public configuration's frame_kit_enabled): false means no document
 *  of its own exists there, and asking for one only earns a 404, so the apex's address is the one candidate; true, or null
 *  (not known: unread, slow or silent), asks as it always did. */
export function releaseDocCandidates(origin: string, kitOffered: boolean | null = null): Array<{ url: string; source: ReleaseSource }> {
  if (kitOffered === false) return [{ url: RELEASE_DOC_URL, source: 'apex' }]
  const own = String(origin || '').replace(/\/+$/, '')
  const out: Array<{ url: string; source: ReleaseSource }> = []
  if (/^https?:\/\/[^/]+$/.test(own)) out.push({ url: own + RELEASE_DOC_PATH, source: 'own' })
  if (!out.some((c) => c.url === RELEASE_DOC_URL)) out.push({ url: RELEASE_DOC_URL, source: 'apex' })
  return out
}

/** The newest release of a signed release document (schema theprotocol-release/1), or null when it is not one. */
export function parseReleaseDoc(doc: unknown): KitRelease | null {
  if (!doc || typeof doc !== 'object') return null
  const d = doc as Record<string, unknown>
  if (d.schema !== 'theprotocol-release/1' || !Array.isArray(d.releases) || d.releases.length === 0) return null
  const r = d.releases[0]
  if (!r || typeof r !== 'object') return null
  const rel = r as Record<string, unknown>
  const kit = (rel.kit && typeof rel.kit === 'object' ? rel.kit : {}) as Record<string, unknown>
  const version = typeof rel.version === 'string' ? rel.version : ''
  const sha256 = typeof kit.sha256 === 'string' ? kit.sha256.toLowerCase() : ''
  const sizeBytes = typeof kit.size_bytes === 'number' && Number.isFinite(kit.size_bytes) ? kit.size_bytes : 0
  const url = typeof kit.url === 'string' ? kit.url : ''
  const filename = typeof kit.filename === 'string' ? kit.filename : ''
  if (!SAFE_VERSION.test(version) || !HEX64.test(sha256) || sizeBytes <= 0 || !url.startsWith('https://') || !SAFE_NAME.test(filename)) return null
  return {
    version,
    releasedAt: typeof rel.released_at === 'string' ? rel.released_at : null,
    registryVersion: typeof rel.registry_software_version === 'string' ? rel.registry_software_version : null,
    kit: { filename, sha256, sizeBytes, url },
    images: parseImages(rel.images),
  }
}

function parseImages(raw: unknown): KitRelease['images'] {
  if (!raw || typeof raw !== 'object') return null
  const img = raw as Record<string, unknown>
  const prefix = typeof img.prefix === 'string' ? img.prefix : ''
  const tag = typeof img.tag === 'string' ? img.tag : ''
  if (!SAFE_IMAGE.test(prefix) || !SAFE_VERSION.test(tag) || !img.digests || typeof img.digests !== 'object') return null
  const digests = Object.entries(img.digests as Record<string, unknown>)
    .filter((e): e is [string, string] => SAFE_NAME.test(e[0]) && typeof e[1] === 'string' && DIGEST.test(e[1]))
    .map(([name, digest]) => ({ name, digest }))
    .sort((a, b) => a.name.localeCompare(b.name))
  return digests.length ? { prefix, tag, digests } : null
}

type Fetch = (url: string, init?: RequestInit) => Promise<Response>

/** The newest release and where it was read, or null when no address gave a document that parses. */
export async function readReleaseDoc(origin: string, fetchFn: Fetch = fetch, kitOffered: boolean | null = null): Promise<{ release: KitRelease; source: ReleaseSource } | null> {
  for (const c of releaseDocCandidates(origin, kitOffered)) {
    try {
      // a public document: no cookies go with it, on either address (and only safelisted headers, so no preflight)
      const res = await fetchFn(c.url, { credentials: 'omit', headers: { Accept: 'application/json' } })
      if (!res.ok) continue
      const release = parseReleaseDoc(await res.json())
      if (release) return { release, source: c.source }
    } catch {
      /* not readable here (no such path, not JSON, refused across origins): the next address */
    }
  }
  return null
}

export interface ManifestFile {
  filename: string
  description: string
  available: boolean
  url: string
  renderedPerRequest: boolean
  /** null for an entry rendered per request, and for one the manifest gives no figure for */
  sizeBytes: number | null
  sha256: string | null
}

/** The files a downloads manifest lists, as it lists them; null when the body is not a manifest. */
export function parseManifest(body: unknown): ManifestFile[] | null {
  const files = body && typeof body === 'object' ? (body as { files?: unknown }).files : undefined
  if (!Array.isArray(files)) return null
  return files.flatMap((f): ManifestFile[] => {
    if (!f || typeof f !== 'object') return []
    const e = f as Record<string, unknown>
    if (typeof e.filename !== 'string' || !e.filename.trim() || typeof e.url !== 'string') return []
    const rendered = e.rendered_per_request === true
    const sha = typeof e.sha256 === 'string' && HEX64.test(e.sha256.toLowerCase()) ? e.sha256.toLowerCase() : null
    const size = typeof e.size_bytes === 'number' && Number.isFinite(e.size_bytes) && e.size_bytes >= 0 ? e.size_bytes : null
    return [{
      filename: e.filename,
      description: typeof e.description === 'string' ? e.description : '',
      available: e.available === true,
      url: e.url,
      renderedPerRequest: rendered,
      sizeBytes: rendered ? null : size,
      sha256: rendered ? null : sha,
    }]
  })
}

/** This registry's manifest (the page's own origin), or null when it does not answer as one. */
export async function readManifest(fetchFn: Fetch = fetch): Promise<ManifestFile[] | null> {
  try {
    const res = await fetchFn(MANIFEST_PATH, { credentials: 'omit', headers: { Accept: 'application/json' } })
    if (!res.ok) return null
    return parseManifest(await res.json())
  } catch {
    return null
  }
}

/** 46838132 -> "46.8 MB" (powers of 1000), in the reader's locale. */
export function formatBytes(n: number, locale: string): string {
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = Math.max(0, n)
  let i = 0
  while (v >= 1000 && i < units.length - 1) { v /= 1000; i++ }
  let nf: Intl.NumberFormat
  try { nf = new Intl.NumberFormat(locale || 'en', { maximumFractionDigits: i === 0 ? 0 : 1 }) } catch { nf = new Intl.NumberFormat('en', { maximumFractionDigits: i === 0 ? 0 : 1 }) }
  return `${nf.format(v)} ${units[i]}`
}

/** The address to type for a manifest entry: a path on this registry joined to its base, an address as it is, and
 *  nothing for anything else. */
export function fileAddress(url: string, base: string): string {
  if (/^https?:\/\//.test(url)) return url
  if (!url.startsWith('/') || url.startsWith('//')) return ''
  return `${String(base || '').replace(/\/+$/, '')}${url}`
}

/** Download a file under its own name and check it against its SHA-256 (null when a value has no plain shape). */
export function checkCommand(url: string, filename: string, sha256: string): string | null {
  if (!SAFE_URL.test(url) || !SAFE_NAME.test(filename) || !HEX64.test(sha256)) return null
  return `curl -fsSL -o ${filename} ${url} && echo "${sha256}  ${filename}" | sha256sum -c -`
}

/** Download a file rendered for each request (there is nothing to check it against). */
export function fetchCommand(url: string, filename: string): string | null {
  if (!SAFE_URL.test(url) || !SAFE_NAME.test(filename)) return null
  return `curl -fsSL -o ${filename} ${url}`
}

/** Pull an image by the digest the signed document names; Docker refuses content that does not match it. */
export function pullCommand(prefix: string, name: string, digest: string): string | null {
  if (!SAFE_IMAGE.test(prefix) || !SAFE_NAME.test(name) || !DIGEST.test(digest)) return null
  return `docker pull ${prefix}/${name}@${digest}`
}

/** The SDK's install line names no version: the console's SDK version can be one PyPI gets at its release step, and an
 *  install must work on the day it is read. */
export const SDK_INSTALL_COMMAND = `pip install ${SDK_PACKAGE}`

/** The SDK's files as PyPI serves them, with their SHA-256, to compare with the ones PyPI lists. */
export function sdkCheckCommand(version: string): string | null {
  if (!SAFE_VERSION.test(version)) return null
  return `pip download ${SDK_PACKAGE}==${version} --no-deps -d ${SDK_PACKAGE} && sha256sum ${SDK_PACKAGE}/*`
}

/** From the unpacked frame kit: install the operator tool and print its version. */
export const OPERATOR_INSTALL_COMMAND = 'pip install ./tools/operator-cli && tp-operator version'
