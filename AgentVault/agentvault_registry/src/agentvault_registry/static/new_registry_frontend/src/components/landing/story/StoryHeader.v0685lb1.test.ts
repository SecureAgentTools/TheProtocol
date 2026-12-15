import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

// V0685 85-LB1: the story landing page's header and footer. The bar's five links (Journal only where the frame carries
// the journal), the live pill's release read from the frame's signed registry card (a dash until it is read, and after
// a read that yields none), the pill's menu, and the roadmap in the footer, not on the bar. RED on 43a92ea8f: none of it
// existed.

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({
  t: (_k: string, f?: string) => f ?? _k,
  tp: (_k: string, f: string) => f,
  locale: 'en',
  availableLocales: { en: 'English', de: 'Deutsch' },
}) }))
vi.mock('@/i18n', () => ({ setLocale: vi.fn() }))
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  const config = ref<Record<string, unknown>>({})
  return { useRegistryConfig: () => ({ config }), __config: config }
})

import * as registryConfig from '@/composables/useRegistryConfig'
import { __resetStoryLive } from '@/composables/landing/useStoryLive'
import StoryHeader from './StoryHeader.vue'
import StoryFooter from './StoryFooter.vue'

const config = (registryConfig as unknown as { __config: { value: Record<string, unknown> } }).__config
const CARD = '/.well-known/registry-card.json'
const HEALTH = { services: [], healthy: 11, total: 11, scored_healthy: 11, scored_total: 11 }

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

let cardAnswer: () => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn>

async function mountIt(component: unknown) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(component as any, { global: { plugins: [router], stubs: { ProtocolMark: true } }, attachTo: document.body })
  await flushPromises()
  return w
}

beforeEach(() => {
  __resetStoryLive()
  config.value = {}
  cardAnswer = () => json({ identity: { software_version: 'TheProtocolReleaseV0684' } })
  fetchMock = vi.fn((url: string) => (String(url).endsWith(CARD) ? cardAnswer() : json(HEALTH)))
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

const navOf = (w: Awaited<ReturnType<typeof mountIt>>) =>
  w.find('[data-testid=story-nav]').findAll('a').map((a) => [a.text(), a.attributes('href')])

describe("the story header's links (V0685 85-LB1)", () => {
  it('Explore, Blueprints, Compliance, Docs and Journal, in that order, where the frame carries the journal', async () => {
    config.value = { journal_enabled: true }
    const w = await mountIt(StoryHeader)
    expect(navOf(w)).toEqual([
      ['Explore', '/explore'], ['Blueprints', '/blueprints'], ['Compliance', '/compliance'], ['Docs', '/docs'], ['Journal', '/blog'],
    ])
  })

  it.each([[{ journal_enabled: false }], [{}]])('the four others where the frame does not carry the journal (%j)', async (c) => {
    config.value = c
    const w = await mountIt(StoryHeader)
    expect(navOf(w)).toEqual([['Explore', '/explore'], ['Blueprints', '/blueprints'], ['Compliance', '/compliance'], ['Docs', '/docs']])
  })

  it('Log in and Register beside them', async () => {
    const w = await mountIt(StoryHeader)
    expect(w.find('[data-testid=story-login]').attributes('href')).toBe('/login')
    expect(w.find('[data-testid=story-register]').attributes('href')).toBe('/register')
  })

  it('the bar names no admin MCP endpoint, no outside MCP registry and no roadmap; the roadmap is in the footer', async () => {
    config.value = { journal_enabled: true }
    const header = await mountIt(StoryHeader)
    await header.find('[data-testid=story-pill]').trigger('click')
    const html = header.html()
    expect(html).not.toContain('/mcp/admin')
    expect(html).not.toContain('modelcontextprotocol')
    expect(html).not.toContain('/roadmap')
    const footer = await mountIt(StoryFooter)
    const roadmap = footer.find('[data-testid=story-footer-roadmap]')
    expect(roadmap.attributes('href')).toBe('/roadmap')
    expect(roadmap.text()).toBe('Roadmap')
  })
})

describe("the story header's release, from the frame's signed registry card (V0685 85-LB1)", () => {
  it('a dash until the card is read, then the release it states', async () => {
    let answer!: (r: Response) => void
    cardAnswer = () => new Promise<Response>((r) => { answer = r })
    const w = await mountIt(StoryHeader)
    const pill = () => w.find('[data-testid=story-pill-release]').text()
    expect(pill()).toBe('–')
    answer(new Response(JSON.stringify({ identity: { software_version: 'TheProtocolReleaseV0684' } }), { status: 200 }))
    await flushPromises()
    expect(pill()).toBe('V0684')
  })

  it('reads the card of the frame serving the page', async () => {
    await mountIt(StoryHeader)
    const asked = fetchMock.mock.calls.map((c) => String(c[0]))
    expect(asked).toContain(`${window.location.origin}${CARD}`)
  })

  it.each([
    ['a read that fails', () => Promise.reject(new Error('down'))],
    ['a card the frame does not serve', () => json({ detail: 'not found' }, 404)],
    ['a card naming no release', () => json({ identity: { software_version: 'dev' } })],
    ['a card with no identity', () => json({ registry_card_version: '0.6' })],
  ])('a dash after %s', async (_label, answer) => {
    cardAnswer = answer as () => Promise<Response>
    const w = await mountIt(StoryHeader)
    expect(w.find('[data-testid=story-pill-release]').text()).toBe('–')
  })

  it('one card read for every reader on the page', async () => {
    await mountIt(StoryHeader)
    await mountIt(StoryHeader)
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).endsWith(CARD))).toHaveLength(1)
  })
})

describe("the live pill's menu (V0685 85-LB1)", () => {
  it('the status page, the signed card, the API reference, the MCP endpoint to copy and the A2A showcase', async () => {
    const w = await mountIt(StoryHeader)
    await w.find('[data-testid=story-pill]').trigger('click')
    const base = window.location.origin
    expect(w.find('[data-testid=story-pill-status]').attributes('href')).toBe('/status')
    expect(w.find('[data-testid=story-pill-card]').attributes('href')).toBe(`${base}${CARD}`)
    expect(w.find('[data-testid=story-pill-api]').attributes('href')).toBe(`${base}/docs`)
    expect(w.find('[data-testid=story-pill-showcase]').attributes('href')).toBe('/showcase')
    const writeText = vi.fn(() => Promise.resolve())
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    await w.find('[data-testid=story-pill-mcp]').trigger('click')
    expect(writeText).toHaveBeenCalledWith(`${base}/mcp/sse`)
  })

  it("the dot is the status line's verdict", async () => {
    const w = await mountIt(StoryHeader)
    expect(w.find('[data-testid=story-pill-dot]').classes()).toContain('sh-dot--up')
  })
})
