/**
 * V0691: an open order page reads again (a bid that arrives shows without a press): on a timer while the work is not ended, when the tab
 * is looked at again, and when its address is opened again. It blanks nothing, keeps what is typed and a question that stands open, and a
 * reading that fails leaves what is shown.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any> }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ name: 'guild-order', fullPath: '/guild/orders/gwo_1', query: {} as Record<string, string>, params: { id: 'gwo_1' } as Record<string, string> })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
// no agreed test: its read answers at once, as every read here does
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { read: vi.fn(async () => ({ read: null, served: false })), agree: vi.fn() } }))

import GuildOrderPage from './GuildOrderPage.vue'
import { READ_AGAIN_MS } from '@/composables/useReadAgain'

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const A = 'did:theprotocol:eu.theprotocol.cloud:ada'
const order = { id: 'gwo_1', title: 'Ship it', spec: 'what done is', bounty: '70', currency: 'SBXA', poster_did: POSTER, status: 'open',
  created_at: '2026-11-20T09:00:00Z', deadline: '2026-11-29T12:00:00Z', required_skills: [] }
const bid = { id: 1, bidder_did: A, price: '60', eta_seconds: 172800, reputation: 700, status: 'open', pitch: 'words', created_at: '2026-11-20T10:00:00Z' }
const answer = (bids: any[] = [], more: Record<string, any> = {}) => ({ events: [], names: { [A]: 'Ada' }, records: {}, bids, order: { ...order, ...more } })

let now: any
async function page(me: string = POSTER) {
  h.guild.detail = vi.fn(async () => now)
  h.auth = { token: 'tok', isAuthenticated: true, agentToken: 'agent-tok', activeAgent: { did: me, name: 'Me' } }
  const w = mount(GuildOrderPage, { attachTo: document.body, global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true, AgreedTest: true } } })
  await flushPromises()
  return w
}
const at = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const later = async () => { await vi.advanceTimersByTimeAsync(READ_AGAIN_MS); await flushPromises() }

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  h.guild = {}
  h.route.query = {}
  h.route.params = { id: 'gwo_1' }
  h.route.fullPath = '/guild/orders/gwo_1'
  now = answer()
})
afterEach(() => { vi.useRealTimers() })

describe('an open order page', () => {
  it('shows a bid that arrives, without a press and without blinking', async () => {
    const w = await page()
    expect(at(w, 'gop-nobids-mine').exists()).toBe(true)
    now = answer([bid])
    await vi.advanceTimersByTimeAsync(READ_AGAIN_MS)
    expect(at(w, 'gop-loading').exists()).toBe(false)
    await flushPromises()
    expect(at(w, 'gop-choose-line').exists()).toBe(true)
    w.unmount()
  })

  it('leaves a typed price and a standing question as they are', async () => {
    const w = await page(A)
    await at(w, 'gop-bid-price').setValue('55')
    now = answer([], { title: 'Ship it soon' })
    await later()
    expect(at(w, 'gop-title').text()).toBe('Ship it soon')
    expect((at(w, 'gop-bid-price').element as HTMLInputElement).value).toBe('55')
    w.unmount()

    now = answer()
    const own = await page()
    await at(own, 'gop-cancel').trigger('click')
    expect(at(own, 'gop-ask').exists()).toBe(true)
    now = answer([bid])
    await later()
    expect(at(own, 'gop-ask').exists()).toBe(true)
    own.unmount()
  })

  it('reads again when its address is opened again, with another query or none', async () => {
    h.route.query = { posted: '1' }
    h.route.fullPath = '/guild/orders/gwo_1?posted=1'
    const w = await page()
    now = answer([bid])
    h.route.query = {}
    h.route.fullPath = '/guild/orders/gwo_1'
    await flushPromises()
    expect(h.guild.detail).toHaveBeenCalledTimes(2)
    expect(at(w, 'gop-choose-line').exists()).toBe(true)
    w.unmount()
  })

  it('keeps what is shown when a reading fails, and tries again', async () => {
    const w = await page()
    h.guild.detail.mockRejectedValueOnce(new Error('gone for a moment'))
    now = answer([bid])
    await later()
    expect(at(w, 'gop-title').text()).toBe('Ship it')
    expect(at(w, 'gop-failed').exists()).toBe(false)
    await later()
    expect(at(w, 'gop-choose-line').exists()).toBe(true)
    w.unmount()
  })

  it('does not read ended work on a timer, and does when the tab is looked at again', async () => {
    now = answer([], { status: 'settled' })
    const w = await page()
    await later()
    await later()
    expect(h.guild.detail).toHaveBeenCalledTimes(1)
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(h.guild.detail).toHaveBeenCalledTimes(2)
    w.unmount()
  })
})
