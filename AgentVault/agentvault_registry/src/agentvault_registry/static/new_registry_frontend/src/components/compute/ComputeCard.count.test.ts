import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import fx from '../physical/__fixtures__/physicalProfile.json'

/**
 * V0684 83-PF: the compute card's counts read "1 backends" and "1 problems found here". A count of one is singular, in
 * every locale the console ships: only the English bundle carries this card's keys, so every other locale shows the
 * component's English fallback, and that says both forms too. BASE (fe0bba062): "1 backends its owner declares, by
 * hardware class." and "1 problems found here", in English and through the fallback alike.
 */
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const { ref, computed } = await import('vue')
  const cfg = ref<Record<string, any>>({})
  return { ...(await importOriginal<object>()), useRegistryConfig: () => ({ config: computed(() => cfg.value) }), __cfg: cfg }
})
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn() } }))

import * as rc from '@/composables/useRegistryConfig'
import { apiClient } from '@/services/api/client'
import { setLocale } from '@/i18n'
import ComputeCard from './ComputeCard.vue'
import { _resetExtensionReads } from '@/services/api/physical'

const cfg = (rc as any).__cfg
const get = apiClient.get as any
enableAutoUnmount(afterEach)

/** The fixture's read (one backend, rack-1), with the backends and the check a case needs. */
function readWith(backends: number, problems: number | null) {
  const r = JSON.parse(JSON.stringify(fx.computeRead))
  const one = r.declared.backends[0]
  r.declared.backends = Array.from({ length: backends }, (_, i) => ({ ...one, id: `rack-${i + 1}`, name: `Rack ${i + 1}` }))
  if (problems != null) r.check = { ...(r.check || {}), valid: false, problems: Array.from({ length: problems }, (_, i) => `problem ${i + 1}`) }
  return r
}
async function card(backends: number, problems: number | null = null) {
  _resetExtensionReads()   // the card's read is kept per agent; each case reads its own
  get.mockImplementation(() => Promise.resolve({ data: readWith(backends, problems) }))
  const w = mount(ComputeCard, { props: { did: fx.computeDid, variant: 'full' } })
  await flushPromises()
  return w
}

beforeEach(() => {
  _resetExtensionReads()
  get.mockReset()
  cfg.value = { compute_workloads: fx.computeBlock, guild_acceptance_kinds: ['schema', 'tolerance'] }
})
afterEach(async () => { await setLocale('en'); await flushPromises() })

describe("the compute card's counts are singular for one", () => {
  it('one backend: "1 backend its owner declares"', async () => {
    const w = await card(1)
    expect(w.find('[data-testid="cc-rack-note"]').text()).toBe('1 backend its owner declares, by hardware class.')
  })

  it('control: two backends are plural', async () => {
    const w = await card(2)
    expect(w.find('[data-testid="cc-rack-note"]').text()).toBe('2 backends its owner declares, by hardware class.')
  })

  it('one problem: "1 problem found here"; two: plural', async () => {
    const one = await card(1, 1)
    expect(one.find('[data-testid="cc-check"]').text()).toBe('1 problem found here (shadow)')
    const two = await card(1, 2)
    expect(two.find('[data-testid="cc-check"]').text()).toBe('2 problems found here (shadow)')
  })

  it('in another locale (whose bundle carries none of the card\'s keys) the fallback is singular for one too', async () => {
    for (const loc of ['de', 'ja'] as const) {
      await setLocale(loc); await flushPromises()
      const w = await card(1, 1)
      expect(w.find('[data-testid="cc-rack-note"]').text(), loc).toBe('1 backend its owner declares, by hardware class.')
      expect(w.find('[data-testid="cc-check"]').text(), loc).toContain('1 problem found here')
      w.unmount()
    }
  })
})
