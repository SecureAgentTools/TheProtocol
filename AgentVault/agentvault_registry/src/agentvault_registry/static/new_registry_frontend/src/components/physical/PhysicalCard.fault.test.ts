import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import fx from './__fixtures__/physicalProfile.json'

/**
 * V0685 85-PH: a machine whose last reading carries a fatal error. The registry answers it as not available to everyone
 * (the card, a Discover tile and the pay page all read its machine view), and to the owner and the parties to a live
 * agreement it adds fault: true beside the state word and the reading's time. The card says so to those readers only;
 * available or not stays the registry's word, and a reading without the fault reads as before. Red on 43a92ea8f: the card
 * shows "Not available · idle" with no word of the fault.
 */
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const { ref, computed } = await import('vue')
  const cfg = ref<Record<string, any>>({})
  return { ...(await importOriginal<object>()), useRegistryConfig: () => ({ config: computed(() => cfg.value) }), __cfg: cfg }
})
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn() } }))

import * as rc from '@/composables/useRegistryConfig'
import { apiClient } from '@/services/api/client'
import PhysicalCard from './PhysicalCard.vue'
import PayMachineNotice from './PayMachineNotice.vue'
import { _resetExtensionReads } from '@/services/api/physical'
import { machineWord } from '@/services/physical/physicalCard'

const cfg = (rc as any).__cfg
const get = apiClient.get as any
const ok = (data: unknown) => Promise.resolve({ data })

const FAULT_OWNER = { available: false, visible: 'state', state: 'idle', read_at: '2026-12-07T11:59:50Z', age_seconds: 10,
  source: 'proxy status report', fault: true }
const CLEAR_OWNER = { available: true, visible: 'state', state: 'idle', read_at: '2026-12-07T11:59:57Z', age_seconds: 3,
  source: 'proxy status report' }
const PUBLIC_DOWN = { available: false, visible: 'available' }

enableAutoUnmount(afterEach)

beforeEach(() => {
  _resetExtensionReads()
  get.mockReset()
  cfg.value = { physical_profiles: fx.registryBlock }
})

async function card(machine: Record<string, unknown>, variant: 'full' | 'tile' = 'full') {
  _resetExtensionReads()
  get.mockImplementationOnce(() => ok({ ...fx.read, machine }))
  const w = mount(PhysicalCard, { props: { did: fx.did, variant, params: fx.extension.params, facets: fx.discoverItemFacets as any } })
  await flushPromises()
  return w.find('[data-testid="pc-machine"]')
}

describe('a machine standing on a fatal error', () => {
  it('the owner or a party reads that a fatal error holds it, beside the state word and the reading\'s age', async () => {
    const m = await card(FAULT_OWNER)
    expect(m.attributes('data-machine')).toBe('unavailable')
    expect(m.attributes('data-fault')).toBe('true')
    expect(m.text()).toBe('Not available · a fatal error holds it · idle · read 10 s ago')
    expect(m.attributes('title')).toContain('last reading carries a fatal error')
    expect(m.attributes('title')).toContain('because you own it or are a party to an agreement with it')
  })

  it('the public reads not available and nothing more, on the card and on a Discover tile', async () => {
    // a tile reads once it comes into view
    const io = vi.fn(function (this: any, cb: any) { this.observe = () => cb([{ isIntersecting: true }]); this.disconnect = () => {} })
    vi.stubGlobal('IntersectionObserver', io)
    for (const variant of ['full', 'tile'] as const) {
      const m = await card(PUBLIC_DOWN, variant)
      expect(m.attributes('data-machine'), variant).toBe('unavailable')
      expect(m.attributes('data-fault'), variant).toBeUndefined()
      expect(m.text(), variant).toBe('Not available')
      expect(m.text(), variant).not.toContain('fatal')
      expect(m.attributes('title'), variant).not.toContain('fatal')
    }
    expect(io).toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('a fault on a view that shows no state is never drawn (the state\'s readers only)', async () => {
    const m = await card({ ...PUBLIC_DOWN, fault: true })
    expect(m.attributes('data-fault')).toBeUndefined()
    expect(m.text()).toBe('Not available')
    expect(machineWord({ ...PUBLIC_DOWN, fault: true } as any)).toEqual({ kind: 'unavailable', state: null, fault: false })
    expect(machineWord(FAULT_OWNER as any)).toEqual({ kind: 'unavailable', state: 'idle', fault: true })
    expect(machineWord({ ...FAULT_OWNER, fault: 'drive fault' } as any).fault).toBe(false)
    expect(machineWord(null)).toEqual({ kind: 'unknown', state: null, fault: false })
  })

  it('the next reading without the fault reads as before', async () => {
    const m = await card(CLEAR_OWNER)
    expect(m.attributes('data-machine')).toBe('available')
    expect(m.attributes('data-fault')).toBeUndefined()
    expect(m.text()).toBe('Available · idle · read 3 s ago')
    expect(m.attributes('title')).toContain('Source: the proxy status report')
  })
})

describe('the pay page', () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }) })
  afterEach(() => { vi.useRealTimers() })

  it('reads not available for a machine the registry answers as not available, and names no fault', async () => {
    for (const machine of [PUBLIC_DOWN, FAULT_OWNER]) {
      _resetExtensionReads()
      get.mockImplementationOnce(() => ok({ ...fx.read, machine }))
      const w = mount(PayMachineNotice, { props: { did: fx.did, permit: 'att_dock-a-pallets' } })
      vi.advanceTimersByTime(600)
      await flushPromises()
      const a = w.find('[data-testid="pay-machine-available"]')
      expect(a.attributes('data-available')).toBe('unavailable')
      expect(a.text()).toBe('Not available now, as this registry reads its status report.')
      expect(w.text()).not.toContain('fatal')
      w.unmount()
    }
  })
})
