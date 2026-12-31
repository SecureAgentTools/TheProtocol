/**
 * 91-IN: a plan after its first decision in the pinned panel: stopped at a failed step (Go on) or asking to change a step (Accept the
 * change, Refuse the change), with the phone's confirmation where the room asks for one, and no button for who does not decide.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ chat: {} as Record<string, ReturnType<typeof vi.fn>> }))
vi.mock('@/services/api/chat', () => ({ chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }) }))

import OurChatApprovals from './OurChatApprovals.vue'

const SHA = 'c'.repeat(64)
const NEW = 'd'.repeat(64)
const later = () => new Date(Date.now() + 3600e3).toISOString()
const step = (n: number, over: Record<string, any> = {}) => ({ step: n, label: `act ${n}`, kind: 'step', production: false, artifact_sha256: SHA, state: 'waiting', amendments: [], ...over })
const plan = (over: Record<string, any> = {}) => ({ id: 'apr_p', conversation_id: 'room1', status: 'approved', title: 'The line change',
  requester: { agent_did: 'did:x', name: 'Runner' }, expires_at: later(),
  plan: { ordered: true, halted: null, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true, steps: [step(1), step(2)] }, ...over })
const stopped = plan({ plan: { ordered: true, halted: { at: '2026-12-28T04:00:00Z', step: 1 }, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true,
  steps: [step(1, { state: 'failed', failed: { at: '2026-12-28T04:00:00Z', note: 'the window did not open' } }), step(2)] } })
const change = { id: 'ama_1', step: 2, status: 'pending', old: { label: 'act 2', artifact_sha256: SHA }, new: { label: 'act two, fixed', artifact_sha256: NEW },
  reason: 'the script had a typo', expires_at: later() }
const changing = plan({ plan: { ordered: true, halted: null, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true, steps: [step(1), step(2, { amendments: [change] })] } })
const listing = (plans: any[], canDecide = true) => ({ items: [], plans_waiting: plans, can_decide: canDecide, presence: 'off' })
const needsPhone = () => Object.assign(new Error('step up'), { status: 428, body: { error: 'step_up_required', step_up: { challenge_id: 'pch_1', facts: {}, expires_at: later(), methods: ['device'] } } })

async function panel(extra: Record<string, unknown> = {}) {
  const w = mount(OurChatApprovals, { props: { conversationId: 'room1', token: 'dev-tok', ...extra }, global: { stubs: { Icon: true, StepUpConfirm: {
    name: 'StepUpConfirm', props: ['show', 'challenge', 'expiredText'], emits: ['approved', 'update:show'], template: '<div v-if="show" data-testid="stepup-confirm" />' } } } })
  await flushPromises()
  return w
}
const q = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

beforeEach(() => { h.chat = {}; sessionStorage.clear() })

describe('a stopped plan', () => {
  it('stands in the panel with what failed, counted, and Go on resumes it', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([stopped]))
    h.chat.resumePlan = vi.fn().mockResolvedValue({ approval: { title: 'The line change' } })
    const w = await panel()
    expect(q(w, 'oca-count').text()).toContain('1 waiting')
    expect(q(w, 'oca-waiting-plan-apr_p').text()).toContain('the window did not open')
    expect(q(w, 'oca-waiting-plan-apr_p').text()).toContain('may be tried once more')
    h.chat.listApprovals.mockResolvedValue(listing([]))
    await q(w, 'aps-go-on').trigger('click'); await flushPromises()
    expect(h.chat.resumePlan).toHaveBeenCalledWith('dev-tok', 'apr_p', { surface: 'console' })
    expect(q(w, 'oca-waiting-plan-apr_p').exists()).toBe(false)
  })

  it("where the room asks for the phone, the same act is sent again with the confirmation", async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([stopped]))
    h.chat.resumePlan = vi.fn().mockRejectedValueOnce(needsPhone()).mockResolvedValue({ approval: { title: 'The line change' } })
    const w = await panel()
    await q(w, 'aps-go-on').trigger('click'); await flushPromises()
    expect(q(w, 'stepup-confirm').exists()).toBe(true)
    expect(w.findComponent({ name: 'StepUpConfirm' }).props('expiredText')).toContain('Press the button again')
    w.findComponent({ name: 'StepUpConfirm' }).vm.$emit('approved', 'pch_1'); await flushPromises()
    expect(h.chat.resumePlan).toHaveBeenLastCalledWith('dev-tok', 'apr_p', { surface: 'console', challenge_id: 'pch_1' })
    expect(q(w, 'stepup-confirm').exists()).toBe(false)
  })

  it('who does not decide reads what waits and who decides, and has no button', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([stopped], false))
    const w = await panel()
    expect(q(w, 'oca-waiting-plan-apr_p').exists()).toBe(true)
    expect(q(w, 'aps-go-on').exists()).toBe(false)
    expect(q(w, 'aps-who').text()).toContain('named approver')
  })

  it('a link that names it opens it and never says it no longer waits', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue({ ...listing([stopped]), items: [{ id: 'apr_s', status: 'pending', title: 'One act', artifact_sha256: SHA, requester: { agent_did: 'did:y', name: 'Other' }, expires_at: later() }] })
    const w = await panel({ focusId: 'apr_p', compact: true })
    expect(q(w, 'oca-waiting-plan-apr_p').exists()).toBe(true)
    expect(q(w, 'oca-item-apr_s').exists()).toBe(false)          // the compact card shows the one the link named
    expect(q(w, 'oca-gone').exists()).toBe(false)
  })

  it('tells the thread which plans wait and whether this person decides them', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([stopped]))
    const w = await panel()
    const told = w.emitted('plans')!
    expect(told[told.length - 1]).toEqual([['apr_p'], true])
  })
})

describe('a change of one step', () => {
  it('shows both acts with why, and is accepted or refused by its own call', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([changing]))
    h.chat.decideAmendment = vi.fn().mockResolvedValue({})
    const w = await panel()
    const shown = q(w, 'aps-change-2').text()
    for (const part of ['Now: act 2', 'Instead: act two, fixed', 'cccccccccccc', 'dddddddddddd', 'Why: the script had a typo']) expect(shown).toContain(part)
    await q(w, 'aps-accept-2').trigger('click'); await flushPromises()
    expect(h.chat.decideAmendment).toHaveBeenLastCalledWith('dev-tok', 'apr_p', 'ama_1', { surface: 'console', decision: 'approve' })
    await q(w, 'aps-refuse-2').trigger('click'); await flushPromises()
    expect(h.chat.decideAmendment).toHaveBeenLastCalledWith('dev-tok', 'apr_p', 'ama_1', { surface: 'console', decision: 'deny' })
  })

  it('after the phone confirms, the confirmed change is the one sent', async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue(listing([changing]))
    h.chat.decideAmendment = vi.fn().mockRejectedValueOnce(needsPhone()).mockResolvedValue({})
    const w = await panel()
    await q(w, 'aps-accept-2').trigger('click'); await flushPromises()
    w.findComponent({ name: 'StepUpConfirm' }).vm.$emit('approved', 'pch_1'); await flushPromises()
    expect(h.chat.decideAmendment).toHaveBeenLastCalledWith('dev-tok', 'apr_p', 'ama_1', { surface: 'console', challenge_id: 'pch_1', decision: 'approve' })
  })
})
