/**
 * V0685 85-PM2 (design 84-PM section 5, Home): `compact` is Home's Recent activity, the newest few ledger rows of your agents as one
 * flat list with none of the Activity page's own chrome; the page itself is unchanged. BASE (85-PM tip): PocketActivity had no compact mode
 * (Home listed accounts), so Recent activity could not be drawn without a second reader of the same ledger.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h as vh, ref } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a) } }))
vi.mock('@/composables/usePocketAgent', () => ({ usePocketAgent: () => ({ credAgents: computed(() => [{ did: 'did:theprotocol:mine', name: 'Mine' }]) }) }))
vi.mock('@/composables/useLedgerStream', () => ({
  useLedgerStream: () => ({ anyConnected: ref(false), totalEvents: ref(0), droppedForRender: ref(0), onVerbs: () => () => {} }),
}))
vi.mock('@/composables/usePullToRefresh', () => ({
  usePullToRefresh: () => ({ ptrH: ref(0), ptrArmed: ref(false), onTouchStart() {}, onTouchMove() {}, onTouchEnd() {} }),
}))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ amount: (v: unknown) => String(v) }) }))

import PocketActivity from './PocketActivity.vue'

const send = (n: number) => ({
  id: `e${n}`, event_type: 'TokensTransferred', timestamp: `2026-10-12T07:0${n}:00Z`, aggregate_id: 'did:theprotocol:mine',
  data: { amount: String(n), message: `send number ${n}` },
})
// served in ascending order on purpose: the newest are the last ones
const seven = [1, 2, 3, 4, 5, 6, 7].map(send)
const stubs = { Icon: true }
async function draw(props: Record<string, unknown>, events = seven) {
  h.get.mockReset().mockResolvedValue({ data: { events, sampled_window: 200 } })
  const w = mount(PocketActivity, { props, global: { stubs } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}

describe('compact: the newest few rows, one flat list', () => {
  it('shows the newest five, newest first, with the day beside the time', async () => {
    const w = await draw({ compact: true })
    const rows = w.findAll('[data-testid="pv-recent"] li')
    expect(rows).toHaveLength(5)
    const text = rows.map((r) => r.text())
    ;[7, 6, 5, 4, 3].forEach((n, i) => expect(text[i]).toContain(`send number ${n}`))
    expect(w.text()).not.toContain('send number 2')
    expect(w.text()).not.toContain('send number 1')
    expect(w.findAll('.pv-day-label')).toHaveLength(0)
  })

  it('the limit is the caller\'s', async () => {
    const w = await draw({ compact: true, limit: 2 })
    expect(w.findAll('[data-testid="pv-recent"] li')).toHaveLength(2)
  })

  it('draws none of the page\'s own chrome, even where the person has agents to scope by', async () => {
    const w = await draw({ compact: true })
    expect(w.find('.pv-title').exists()).toBe(false)
    expect(w.find('[data-testid="pv-scope-sel"]').exists()).toBe(false)
    expect(w.find('[data-testid="pv-scope"]').exists()).toBe(false)
    expect(w.find('.pkx-ptr').exists()).toBe(false)
    expect(w.find('[data-testid="pv-live"]').exists()).toBe(false)
  })

  it('an answered read with nothing in it is one quiet line, with no console door', async () => {
    const w = await draw({ compact: true }, [])
    const q = w.find('[data-testid="pv-quiet"]')
    expect(q.exists()).toBe(true)
    expect(q.element.tagName).toBe('P')
    expect(q.text()).toContain('All quiet')
    expect(w.find('a.pv-adv').exists()).toBe(false)
  })

  it('the host can read it again (the balance refresh does)', async () => {
    const w = await draw({ compact: true })
    h.get.mockClear()
    ;(w.vm as unknown as { reload: () => void }).reload()
    for (let i = 0; i < 3; i++) await flushPromises()
    expect(h.get).toHaveBeenCalled()
  })

  it('a parent that holds the component by a template ref can reload it (the page\'s refresh button reaches it that way)', async () => {
    h.get.mockReset().mockResolvedValue({ data: { events: seven, sampled_window: 200 } })
    const Parent = defineComponent({
      setup() { const a = ref<{ reload?: () => unknown } | null>(null); return { a } },
      render() { return vh(PocketActivity, { ref: 'a', compact: true }) },
    })
    const w = mount(Parent, { global: { stubs } })
    for (let i = 0; i < 4; i++) await flushPromises()
    const child = (w.vm.$refs as { a: { reload?: () => unknown } }).a
    expect(typeof child.reload).toBe('function')
    h.get.mockClear()
    child.reload?.()
    for (let i = 0; i < 3; i++) await flushPromises()
    expect(h.get).toHaveBeenCalled()
  })
})

describe('the Activity page itself is unchanged', () => {
  it('keeps its title, scope picker and day groups', async () => {
    const w = await draw({})
    expect(w.find('.pv-title').text()).toBe('Activity')
    expect(w.find('[data-testid="pv-scope-sel"]').exists()).toBe(true)
    expect(w.findAll('.pv-day-label').length).toBeGreaterThan(0)
    expect(w.text()).toContain('send number 1')
    expect(w.find('[data-testid="pv-recent"]').exists()).toBe(false)
  })

  it('an empty page offers the ledger in the full console, named as the console', async () => {
    const w = await draw({}, [])
    const a = w.find('a.pv-adv')
    expect(a.exists()).toBe(true)
    expect(a.text()).toBe('Open the ledger in the full console →')
  })
})
