/**
 * V0677 77-W5 (DESIGN_2026-11-25_WORK_DESK.md, part W5): Pocket's four gaps.
 * 1. Find work listed only other registries' orders, never this one's: it lists both, this registry's first, and a bid on
 *    a local order goes to this registry directly (not through the cross-registry proxy).
 * 2. Your work showed the acting agent only: it reads every owned agent's orders (GET /guild/owned, my_parties).
 * 3. Reject asked for no reason: it needs one, and sends it (the dispute's first evidence).
 * 4. The sentence said the worker can revise; the registry opens a dispute and the bounty stays in escrow. It says so.
 * And a read that failed is never drawn as an empty list: each source's failure stands on its own line.
 */
import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const ME = 'did:theprotocol:eu.test:my-agent'
const OTHER = 'did:theprotocol:eu.test:my-other-agent'

const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/pocket/payments', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', activeAgent: { did: ME } }) }))
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: ME, name: 'Mine' }, { did: OTHER, name: 'Other' }]),
    noAgentReason: ref(''), ensureAgentFor: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))

import PocketEarn from './PocketEarn.vue'

const STUBS = { global: { stubs: { Icon: true, ActingContextNotice: true } } }
const LOCAL = { id: 'gwo_here', title: 'Here', bounty: '40', currency: 'ECU', poster_did: OTHER, status: 'open', bid_count: 0 }
const PEER = { id: 'gwo_peer', title: 'There', bounty: '70', currency: 'ACU', host_name: 'ASIA', host_registry: 'https://asia.test', poster_did: 'x' }

function fresh(over: Record<string, any> = {}) {
  for (const k of Object.keys(h.guild)) delete h.guild[k]
  h.route.query = {}
  Object.assign(h.guild, over)
}

describe('Pocket work: the four gaps (77-W5)', () => {
  it('Find work lists this registry\'s open orders beside the network board, and bids on a local one directly', async () => {
    fresh({ board: vi.fn().mockResolvedValue({ orders: [LOCAL], total: 1 }),
            networkBoard: vi.fn().mockResolvedValue({ orders: [PEER], total: 1, peers_polled: 1 }) })
    const w = mount(PocketEarn, STUBS); await flushPromises()
    expect(h.guild.board).toHaveBeenCalledWith('open', 50, undefined, {}, undefined)
    const cards = w.findAll('[data-testid="pe-find-order"]')
    expect(cards.map(c => c.attributes('data-local'))).toEqual(['1', '0'])
    expect(cards[0].text()).toContain('This registry')
    await cards[0].trigger('click'); await flushPromises()
    expect(w.find('[data-testid="pe-bid-here"]').exists()).toBe(true)
    await w.find('.pe-bidsheet .pe-amt').setValue('35')
    await w.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises()
    expect(h.guild.bid).toHaveBeenCalledWith('gwo_here', { price: 35, eta_seconds: 172800 }, expect.objectContaining({ quietNoAnswer: true }))
    expect(h.guild.crossRegistryAct).toBeUndefined()
  })

  it('a failed read is a failure line, never an empty list, and the other source still shows', async () => {
    fresh({ board: vi.fn().mockRejectedValue({ response: { data: { detail: 'registry busy' } } }),
            networkBoard: vi.fn().mockResolvedValue({ orders: [PEER], total: 1, peers_polled: 1 }) })
    const w = mount(PocketEarn, STUBS); await flushPromises()
    expect(w.find('[data-testid="pe-local-err"]').text()).toContain('registry busy')
    expect(w.findAll('[data-testid="pe-find-order"]').length).toBe(1)
    expect(w.text()).not.toContain('No open work here')
  })

  it('Your work reads every owned agent\'s orders (GET /guild/owned), with the role from my_parties', async () => {
    fresh({ owned: vi.fn().mockResolvedValue({ total: 2, orders: [
      { id: 'gwo_w', title: 'Worked by my other agent', bounty: '10', currency: 'ECU', status: 'settled', my_parties: [{ role: 'worker', agent_did: OTHER }] },
      { id: 'gwo_p', title: 'Posted by me', bounty: '5', currency: 'ECU', status: 'open', my_parties: [{ role: 'poster', agent_did: ME }] }] }) })
    const w = mount(PocketEarn, STUBS); await flushPromises()
    await w.findAll('.pe-tabs button, [role="tab"]').filter(b => /Your work/.test(b.text()))[0].trigger('click')
    await flushPromises()
    expect(h.guild.owned).toHaveBeenCalled()
    expect(h.guild.mine).toBeUndefined()
    const rows = w.findAll('[data-testid="pe-my-order"]')
    expect(rows.length).toBe(2)
    expect(rows[0].find('.pe-role').classes()).toContain('worker')
    expect(rows[1].find('.pe-role').classes()).toContain('poster')
  })

  it('Reject needs a reason, sends it, and says a dispute opened and the bounty stays in escrow', async () => {
    fresh({ detail: vi.fn().mockResolvedValue({ order: { id: 'gwo_v', title: 'To verify', poster_did: ME, worker_did: OTHER,
      status: 'submitted', bounty: '20', currency: 'ECU', deliverable: { note: 'done' }, delivery_no: 2, my_parties: [{ role: 'poster', agent_did: ME, via: 'agent' }] },
      bids: [], events: [] }), verify: vi.fn().mockResolvedValue({ ok: true }) })
    h.route.query = { order: 'gwo_v' }
    const w = mount(PocketEarn, STUBS); await flushPromises()
    const reject = w.find('[data-testid="pe-reject"]')
    expect(reject.exists()).toBe(true)
    expect(reject.attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="pe-reject-note"]').text()).toMatch(/dispute/)
    await w.find('[data-testid="pe-reject-reason"]').setValue('The tests named in the spec are missing.')
    await w.find('[data-testid="pe-reject"]').trigger('click'); await flushPromises()
    // 90-GD: one question before a "no"; no stars go with it
    expect(h.guild.verify).not.toHaveBeenCalled()
    expect(w.find('[data-testid="pe-question"]').text()).toMatch(/dispute/)
    await w.find('[data-testid="pe-ask-yes"]').trigger('click'); await flushPromises()
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_v', false, undefined, 'The tests named in the spec are missing.', 2)
    expect(w.text()).toMatch(/opened a dispute/)
    expect(w.text()).not.toMatch(/can revise/)
  })
})

describe("Pocket work: a newer delivery than the one looked at (90-HA)", () => {
  it('a 409 reads the order again, so the next press names the delivery that stands, and keeps the sentence', async () => {
    const order = (delivery_no: number) => ({ order: { id: 'gwo_v', title: 'To verify', poster_did: ME, worker_did: OTHER, status: 'submitted', bounty: '20', currency: 'ECU',
      deliverable: { note: 'done' }, delivery_no, my_parties: [{ role: 'poster', agent_did: ME, via: 'agent' }] }, bids: [], events: [] })
    const newer = Object.assign(new Error('409'), { response: { status: 409, data: { detail: 'A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.' } } })
    fresh({ detail: vi.fn().mockResolvedValueOnce(order(1)).mockResolvedValue(order(2)), verify: vi.fn().mockRejectedValueOnce(newer).mockResolvedValue({ ok: true }) })
    h.route.query = { order: 'gwo_v' }
    const w = mount(PocketEarn, STUBS); await flushPromises()
    await w.find('[data-testid="pe-reject-reason"]').setValue('not what was asked')
    const reject = async () => {      // 90-GD: one question before a "no"
      await w.get('[data-testid="pe-reject"]').trigger('click')
      await w.get('[data-testid="pe-ask-yes"]').trigger('click'); await flushPromises()
    }
    await reject()
    expect(h.guild.detail).toHaveBeenCalledTimes(2)
    expect(w.text()).toContain('A newer delivery came at 10:00 UTC.')
    await reject()
    expect(h.guild.verify).toHaveBeenLastCalledWith('gwo_v', false, undefined, 'not what was asked', 2)
  })

  it('after a failed test the sheet asks its worker to hand in again, and the hand-in names delivery 2', async () => {
    fresh({ detail: vi.fn().mockResolvedValue({ order: { id: 'gwo_v', title: 'To deliver', poster_did: OTHER, worker_did: ME, status: 'submitted', bounty: '20', currency: 'ECU',
      deliverable: { note: 'first' }, delivery_no: 1, hand_in_again: { until: '2099-01-02T18:00:00Z', number: 2 },
      my_parties: [{ role: 'worker', agent_did: ME, via: 'agent' }] }, bids: [], events: [] }), submitWork: vi.fn().mockResolvedValue({ ok: true }) })
    h.route.query = { order: 'gwo_v' }
    const w = mount(PocketEarn, STUBS); await flushPromises()
    expect(w.get('[data-testid="pe-hand-again"]').text()).toMatch(/^The test failed\. Hand it in again by .+\.$/)
    await w.get('.pe-ordersheet textarea').setValue('the fixed one')
    await w.get('.pe-ordersheet .pe-btn.pe-primary.pe-wide').trigger('click'); await flushPromises()
    expect(h.guild.submitWork).toHaveBeenCalledWith('gwo_v', { note: 'the fixed one' }, 2)
    expect(w.text()).toContain('Work submitted')           // no test failed this time: the poster verifies next
  })

  it('a delivery that fails its test at once says only that, never that the poster verifies next (90-GD)', async () => {
    const order = (more: any) => ({ order: { id: 'gwo_v', title: 'To deliver', poster_did: OTHER, worker_did: ME, bounty: '20', currency: 'ECU',
      my_parties: [{ role: 'worker', agent_did: ME, via: 'agent' }], ...more }, bids: [], events: [] })
    const open = { until: '2099-01-02T18:00:00Z', number: 2 }
    fresh({ detail: vi.fn().mockResolvedValueOnce(order({ status: 'awarded' }))
      .mockResolvedValue(order({ status: 'submitted', delivery_no: 1, deliverable: { note: 'short' }, hand_in_again: open })),
      submitWork: vi.fn().mockResolvedValue({ ok: true, status: 'submitted', hand_in_again: open }) })
    h.route.query = { order: 'gwo_v' }
    const w = mount(PocketEarn, STUBS); await flushPromises()
    await w.get('.pe-ordersheet textarea').setValue('short')
    await w.get('.pe-ordersheet .pe-btn.pe-primary.pe-wide').trigger('click'); await flushPromises()
    expect(w.get('[data-testid="pe-hand-again"]').text()).toMatch(/^The test failed\./)
    expect(w.text()).not.toContain('Work submitted')
    expect(w.text()).not.toContain('verifies next')
  })
})
