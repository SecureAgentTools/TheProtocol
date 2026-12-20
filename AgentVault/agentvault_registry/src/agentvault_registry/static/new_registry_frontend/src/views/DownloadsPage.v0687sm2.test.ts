import { beforeEach, describe, expect, it, vi } from 'vitest'

// V0687 87-SM point 2: on a registry that offers no frame kit, the Downloads page asked that registry for the signed
// release document first and got a 404 (the console suite's sandboxes: the same 404 on every visit). Where the registry's
// public configuration says it offers no kit (frame_kit_enabled false), the page now asks for the document at its public
// address at once; the page shows the same as before. A configuration that is unread, failed or silent on the field is
// not a "no": the page asks as it always did (this origin, then the apex's address).

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale: ref('en') }) }
})
vi.mock('@/components/landing/story/StoryHeader.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/landing/story/StoryFooter.vue', () => ({ default: { render: () => null } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ setBrandThemeEphemeral: vi.fn() }) }))
vi.mock('@/composables/useSdkVersion', async () => {
  const { ref } = await import('vue')
  return { useSdkVersion: () => ({ sdkVersion: ref('0.13.1'), load: async () => {} }) }
})
vi.mock('@/composables/useFrameManifest', () => ({ whenFrameManifest: async () => null, currentFrameManifest: () => null }))

import { RELEASE_DOC_PATH, RELEASE_DOC_URL, readReleaseDoc, releaseDocCandidates } from '@/services/landing/downloads'

const SHA = '4a45c16992a7'.padEnd(64, '0')
const DOC = {
  schema: 'theprotocol-release/1',
  releases: [{
    version: '1.0.0-beta.42', released_at: '2026-12-15T14:55:54Z', registry_software_version: 'TheProtocolReleaseV0685',
    kit: { filename: 'theprotocol-frame-kit-1.0.0-beta.42.tar.gz', sha256: SHA, size_bytes: 46838132, url: 'https://theprotocol.cloud/downloads/frame-kit/theprotocol-frame-kit-1.0.0-beta.42.tar.gz' },
    images: { prefix: 'images.theprotocol.cloud/theprotocol', tag: '1.0.0-beta.42', digests: { registry: `sha256:${'1'.repeat(64)}`, auditor: `sha256:${'2'.repeat(64)}` } },
  }],
}
const MANIFEST = { files: [{ filename: 'mcp-stdio-bridge.js', description: 'The MCP bridge', size_bytes: 26433, sha256: 'c'.repeat(64), url: '/api/v1/downloads/mcp-stdio-bridge.js', available: true }] }
const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

const OWN = `${window.location.origin}${RELEASE_DOC_PATH}`
const CONFIG_URL = `${window.location.origin}/api/v1/public/registry-config`
let asked: string[] = []
let config: { status: number; body: unknown } = { status: 200, body: {} }
let docAtOwn = false

function stubFetch() {
  asked = []
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    const u = String(url)
    asked.push(u)
    if (u === CONFIG_URL) return json(config.body, config.status)
    if (u === '/api/v1/downloads/manifest') return json(MANIFEST)
    if (u === RELEASE_DOC_URL) return json(DOC)
    if (u === OWN) return docAtOwn ? json(DOC) : json({ detail: 'Not Found' }, 404)
    return json({}, 404)
  }))
}
beforeEach(() => { config = { status: 200, body: {} }; docAtOwn = false; stubFetch() })

/** the registry's configuration, as it answers the page's own read */
const registryAnswers = (body: unknown, status = 200) => { config = { status, body } }
/** Every mount is a cold start: the console keeps ONE read of the configuration per page load (module state), so the
 *  modules are loaded afresh and the page itself makes that read, as a visitor's first arrival does. */
async function mountIt() {
  vi.resetModules()
  const { flushPromises, mount } = await import('@vue/test-utils')
  const { createMemoryHistory, createRouter } = await import('vue-router')
  const { default: DownloadsPage } = await import('./DownloadsPage.vue')
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/downloads')
  const w = mount(DownloadsPage, { global: { plugins: [router] }, attachTo: document.body })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const docReads = () => asked.filter((u) => u.endsWith('/downloads/frame-kit/latest.json'))

describe('the Downloads page and a registry that offers no frame kit', () => {
  it('a configuration that cannot be read is not a "no": this origin first, then the apex address, as before', async () => {
    registryAnswers({ detail: 'down' }, 503)
    const w = await mountIt()
    expect(asked).toContain(CONFIG_URL)
    expect(docReads()).toEqual([OWN, RELEASE_DOC_URL])
    expect(w.find('[data-testid="download-kit-version"]').text()).toBe('1.0.0-beta.42')
    w.unmount()
  })

  it('frame_kit_enabled false: the signed document is asked for at the apex address at once, no 404 from this registry first', async () => {
    registryAnswers({ frame_kit_enabled: false })
    const w = await mountIt()
    // the page waited for its own first read of the configuration: nothing went to this registry's document address
    expect(asked.indexOf(CONFIG_URL)).toBeGreaterThanOrEqual(0)
    expect(docReads()).toEqual([RELEASE_DOC_URL])
    expect(asked).not.toContain(OWN)
    w.unmount()
  })

  it('shows the same as before: the same kit, images and checks as the page that asked this registry first', async () => {
    registryAnswers({ frame_kit_enabled: false })
    const wNew = await mountIt()
    const now = wNew.text()
    expect(docReads()).toEqual([RELEASE_DOC_URL])
    wNew.unmount()
    registryAnswers({})                            // no answer on the kit: the old order, this registry's 404 first
    stubFetch()
    const wOld = await mountIt()
    expect(docReads()).toEqual([OWN, RELEASE_DOC_URL])
    expect(now).toBe(wOld.text())
    expect(now).toContain('1.0.0-beta.42')
    wOld.unmount()
  })

  it('frame_kit_enabled true: this registry\'s own document first, and read there when it is there', async () => {
    registryAnswers({ frame_kit_enabled: true })
    docAtOwn = true
    const w = await mountIt()
    expect(docReads()).toEqual([OWN])
    expect(w.find('[data-testid="download-kit-version"]').text()).toBe('1.0.0-beta.42')
    w.unmount()
  })

  it('frame_kit_enabled true but no document here: the apex address next, as before', async () => {
    registryAnswers({ frame_kit_enabled: true })
    const w = await mountIt()
    expect(docReads()).toEqual([OWN, RELEASE_DOC_URL])
    w.unmount()
  })

  it('a configuration that does not name the frame kit (an older registry) asks as before', async () => {
    registryAnswers({ registry_name: 'Older' })
    const w = await mountIt()
    expect(docReads()).toEqual([OWN, RELEASE_DOC_URL])
    w.unmount()
  })
})

describe('the release document\'s candidates', () => {
  it('false names the apex address alone, every other answer keeps the order of before', () => {
    const origin = 'https://sbx-alpha.example.org'
    expect(releaseDocCandidates(origin, false)).toEqual([{ url: RELEASE_DOC_URL, source: 'apex' }])
    const before = [{ url: origin + RELEASE_DOC_PATH, source: 'own' }, { url: RELEASE_DOC_URL, source: 'apex' }]
    expect(releaseDocCandidates(origin)).toEqual(before)
    expect(releaseDocCandidates(origin, null)).toEqual(before)
    expect(releaseDocCandidates(origin, true)).toEqual(before)
    // on the apex itself its own address is the apex address: one candidate, as it always was
    expect(releaseDocCandidates('https://theprotocol.cloud', true)).toEqual([{ url: RELEASE_DOC_URL, source: 'own' }])
  })

  it('readReleaseDoc with false sends one request, to the apex address, and reads the document there', async () => {
    const seen: string[] = []
    const fetchFn = async (url: string) => { seen.push(url); return new Response(JSON.stringify(DOC), { status: 200 }) }
    const r = await readReleaseDoc('https://sbx-alpha.example.org', fetchFn, false)
    expect(seen).toEqual([RELEASE_DOC_URL])
    expect(r?.source).toBe('apex')
    expect(r?.release.version).toBe('1.0.0-beta.42')
  })
})
