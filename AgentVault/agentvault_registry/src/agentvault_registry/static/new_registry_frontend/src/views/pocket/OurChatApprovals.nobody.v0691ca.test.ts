/**
 * 91-CA: a request nobody of this room can decide says so, in the pinned panel and on its card, and the panel names those
 * requests to the thread.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({ chat: {} as Record<string, ReturnType<typeof vi.fn>> }))
vi.mock('@/services/api/chat', () => ({ chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }) }))

import OurChatApprovals from './OurChatApprovals.vue'
import OurStateCard from '@/components/ourstate/OurStateCard.vue'

const LINE = 'Nobody in this room can decide this'
const later = () => new Date(Date.now() + 3600e3).toISOString()
const item = (id: string, over: Record<string, any> = {}) => ({ id, conversation_id: 'room1', status: 'pending', title: id,
  requester: { agent_did: 'did:x', name: 'Runner' }, expires_at: later(), ...over })
const stubs = { global: { stubs: { Icon: true } } }
const q = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

beforeEach(() => { h.chat = {}; sessionStorage.clear(); setActivePinia(createPinia()) })

describe('the pinned panel', () => {
  it('says it under the request nobody can decide, not under one somebody can, and names it to the thread', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue({ items: [item('apr_n', { deciders_here: 0 }), item('apr_s', { deciders_here: 2 }),
      item('apr_old')], can_decide: false, presence: 'off' })
    const w = mount(OurChatApprovals, { props: { conversationId: 'room1', token: 'dev-tok' }, ...stubs })
    await flushPromises()
    expect(q(w, 'oca-nobody-apr_n').text()).toBe(LINE)
    expect(q(w, 'oca-nobody-apr_s').exists()).toBe(false)
    expect(q(w, 'oca-nobody-apr_old').exists()).toBe(false)          // an older registry says nothing: nor does the panel
    expect(w.emitted('nobody')!.slice(-1)[0]).toEqual([['apr_n']])
  })
})

describe('the card', () => {
  const data = { approval_id: 'apr_1', title: 'Roll', expires_at: null, production_impact: false, requester_did: 'did:x' }
  const ask = { v: 1, type: 'approval.request', refs: { approval_id: 'apr_1' }, data }
  const choice = { v: 1, type: 'choice.request', refs: { approval_id: 'apr_1' }, data: { ...data, options: ['one', 'two'] } }
  const card = (c: any, props: Record<string, unknown>) => mount(OurStateCard, { props: { card: c, ...props }, ...stubs })

  it.each([['an approval', ask], ['a choice', choice]])('%s says it while it waits, instead of where it is decided', (_n, c) => {
    const w = card(c, { nobodyDecides: true, liveApproval: 'pending' })
    expect(q(w, 'osc-nobody').text()).toBe(LINE)
    expect(w.text()).not.toMatch(/approvals panel|panel pinned/)
  })
  it.each([['an approval', ask], ['a choice', choice]])('%s says nothing of it once decided, or where somebody can', (_n, c) => {
    expect(q(card(c, { nobodyDecides: true, liveApproval: 'denied' }), 'osc-nobody').exists()).toBe(false)
    const w = card(c, { liveApproval: 'pending' })
    expect(q(w, 'osc-nobody').exists()).toBe(false)
    expect(w.text()).toMatch(/approvals panel|panel pinned/)
  })
})
