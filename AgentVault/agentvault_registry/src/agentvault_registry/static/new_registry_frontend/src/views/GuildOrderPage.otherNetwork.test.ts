/**
 * V0687 87-TG: the order page when the worker is on another network. Every answer is the registry's own, recorded (otherNetwork.fixture.ts).
 */
import { beforeEach, describe, expect, it, vi, afterEach } from 'vitest'
import { flushPromises, mount, enableAutoUnmount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ path: '/guild/orders/gwo_1', query: {}, params: { id: 'gwo_1' } })
  return { useRoute: () => route, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', async () => {
  const { POSTER } = await import('@/services/guild/otherNetwork.fixture')
  return { useAuthStore: () => ({ token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: POSTER, name: 'Me' } }) }
})
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
// 90-HA: a refused act reads the order again, its agreed test included: nothing here leaves the test
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockResolvedValue({ data: {} }), post: vi.fn().mockResolvedValue({ data: {} }) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))

import GuildOrderPage from './GuildOrderPage.vue'

enableAutoUnmount(afterEach)   // an answer that comes after its test finds no page to draw
import { ACCEPT_REFUSED, DISPUTE_PAID, DISPUTE_RETURNED, OPEN, PAID, RETURNED, SUBMITTED, WAITS } from '@/services/guild/otherNetwork.fixture'

const THERE = 'on another network (partner.example.net)'
/** the poster reads what was handed in */
const asPoster = (read: any) => ({ ...read, order: { ...read.order, deliverable: { text: 'done' }, deliverable_withheld: undefined } })
async function page(read: any) {
  h.guild.detail = vi.fn(async () => read)
  const w = mount(GuildOrderPage, { global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true, AgreedTest: true } } })
  await flushPromises()
  const get = (id: string) => w.get(`[data-testid="${id}"]`)
  return { w, get, has: (id: string) => w.find(`[data-testid="${id}"]`).exists() }
}

describe('the order page with a worker on another network', () => {
  beforeEach(() => { h.guild = {} })

  it('open: each bid names its network, and can be awarded like any other', async () => {
    const { get, has } = await page(OPEN)
    const rows = get('gop-bids').findAll('.bss-row')
    expect(rows.map((b) => b.text().includes(`did:theprotocol…payee, ${THERE}`) || b.text().includes(`did:theprotocol…other, ${THERE}`))).toEqual([true, true])
    expect(has('bss-choose-1') && has('bss-choose-2')).toBe(true)
    expect(has('other-network-pay') || has('other-network-waits')).toBe(false)
  })

  it('delivered: the worker and the awarded bid name the network, the payment is explained, and the poster accepts', async () => {
    const { get, has } = await page(asPoster(SUBMITTED))
    expect(get('gop-worker').text()).toContain(`did:theprotocol…payee, ${THERE}`)
    expect(get('gop-awarded-bid').text()).toContain(THERE)
    expect(get('other-network-pay').text()).toContain('5.25 BCU')
    expect(get('gop-accept').attributes('disabled')).toBeUndefined()
    expect(has('gop-ended-by')).toBe(false)
  })

  it('once nobody can pay it: Accept is closed with the reason, and rejecting stays open', async () => {
    const { get, has } = await page(asPoster(WAITS))
    expect(get('other-network-waits').text()).toContain('An administrator of this registry ends this order: the room kept for it has ended')
    expect(get('gop-accept').attributes('disabled')).toBeDefined()
    expect(get('gop-reject').attributes('disabled')).toBeUndefined()
    expect(has('other-network-pay')).toBe(false)
  })

  it('a refusal of the payment is shown in the registry\'s words', async () => {
    const { get, has } = await page(asPoster(SUBMITTED))
    // 90-GD: an accept without stars says what they are for first, then asks
    const accept = async () => {
      await get('gop-accept').trigger('click')
      if (!has('gop-ask')) await get('gop-accept').trigger('click')
      await get('gop-ask-yes').trigger('click')
    }
    h.guild.verify = vi.fn().mockRejectedValue({ message: 'Request failed with status code 409', response: { status: ACCEPT_REFUSED.status, data: ACCEPT_REFUSED.body } })
    await accept()
    await flushPromises()
    expect(get('gop-act-err').text()).toBe(ACCEPT_REFUSED.body.detail)
    // an object refusal travels as JSON text: its message is shown, not the text
    const detail = JSON.stringify({ error: 'funds_hold_waits', message: 'The funds of the poster are held. Nothing moved.' })
    h.guild.verify = vi.fn().mockRejectedValue({ response: { status: 423, data: { error: { detail, type: 'error' }, status: 423, detail } } })
    await accept()
    await flushPromises()
    expect(get('gop-act-err').text()).toBe('The funds of the poster are held. Nothing moved.')
  })

  it.each([
    ['delivered, and its bounty went back', RETURNED, 'undecided', 'refunded'], ['delivered, and paid', PAID, 'undecided', 'paid'],
    ['disputed, and its bounty went back', DISPUTE_RETURNED, 'undecided', 'refunded'], ['disputed, and paid', DISPUTE_PAID, 'undecided', 'paid'],
  ])('ended by an administrator (%s): nobody judged the work, and the reason is shown', async (_n, read, verification, outcome) => {
    const { get, has } = await page(asPoster(read))
    expect(get('gop-verification').attributes('data-state')).toBe(verification)
    expect(get('gop-verification').text()).toContain('The work was handed in, and the order ended without a decision about it.')
    expect(get('gop-verification').text()).not.toMatch(/accepted the work|A ruling decided/)
    expect(get('gop-ended-by').text()).toBe('An administrator of this registry ended the order: the treaty is over')
    expect(get('gop-money').attributes('data-outcome')).toBe(outcome)
    expect(has('gop-accept') || has('other-network-waits') || has('other-network-pay')).toBe(false)
  })
})
