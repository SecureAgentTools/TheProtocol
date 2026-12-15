// V0685 85-LC2: the landing's discovery section never shows a row of empty cards. The section reads the landing selection
// to decide whether to show at all; it now hands those rows to the grid, which shows them at once and reads nothing more
// (the grid waited behind two reads it never shows and then read the same answer again, its nine empty cards up for 15 s
// and more on a slow frame). A preview draws no empty cards while it reads, and neither does its firms lane, which in a
// preview draws one row: the ranking's top three (the full list is one click away). RED on 6c4816664.
import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive } from 'vue'

const hoisted = vi.hoisted(() => ({ get: vi.fn(), route: { query: {} as Record<string, string> } }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: hoisted.get } }))
vi.mock('vue-router', () => ({ useRoute: () => hoisted.route, useRouter: () => ({ push: vi.fn(), replace: vi.fn(async () => {}) }) }))

const seen: Record<string, unknown>[] = []
vi.mock('@/views/Discovery.vue', () => ({
  __esModule: true,   // the section loads the view with defineAsyncComponent, which takes a module's default
  default: defineComponent({
    name: 'DiscoveryStub',
    props: { embedded: Boolean, previewLimit: Number, selection: String, seed: Array },
    setup(props) {
      seen.push({ ...props })
      return () => h('div', { 'data-testid': 'disc-stub' })
    },
  }),
}))

import LandingDiscovery from './LandingDiscovery.vue'
import FirmsLane from '@/components/discovery/FirmsLane.vue'
import { discoveryService } from '@/services/api/discovery'

const VIEW = fs.readFileSync(path.resolve(__dirname, '../../views/Discovery.vue'), 'utf8')
const between = (from: string, to: string) => { const a = VIEW.indexOf(from); const b = VIEW.indexOf(to, a + from.length); return a < 0 || b < 0 ? '' : VIEW.slice(a, b) }

const ROWS = [
  { id: 'a1', did: 'did:theprotocol:alpha.example:a1', name: 'Alpha Desk', description: 'Answers questions', tags: ['qa'] },
  { id: 'b2', did: 'did:theprotocol:alpha.example:b2', name: 'Beta Ledger', description: 'Keeps books', tags: [] },
]
const FIRM = { org_id: 'o1', slug: 'meridian', name: 'Meridian Ledger Works', verified_jobs: 3, commissioned: 1, stars_n: 0,
  engage_available: false, engage_reason: 'no intake agent' }

beforeEach(() => { hoisted.get.mockReset(); hoisted.route = reactive({ query: {} }); seen.length = 0 })
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = '' })

describe("the landing's discovery grid shows the rows the section read (V0685 85-LC2)", () => {
  it('the section hands the rows of its one read to the grid', async () => {
    const f = vi.fn(async () => ({ ok: true, json: async () => ({ items: ROWS, total: 2, facets: { total: 40 } }) }))
    vi.stubGlobal('fetch', f)
    const w = mount(LandingDiscovery)
    await flushPromises()
    await vi.waitFor(() => expect(w.find('[data-testid=disc-stub]').exists()).toBe(true), { timeout: 5000 })
    expect(f).toHaveBeenCalledTimes(1)
    expect(seen[seen.length - 1]).toEqual({ embedded: true, previewLimit: 6, selection: 'landing', seed: ROWS })
  })

  it('the grid shows the rows it is handed at once and reads nothing more', () => {
    expect(between('const props = withDefaults(defineProps<', '>()')).toContain('seed?: unknown[]')
    const mounted = between('onMounted(async () => {', '\n})\n')
    const start = mounted.indexOf('if (props.embedded && props.seed) {')
    expect(start).toBeGreaterThan(-1)
    const branch = mounted.slice(start, mounted.indexOf('\n  }\n', start))
    expect(branch).toContain('searchResults.value = discoveryService.resultsFromItems(props.seed)')
    expect(branch).toContain('loading.value = false')
    expect(branch).toMatch(/\n {4}return\n?$/)
    // no read of any kind in the branch, and the branch comes before every read of the page
    expect(branch).not.toMatch(/await |performSearch|loadEncircledAgents|loadForeignAgents|loadIndex|discoveryService\.discover\(/)
    for (const read of ['loadEncircledAgents()', 'performSearch()', 'loadNetworkData()']) expect(start, read).toBeLessThan(mounted.indexOf(read))
  })

  it('the service maps handed rows exactly as discover maps its own answer', async () => {
    hoisted.get.mockResolvedValue({ data: { items: ROWS, total: 2, facets: { total: 40 } } })
    const answer = await discoveryService.discover({ selection: 'landing' })
    expect(answer.results).toHaveLength(2)
    expect(discoveryService.resultsFromItems(ROWS)).toEqual(answer.results)
    expect(discoveryService.resultsFromItems(null)).toEqual([])
    expect(discoveryService.resultsFromItems('rows')).toEqual([])
  })
})

describe('a preview draws no empty cards (V0685 85-LC2)', () => {
  it("the grid's loading cards are the full page's only; a preview draws none", () => {
    expect(VIEW).toContain('<div v-if="loading && !embedded" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4" role="status"')
    expect(VIEW.match(/class="disc-skel-card"/g)).toHaveLength(1)
  })

  it('the view makes its firms lane quiet in a preview, and one row long', () => {
    expect(VIEW).toContain('<FirmsLane v-if="!firmsHidden" :quiet="embedded" :max="embedded ? 3 : 0" @engage="viewAgentByDID" />')
  })

  const ranked = (n: number) => Array.from({ length: n }, (_, i) => ({ ...FIRM, org_id: `o${i}`, slug: `firm-${i}`, name: `Firm ${i}`, verified_jobs: 10 - i }))

  it("a lane with a cap draws the ranking's top, in order", async () => {
    hoisted.get.mockResolvedValueOnce({ data: { firms: ranked(5) } })
    hoisted.get.mockResolvedValue({ data: { firms: [] } })
    const w = mount(FirmsLane, { props: { max: 3 } })
    await flushPromises()
    const cards = w.findAll('.fl-card:not(.fl-card--skel)').map((c) => c.attributes('data-testid'))
    expect(cards).toEqual(['fl-firm-firm-0', 'fl-firm-firm-1', 'fl-firm-firm-2'])
  })

  it('a firm a voice ask matched is drawn even past the cap', async () => {
    hoisted.route.query = { firm: 'firm 4' }
    hoisted.get.mockResolvedValueOnce({ data: { firms: ranked(5) } })
    hoisted.get.mockResolvedValue({ data: { firms: [] } })
    const w = mount(FirmsLane, { props: { max: 3 } })
    // the ask is matched after the federation read, a few awaits after the firms arrive
    const cards = () => w.findAll('.fl-card:not(.fl-card--skel)').map((c) => c.attributes('data-testid'))
    await vi.waitFor(() => expect(cards()).toHaveLength(4), { timeout: 8000 })
    expect(cards()).toEqual(['fl-firm-firm-0', 'fl-firm-firm-1', 'fl-firm-firm-2', 'fl-firm-firm-4'])
  }, 15_000)

  it('its control: without a cap the lane draws every firm it read', async () => {
    hoisted.get.mockResolvedValueOnce({ data: { firms: ranked(5) } })
    hoisted.get.mockResolvedValue({ data: { firms: [] } })
    const w = mount(FirmsLane)
    await flushPromises()
    expect(w.findAll('.fl-card:not(.fl-card--skel)')).toHaveLength(5)
  })

  it('a quiet firms lane draws nothing while the firms are read, then the firms it read', async () => {
    let answer: (v: unknown) => void = () => {}
    hoisted.get.mockImplementationOnce(() => new Promise((r) => { answer = r }))
    hoisted.get.mockResolvedValue({ data: { firms: [] } })
    const w = mount(FirmsLane, { props: { quiet: true } })
    await flushPromises()
    expect(w.find('[data-testid="firms-lane"]').exists()).toBe(false)
    expect(w.findAll('.fl-card--skel')).toHaveLength(0)
    answer({ data: { firms: [FIRM] } })
    await flushPromises()
    expect(w.find('[data-testid="fl-firm-meridian"]').exists()).toBe(true)
  })

  it('its control: the lane on the full page keeps its three loading cards', async () => {
    hoisted.get.mockImplementation(() => new Promise(() => {}))
    const w = mount(FirmsLane)
    await flushPromises()
    expect(w.find('[data-testid="firms-lane"]').exists()).toBe(true)
    expect(w.findAll('.fl-card--skel')).toHaveLength(3)
  })
})
