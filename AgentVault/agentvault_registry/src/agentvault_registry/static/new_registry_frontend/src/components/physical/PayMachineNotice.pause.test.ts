import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import fx from './__fixtures__/physicalProfile.json'

/**
 * V0683 83-PB: the pay page binds the typed recipient to the machine notice, so the notice reads only once the address
 * has stood unchanged for 600 ms. Typing an address asks once, for the whole address, not once per character; a pasted
 * or scanned address asks once, after the pause; a page left during the pause asks nothing.
 */
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const { ref, computed } = await import('vue')
  const cfg = ref<Record<string, any>>({})
  return { ...(await importOriginal<object>()), useRegistryConfig: () => ({ config: computed(() => cfg.value) }), __cfg: cfg }
})
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn() } }))

import * as rc from '@/composables/useRegistryConfig'
import { apiClient } from '@/services/api/client'
import PayMachineNotice from './PayMachineNotice.vue'
import { _resetExtensionReads } from '@/services/api/physical'

const cfg = (rc as any).__cfg
const get = apiClient.get as any
const notFound = () => Promise.reject(Object.assign(new Error('answered 404'), { response: { status: 404 } }))
const PAYEE = 'did:theprotocol:sbx-alpha:0f0e0d0c-0b0a-4000-8000-000000000004'

enableAutoUnmount(afterEach)

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  _resetExtensionReads()
  get.mockReset()
  cfg.value = { physical_profiles: fx.registryBlock }
})
afterEach(() => { vi.useRealTimers() })

describe('the machine notice on the pay page', () => {
  it('typing an address by hand asks once, for the whole address, once it has stood for 600 ms', async () => {
    get.mockImplementation(notFound)
    const w = mount(PayMachineNotice, { props: { did: 'did:' } })
    for (let i = 'did:'.length + 1; i <= PAYEE.length; i++) {
      await w.setProps({ did: PAYEE.slice(0, i) })
      vi.advanceTimersByTime(150)
    }
    await flushPromises()
    expect(get, 'no ask while the address is still being typed').not.toHaveBeenCalled()
    vi.advanceTimersByTime(449)
    await flushPromises()
    expect(get).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(1)
    expect(get.mock.calls[0][0]).toBe(`/physical/agents/${encodeURIComponent(PAYEE)}`)
    expect(get.mock.calls[0][1]?.expectedStatuses).toEqual([404])
    expect(w.find('[data-testid="pay-machine"]').exists()).toBe(false)
    expect(w.emitted('machine')!.slice(-1)[0]).toEqual([false])
  })

  it('84-NT: an ordinary payee is asked for "none" as an answer and shows nothing', async () => {
    get.mockImplementation(() => Promise.resolve({ data: { agent_did: PAYEE, profile: 'none' } }))
    const w = mount(PayMachineNotice, { props: { did: PAYEE } })
    vi.advanceTimersByTime(600)
    await flushPromises()
    expect(get.mock.calls[0][1]?.params).toEqual({ optional: true })
    expect(w.find('[data-testid="pay-machine"]').exists()).toBe(false)
    expect(w.emitted('machine')!.slice(-1)[0]).toEqual([false])
  })

  it('a pasted or scanned address asks once, after the pause, and names the machine', async () => {
    get.mockImplementation(() => Promise.resolve({ data: fx.read }))
    const w = mount(PayMachineNotice, { props: { did: '' } })
    await w.setProps({ did: fx.did })
    vi.advanceTimersByTime(599)
    await flushPromises()
    expect(get).not.toHaveBeenCalled()
    expect(w.find('[data-testid="pay-machine"]').exists(), 'nothing shows while the address stands').toBe(false)
    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="pay-machine-name"]').text()).toBe('Forklift FX-6 (hall 3)')
    expect(w.emitted('machine')!.slice(-1)[0]).toEqual([true])
  })

  it('a page left during the pause asks nothing', async () => {
    get.mockImplementation(notFound)
    const w = mount(PayMachineNotice, { props: { did: fx.did } })
    vi.advanceTimersByTime(300)
    w.unmount()
    vi.advanceTimersByTime(1000)
    await flushPromises()
    expect(get).not.toHaveBeenCalled()
  })
})
