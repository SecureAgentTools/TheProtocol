/**
 * V0677 77-B3 (sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B3): the Backlog tab, #/code-changes/backlog.
 *   - the person's link first (V0678 Group B): no link, or a closed account, is the sentence and the link control as the page's state, and the
 *     backlog is never asked (the registry answers that read 403 by design: a refusal on a page is not a failed read)
 *   - the scope switch (all, the protocol, each of the person's organizations) asks the rail for that backlog
 *   - filters with counts, the counts the rail answers (never counted on the page from one page of items)
 *   - a hand is raised once, on an item still to be taken, only by someone who can act; a paused account reads
 *   - on a registry that does not govern code, the registry's sentence and no Propose
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ mine: null as any, hand: null as any, repo: null as any }))
vi.mock('@/services/api/backlog', async (orig) => ({ ...(await orig() as any), myBacklog: (...a: any[]) => h.mine(...a), raiseHand: (...a: any[]) => h.hand(...a) }))
vi.mock('@/services/api/repoAccount', () => ({ getRepoAccount: () => h.repo() }))

import Backlog from './Backlog.vue'

const ID = (n: number) => 'bli_' + String(n).padStart(24, '0')
const item = (n: number, over: Record<string, any> = {}) => ({ id: ID(n), scope: 'protocol', organization: null, line: null, title: `Item ${n}`, problem: 'P', proof: 'Q',
  proof_test: null, paths: ['views/A.vue'], kind: 'code', size: 'S', suggested_bounty: 30, security_sensitive: false, state: 'accepted', drop_reason: null, proposer: 'Member #4',
  links: { order_id: null, code_change_id: null, released_in: null, shipped_at: null }, hands: 0, my_hand: false, you_decide: false, ...over })
const page = (over: Record<string, any> = {}) => ({
  items: [item(1), item(2, { scope: 'organization', organization: { id: 'org_1', name: 'Halden' }, state: 'proposed' })], total: 2,
  counts: { state: { proposed: 1, accepted: 1, scheduled: 0, in_work: 0, done: 0, dropped: 0 }, kind: { code: 2, test: 0, docs: 0, design: 0, ops: 0, research: 0 },
    size: { S: 2, M: 0, L: 0 }, scope: { protocol: 1, organization: 1 } },
  filters: {}, limit: 50, offset: 0, authority: { governing_here: true, name: 'EU', console: null, sentence: null }, protocol_treasury: null,
  organizations: [{ id: 'org_1', name: 'Halden', role: 'member', decides: false }], link: { state: 'active', username: 'ada' }, can_act: true, ...over })
const refusal = (status: number, code: string, detail: string) => Object.assign(new Error(detail), { response: { status, data: { code, detail } } })
const NO_LINK = 'The backlog opens once your account is linked to the code host: press Link repository account on the Code changes page.'
const mountIt = () => mount(Backlog, { global: { stubs: { Icon: true, CodeChangesTabs: true, RepoAccountLink: { props: ['status'], template: '<div data-testid="stub-ra-link" />' },
  BacklogPropose: true, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the Backlog tab', () => {
  beforeEach(() => { h.mine = vi.fn(async () => page()); h.hand = vi.fn(); h.repo = vi.fn(async () => ({ enabled: true, linked: true, state: 'active' })) })

  it('with no link the page is the sentence and the link control, and the backlog is never asked', async () => {
    h.repo = vi.fn(async () => ({ enabled: true, linked: false, state: null }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'bl-nolink').text()).toContain(NO_LINK)
    expect(tid(w, 'stub-ra-link').exists()).toBe(true)
    expect(tid(w, 'bl-list').exists()).toBe(false)
    expect(tid(w, 'bl-error').exists(), 'a refusal on a page is not a failed read').toBe(false)
    expect(h.mine).not.toHaveBeenCalled()
  })

  it('where repository accounts are not open, the sentence says so too, and the backlog is never asked', async () => {
    h.repo = vi.fn(async () => ({ enabled: false, linked: false, state: null }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'bl-nolink').text()).toContain(NO_LINK)
    expect(tid(w, 'bl-nolink').text()).toContain('Repository accounts are not open on this registry')
    expect(h.mine).not.toHaveBeenCalled()
  })

  it('a closed account: the closed sentence, no link control, and the backlog is never asked', async () => {
    h.repo = vi.fn(async () => ({ enabled: true, linked: true, state: 'closed' }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'bl-nolink').text()).toContain('Your repository account is closed')
    expect(tid(w, 'stub-ra-link').exists()).toBe(false)
    expect(h.mine).not.toHaveBeenCalled()
  })

  it('a link that could not be read: the registry decides, and its 403 shows its sentence and the link control', async () => {
    h.repo = vi.fn(async () => { throw new Error('502') })
    h.mine = vi.fn(async () => { throw refusal(403, 'repo_account_required', NO_LINK) })
    const w = mountIt(); await flushPromises()
    expect(h.mine).toHaveBeenCalled()
    expect(tid(w, 'bl-nolink').text()).toContain(NO_LINK)
    expect(tid(w, 'stub-ra-link').exists()).toBe(true)
    expect(tid(w, 'bl-list').exists()).toBe(false)
  })

  it('lists the items with the counts the rail answers, and a hand only where it can be raised', async () => {
    const w = mountIt(); await flushPromises()
    expect(w.findAll('[data-testid^="bl-card-"]')).toHaveLength(2)
    expect(tid(w, 'bl-f-state-proposed').text()).toContain('1')
    expect(tid(w, 'bl-f-state-accepted').text()).toContain('1')
    expect(tid(w, 'bl-f-kind-code').text()).toContain('2')
    expect(tid(w, `bl-hand-${ID(1)}`).exists()).toBe(true)
    h.hand = vi.fn(async () => item(1, { hands: 1, my_hand: true }))
    await tid(w, `bl-hand-${ID(1)}`).trigger('click'); await flushPromises()
    expect(h.hand).toHaveBeenCalledWith(ID(1))
    expect(tid(w, `bl-hand-${ID(1)}`).exists()).toBe(false)
    expect(tid(w, `bl-hands-${ID(1)}`).text()).toContain('1')
  })

  it('the scope switch and a filter ask the rail again', async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'bl-scope-org_1').trigger('click'); await flushPromises()
    expect(h.mine).toHaveBeenLastCalledWith(expect.objectContaining({ scope: 'organization', organization_id: 'org_1' }))
    await tid(w, 'bl-f-state-proposed').trigger('click'); await flushPromises()
    expect(h.mine).toHaveBeenLastCalledWith(expect.objectContaining({ scope: 'organization', organization_id: 'org_1', state: 'proposed' }))
    await tid(w, 'bl-scope-protocol').trigger('click'); await flushPromises()
    expect(h.mine).toHaveBeenLastCalledWith(expect.objectContaining({ scope: 'protocol', state: 'proposed' }))
  })

  it('a paused account reads: no hand and no Propose, and the page says why', async () => {
    h.repo = vi.fn(async () => ({ enabled: true, linked: true, state: 'paused' }))
    h.mine = vi.fn(async () => page({ can_act: false, link: { state: 'paused', username: 'ada' } }))
    const w = mountIt(); await flushPromises()
    expect(w.findAll('[data-testid^="bl-card-"]')).toHaveLength(2)
    expect(w.findAll('[data-testid^="bl-hand-"]')).toHaveLength(0)
    expect(tid(w, 'bl-propose-open').exists()).toBe(false)
    expect(tid(w, 'bl-readonly').exists()).toBe(true)
    expect(tid(w, 'bl-readonly').text()).toContain('paused')
    expect(h.mine).toHaveBeenCalled()
  })

  it('on a registry that does not govern code: the registry sentence and no Propose', async () => {
    h.mine = vi.fn(async () => page({ can_act: false, authority: { governing_here: false, name: 'EU', console: 'https://eu.example', sentence: 'The backlog is kept on EU, the registry that governs code; open it there: https://eu.example' } }))
    const w = mountIt(); await flushPromises()
    expect(w.text()).toContain('The backlog is kept on EU')
    expect(tid(w, 'bl-propose-open').exists()).toBe(false)
  })

  // V0679 79-LO: the tab's row says a lapsed order in one line, with its end time
  it("a row whose order lapsed says so with the order's end time, and reads not as scheduled", async () => {
    const order = { id: 'gwo_' + '1'.repeat(24), read: true, status: 'expired', live: false, ended: 'lapsed', ended_at: '2026-11-27T09:00:00+00:00',
      refunded: false, refund_owed: true, schedule_again: false, why_not: 'owed' }
    h.mine = vi.fn(async () => page({ items: [item(1, { state: 'scheduled', links: { order_id: order.id, code_change_id: null, released_in: null, shipped_at: null },
      order }), item(2)] }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, `bl-order-line-${ID(1)}`).text()).toContain('lapsed')
    expect(tid(w, `bl-order-line-${ID(1)}`).text()).toContain('its refund is still owed')
    expect(tid(w, `bl-order-line-${ID(2)}`).exists()).toBe(false)
  })
})
