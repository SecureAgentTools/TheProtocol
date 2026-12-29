// V0690 90-RM (C12): /dispute in a thread on the desktop lands on the disputes page with the other side in the address.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

const h = vi.hoisted(() => ({ readAll: vi.fn(), queue: vi.fn() }))
vi.mock('@/services/api/disputes', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  disputesApi: { readAll: h.readAll, rulerQueue: h.queue },
}))
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:a' }, isAuthenticated: true,
  user: { id: 1 }, availableAgents: [] }) }))

import Disputes from './Disputes.vue'

const PEER = 'did:theprotocol:eu.test:translator'
const stubs = { Icon: true, DisputeTimeline: true, DisputeAnalytics: true, ReadFailedNotice: true, teleport: true, RouterLink: true }
const Empty = { render: () => null }

async function page(address: string) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/disputes', component: Empty }] })
  await router.push(address)
  const w = mount(Disputes, { global: { stubs, plugins: [router] } })
  await flushPromises()
  return { w, router }
}
const field = (w: any) => w.find('#fd-defendant')

beforeEach(() => {
  setActivePinia(createPinia())
  h.readAll.mockReset().mockResolvedValue({ rows: [], stats: { total_disputes: 0, open_disputes: 0, resolved_disputes: 0, resolution_rate: 0, average_resolution_time: 0, capped: false } })
  h.queue.mockReset().mockResolvedValue({ items: [] })
})

describe('the disputes page, reached from a thread', () => {
  it('opens the filing form with the other side named, then takes it out of the address', async () => {
    const { w, router } = await page(`/disputes?against=${encodeURIComponent(PEER)}`)
    expect((field(w).element as HTMLInputElement).value).toBe(PEER)
    expect(router.currentRoute.value.fullPath).toBe('/disputes')
    w.unmount()
  })

  it('the File button afterwards opens an empty form', async () => {
    const { w } = await page(`/disputes?against=${encodeURIComponent(PEER)}`)
    const modal = w.findComponent({ name: 'FileDisputeModal' })
    modal.vm.$emit('update:modelValue', false)
    await flushPromises()
    await w.find('[data-tour="dsp-file"]').trigger('click')
    await flushPromises()
    expect((field(w).element as HTMLInputElement).value).toBe('')
    w.unmount()
  })

  it('without another side in the address no form opens', async () => {
    const { w } = await page('/disputes')
    expect(field(w).exists()).toBe(false)
    w.unmount()
  })
})
