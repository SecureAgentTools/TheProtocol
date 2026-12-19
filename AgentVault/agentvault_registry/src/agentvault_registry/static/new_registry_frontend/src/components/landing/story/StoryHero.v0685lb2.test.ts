import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

// V0685 85-LB2: the hero's four stat slots on live sources. Each slot takes its value only from its source in the
// frame's public answers (registries live: the published peers its stack health has up; agents: the event store's
// unique_agents; ledger events: the store's per-type counts over the types the emission policy emits; supply drift: the
// supply invariant with the time it was checked), shows a dash while that source is unread, and holds no number of its
// own. RED on 43a92ea8f: the hero did not exist (and on the 85-LB1 tip every slot was a dash).
// V0685 85-LC2: the drift moved into a small door to the public auditor (StoryDrift); these tests read its value there
// ('Δ 0' for a read zero, 'Δ –' while unread) and the time of the check in its title.

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const locale = ref('en')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return {
    useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale }),
    __locale: locale,
  }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  const config = ref<Record<string, unknown>>({})
  return { useRegistryConfig: () => ({ config }), __config: config }
})
vi.mock('@/composables/useLedgerStream', () => ({ useLedgerStream: () => ({ onRaw: () => () => {} }), stripHasFrames: () => false }))
// an ES module to the hero's async loader, which takes its default export (the hero loads the globe 800 ms after mount)
vi.mock('@/views/AgentWorldCesium.vue', () => ({ __esModule: true, default: { render: () => null } }))

import * as i18n from '@/composables/useI18n'
import * as registryConfig from '@/composables/useRegistryConfig'
import { STATS_POLL_MS, STATUS_POLL_MS, __resetStoryLive } from '@/composables/landing/useStoryLive'
import StoryHero from './StoryHero.vue'
import { requireNoMountsLeft } from '@/test/noMountsLeft'

// each test leaves nothing mounted (V0686 86-VF)
requireNoMountsLeft(afterEach)

const config = (registryConfig as unknown as { __config: { value: Record<string, unknown> } }).__config
const locale = (i18n as unknown as { __locale: { value: string } }).__locale

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

type Answer = () => Promise<Response>
let answers: Record<string, Answer>
const PATHS = {
  health: '/api/v1/stack-health',
  stats: '/api/v1/public/eventstore-stats',
  policies: '/api/v1/agents/locations/emission-policies',
  supply: '/api/v1/public/supply-invariant',
}

const PEERS = [
  { key: 'asia', role: 'frame', public_url: 'https://asia.theprotocol.cloud' },
  { key: 'rosa', role: 'frame', public_url: 'https://rosa.theprotocol.cloud' },
  { key: 'lisbon', role: 'operator', public_url: 'https://lisbon.op.theprotocol.cloud' },
]
const up = (publicUrl: string, status = 'healthy') => ({ name: publicUrl, status, group: 'frame', tier: 'federation', publicUrl })
const HEALTH = {
  services: [up('https://asia.theprotocol.cloud'), up('https://rosa.theprotocol.cloud', 'down'), up('https://lisbon.op.theprotocol.cloud')],
  healthy: 2, total: 3, scored_healthy: 2, scored_total: 3,
}
const STATS = { total_events: 999_999, unique_agents: 4711, event_counts: { TokensTransferred: 30_000, LedgerBalanceChanged: 7, AgentHeartbeat: 5, NoRow: 11 } }
const POLICIES = { policies: [
  { event_type: 'TokensTransferred', emit_from_registry: true, emit_from_teg: false },
  { event_type: 'LedgerBalanceChanged', emit_from_registry: false, emit_from_teg: true },
  { event_type: 'AgentHeartbeat', emit_from_registry: false, emit_from_teg: false },
] }
const SUPPLY = { delta: 0, status: 'OK', checked_at: '2026-12-13T02:49:12Z' }

function route(url: string): Promise<Response> {
  const p = new URL(url).pathname
  for (const [k, path] of Object.entries(PATHS)) if (p === path) return answers[k]!()
  return json({})
}

const mounted: Array<{ unmount(): void }> = []
async function mountHero() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryHero, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w)
  await flushPromises()
  return w
}

const slot = (w: Awaited<ReturnType<typeof mountHero>>, id: string) => w.find(`[data-testid=story-stat-${id}-value]`).text()
const slots = (w: Awaited<ReturnType<typeof mountHero>>) => ({
  ...Object.fromEntries(['registries', 'agents', 'events'].map((id) => [id, slot(w, id)])),
  drift: w.find('[data-testid=story-drift-value]').text(),
})
const driftTitle = (w: Awaited<ReturnType<typeof mountHero>>) => w.find('[data-testid=story-drift]').attributes('title') ?? ''

beforeEach(() => {
  __resetStoryLive()
  locale.value = 'en'
  config.value = { peers: PEERS }
  answers = { health: () => json(HEALTH), stats: () => json(STATS), policies: () => json(POLICIES), supply: () => json(SUPPLY) }
  vi.stubGlobal('fetch', vi.fn((url: string) => route(String(url))))
})
afterEach(() => {
  // each hero leaves and its polls stop before fetch is the network again
  for (const w of mounted.splice(0)) w.unmount()
  __resetStoryLive()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe("the hero's stat slots (V0685 85-LB2)", () => {
  it('every slot is a dash until its source answers, and shows no number before', async () => {
    const never: Answer = () => new Promise<Response>(() => {})
    answers = { health: never, stats: never, policies: never, supply: never }
    const w = await mountHero()
    expect(slots(w)).toEqual({ registries: '–', agents: '–', events: '–', drift: 'Δ –' })
    expect(w.find('[data-testid=story-stats]').text()).not.toMatch(/\d/)
  })

  it("each slot shows its own source's value", async () => {
    const w = await mountHero()
    expect(slots(w)).toEqual({ registries: '3', agents: '4,711', events: '30,007', drift: 'Δ 0' })
    expect(driftTitle(w)).toContain('checked 02:49 UTC')
  })

  it('the slots follow their sources: other answers, other values', async () => {
    config.value = { peers: [] }
    answers.stats = () => json({ total_events: 3, unique_agents: 12, event_counts: { TokensTransferred: 5 } })
    answers.supply = () => json({ delta: 0.25, status: 'BREACH', checked_at: '2026-12-13T23:05:00Z' })
    const w = await mountHero()
    expect(slots(w)).toEqual({ registries: '1', agents: '12', events: '5', drift: 'Δ 0.25' })
    expect(driftTitle(w)).toContain('checked 23:05 UTC')
  })

  it('a source that fails leaves its own slots a dash; the others still read', async () => {
    answers.stats = () => json({ detail: 'down' }, 503)
    answers.health = () => Promise.reject(new Error('down'))
    const w = await mountHero()
    expect(slots(w)).toEqual({ registries: '–', agents: '–', events: '–', drift: 'Δ 0' })
  })

  it('the events slot waits for the emission policy as well as the store', async () => {
    answers.policies = () => json({ detail: 'down' }, 500)
    const w = await mountHero()
    expect(slot(w, 'events')).toBe('–')
    expect(slot(w, 'agents')).toBe('4,711')
  })

  it("the numbers are digits in the reader's locale", async () => {
    locale.value = 'de'
    const w = await mountHero()
    expect(slots(w)).toEqual({ registries: '3', agents: '4.711', events: '30.007', drift: 'Δ 0' })
  })

  it('a source whose next read fails turns its slots back to a dash', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const w = await mountHero()
    expect(slots(w)).toEqual({ registries: '3', agents: '4,711', events: '30,007', drift: 'Δ 0' })
    const down: Answer = () => json({ detail: 'down' }, 503)
    answers = { health: down, stats: down, policies: down, supply: down }
    vi.advanceTimersByTime(Math.max(STATS_POLL_MS, STATUS_POLL_MS))
    await flushPromises()
    expect(slots(w)).toEqual({ registries: '–', agents: '–', events: '–', drift: 'Δ –' })
    expect(driftTitle(w)).not.toContain('checked')
  })

  it('the events slot reads once the emission policy answers on a later read', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    answers.policies = () => json({ detail: 'down' }, 500)
    const w = await mountHero()
    expect(slot(w, 'events')).toBe('–')
    answers.policies = () => json(POLICIES)
    vi.advanceTimersByTime(STATS_POLL_MS)
    await flushPromises()
    expect(slot(w, 'events')).toBe('30,007')
  })

  it('reads the emission policy once, the store and the supply at every poll', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    await mountHero()
    for (let i = 0; i < 2; i++) {
      vi.advanceTimersByTime(STATS_POLL_MS)
      await flushPromises()
    }
    const asked = (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mock.calls.map((c) => new URL(String(c[0])).pathname)
    expect(asked.filter((p) => p === PATHS.policies)).toHaveLength(1)
    expect(asked.filter((p) => p === PATHS.stats)).toHaveLength(3)
    expect(asked.filter((p) => p === PATHS.supply)).toHaveLength(3)
  })

  it('reads each source from the frame serving the page', async () => {
    await mountHero()
    const asked = (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mock.calls.map((c) => String(c[0]))
    for (const p of Object.values(PATHS)) expect(asked).toContain(`${window.location.origin}${p}`)
  })
})

describe('the stat slot markup (V0685 85-LB2)', () => {
  it("holds no number: a slot's value comes only from its source", () => {
    const src = fs.readFileSync(path.resolve(__dirname, 'StoryHero.vue'), 'utf8')
    const a = src.indexOf('<dl class="shero-stats"')
    const b = src.indexOf('</dl>', a)
    expect(a).toBeGreaterThan(-1)
    const block = src.slice(a, b)
    expect(block).toContain('{{ slotValues[slot.id] }}')
    expect(block).not.toMatch(/\d/)
  })
})
