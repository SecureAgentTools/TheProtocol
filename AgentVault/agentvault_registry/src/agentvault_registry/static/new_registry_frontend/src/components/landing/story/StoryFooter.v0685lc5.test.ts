import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'

// V0685 85-LC5: both landing pages' footers link to the public code base on GitHub: beside the footer's other links and
// in their style, in a new tab, through safeExternalUrl, labelled with the brand's own name in every language. RED on
// 60a86699b: neither footer had the link.

const REPO = 'https://github.com/SecureAgentTools/TheProtocol'
const SRC = path.resolve(__dirname, '../../..')
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']

const state = vi.hoisted(() => ({ bundle: null as Record<string, unknown> | null }))

function pick(o: unknown, key: string): string | undefined {
  let cur: any = o
  for (const p of key.split('.')) cur = cur?.[p]
  return typeof cur === 'string' ? cur : undefined
}

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({
  t: (k: string, f?: string) => pick(state.bundle, k) ?? f ?? k,
  tp: (k: string, f: string) => pick(state.bundle, k) ?? f,
  locale: 'en',
  availableLocales: { en: 'English', de: 'Deutsch' },
}) }))

import StoryFooter from './StoryFooter.vue'

async function mountFooter() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryFooter as any, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return w
}

const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), 'utf8')
const bundle = (l: string) => JSON.parse(read(`i18n/locales/${l}.json`))

beforeEach(() => { state.bundle = en as unknown as Record<string, unknown> })

describe('85-LC5: the story footer links to the code base on GitHub', () => {
  it('a link to the repository, in a new tab that cannot reach back into this page', async () => {
    const w = await mountFooter()
    const a = w.find('[data-testid=story-footer-github]')
    expect(a.exists()).toBe(true)
    expect(a.element.tagName).toBe('A')
    expect(a.attributes('href')).toBe(REPO)
    expect(a.attributes('target')).toBe('_blank')
    expect((a.attributes('rel') ?? '').split(/\s+/)).toContain('noopener')
    expect(a.text()).toBe('GitHub')
    w.unmount()
  })

  it("sits among the footer's links, right after the docs, and wears their style (a plain link in the same row)", async () => {
    const w = await mountFooter()
    const nav = w.find('nav.sfoot-links')
    const links = nav.findAll('a')
    // the control: the row still holds the footer's other links
    expect(links.length).toBeGreaterThan(10)
    const ids = links.map((l) => l.attributes('data-testid'))
    expect(ids.indexOf('story-footer-github')).toBe(ids.indexOf('story-footer-docs') + 1)
    const a = w.find('[data-testid=story-footer-github]')
    expect(a.element.parentElement).toBe(nav.element)
    expect(a.attributes('class') ?? '').toBe('')
    // the same rule styles every link in the row
    expect(read('components/landing/story/StoryFooter.vue')).toMatch(/\.sfoot-links a \{[^}]*color:/)
    w.unmount()
  })

  it('its address goes through safeExternalUrl, as the page\'s other outside links do', () => {
    const src = read('components/landing/story/StoryFooter.vue')
    const tpl = src.slice(0, src.indexOf('<script'))
    expect(tpl).toMatch(/<a\s[^>]*:href="safeExternalUrl\(l\.href\)"[^>]*target="_blank"[^>]*rel="noopener"/)
    expect(src).toMatch(/\{ id: 'github', href: GITHUB_REPO_URL, key: 'landingPage\.footer\.github', fallback: 'GitHub' \}/)
    expect(read('components/landing/projectLinks.ts')).toContain(`'${REPO}'`)
  })

  it('reads GitHub in every language, from each bundle, and without one', async () => {
    for (const l of LOCALES) expect(bundle(l).landingPage?.footer?.github, l).toBe('GitHub')
    state.bundle = de as unknown as Record<string, unknown>
    let w = await mountFooter()
    expect(w.find('[data-testid=story-footer-github]').text()).toBe('GitHub')
    // the control: the German bundle is in use (its docs link is German)
    expect(w.find('[data-testid=story-footer-docs]').text()).toBe((de as any).landingPage.footer.docs)
    w.unmount()
    state.bundle = {}
    w = await mountFooter()
    expect(w.find('[data-testid=story-footer-github]').text()).toBe('GitHub')
    w.unmount()
  })
})

describe('85-LC5: the classic landing page links to it too', () => {
  it('its footer had no GitHub link; it now has the same one, right after the docs', () => {
    const src = read('views/LandingPage.vue')
    const start = src.indexOf('<div class="lp-footer-links">')
    expect(start).toBeGreaterThan(-1)
    const block = src.slice(start, src.indexOf('</div>', start))
    const docs = block.indexOf('<RouterLink to="/docs">')
    const gh = block.indexOf('data-testid="lp-footer-github"')
    expect(docs).toBeGreaterThan(-1)
    expect(gh).toBeGreaterThan(docs)
    expect(gh).toBeLessThan(block.indexOf('<RouterLink to="/status"'))
    expect(block).toMatch(/<a :href="safeExternalUrl\(GITHUB_REPO_URL\)" target="_blank" rel="noopener" data-testid="lp-footer-github">\{\{ t\('landingPage\.footer\.github', 'GitHub'\) \}\}<\/a>/)
    expect(src).toMatch(/import \{ GITHUB_REPO_URL \} from '@\/components\/landing\/projectLinks'/)
    expect(src).toMatch(/import \{ safeExternalUrl \} from '@\/utils\/safeUrl'/)
  })
})
