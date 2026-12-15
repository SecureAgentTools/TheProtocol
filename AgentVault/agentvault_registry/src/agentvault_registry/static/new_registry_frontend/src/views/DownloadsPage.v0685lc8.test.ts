import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { styleRules } from '@/test/sfcStyle'

// V0685 85-LC8: Downloads, a page of its own. Each download is a row with what it is, its version where it has one,
// its size, its SHA-256, a real link and the line that checks it; the files come from the registry's own manifest as
// it lists them, so a file it adds later shows here, an unavailable one is no link, and one rendered per request says
// it has no figure of its own. The kit and the images come from the signed release document (this origin first, then
// the apex's address); unread, the page says where those figures are and shows none. RED on df5e76dba (no such page).

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale: ref('en') }) }
})
vi.mock('@/components/landing/story/StoryHeader.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/landing/story/StoryFooter.vue', () => ({ default: { render: () => null } }))
const setTheme = vi.fn()
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ setBrandThemeEphemeral: setTheme }) }))
vi.mock('@/composables/useSdkVersion', async () => {
  const { ref } = await import('vue')
  return { useSdkVersion: () => ({ sdkVersion: ref('0.13.1'), load: async () => {} }) }
})
vi.mock('@/composables/useFrameManifest', () => ({ whenFrameManifest: async () => null, currentFrameManifest: () => null }))

import DownloadsPage from './DownloadsPage.vue'
import { RELEASE_DOC_URL } from '@/services/landing/downloads'
import { DOWNLOADS_DOC, IMAGE_REGISTRY_URL, OPERATOR_CLI_SOURCE_URL, PYPI_SDK_URL } from '@/components/landing/projectLinks'

const SHA = '4a45c16992a7'.padEnd(64, '0')
const KIT_URL = 'https://theprotocol.cloud/downloads/frame-kit/theprotocol-frame-kit-1.0.0-beta.41.tar.gz'
const DOC = {
  schema: 'theprotocol-release/1',
  releases: [{
    version: '1.0.0-beta.41', released_at: '2026-12-09T14:09:59Z', registry_software_version: 'TheProtocolReleaseV0683',
    kit: { filename: 'theprotocol-frame-kit-1.0.0-beta.41.tar.gz', sha256: SHA, size_bytes: 46838132, url: KIT_URL },
    images: { prefix: 'images.theprotocol.cloud/theprotocol', tag: '1.0.0-beta.41', digests: { registry: `sha256:${'1'.repeat(64)}`, auditor: `sha256:${'2'.repeat(64)}` } },
  }],
}
// a manifest as the registry lists it, with a file no line of the page names (one the registry adds later)
const MANIFEST = {
  files: [
    { filename: 'mcp-stdio-bridge.js', description: 'The MCP bridge', size_bytes: 26433, sha256: 'c'.repeat(64), url: '/api/v1/downloads/mcp-stdio-bridge.js', available: true },
    { filename: 'later-tool.py', description: 'A file added later', size_bytes: 1200, sha256: 'd'.repeat(64), url: '/api/v1/downloads/later-tool.py', available: true },
    { filename: 'CLAUDE.md', description: 'Rendered for you', size_bytes: null, sha256: null, url: '/api/v1/downloads/CLAUDE.md', available: true, rendered_per_request: true },
    { filename: 'retired.js', description: 'Gone', size_bytes: 10, sha256: 'e'.repeat(64), url: '/api/v1/downloads/retired.js', available: false },
    { filename: 'odd.js', description: 'A bad address', size_bytes: 10, sha256: 'f'.repeat(64), url: 'javascript:alert(1)', available: true },
  ],
}
const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
let asked: string[] = []
let docAt: 'own' | 'apex' | 'none' = 'apex'
let manifestOk = true

beforeEach(() => {
  asked = []
  docAt = 'apex'
  manifestOk = true
  setTheme.mockClear()
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    const u = String(url)
    asked.push(u)
    if (u === '/api/v1/downloads/manifest') return manifestOk ? json(MANIFEST) : json({ detail: 'down' }, 503)
    if (u === RELEASE_DOC_URL) return docAt === 'apex' ? json(DOC) : Promise.reject(new TypeError('Failed to fetch'))
    if (u.endsWith('/downloads/frame-kit/latest.json')) return docAt === 'own' ? json(DOC) : json({}, 404)
    return json({}, 404)
  }))
})

async function mountIt() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/downloads')
  const w = mount(DownloadsPage, { global: { plugins: [router] }, attachTo: document.body })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const tid = (w: Awaited<ReturnType<typeof mountIt>>, id: string) => w.find(`[data-testid="${id}"]`)

describe('the files this registry serves, as its manifest lists them', () => {
  it('each available file with its size, its SHA-256, a real link and the line that checks it, a later file too', async () => {
    const w = await mountIt()
    for (const [name, size, sha] of [['mcp-stdio-bridge.js', '26.4 KB', 'c'.repeat(64)], ['later-tool.py', '1.2 KB', 'd'.repeat(64)]] as const) {
      const row = tid(w, `download-file-${name}`)
      expect(row.exists(), name).toBe(true)
      expect(tid(w, `download-file-${name}-size`).text()).toBe(size)
      expect(tid(w, `download-file-${name}-sha256`).text()).toBe(sha)
      const a = tid(w, `download-file-${name}-link`)
      expect(a.element.tagName).toBe('A')
      expect(a.attributes('href')).toBe(`/api/v1/downloads/${name}`)
      expect(a.attributes('download')).toBe(name)
      const check = tid(w, `download-file-${name}-check`).find('code').text()
      expect(check).toContain(`-o ${name} `)
      expect(check).toContain(`/api/v1/downloads/${name} && echo "${sha}  ${name}" | sha256sum -c -`)
      expect(check, 'an address to type, never a bare path').toMatch(/^curl -fsSL -o \S+ https?:\/\//)
    }
    w.unmount()
  })

  it('an unavailable file is no link: it says so, and shows no figures and no command', async () => {
    const w = await mountIt()
    const row = tid(w, 'download-file-retired.js')
    expect(row.exists()).toBe(true)
    expect(row.findAll('a')).toHaveLength(0)
    expect(row.find('[href]').exists()).toBe(false)
    expect(tid(w, 'download-file-retired.js-unavailable').exists()).toBe(true)
    expect(row.find('.dl-facts').exists()).toBe(false)
    expect(row.find('code').exists()).toBe(false)
    w.unmount()
  })

  it('a file rendered for each request says it has no size or SHA-256 of its own, never an empty field', async () => {
    const w = await mountIt()
    const row = tid(w, 'download-file-CLAUDE.md')
    expect(tid(w, 'download-file-CLAUDE.md-rendered').text()).toMatch(/no fixed size or SHA-256/)
    expect(row.find('.dl-facts').exists()).toBe(false)
    expect(row.find('.dl-hash').exists()).toBe(false)
    expect(tid(w, 'download-file-CLAUDE.md-link').attributes('href')).toBe('/api/v1/downloads/CLAUDE.md')
    expect(tid(w, 'download-file-CLAUDE.md-check').find('code').text()).not.toContain('sha256sum')
    w.unmount()
  })

  it('an address that is not http(s) or a path gets no href and no command', async () => {
    const w = await mountIt()
    expect(tid(w, 'download-file-odd.js-link').attributes('href')).toBeUndefined()
    expect(tid(w, 'download-file-odd.js-check').exists()).toBe(false)
    w.unmount()
  })

  it('a manifest that does not answer says so, with the chapter beside it', async () => {
    manifestOk = false
    const w = await mountIt()
    expect(tid(w, 'downloads-files-failed').exists()).toBe(true)
    expect(tid(w, 'downloads-files-failed').find('a').attributes('href')).toBe(DOWNLOADS_DOC)
    expect(w.findAll('[data-testid^=download-file-]')).toHaveLength(0)
    w.unmount()
  })
})

describe('the frame kit and the release images, from the signed release document', () => {
  it('the kit with its version, size, SHA-256, a link to the tarball and to the document, and the line that checks it', async () => {
    const w = await mountIt()
    expect(tid(w, 'download-kit-version').text()).toBe('1.0.0-beta.41')
    expect(tid(w, 'download-kit-size').text()).toBe('46.8 MB')
    expect(tid(w, 'download-kit-size').attributes('title')).toBe('46,838,132 bytes')
    expect(tid(w, 'download-kit-sha256').text()).toBe(SHA)
    expect(tid(w, 'download-kit-link').attributes('href')).toBe(KIT_URL)
    expect(tid(w, 'download-kit-document').attributes('href')).toBe(RELEASE_DOC_URL)
    expect(tid(w, 'download-kit-check').find('code').text())
      .toBe(`curl -fsSL -o theprotocol-frame-kit-1.0.0-beta.41.tar.gz ${KIT_URL} && echo "${SHA}  theprotocol-frame-kit-1.0.0-beta.41.tar.gz" | sha256sum -c -`)
    // the operator tool ships in that kit
    expect(tid(w, 'download-tool-version').text()).toBe('in kit 1.0.0-beta.41')
    w.unmount()
  })

  it('each image pulled by the digest the document names, and the image registry beside them', async () => {
    const w = await mountIt()
    expect(tid(w, 'download-images-tag').text()).toBe('1.0.0-beta.41')
    expect(tid(w, 'download-image-auditor').find('code').text()).toBe(`docker pull images.theprotocol.cloud/theprotocol/auditor@sha256:${'2'.repeat(64)}`)
    expect(tid(w, 'download-image-registry').find('code').text()).toBe(`docker pull images.theprotocol.cloud/theprotocol/registry@sha256:${'1'.repeat(64)}`)
    expect(tid(w, 'download-images-registry').attributes('href')).toBe(IMAGE_REGISTRY_URL)
    w.unmount()
  })

  it('reads this origin first, then the apex address', async () => {
    const w = await mountIt()
    const reads = asked.filter((u) => u.endsWith('/downloads/frame-kit/latest.json'))
    expect(reads).toEqual([`${window.location.origin}/downloads/frame-kit/latest.json`, RELEASE_DOC_URL])
    w.unmount()
    asked = []
    docAt = 'own'
    const w2 = await mountIt()
    expect(asked.filter((u) => u.endsWith('/downloads/frame-kit/latest.json'))).toEqual([`${window.location.origin}/downloads/frame-kit/latest.json`])
    expect(tid(w2, 'download-kit-version').text()).toBe('1.0.0-beta.41')
    w2.unmount()
  })

  it('unread at both: no figure at all, only where they are (the signed document and the chapter)', async () => {
    docAt = 'none'
    const w = await mountIt()
    expect(tid(w, 'download-kit').exists()).toBe(false)
    expect(tid(w, 'download-kit-link').exists()).toBe(false)
    const unread = tid(w, 'download-kit-unread')
    expect(unread.text()).toMatch(/signed release document/)
    expect(unread.findAll('a').map((a) => a.attributes('href'))).toEqual([RELEASE_DOC_URL, DOWNLOADS_DOC])
    expect(tid(w, 'download-images-unread').exists()).toBe(true)
    expect(w.findAll('[data-testid^=download-image-]')).toHaveLength(0)
    expect(tid(w, 'download-tool-version').exists()).toBe(false)
    w.unmount()
  })
})

describe('the SDK and the operator tool', () => {
  it('the SDK: its version from the console\'s source, its PyPI page, the install line and the check for that version', async () => {
    const w = await mountIt()
    expect(tid(w, 'download-sdk-version').text()).toBe('0.13.1')
    expect(tid(w, 'download-sdk-pypi').attributes('href')).toBe(PYPI_SDK_URL)
    expect(PYPI_SDK_URL).toBe('https://pypi.org/project/theprotocol-sdk/')
    expect(tid(w, 'download-sdk-install').find('code').text()).toBe('pip install theprotocol-sdk')
    expect(tid(w, 'download-sdk-check').find('code').text()).toBe('pip download theprotocol-sdk==0.13.1 --no-deps -d theprotocol-sdk && sha256sum theprotocol-sdk/*')
    w.unmount()
  })

  it('the operator tool: its source, and the line that installs it from the kit', async () => {
    const w = await mountIt()
    expect(tid(w, 'download-tool-source').attributes('href')).toBe(OPERATOR_CLI_SOURCE_URL)
    expect(OPERATOR_CLI_SOURCE_URL).toBe('https://github.com/SecureAgentTools/TheProtocol/tree/main/tools/operator-cli')
    expect(tid(w, 'download-tool-install').find('code').text()).toBe('pip install ./tools/operator-cli && tp-operator version')
    w.unmount()
  })

  it('the five parts in order, each numbered, and the landing page\'s colours at rest', async () => {
    const w = await mountIt()
    expect(w.findAll('section.dl-part').map((s) => s.attributes('data-testid'))).toEqual(['downloads-kit', 'downloads-images', 'downloads-files', 'downloads-sdk', 'downloads-tool'])
    expect(w.findAll('section.dl-part .dl-part-head .dl-n').map((n) => n.text())).toEqual(['01', '02', '03', '04', '05'])
    expect(setTheme).toHaveBeenCalledWith('sovereign')
    w.unmount()
  })
})

describe('the route and the page\'s rules', () => {
  const SRC = fs.readFileSync(path.resolve(__dirname, 'DownloadsPage.vue'), 'utf8')
  const CSS = (SRC.match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? '').replace(/\/\*[\s\S]*?\*\//g, '')

  it('#/downloads is public and owns its main', async () => {
    const { default: router } = await import('@/router')
    const r = router.resolve('/downloads')
    expect(r.name).toBe('downloads')
    expect(r.meta.requiresAuth).toBe(false)
    expect(r.meta.ownsMain).toBe(true)
  })

  it('nothing repaints on scroll and nothing moves under reduced motion', () => {
    expect(CSS).not.toMatch(/backdrop-filter|filter:\s*blur|background-attachment:\s*fixed/)
    expect(CSS).not.toMatch(/@keyframes|animation:/)
    // every part of the page that moves stops under reduced motion
    const rules = styleRules(SRC)
    const moving = rules.filter((r) => !r.media && r.decls.transition && r.decls.transition !== 'none')
    expect(moving.length).toBeGreaterThan(0)
    const stopped = rules.filter((r) => r.media?.includes('prefers-reduced-motion: reduce') && r.decls.transition === 'none').flatMap((r) => r.selectors)
    for (const r of moving) for (const sel of r.selectors) expect(stopped, `${sel} stops under reduced motion`).toContain(sel)
    // the jump list scrolls without the hash (the console routes by it)
    expect(SRC).not.toMatch(/href="#dl-/)
    expect(SRC).toContain("scrollIntoView({ behavior: still ? 'auto' : 'smooth'")
  })

  it('the page loads the Plex fonts it names: its style block imports /fonts/fonts-extra.css as its first statement', () => {
    // the console's index.html loads Inter and Plex Serif only, and CSS drops an @import that follows a rule
    expect(CSS.trim().split(';')[0].trim()).toBe("@import url('/fonts/fonts-extra.css')")
    expect(CSS).toContain("font-family: 'IBM Plex Sans'")
    expect(CSS).toContain("font-family: 'IBM Plex Mono'")
  })

  it('every outside address goes through safeExternalUrl, and the page draws its own glyphs', () => {
    for (const m of SRC.matchAll(/:href="([^"]+)"/g)) expect(m[1], m[1]).toMatch(/^safeExternalUrl\(/)
    expect(SRC).not.toMatch(/Iconify|@iconify|<Icon\b/)
  })
})

describe('the page\'s texts in the nine languages', () => {
  const SRC = fs.readFileSync(path.resolve(__dirname, 'DownloadsPage.vue'), 'utf8')
  const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'] as const
  const bundle = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${l}.json`), 'utf8')) as Record<string, unknown>
  const pick = (o: unknown, key: string): string | undefined => {
    let cur: any = o
    for (const p of key.split('.')) cur = cur?.[p]
    return typeof cur === 'string' ? cur : undefined
  }
  // every text the page shows, with the English it falls back to
  const USED = [...SRC.matchAll(/\bt[p]?\(\s*'(downloads\.[A-Za-z0-9_.]+)',\s*(?:'((?:[^'\\]|\\.)*)'|"([^"]*)")/g)].map((m) => [m[1]!, (m[2] ?? m[3] ?? '').replace(/\\'/g, "'")] as const)
  const slots = (s: string) => [...s.matchAll(/\{\w+\}/g)].map((m) => m[0]).sort().join(',')
  /** the words that read the same in a language: the name of a command, a unit, a word the language borrows */
  const SAME: Record<string, string[]> = {
    de: ['downloads.eyebrow', 'downloads.fact.tag', 'downloads.cmd.pull'],
    es: ['downloads.fact.bytes', 'downloads.cmd.pull'],
    fr: ['downloads.cmd.pull'],
    pt: ['downloads.eyebrow', 'downloads.fact.bytes', 'downloads.cmd.pull'],
    ru: ['downloads.cmd.pull'],
  }

  it('the page reads its texts by key (the guard is not an empty loop)', () => {
    expect(USED.length).toBeGreaterThanOrEqual(45)
    expect(SRC.match(/\bt[p]?\(\s*`downloads\./)).toBeNull()
  })

  it('the English is the page\'s own fallback, and each language has every text, with its slots and no em dash', () => {
    const en = bundle('en')
    for (const [k, fallback] of USED) expect(pick(en, k), k).toBe(fallback)
    for (const l of LOCALES) {
      const b = bundle(l)
      for (const [k, fallback] of USED) {
        const v = pick(b, k)
        expect(v, `${l} ${k}`).toBeTruthy()
        expect(slots(v!), `${l} ${k}`).toBe(slots(fallback))
        expect(v, `${l} ${k}`).not.toMatch(/[—]/)
        if (l !== 'en' && !(SAME[l] ?? []).includes(k)) expect(v, `${l} ${k} is translated`).not.toBe(fallback)
      }
    }
  })
})
