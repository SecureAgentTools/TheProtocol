// 90-HA: the order page while a failed test leaves the order open, and after a second delivery.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any>, test: null as any }))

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
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { read: vi.fn(async () => ({ served: !!h.test, read: h.test })), agree: vi.fn() } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))

import GuildOrderPage from './GuildOrderPage.vue'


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
  beforeEach(() => { h.guild = {}; h.test = null; h.route.params = { id: 'gwo_1' } })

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
  beforeEach(() => { h.guild = {}; h.test = null; h.route.params = { id: 'gwo_1' } })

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

// 90-GD: the registry would refuse the accept of a delivery that failed its test (GUILD_ACCEPTANCE_MODE on)
const failed = () => ({ mode: 'on', agreement: { agreement: { kind: 'schema', checker: { kind: 'registry' }, verdict_within_hours: 24 } },
  delivery: { status: 'submitted', digest: 'sha256:1' }, verdicts: [{ verdict: { delivery_digest: 'sha256:1', outcome: 'failed' } }] })

describe('the accept of a delivery that failed its test', () => {
  beforeEach(() => { h.guild = {}; h.test = null; h.route.params = { id: 'gwo_1' } })

  it('is not offered: its place says why and until when, once; the reject stays', async () => {
    h.test = failed()
    const w = await page({ hand_in_again: AGAIN, acceptance_kind: 'schema' }, POSTER)
    expect(w.find('[data-testid="gop-accept"]').exists()).toBe(false)
    expect(w.get('[data-testid="gop-test-gate"]').text()).toMatch(/cannot be accepted\. .+ can hand in again until .+\.$/)
    expect(w.find('[data-testid="gop-hand-again"]').exists()).toBe(false)
    expect(w.find('[data-testid="gop-reject"]').exists()).toBe(true)
  })

  it('a refusal that comes anyway is a sentence at the button, not the code', async () => {
    const w = await page({}, POSTER)
    h.guild.verify = vi.fn(async () => { throw Object.assign(new Error('409'), { response: { status: 409, data: { detail: 'acceptance_verdict_failed: the agreed test (schema) failed on this delivery' } } }) })
    await accept(w)
    expect(w.get('[data-testid="gop-refused"]').text()).toBe('Nothing was paid: this delivery failed its agreed test.')
    expect(w.text()).not.toContain('acceptance_verdict_failed')
  })
})

// 90-GD: the answer to a pay press got lost
const noAnswer = () => Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })

describe('a payment whose answer got lost', () => {
  beforeEach(() => { h.guild = {}; h.test = null; h.route.params = { id: 'gwo_1' } })

  it('says it is not known, offers to read again in the place of the pay button, until a read says it', async () => {
    const w = await page({}, POSTER)
    h.guild.verify = vi.fn(async () => { throw noAnswer() })
    h.guild.detail = vi.fn(async () => { throw noAnswer() })
    await accept(w)
    expect(w.get('[data-testid="gop-lost"]').text()).toContain('The answer got lost. Whether it is paid is not known yet.')
    for (const id of ['gop-accept', 'gop-reject', 'gop-act-err']) expect(w.find(`[data-testid="${id}"]`).exists(), id).toBe(false)
    h.guild.detail = vi.fn(async () => ({ order: { ...base, status: 'settled' }, bids: [], events: [], names: {} }))
    await w.get('[data-testid="gop-read-again"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="gop-lost"]').exists()).toBe(false)
    expect(w.find('[data-testid="gop-accept"]').exists()).toBe(false)
  })

  it('keeps saying it while the order is still settling', async () => {
    const w = await page({}, POSTER)
    h.guild.verify = vi.fn(async () => { throw noAnswer() })
    h.guild.detail = vi.fn(async () => ({ order: { ...base, status: 'settling' }, bids: [], events: [], names: {} }))
    await accept(w)
    expect(w.find('[data-testid="gop-lost"]').exists()).toBe(true)
  })

  it('a read that still shows it waiting brings the pay button back', async () => {
    const w = await page({}, POSTER)
    h.guild.verify = vi.fn(async () => { throw Object.assign(new Error('502'), { response: { status: 502, data: {} } }) })
    await accept(w)
    expect(w.find('[data-testid="gop-lost"]').exists()).toBe(false)
    expect(w.find('[data-testid="gop-accept"]').exists()).toBe(true)
  })

  it('a refusal is no lost answer', async () => {
    const w = await page({}, POSTER)
    h.guild.verify = vi.fn(async () => { throw Object.assign(new Error('400'), { response: { status: 400, data: { detail: 'No' } } }) })
    await accept(w)
    expect(w.find('[data-testid="gop-lost"]').exists()).toBe(false)
    expect(w.get('[data-testid="gop-act-err"]').text()).toContain('No')
  })
})

