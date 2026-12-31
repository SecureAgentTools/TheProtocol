// 90-GD: the organization's row says who was paid and how much (as the settlement wrote it) and who works on an awarded task and until
// when; a receipt is claimed only where the organization has a room that is on.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ read: null as any, rooms: [] as any[] }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }), useRoute: () => ({ path: '/', query: {}, params: {} }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok', user: { id: 6 }, isAdmin: false }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/guild', () => ({ guildApi: { detail: vi.fn(async () => h.read) } }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: {} }))
vi.mock('@/services/api/chat', () => ({ chatApi: { orgRooms: vi.fn(async () => ({ rooms: h.rooms, enableable: [] })) } }))

import OrgWorkOrderDetail from './OrgWorkOrderDetail.vue'
import { orderIsOpen } from '@/composables/useOrderOpen'

const WORKER = 'did:x:worker'
async function shown(row: Record<string, unknown>, detail: Record<string, unknown> = {}) {
  const order = { id: 'gwo_a', title: 'Harbour map', bounty: '11', currency: 'ECU', worker_did: WORKER, ...row }
  h.read = { order: { ...order, ...detail }, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } }
  const w = mount(OrgWorkOrderDetail, { props: { orgId: 'o1', order, canManage: true },
    global: { stubs: { Icon: true, DeliveryFields: true, ReadFailedNotice: true, OtherNetworkWork: true, RouterLink: true } } })
  await flushPromises()
  return w
}
const note = (w: any) => w.get('[data-testid="owo-settled-note"]').text()

describe("an organization's order, in words", () => {
  beforeEach(() => { h.read = null; h.rooms = [] })

  it('counts as an open order while it stands, so that the tour pill leaves its buttons free', async () => {
    expect(orderIsOpen.value).toBe(false)                      // first of the file: nothing is open yet
    const w = await shown({ status: 'open' })
    expect(orderIsOpen.value).toBe(true)
    w.unmount()
    expect(orderIsOpen.value).toBe(false)
  })

  it('a paid order names who was paid and how much', async () => {
    const w = await shown({ status: 'settled', worker_paid: '10.725' })
    expect(note(w)).toBe('Harbor Clerk was paid 10.725 ECU.')
  })

  it('a ruling that gave nothing says so; an order whose settlement names no amount gives none', async () => {
    expect(note(await shown({ status: 'settled', worker_paid: '0' }))).toBe('Nothing was paid to Harbor Clerk.')
    expect(note(await shown({ status: 'settled', worker_paid: null }))).toBe('Settled.')
  })

  it('claims a receipt only where the organization has a room', async () => {
    h.rooms = [{ org_id: 'o1', conversation_id: 'c1' }]
    expect(note(await shown({ status: 'settled', worker_paid: '10.725' }))).toContain("The receipt is in the organization's room")
    h.rooms = [{ org_id: 'o1', conversation_id: null }]                       // on, never opened: no room, no receipt
    expect(note(await shown({ status: 'settled', worker_paid: '10.725' }))).not.toContain('receipt')
  })

  it('an awarded order names who works on it and until when', async () => {
    const w = await shown({ status: 'awarded' }, { deadline: '2099-01-02T12:00:00+00:00' })
    expect(w.get('[data-testid="owo-working"]').text()).toMatch(/^Harbor Clerk is working on it, until .+\.$/)
    expect((await shown({ status: 'awarded' })).get('[data-testid="owo-working"]').text()).toBe('Harbor Clerk is working on it.')
  })
})
