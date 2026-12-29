/**
 * V0677 77-A6 (order gwo_6d3fa0333a4819650fe65a3f): the order page shows the order's agreed test (77-A1's read) and where it stands
 * on the delivery standing, and its poster may name one while the order is open and has no bid. RED before: no such section.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any>, acc: {} as Record<string, any> }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild/orders/gwo_1', query: {}, params: { id: 'gwo_1' } })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: new Proxy({}, { get: (_t, k: string) => (h.acc[k] ??= vi.fn().mockResolvedValue({})) }) }))

import GuildOrderPage from './GuildOrderPage.vue'

enableAutoUnmount(afterEach)   // an answer that comes after its test finds no page to draw

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const WORKER = 'did:theprotocol:eu.theprotocol.cloud:worker'
const D1 = 'sha256:' + '1'.repeat(64)
const SCHEMA = { type: 'theprotocol.acceptance/1', kind: 'schema', params: { schema: { type: 'object' } }, checker: { kind: 'registry' },
  verdict_within_hours: 24 }
const base = { id: 'gwo_1', title: 'Ship it', spec: 'x', bounty: '10', currency: 'ECU', poster_did: POSTER, created_at: '2026-11-20T09:00:00Z' }
const opts = { global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true } } }

async function page(order: any, test: { served: boolean; read: any }, me: string, bids: any[] = []) {
  h.guild.detail = vi.fn(async () => ({ order, bids, events: [], names: {} }))
  h.acc.read = vi.fn(async () => test)
  h.acc.agree = vi.fn(async () => ({ ok: true }))
  h.auth = { token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent', activeAgent: { did: me, name: 'Me' } }
  const w = mount(GuildOrderPage, opts)
  await flushPromises()
  return w
}

describe('the order page\'s agreed test', () => {
  beforeEach(() => { h.guild = {}; h.acc = {} })

  it('a failed verdict on the delivery standing: the test, its state, the sentence that it cannot be accepted, and its reason', async () => {
    const w = await page({ ...base, status: 'submitted', worker_did: WORKER }, { served: true, read: { mode: 'on', agreement: { agreement: SCHEMA },
      verdicts: [{ verdict: { outcome: 'failed', delivery_digest: D1, reason: 'the delivery does not validate: $.uri is required' } }],
      delivery: { status: 'submitted', digest: D1 } } }, POSTER)
    expect(h.acc.read).toHaveBeenCalledWith('gwo_1')
    const sec = w.get('[data-testid="agreed-test"]')
    expect(sec.attributes('data-state')).toBe('failed')
    expect(w.get('[data-testid="agreed-test-sentence"]').text()).toContain('cannot be accepted')
    expect(w.get('[data-testid="agreed-test-reason"]').text()).toContain('$.uri is required')
    expect(w.find('[data-testid="gop-name-test"]').exists()).toBe(false)
  })

  it('a passed verdict reads passed; then the poster accepts as before', async () => {
    const w = await page({ ...base, status: 'submitted', worker_did: WORKER }, { served: true, read: { mode: 'on', agreement: { agreement: SCHEMA },
      verdicts: [{ verdict: { outcome: 'passed', delivery_digest: D1 } }], delivery: { status: 'submitted', digest: D1 } } }, POSTER)
    expect(w.get('[data-testid="agreed-test"]').attributes('data-state')).toBe('passed')
  })

  it('the poster of an open order with no bid names a test; the agreement sent is the form\'s', async () => {
    const w = await page({ ...base, status: 'open' }, { served: true, read: null }, POSTER)
    expect(w.find('[data-testid="gop-name-test"]').exists()).toBe(true)
    const send = w.get('[data-testid="gop-name-test-send"]')
    expect(send.attributes('disabled')).toBeDefined()                       // no kind chosen: nothing to send
    await w.get('[data-testid="acceptance-kind"]').setValue('schema')
    await w.get('[data-testid="acceptance-schema"]').setValue('{"type": "object", "required": ["uri"]}')
    await flushPromises()
    expect(w.get('[data-testid="gop-name-test-send"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-testid="gop-name-test-send"]').trigger('click')
    await flushPromises()
    expect(h.acc.agree).toHaveBeenCalledWith('gwo_1', expect.objectContaining({ kind: 'schema', checker: { kind: 'registry' },
      params: { schema: { type: 'object', required: ['uri'] } } }))
  })

  it('no form once a bid came, for anyone but the poster, or where agreed tests are off', async () => {
    const bid = [{ id: 7, bidder_did: WORKER, price: '4', status: 'open', created_at: '' }]
    expect((await page({ ...base, status: 'open' }, { served: true, read: null }, POSTER, bid)).find('[data-testid="gop-test"]').exists()).toBe(false)
    expect((await page({ ...base, status: 'open' }, { served: true, read: null }, WORKER)).find('[data-testid="gop-test"]').exists()).toBe(false)
    expect((await page({ ...base, status: 'open' }, { served: false, read: null }, POSTER)).find('[data-testid="gop-test"]').exists()).toBe(false)
  })

  // 77-A3c (the lead, work room seq 2766): a page with no test section reads as an order with no test, and the poster may accept on
  // that, so a read that fails says so in the section, with a retry; the order shows as it is
  it('a read that fails shows the order as it is and says its test could not be read', async () => {
    h.guild.detail = vi.fn(async () => ({ order: { ...base, status: 'open' }, bids: [], events: [], names: {} }))
    h.acc.read = vi.fn(async () => { throw new Error('down') })
    h.auth = { token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent', activeAgent: { did: POSTER, name: 'Me' } }
    const w = mount(GuildOrderPage, opts)
    await flushPromises()
    expect(w.find('[data-testid="gop-title"]').exists()).toBe(true)
    expect(w.find('[data-testid="gop-test"]').exists()).toBe(true)
    expect(w.find('[data-testid="gop-test-failed"]').exists()).toBe(true)
    expect(w.find('[data-testid="gop-name-test"]').exists()).toBe(false)   // never offered to name a test it could not read
  })
})
