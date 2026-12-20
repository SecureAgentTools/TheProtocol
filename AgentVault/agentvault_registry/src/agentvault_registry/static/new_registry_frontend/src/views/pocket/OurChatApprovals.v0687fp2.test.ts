import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0687 87-FP2, point 4: the "waiting for a decision" panel.
 *
 * What was seen (a phone, 390 px, after an approval opened from a link): the sentence "This request no longer waits for a decision:
 * its decision, or its expiry, is in the thread." stood directly above a card with Approve and Deny. The sentence is about the request
 * the link named (decided, gone from the list); the card under it was ANOTHER request that still waited. Nothing decided was listed, but
 * nothing in the sentence said which request it was about, so it read as being about the card below it.
 * Now: the sentence names the request (the title its record gives; without a title the old sentence stands), and a request past its
 * expiry shows no Approve and no Deny (they were a disabled pair), the panel reading once more when one expires.
 * BASE (cbf2f5eb0): the unnamed sentence over the listed card; an expired request kept its disabled buttons.
 */
const h = vi.hoisted(() => ({ chat: {} as Record<string, ReturnType<typeof vi.fn>> }))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))

import OurChatApprovals from './OurChatApprovals.vue'

const item = (id: string, over: Record<string, unknown> = {}) => ({
  id, conversation_id: 'room1', status: 'pending', title: `Part two ${id} production card`,
  requester: { agent_did: 'did:theprotocol:eu:00000000aaaaaa', name: 'session-release' },
  created_at: '2026-10-31T03:50:00Z', expires_at: new Date(Date.now() + 3600e3).toISOString(), production_impact: true, ...over,
})
const listing = (items: unknown[]) => ({ items, can_decide: true, presence: 'off' })
const mountWith = (focusId: string) => mount(OurChatApprovals, {
  props: { conversationId: 'room1', token: 'dev-tok', focusId },
  global: { stubs: { Icon: true, StepUpConfirm: true } },
})

describe('the sentence about a request that no longer waits says which request it is about', () => {
  beforeEach(() => { h.chat = {} })

  it('names the request the link opened, while another request that still waits is listed under it with its buttons', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([item('apr_c')]))
    h.chat.getApproval = vi.fn().mockResolvedValue({ id: 'apr_b', title: 'Part two apr_b production card', decision: { decision: 'approved', decided_at: '2026-12-20T06:48:00Z' } })
    const w = mountWith('apr_b')
    await flushPromises()
    const said = w.find('[data-testid="oca-gone"]').text()
    expect(said).toContain('“Part two apr_b production card” no longer waits for a decision')
    expect(h.chat.getApproval).toHaveBeenCalledWith('dev-tok', 'apr_b')
    // the other request is the one that waits: it is listed, with its two buttons, and the sentence does not name it
    expect(w.find('[data-testid="oca-approve-apr_c"]').exists()).toBe(true)
    expect(w.find('[data-testid="oca-deny-apr_c"]').exists()).toBe(true)
    expect(said).not.toContain('apr_c')
    w.unmount()
  })

  it('control: a record that cannot be read leaves the sentence as it was, and an untitled one too', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([item('apr_c')]))
    h.chat.getApproval = vi.fn().mockRejectedValue(Object.assign(new Error('x'), { status: 404 }))
    const a = mountWith('apr_b')
    await flushPromises()
    expect(a.find('[data-testid="oca-gone"]').text()).toBe('This request no longer waits for a decision: its decision, or its expiry, is in the thread.')
    h.chat.getApproval = vi.fn().mockResolvedValue({ id: 'apr_b' })
    const b = mountWith('apr_b')
    await flushPromises()
    expect(b.find('[data-testid="oca-gone"]').text()).toBe('This request no longer waits for a decision: its decision, or its expiry, is in the thread.')
    a.unmount(); b.unmount()
  })

  it('control: a request that still waits shows no such sentence and no record is read', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([item('apr_c')]))
    h.chat.getApproval = vi.fn().mockResolvedValue({})
    const w = mountWith('apr_c')
    await flushPromises()
    expect(w.find('[data-testid="oca-gone"]').exists()).toBe(false)
    expect(h.chat.getApproval).not.toHaveBeenCalled()
    w.unmount()
  })
})

describe('a request past its expiry shows no Approve and no Deny', () => {
  beforeEach(() => { h.chat = {} })
  afterEach(() => { vi.useRealTimers() })

  it('listed as expired: the card says so and carries no button, where a pending one beside it keeps both', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([
      item('apr_old', { expires_at: new Date(Date.now() - 60_000).toISOString() }), item('apr_live')]))
    const w = mountWith('')
    await flushPromises()
    expect(w.find('[data-testid="oca-item-apr_old"]').attributes('data-expired')).toBe('1')
    expect(w.find('[data-testid="oca-left-apr_old"]').text()).toContain('expired')
    expect(w.find('[data-testid="oca-approve-apr_old"]').exists()).toBe(false)
    expect(w.find('[data-testid="oca-deny-apr_old"]').exists()).toBe(false)
    expect(w.find('[data-testid="oca-approve-apr_live"]').exists()).toBe(true)
    expect(w.find('[data-testid="oca-deny-apr_live"]').exists()).toBe(true)
    w.unmount()
  })

  it('a choice past its expiry shows its options as a list, never as buttons', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([
      item('apr_ch', { options: ['Tonight', 'Tomorrow'], expires_at: new Date(Date.now() - 60_000).toISOString() })]))
    const w = mountWith('')
    await flushPromises()
    expect(w.find('[data-testid="oca-choices-apr_ch"]').exists()).toBe(false)
    expect(w.find('[data-testid="oca-deny-apr_ch"]').exists()).toBe(false)
    expect(w.find('[data-testid="oca-option-list"]').exists()).toBe(true)
    w.unmount()
  })
})
