/**
 * V0690 90-NF: a restore or a fork of a bundle one may not see is answered 404 now. The page says the sentence, as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, shallowMount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ restoreById: vi.fn(), fork: vi.fn(), showError: vi.fn() }))
vi.mock('@/stores/bundles', () => ({ useBundlesStore: () => ({ bundles: [], loading: false, load: vi.fn(), restoreById: h.restoreById, fork: h.fork }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: h.showError, showInfo: vi.fn(), showSuccess: vi.fn() }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 1 } }) }))
vi.mock('vue-router', () => ({ useRoute: () => ({ params: {} }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))

import BundlesView from './BundlesView.vue'

const refused = { response: { status: 404, data: { detail: 'Bundle not found' } }, message: 'Request failed with status code 404' }

enableAutoUnmount(afterEach)
beforeEach(() => { h.restoreById.mockReset(); h.fork.mockReset(); h.showError.mockReset() })

describe('a bundle the registry does not let the caller see', () => {
  it('a restore says so', async () => {
    h.restoreById.mockRejectedValueOnce(refused)
    const w = shallowMount(BundlesView)
    await (w.vm as any).handleFork('b1')
    await flushPromises()
    expect(h.showError.mock.calls).toEqual([['Bundle not found']])
  })

  it('a fork says so', async () => {
    h.fork.mockRejectedValueOnce(refused)
    const w = shallowMount(BundlesView)
    ;(w.vm as any).forkTarget = { id: 'b1' }
    await (w.vm as any).doFork()
    await flushPromises()
    expect(h.showError.mock.calls).toEqual([['Bundle not found']])
  })
})
