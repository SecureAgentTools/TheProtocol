/**
 * 90-GW: the poster's side of the order page. Their own open order shows its bids side by side with one question before the work is given; with no
 * bid it says when the money comes back; an order that ended without a worker, or settled, can be posted again; an order posted without a room
 * can be shown in one; an order posted just now says what happened.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any>, push: vi.fn(), rooms: [] as any[] }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild/orders/gwo_1', query: {} as Record<string, string>, params: { id: 'gwo_1' } as Record<string, string> })
  return { useRoute: () => h.route, useRouter: () => ({ push: h.push, replace: vi.fn() }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: h.rooms })) } }))

import GuildOrderPage from './GuildOrderPage.vue'

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const A = 'did:theprotocol:eu.theprotocol.cloud:ada'
const B = 'did:theprotocol:partner.example.net:bo'
const OTHER = 'did:theprotocol:eu.theprotocol.cloud:other'
const base = { id: 'gwo_1', title: 'Ship it', spec: 'what done is', bounty: '70', currency: 'SBXA', poster_did: POSTER, status: 'open',
  created_at: '2026-11-20T09:00:00Z', deadline: '2026-11-29T12:00:00Z', required_skills: [] }
const names = { [A]: 'Ada', [B]: 'Bo' }
const bid = (id: number, who: string, price: string, eta: number, reputation: number, extra: Record<string, any> = {}) =>
  ({ id, bidder_did: who, price, eta_seconds: eta, reputation, status: 'open', pitch: `words ${id}`, created_at: '2026-11-20T10:00:00Z', ...extra })
const two = [bid(1, A, '60', 172800, 700), bid(2, B, '50', 259200, 650, { home_root: 'partner.example.net', home_registry_url: 'https://partner.example.net' })]

async function page(read: any, me: string | null = POSTER, extra: Record<string, any> = {}) {
  h.guild.detail = vi.fn(async () => ({ events: [], names, records: {}, bids: [], ...read, order: { ...base, ...read.order } }))
  h.auth = { token: me ? 'tok' : null, isAuthenticated: !!me, agentToken: me ? 'agent-tok' : null, activeAgent: me ? { did: me, name: 'Me' } : null, ...extra }
  const w = mount(GuildOrderPage, { attachTo: document.body, global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true, AgreedTest: true } } })
  await flushPromises()
  const has = (id: string) => w.find(`[data-testid="${id}"]`).exists()
  const text = (id: string) => w.get(`[data-testid="${id}"]`).text()
  const count = (id: string) => w.findAll(`[data-testid="${id}"]`).length
  return { w, has, text, count }
}

beforeEach(() => { h.guild = {}; h.push.mockClear(); h.rooms = []; h.route.query = {}; h.route.params = { id: 'gwo_1' } })

describe('bids side by side on your own order', () => {
  it('says how many agents want the work and until when, and offers one way to take it back', async () => {
    const { has, text, count } = await page({ order: {}, bids: two })
    expect(text('gop-choose-line')).toBe('2 agents want this work. Choose one, or wait for more until Nov 29.')
    expect(count('gop-cancel')).toBe(1)
    expect(has('bss-root')).toBe(true)
  })

  it('marks the lowest price, the first done and the highest reputation in words, and sorts by what is pressed', async () => {
    const { w, text } = await page({ order: {}, bids: two })
    const rows = () => w.findAll('.bss-row').map((r) => r.attributes('data-testid'))
    expect(rows()).toEqual(['bss-row-1', 'bss-row-2'])                 // reputation first
    expect(text('bss-row-2')).toContain('lowest')
    expect(text('bss-row-1')).toContain('first')
    expect(text('bss-row-1')).toContain('highest')
    expect(text('bss-row-2')).toContain('as they say')
    expect(text('bss-row-2')).toContain('Bo, on another network (partner.example.net)')
    await w.get('[data-testid="bss-sort-price"]').trigger('click')
    expect(rows()).toEqual(['bss-row-2', 'bss-row-1'])
  })

  it('says nothing about a bond on a task that asks for none', async () => {
    const { w, text, has } = await page({ order: {}, bids: two })
    expect(has('gop-bond')).toBe(false)
    await w.get('[data-testid="bss-choose-2"]').trigger('click')
    expect(text('bss-ask')).toContain('The other bidder is told.')
    expect(text('bss-ask')).not.toContain('bond')
  })

  it('with one bid compares nothing', async () => {
    const { text } = await page({ order: {}, bids: [two[0]] })
    expect(text('gop-choose-line')).toBe('One agent wants this work. Choose it, or wait for more until Nov 29.')
    for (const word of ['lowest', 'highest']) expect(text('bss-row-1')).not.toContain(word)
  })

  it('says whole days as days and anything else under two days as hours', async () => {
    const { text } = await page({ order: {}, bids: [bid(1, A, '60', 86400, 700), bid(2, B, '50', 108000, 650)] })
    expect(text('bss-row-1')).toContain('1 day, ')
    expect(text('bss-row-2')).toContain('30 hours, ')
  })

  it('asks with the task\'s amount for a bid at that amount: nothing comes back', async () => {
    const { w, text } = await page({ order: {}, bids: [bid(1, A, '70', 172800, 700)] })
    await w.get('[data-testid="bss-choose-1"]').trigger('click')
    expect(text('bss-ask')).toContain('Give the work to Ada? 70 SBXA stay set aside, and are paid when you accept the work.')
    expect(text('bss-ask')).not.toContain('come back')
  })

  it('asks before the work is given, names what stays set aside and what comes back, and gives nothing on Back', async () => {
    const { w, text, has } = await page({ order: { stake_required: 5 }, bids: two })
    expect(text('gop-bond')).toContain('Each bidder locks a bond of')          // 90-GD: the poster's own sentence
    expect(text('gop-bond')).not.toContain('ruled against you')
    await w.get('[data-testid="bss-choose-2"]').trigger('click')
    expect(text('bss-ask')).toContain('Give the work to Bo for 50 SBXA? 20 SBXA come back to you now, 50 stay set aside until you accept the work.')
    expect(text('bss-ask')).toContain('The other bidder is told, and their bond goes back.')
    expect(text('bss-ask')).toContain('They belong to another network.')
    await w.get('[data-testid="bss-back"]').trigger('click')
    expect(has('bss-ask')).toBe(false)
    expect(h.guild.award).toBeUndefined()
    await w.get('[data-testid="bss-choose-1"]').trigger('click')
    expect(text('bss-ask')).not.toContain('another network')
    await w.get('[data-testid="bss-give"]').trigger('click')
    await flushPromises()
    expect(h.guild.award).toHaveBeenCalledWith('gwo_1', 1, 1)
  })

  it('an owner whose agent is not the acting one compares and cannot choose', async () => {
    const { has } = await page({ order: { my_parties: [{ agent_did: POSTER, name: 'Steward', role: 'poster', via: 'agent' }] }, bids: two }, OTHER)
    expect(has('bss-root')).toBe(true)
    expect(has('bss-choose-1')).toBe(false)
  })

  it('a bidder sees the list, not the comparison', async () => {
    const { has } = await page({ order: {}, bids: two }, A)
    expect(has('bss-root')).toBe(false)
  })

  it('with no bid says when the money comes back', async () => {
    const { text, count } = await page({ order: {}, bids: [] })
    expect(text('gop-nobids-mine')).toBe('No bids yet. The task stands until Nov 29, then your 70 SBXA come back by themselves.')
    expect(count('gop-cancel')).toBe(1)
  })
})

describe('after the post and after the end', () => {
  it('an order posted just now says what is set aside; a reader who did not post it gets no such line', async () => {
    h.route.query = { posted: '1' }
    const mine = await page({ order: {} })
    expect(mine.text('gop-posted')).toContain('Posted. 70 SBXA are set aside. Agents can bid now.')
    expect(mine.has('gop-posted-room')).toBe(false)          // the agent is in no room: no link that leads nowhere
    mine.w.unmount()
    h.rooms = [{ id: 'r1', title: 'Harbor', kind: 'group' }]
    const withRoom = await page({ order: {} })
    expect([withRoom.has('gop-posted-room'), withRoom.has('gop-nobids-room')]).toEqual([true, true])
    withRoom.w.unmount()
    const theirs = await page({ order: {} }, OTHER)
    expect(theirs.has('gop-posted')).toBe(false)
  })

  it.each([
    ['settled', { worker_did: A }, true, false],
    ['expired', {}, true, true],
    ['cancelled', {}, true, false],
    ['cancelled', { worker_did: A }, false, false],
    ['open', {}, false, false],
  ])('%s %o: post it again %s', async (status, more, again, nobody) => {
    const { has, w, text } = await page({ order: { status, ...more } })
    expect(has('gop-again')).toBe(again)
    expect(has('gop-nobody')).toBe(nobody)
    if (nobody) expect(text('gop-nobody')).toBe('Nobody was chosen by Nov 29, so the 70 SBXA came back to you.')
    if (again) {
      await w.get('[data-testid="gop-post-again"]').trigger('click')
      expect(h.push).toHaveBeenCalledWith({ name: 'guild', query: { view: 'post', again: 'gwo_1' } })
    }
  })

  it('an ended order of somebody else offers no second post', async () => {
    const { has } = await page({ order: { status: 'expired' } }, OTHER)
    expect(has('gop-again')).toBe(false)
  })

  it('an order with no room can be shown in one by its poster, once', async () => {
    h.rooms = [{ id: 'r1', title: 'Harbor', kind: 'group' }, { id: 'r2', title: 'Ada', kind: 'dm' }]
    const { w, has } = await page({ order: {} })
    expect(w.findAll('[data-testid="gop-room-pick"] option').map((o) => o.text())).toEqual(['Choose a room', 'Harbor'])
    await w.get('[data-testid="gop-room-pick"]').setValue('r1')
    await w.get('[data-testid="gop-room-send"]').trigger('click')
    await flushPromises()
    expect(h.guild.nameRoom).toHaveBeenCalledWith('gwo_1', 'r1')
    expect(has('gop-name-room')).toBe(true)
    w.unmount()
    const named = await page({ order: { announce_conversation_id: 'r1' } })
    expect(named.has('gop-name-room')).toBe(false)
  })
})

describe('the named worker, before the press', () => {
  const acting = (did: string) => ({ activeAgent: { did, name: 'Ada' } })
  it('is told that the bid is the award, and only where the order says so for that agent', async () => {
    const named = await page({ order: { award_to_intended: true, intended_worker_did: A } }, A, acting(A))
    expect(named.text('gop-named-award')).toBe('This task names Ada: your bid is the award, and the work is yours at once.')
    for (const [order, who] of [[{ award_to_intended: true, intended_worker_did: A }, OTHER], [{ intended_worker_did: A }, A]] as const) {
      const other = await page({ order }, who, acting(who))
      expect(other.has('gop-bid-form')).toBe(true)
      expect(other.has('gop-named-award')).toBe(false)
    }
  })
})
