// 90-HA: an organization's handed-in order whose test failed says so above the acts, as the desk's pane does.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ read: null as any }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }), useRoute: () => ({ path: '/', query: {}, params: {} }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok', user: { id: 6 }, isAdmin: false }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/guild', () => ({ guildApi: { detail: vi.fn(async () => h.read) } }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: {} }))
vi.mock('@/services/api/chat', () => ({ chatApi: {} }))

import OrgWorkOrderDetail from './OrgWorkOrderDetail.vue'

const UNTIL = '2027-01-02T12:00:00+00:00'
async function shown(over: Record<string, unknown>, canManage = true) {
  h.read = { order: { id: 'gwo_a', title: 'Harbour map', status: 'submitted', bounty: '100', currency: 'ECU', worker_did: 'did:x:worker',
    deliverable: { text: 'done' }, delivery_no: 1, ...over }, bids: [], events: [], names: {} }
  const w = mount(OrgWorkOrderDetail, { props: { orgId: 'o1', order: h.read.order, canManage },
    global: { stubs: { Icon: true, DeliveryFields: true, ReadFailedNotice: true, OtherNetworkWork: true, RouterLink: true } } })
  await flushPromises()
  return w
}

describe("an organization's order after a failed test", () => {
  beforeEach(() => { h.read = null })

  it('says until when the worker can hand in again, above the acts', async () => {
    const w = await shown({ hand_in_again: { until: UNTIL, number: 2 } })
    const line = w.get('[data-testid="owo-hand-again"]')
    expect(line.text()).toContain('The test failed. The worker can hand in again until')
    expect(line.element.compareDocumentPosition(w.get('[data-testid="owo-accept"]').element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    w.unmount()
  })

  it('a member who cannot act reads it too', async () => {
    const w = await shown({ hand_in_again: { until: UNTIL, number: 2 } }, false)
    expect(w.find('[data-testid="owo-hand-again"]').exists()).toBe(true)
    w.unmount()
  })

  it('control: an order with no failed test has no such line', async () => {
    const w = await shown({})
    expect(w.find('[data-testid="owo-hand-again"]').exists()).toBe(false)
    w.unmount()
  })
})
