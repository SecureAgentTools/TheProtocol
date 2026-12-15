import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { parseWhatsNew } from '@/services/landing/whatsNew'

// V0685 85-LB2: section 2, it runs, on live sources: the status line counts the services the frame's stack health
// scores and says how long ago it answered; the latest release is the one the frame's signed card states, with the
// release notes' first line for that release; "Verify it yourself" links the frame's own public reads. RED on 43a92ea8f
// (no section) and on the 85-LB1 tip (the line had no numbers, no time, no release and no reads to verify).

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale: ref('en') }) }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  return { useRegistryConfig: () => ({ config: ref({}) }) }
})
vi.mock('@/composables/useLedgerStream', () => ({ stripHasFrames: () => false }))
vi.mock('@/components/dashboard/McSection.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/dashboard/McLedger.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/exchange/ExchangeTicker.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/landing/LandingDiscovery.vue', () => ({ default: { render: () => null } }))

import { STATUS_POLL_MS, __resetStoryLive, loadLatestNews } from '@/composables/landing/useStoryLive'
import StoryLiveProof from './StoryLiveProof.vue'

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

const NOTES = parseWhatsNew(fs.readFileSync(path.resolve(__dirname, '../../../assets/docs/oracle/38_release_notes.md'), 'utf8'), 1)
const CARD = '/.well-known/registry-card.json'
const card = (release: string) => ({ identity: { software_version: `TheProtocolRelease${release}` } })

let healthAnswer: () => Promise<Response>
let cardAnswer: () => Promise<Response>

async function mountIt() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryLiveProof, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  await flushPromises()
  return w
}

beforeEach(() => {
  __resetStoryLive()
  healthAnswer = () => json({ services: [], healthy: 12, total: 13, scored_healthy: 11, scored_total: 11 })
  cardAnswer = () => json(card(NOTES.version))
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    const p = new URL(String(url)).pathname
    if (p === '/api/v1/stack-health') return healthAnswer()
    if (p === CARD) return cardAnswer()
    return json({})
  }))
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe("section 2's status line (V0685 85-LB2)", () => {
  it('counts the services the stack health scores, all of them up', async () => {
    const w = await mountIt()
    expect(w.find('[data-testid=story-status-text]').text()).toBe('All 11 services up')
  })

  it('says how many are up when one is not', async () => {
    healthAnswer = () => json({ services: [], healthy: 11, total: 12, scored_healthy: 10, scored_total: 11 })
    const w = await mountIt()
    expect(w.find('[data-testid=story-status-text]').text()).toBe('10 of 11 services up')
  })

  it('says it is reading, with no number and no time, until the stack health answers', async () => {
    healthAnswer = () => new Promise<Response>(() => {})
    const w = await mountIt()
    expect(w.find('[data-testid=story-status-text]').text()).toBe('Reading the services')
    expect(w.find('[data-testid=story-status-checked]').exists()).toBe(false)
  })

  it('says how long ago the stack health answered, and keeps counting', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    const w = await mountIt()
    const checked = () => w.find('[data-testid=story-status-checked]').text()
    expect(checked()).toBe('· checked 0 s ago')
    vi.advanceTimersByTime(12_000)
    await flushPromises()
    expect(checked()).toBe('· checked 12 s ago')
    vi.advanceTimersByTime(30_000)
    await flushPromises()
    expect(checked()).toBe('· checked 42 s ago')
  })

  it('after an answer, a read that fails says it is reading again, with no time', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    const w = await mountIt()
    expect(w.find('[data-testid=story-status-text]').text()).toBe('All 11 services up')
    healthAnswer = () => Promise.reject(new Error('down'))
    vi.advanceTimersByTime(STATUS_POLL_MS)
    await flushPromises()
    expect(w.find('[data-testid=story-status-text]').text()).toBe('Reading the services')
    expect(w.find('[data-testid=story-status-checked]').exists()).toBe(false)
  })

  it('in minutes once a minute has passed without a new answer', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    const w = await mountIt()
    healthAnswer = () => new Promise<Response>(() => {})
    vi.advanceTimersByTime(75_000)
    await flushPromises()
    expect(w.find('[data-testid=story-status-checked]').text()).toBe('· checked 1 min ago')
  })
})

describe('the latest release (V0685 85-LB2)', () => {
  it("the card's release, with the release notes' first line for that release and the door to the notes", async () => {
    expect(NOTES.version).toMatch(/^V\d{4,6}$/)
    expect(NOTES.items.length).toBe(1)
    const w = await mountIt()
    await loadLatestNews()
    await flushPromises()
    expect(w.find('[data-testid=story-release-version]').text()).toBe(NOTES.version)
    expect(w.find('[data-testid=story-release-title]').text()).toBe(NOTES.items[0]!.title)
    expect(w.find('[data-testid=story-release-door]').attributes('href')).toBe('/docs/38')
  })

  it("the release alone when the card states another release than the notes' newest", async () => {
    cardAnswer = () => json(card('V9999'))
    const w = await mountIt()
    await loadLatestNews()
    await flushPromises()
    expect(w.find('[data-testid=story-release-version]').text()).toBe('V9999')
    expect(w.find('[data-testid=story-release-title]').exists()).toBe(false)
  })

  it('no release line until the card is read', async () => {
    cardAnswer = () => new Promise<Response>(() => {})
    const w = await mountIt()
    await loadLatestNews()
    await flushPromises()
    expect(w.find('[data-testid=story-release]').exists()).toBe(false)
  })
})

describe('verify it yourself (V0685 85-LB2)', () => {
  it("links the frame's own public reads, and the track record on /explore", async () => {
    const w = await mountIt()
    const base = window.location.origin
    const link = (id: string) => w.find(`[data-testid=story-verify-${id}]`)
    expect(link('supply').attributes('href')).toBe(`${base}/api/v1/public/supply-invariant`)
    expect(link('card').attributes('href')).toBe(`${base}${CARD}`)
    expect(link('circuits').attributes('href')).toBe(`${base}/api/v1/circuits/`)
    expect(link('track').attributes('href')).toBe('/explore')
    expect(link('supply').attributes('target')).toBe('_blank')
    expect(link('supply').attributes('rel')).toBe('noopener')
  })
})
