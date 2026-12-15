import { describe, expect, it, vi } from 'vitest'
import {
  MANIFEST_PATH, OPERATOR_INSTALL_COMMAND, RELEASE_DOC_URL, SDK_INSTALL_COMMAND, checkCommand, fetchCommand, fileAddress, formatBytes,
  parseManifest, parseReleaseDoc, pullCommand, readManifest, readReleaseDoc, releaseDocCandidates, sdkCheckCommand,
} from './downloads'

// V0685 85-LC8: what the Downloads page reads. The signed release document comes from the page's own origin first and
// the apex's address second, and a body that is not a release document is never shown; the manifest is read as the
// registry lists it (an entry rendered per request has no figure of its own); every command line takes only values of a
// plain shape. RED on df5e76dba (no such module).

const SHA = 'a'.repeat(64)
const DIG = (c: string) => `sha256:${c.repeat(64)}`
const DOC = {
  schema: 'theprotocol-release/1',
  version: '1.0.0-beta.41',
  releases: [
    {
      version: '1.0.0-beta.41',
      released_at: '2026-12-09T14:09:59Z',
      registry_software_version: 'TheProtocolReleaseV0683',
      kit: { filename: 'theprotocol-frame-kit-1.0.0-beta.41.tar.gz', sha256: SHA, size_bytes: 46838132, url: 'https://theprotocol.cloud/downloads/frame-kit/theprotocol-frame-kit-1.0.0-beta.41.tar.gz' },
      images: { prefix: 'images.theprotocol.cloud/theprotocol', tag: '1.0.0-beta.41', digests: { registry: DIG('1'), auditor: DIG('2'), 'teg-layer': DIG('3') } },
    },
    { version: '1.0.0-beta.40', kit: { filename: 'old.tar.gz', sha256: 'b'.repeat(64), size_bytes: 1, url: 'https://theprotocol.cloud/x' } },
  ],
}
const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

describe('where the page reads the signed release document', () => {
  it('its own origin first, then the apex address, and the apex once', () => {
    expect(releaseDocCandidates('https://sandbox-a.theprotocol.cloud')).toEqual([
      { url: 'https://sandbox-a.theprotocol.cloud/downloads/frame-kit/latest.json', source: 'own' },
      { url: RELEASE_DOC_URL, source: 'apex' },
    ])
    expect(RELEASE_DOC_URL).toBe('https://theprotocol.cloud/downloads/frame-kit/latest.json')
    expect(releaseDocCandidates('https://theprotocol.cloud')).toEqual([{ url: RELEASE_DOC_URL, source: 'own' }])
    expect(releaseDocCandidates('https://theprotocol.cloud/')).toHaveLength(1)
    // no origin to speak of (a file, a test page): the apex alone
    expect(releaseDocCandidates('null')).toEqual([{ url: RELEASE_DOC_URL, source: 'apex' }])
  })

  it('reads the own origin, and the apex only when that gives no release document; no cookies go with either', async () => {
    const asked: Array<{ url: string; init?: RequestInit }> = []
    const fetchFn = vi.fn((url: string, init?: RequestInit) => {
      asked.push({ url, init })
      // the console's own host answers its app shell for an unknown path: a 200 that is not JSON
      if (url.startsWith('https://sandbox-a.')) return Promise.resolve(new Response('<!doctype html>', { status: 200 }))
      return json(DOC)
    })
    const got = await readReleaseDoc('https://sandbox-a.theprotocol.cloud', fetchFn)
    expect(got?.source).toBe('apex')
    expect(got?.release.version).toBe('1.0.0-beta.41')
    expect(asked.map((a) => a.url)).toEqual(['https://sandbox-a.theprotocol.cloud/downloads/frame-kit/latest.json', RELEASE_DOC_URL])
    for (const a of asked) expect(a.init?.credentials).toBe('omit')
  })

  it('stops at the own origin when it serves the document', async () => {
    const fetchFn = vi.fn(() => json(DOC))
    const got = await readReleaseDoc('https://theprotocol.cloud', fetchFn)
    expect(got?.source).toBe('own')
    expect(fetchFn).toHaveBeenCalledTimes(1)
  })

  it('null when neither address gives one: refused across origins, a 404, or a body that is not a release document', async () => {
    const refused = vi.fn((url: string) => (url === RELEASE_DOC_URL ? Promise.reject(new TypeError('Failed to fetch')) : json({}, 404)))
    expect(await readReleaseDoc('https://sandbox-a.theprotocol.cloud', refused)).toBeNull()
    expect(refused).toHaveBeenCalledTimes(2)
    const wrong = vi.fn(() => json({ schema: 'something-else/1', releases: DOC.releases }))
    expect(await readReleaseDoc('https://theprotocol.cloud', wrong)).toBeNull()
  })
})

describe('the release document, parsed strictly', () => {
  it('the newest release: kit, figures and image digests (sorted by name)', () => {
    const r = parseReleaseDoc(DOC)!
    expect(r.version).toBe('1.0.0-beta.41')
    expect(r.kit).toEqual({ filename: 'theprotocol-frame-kit-1.0.0-beta.41.tar.gz', sha256: SHA, sizeBytes: 46838132, url: DOC.releases[0]!.kit.url })
    expect(r.registryVersion).toBe('TheProtocolReleaseV0683')
    expect(r.images?.digests.map((d) => d.name)).toEqual(['auditor', 'registry', 'teg-layer'])
  })

  it('refuses what is not one, and a kit whose figures do not have their shape', () => {
    const kit = (k: Record<string, unknown>) => ({ ...DOC, releases: [{ ...DOC.releases[0], kit: { ...DOC.releases[0]!.kit, ...k } }] })
    expect(parseReleaseDoc(null)).toBeNull()
    expect(parseReleaseDoc({ ...DOC, releases: [] })).toBeNull()
    expect(parseReleaseDoc(kit({ sha256: 'xyz' }))).toBeNull()
    expect(parseReleaseDoc(kit({ size_bytes: 0 }))).toBeNull()
    expect(parseReleaseDoc(kit({ url: 'http://theprotocol.cloud/k.tgz' })), 'plain http').toBeNull()
    expect(parseReleaseDoc(kit({ filename: 'a b;rm -rf.tgz' }))).toBeNull()
    // a digest that is not one is left out; with none left, no image list at all
    const imgs = { ...DOC, releases: [{ ...DOC.releases[0], images: { prefix: 'images.theprotocol.cloud/theprotocol', tag: 'x', digests: { registry: 'latest' } } }] }
    expect(parseReleaseDoc(imgs)?.images).toBeNull()
  })
})

describe('the manifest, as the registry lists it', () => {
  const BODY = {
    files: [
      { filename: 'mcp-stdio-bridge.js', description: 'The bridge', size_bytes: 26433, sha256: 'C'.repeat(64), url: '/api/v1/downloads/mcp-stdio-bridge.js', available: true },
      { filename: 'CLAUDE.md', description: 'Rendered', size_bytes: null, sha256: null, template_size_bytes: 9, template_sha256: 'd'.repeat(64), url: '/api/v1/downloads/CLAUDE.md', available: true, rendered_per_request: true },
      { filename: 'gone.js', description: '', size_bytes: 1, sha256: 'e'.repeat(64), url: '/api/v1/downloads/gone.js', available: false },
      { filename: '', url: '/x' },
      'not an entry',
    ],
  }

  it('each entry as listed, the hash lower-cased; a rendered one carries no size or digest, never its template\'s', () => {
    const files = parseManifest(BODY)!
    expect(files.map((f) => f.filename)).toEqual(['mcp-stdio-bridge.js', 'CLAUDE.md', 'gone.js'])
    expect(files[0]).toMatchObject({ available: true, sizeBytes: 26433, sha256: 'c'.repeat(64), renderedPerRequest: false })
    expect(files[1]).toMatchObject({ renderedPerRequest: true, sizeBytes: null, sha256: null })
    expect(files[2]!.available).toBe(false)
    expect(parseManifest({})).toBeNull()
    expect(parseManifest('x')).toBeNull()
  })

  it('reads the page\'s own registry, without cookies; null when it does not answer as one', async () => {
    const fetchFn = vi.fn((_u: string, _i?: RequestInit) => json(BODY))
    expect((await readManifest(fetchFn))?.length).toBe(3)
    expect(fetchFn.mock.calls[0]![0]).toBe(MANIFEST_PATH)
    expect(MANIFEST_PATH).toBe('/api/v1/downloads/manifest')
    expect(fetchFn.mock.calls[0]![1]?.credentials).toBe('omit')
    expect(await readManifest(() => json({ detail: 'x' }, 500))).toBeNull()
    expect(await readManifest(() => Promise.reject(new Error('down')))).toBeNull()
  })
})

describe('sizes and the lines that check each download', () => {
  it('sizes in powers of 1000, in the reader\'s locale', () => {
    expect(formatBytes(46838132, 'en')).toBe('46.8 MB')
    expect(formatBytes(26433, 'en')).toBe('26.4 KB')
    expect(formatBytes(999, 'en')).toBe('999 B')
    expect(formatBytes(46838132, 'de')).toBe('46,8 MB')
  })

  it('a path joins the registry base; an address stays', () => {
    expect(fileAddress('/api/v1/downloads/x.js', 'https://api.theprotocol.cloud')).toBe('https://api.theprotocol.cloud/api/v1/downloads/x.js')
    expect(fileAddress('/api/v1/downloads/x.js', 'https://sandbox-a.theprotocol.cloud/')).toBe('https://sandbox-a.theprotocol.cloud/api/v1/downloads/x.js')
    expect(fileAddress('https://e.example/x.js', 'https://api.theprotocol.cloud')).toBe('https://e.example/x.js')
    expect(fileAddress('javascript:alert(1)', 'https://api.theprotocol.cloud')).toBe('')
    expect(fileAddress('//e.example/x.js', 'https://api.theprotocol.cloud')).toBe('')
  })

  it('download under its own name, then sha256sum -c; nothing for a value without a plain shape', () => {
    const u = 'https://theprotocol.cloud/downloads/frame-kit/k-1.tar.gz'
    expect(checkCommand(u, 'k-1.tar.gz', SHA)).toBe(`curl -fsSL -o k-1.tar.gz ${u} && echo "${SHA}  k-1.tar.gz" | sha256sum -c -`)
    expect(checkCommand(u, 'k 1;id', SHA)).toBeNull()
    expect(checkCommand(`${u}?$(id)`, 'k.tgz', SHA)).toBeNull()
    expect(checkCommand(u, 'k.tgz', 'nothex')).toBeNull()
    expect(fetchCommand('https://api.theprotocol.cloud/api/v1/downloads/CLAUDE.md', 'CLAUDE.md')).toBe('curl -fsSL -o CLAUDE.md https://api.theprotocol.cloud/api/v1/downloads/CLAUDE.md')
    expect(fetchCommand('javascript:alert(1)', 'x')).toBeNull()
  })

  it('an image by its digest, the SDK by its version, the operator tool from the kit', () => {
    expect(pullCommand('images.theprotocol.cloud/theprotocol', 'registry', DIG('1'))).toBe(`docker pull images.theprotocol.cloud/theprotocol/registry@${DIG('1')}`)
    expect(pullCommand('images.theprotocol.cloud/theprotocol', 'registry', 'latest')).toBeNull()
    // the install names no version (the console's can be one PyPI gets at release); the check names the version shown
    expect(SDK_INSTALL_COMMAND).toBe('pip install theprotocol-sdk')
    expect(sdkCheckCommand('0.13.1')).toBe('pip download theprotocol-sdk==0.13.1 --no-deps -d theprotocol-sdk && sha256sum theprotocol-sdk/*')
    expect(sdkCheckCommand('')).toBeNull()
    expect(OPERATOR_INSTALL_COMMAND).toBe('pip install ./tools/operator-cli && tp-operator version')
  })
})
