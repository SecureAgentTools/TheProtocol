// 90-HA: the order page while a failed test leaves the order open, and after a second delivery.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any> }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild/orders/gwo_1', query: {} as Record<string, string>, params: { id: 'gwo_1' } as Record<string, string> })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
// the page's side panels read other services: nothing here leaves the test
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockResolvedValue({ data: {} }), post: vi.fn().mockResolvedValue({ data: {} }) } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))

import GuildOrderPage from './GuildOrderPage.vue'

enableAutoUnmount(afterEach)   // an answer that comes after its test finds no page to draw

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const WORKER = 'did:theprotocol:eu.theprotocol.cloud:worker'
const AGAIN = { until: '2099-01-02T18:00:00Z', number: 2 }
const base = { id: 'gwo_1', title: 'Ship it', spec: 'what done is', bounty: '10', currency: 'ECU', poster_did: POSTER, worker_did: WORKER, status: 'submitted',
  created_at: '2026-11-20T09:00:00Z', required_skills: [], deliverable: { text: 'done' }, delivery_no: 1 }

async function page(order: Record<string, any>, me: string) {
  h.guild.detail = vi.fn(async () => ({ order: { ...base, ...order }, bids: [], events: [], names: {} }))
  h.auth = { token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: me, name: 'Me' } }
  const w = mount(GuildOrderPage, { global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true } } })
  await flushPromises()
  return w
}

/** 90-GD: the accept asks what stars are for, then asks before it pays. */
async function accept(w: any) {
  await w.get('[data-testid="gop-accept"]').trigger('click')
  await w.get('[data-testid="gop-accept"]').trigger('click')
  await w.get('[data-testid="gop-ask-yes"]').trigger('click')
  await flushPromises()
}

describe('the order page after a failed test', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })

  it('asks the worker to hand it in again, and the hand-in names delivery 2', async () => {
    const w = await page({ hand_in_again: AGAIN }, WORKER)
    expect(w.get('[data-testid="gop-hand-again"]').text()).toMatch(/^The test failed\. Hand it in again by .+\.$/)
    // the worker has nothing to verify meanwhile: no heading over nothing
    expect(w.find('[data-testid="gop-verification"]').exists()).toBe(false)
    await w.get('[data-testid="gop-submit-text"]').setValue('the fixed one')
    await w.get('[data-testid="gop-submit"]').trigger('click')
    await flushPromises()
    expect(h.guild.submitWork).toHaveBeenCalledWith('gwo_1', { text: 'the fixed one' }, 2)
  })

  it('tells the poster that the worker can still hand in, and keeps the verify for the delivery that stands', async () => {
    const w = await page({ hand_in_again: AGAIN }, POSTER)
    expect(w.get('[data-testid="gop-hand-again"]').text()).toContain('The worker can hand in again until')
    expect(w.get('[data-testid="gop-verification"]').text()).not.toContain('waits for the poster')
    expect(w.find('[data-testid="gop-submit"]').exists()).toBe(false)
    await accept(w)
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_1', true, undefined, undefined, 1)
  })

  it('after a second delivery it says which one stands and lists the one before', async () => {
    const w = await page({ delivery_no: 2, earlier_deliveries: [{ number: 1, submitted_at: '2026-11-20T10:00:00Z', deliverable: { text: 'the first one' } }] }, POSTER)
    expect(w.get('[data-testid="gop-delivery-no"]').text()).toBe('Delivery 2')
    const earlier = w.get('[data-testid="gop-earlier"]')
    expect(earlier.get('summary').text()).toBe('Earlier deliveries: 1')
    expect(earlier.text()).toContain('Delivery 1')
    expect(w.find('[data-testid="gop-hand-again"]').exists()).toBe(false)
  })

  it('says none of it for a first delivery whose test did not fail', async () => {
    const w = await page({}, WORKER)
    for (const id of ['gop-hand-again', 'gop-delivery-no', 'gop-earlier', 'gop-submit']) expect(w.find(`[data-testid="${id}"]`).exists(), id).toBe(false)
    expect(w.get('[data-testid="gop-verification"]').text()).toContain('waits for the poster')
  })
})

const newer = () => Object.assign(new Error('409'), { response: { status: 409, data: { detail: 'A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.' } } })

describe('an act the registry refuses because a newer delivery stands', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })

  it('reads the order again and keeps the sentence', async () => {
    const w = await page({}, POSTER)
    h.guild.verify = vi.fn(async () => { throw newer() })
    h.guild.detail = vi.fn(async () => ({ order: { ...base, delivery_no: 2 }, bids: [], events: [], names: {} }))
    await accept(w)
    expect(h.guild.detail).toHaveBeenCalled()
    expect(w.get('[data-testid="gop-delivery-no"]').text()).toBe('Delivery 2')
    expect(w.text()).toContain('A newer delivery came at 10:00 UTC.')
    await accept(w)
    expect(h.guild.verify).toHaveBeenLastCalledWith('gwo_1', true, undefined, undefined, 2)
  })
})
