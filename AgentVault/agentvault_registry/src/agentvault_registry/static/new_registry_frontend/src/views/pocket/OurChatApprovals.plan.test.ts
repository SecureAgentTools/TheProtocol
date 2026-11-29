// V0678 77-P4: the pinned panel lists a plan's steps before the decision: one decision covers every one of them.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ chat: {} as Record<string, ReturnType<typeof vi.fn>> }))
vi.mock('@/services/api/chat', () => ({ chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }) }))

import OurChatApprovals from './OurChatApprovals.vue'

const SHA = 'c'.repeat(64)
const planItem = { id: 'apr_p', conversation_id: 'room1', status: 'pending', title: 'The line change', requester: { agent_did: 'did:x', name: 'session-release' },
  created_at: '2026-11-28T03:50:00Z', expires_at: new Date(Date.now() + 3600e3).toISOString(),
  plan: { ordered: true, halted: null, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: false,
          steps: [1, 2, 3].map((n) => ({ step: n, label: `act ${n}`, kind: n === 3 ? 'restore' : 'step', production: false, artifact_sha256: SHA, state: 'waiting' })) } }
const single = { ...planItem, id: 'apr_s', title: 'One act', plan: undefined, artifact_sha256: SHA }

describe('the pinned panel and a plan', () => {
  it("lists a plan's steps under its request, before the decision; a single act lists none", async () => {
    h.chat.listApprovals = vi.fn().mockResolvedValue({ items: [planItem, single], can_decide: true, presence: 'off' })
    const w = mount(OurChatApprovals, { props: { conversationId: 'room1', token: 'dev-tok' }, global: { stubs: { Icon: true, StepUpConfirm: true } } })
    await flushPromises()
    const p = w.find('[data-testid="oca-plan-apr_p"]')
    expect(p.exists()).toBe(true)
    expect(p.findAll('[data-testid^="aps-step-"]')).toHaveLength(3)
    expect(p.text()).toContain('act 1')
    expect(w.find('[data-testid="oca-plan-apr_s"]').exists()).toBe(false)
  })

  it('"Approve all" leaves the plan out (it is approved by itself, 77-P3\'s rule): it counts and sends the single acts only', async () => {
    h.chat = {}
    const second = { ...single, id: 'apr_t', title: 'Another act' }
    h.chat.listApprovals = vi.fn().mockResolvedValue({ items: [planItem, single, second], can_decide: true, presence: 'off' })
    h.chat.decideApprovals = vi.fn().mockResolvedValue({ decided: [], skipped: [] })
    const w = mount(OurChatApprovals, { props: { conversationId: 'room1', token: 'dev-tok' }, global: { stubs: { Icon: true, StepUpConfirm: true } } })
    await flushPromises()
    const all = w.find('[data-testid="oca-approve-all"]')
    expect(all.text()).toContain('(2)')
    await all.trigger('click'); await flushPromises()
    const body = h.chat.decideApprovals.mock.calls[0][2]
    expect(body.decision).toBe('approve')
    expect([...body.approval_ids].sort()).toEqual(['apr_s', 'apr_t'])
    expect(w.find('[data-testid="oca-approve-apr_p"]').exists()).toBe(true)        // the plan keeps its own Approve
  })
})
