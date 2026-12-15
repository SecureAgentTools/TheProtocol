// V0685 85-LA2: the landing's discovery section shows the landing's own selection (the frame's pins, then its rule),
// never /explore's first page. RED on 43a92ea8f: the section read discover?limit=1 and mounted the grid with no selection.
import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({
  t: (_k: string, f?: string) => f ?? _k,
  tp: (_k: string, f: string, p: Record<string, unknown> = {}) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? '')),
}) }))

const seen: Record<string, unknown>[] = []
vi.mock('@/views/Discovery.vue', () => ({
  __esModule: true,   // the section loads the view with defineAsyncComponent, which takes a module's default
  default: defineComponent({
    name: 'DiscoveryStub',
    props: { embedded: Boolean, previewLimit: Number, selection: String },
    setup(props) {
      seen.push({ ...props })
      return () => h('div', { 'data-testid': 'disc-stub' })
    },
  }),
}))

import LandingDiscovery from './LandingDiscovery.vue'

// the registry's two answers: the landing selection (selection=landing) and the population (any other discover read)
const answer = (selection: unknown, population: unknown = { items: [{ id: 'p' }], total: 99 }, ok = true) => {
  const f = vi.fn(async (url: string) => ({ ok, json: async () => (String(url).includes('selection=landing') ? selection : population) }))
  vi.stubGlobal('fetch', f)
  return f
}

const settle = async (w: ReturnType<typeof mount>) => {
  await flushPromises()
  await vi.waitFor(() => expect(w.find('[data-testid=disc-stub]').exists()).toBe(true), { timeout: 5000 })
}

afterEach(() => { vi.unstubAllGlobals(); seen.length = 0 })

describe("the landing's discovery section (V0685 85-LA2)", () => {
  it('reads the landing selection and mounts the grid asking for it', async () => {
    const f = answer({ items: [{ id: 'a' }], total: 1, facets: { total: 42 } })
    const w = mount(LandingDiscovery)
    await settle(w)
    expect(f).toHaveBeenCalledTimes(1)
    expect((f.mock.calls[0] as unknown[])[0]).toBe('/api/v1/agent-cards/discover?selection=landing&limit=6')
    expect(seen[seen.length - 1]).toEqual({ embedded: true, previewLimit: 6, selection: 'landing' })
  })

  it("the door counts the population /explore opens with (the answer's facets), not the six", async () => {
    answer({ items: [{ id: 'a' }, { id: 'b' }], total: 2, facets: { total: 1234 } })
    const w = mount(LandingDiscovery)
    await settle(w)
    expect(w.find('[data-testid=lp-disc-cta]').text()).toBe(`Explore all ${(1234).toLocaleString()} agents`)
  })

  it('stays hidden when the selection is empty, however many agents the network holds', async () => {
    answer({ items: [], total: 0, facets: { total: 500 } }, { items: [{ id: 'p' }, { id: 'q' }], total: 500 })
    const w = mount(LandingDiscovery)
    await flushPromises()
    await new Promise((r) => setTimeout(r, 20))
    expect(w.find('[data-testid=lp-disc]').exists()).toBe(false)
  })

  it('stays hidden when the read is refused, whatever its body says', async () => {
    answer({ items: [{ id: 'a' }], total: 1 }, { items: [{ id: 'p' }], total: 9 }, false)
    const w = mount(LandingDiscovery)
    await flushPromises()
    expect(w.find('[data-testid=lp-disc]').exists()).toBe(false)
  })
})
