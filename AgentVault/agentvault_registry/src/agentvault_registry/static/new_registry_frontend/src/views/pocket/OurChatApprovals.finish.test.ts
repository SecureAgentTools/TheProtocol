import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * 84-AB: an approval that needs a confirmation on another device. The step that finishes it on this screen was a line of
 * small text under the dialog, and the only notice after the press read like a done approval. The step is now the
 * dialog's main button, and "Approved" is said only from what the registry recorded after the confirmation: never from
 * the press, and never after a deny, an expiry or a decision made before.
 * BASE (fe0bba062): the door is a text link without the focus, and nothing says "Approved" after the confirmation.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  bus: [] as Array<Record<string, (d: any) => void>>,
  say: vi.fn(),
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 6 } }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showNotification: h.say }) }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: (m: Record<string, (d: any) => void>) => { h.bus.push(m) } }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: vi.fn().mockResolvedValue({ challenges: [] }) } }))
vi.mock('@/composables/useThisDeviceApproval', async () => {
  const { ref } = await import('vue')
  return {
    useThisDeviceApproval: () => {
      const canSign = ref(false)
      const known = ref(false)
      return { canSign, known, mayHoldKey: ref(false), check: vi.fn(async () => { known.value = true; return false }), approve: vi.fn() }
    },
  }
})

import OurChatApprovals from './OurChatApprovals.vue'

const item = {
  id: 'apr_1', conversation_id: 'room1', status: 'pending', title: 'Roll the release', unlocks: 'the production roll',
  requester: { agent_did: 'did:theprotocol:eu:00000000aaaaaa', name: 'session-release' },
  created_at: new Date(Date.now() - 60_000).toISOString(), expires_at: new Date(Date.now() + 3_600_000).toISOString(),
}
const stepUp428 = (id = 'lch_7') => Object.assign(new Error('428'), {
  status: 428,
  body: { error: 'step_up_required', step_up: {
    reason: 'presence', challenge_id: id, challenge_hash: 'ab12', ttl_seconds: 120,
    expires_at: new Date(Date.now() + 120_000).toISOString(), methods: ['device'],
    facts: { action: 'Approve a request in this room', title: 'Roll the release' },
  } },
})
const decided = (status: string) => ({ decision: status, decided: [{ ...item, status }], skipped: {}, already: false })

async function pressApprove() {
  const w = mount(OurChatApprovals, {
    attachTo: document.body,
    props: { conversationId: 'room1', token: 'dev-tok', inPocket: true },
    global: { stubs: { Icon: true, teleport: true, Teleport: true } },
  })
  await flushPromises()
  await w.find('[data-testid="oca-approve-apr_1"]').trigger('click')
  await flushPromises()
  return w
}
async function answer(status: 'approved' | 'denied') {
  for (const m of h.bus) m['liability.resolved']?.({ challenge_id: 'lch_7', status })
  await flushPromises()
}

describe('an approval finished on another device', () => {
  beforeEach(() => {
    h.chat = {}
    h.chat.listApprovals = vi.fn().mockResolvedValue({ items: [item], can_decide: true, presence: 'all' })
    h.chat.decideApprovals = vi.fn().mockRejectedValueOnce(stepUp428()).mockResolvedValue(decided('approved'))
    h.say.mockReset()
    h.bus = []
    sessionStorage.clear()
  })

  it('the way to finish it on this screen is the dialog\'s main button, with the focus', async () => {
    const w = await pressApprove()
    const door = w.find('[data-testid="stepup-approvals-door"]')
    expect(door.exists()).toBe(true)
    expect(door.attributes('href')).toBe('#/pocket/approvals')
    expect(door.classes()).toEqual(expect.arrayContaining(['tp-btn', 'tp-btn--primary']))
    expect(document.activeElement).toBe(door.element)
    w.unmount()
  })

  it('the press says nothing; the confirmed decision is said once, as the registry recorded it', async () => {
    const w = await pressApprove()
    expect(w.find('[data-testid="stepup-confirm"]').exists()).toBe(true)
    expect(h.say, 'the press approved nothing').not.toHaveBeenCalled()
    await answer('approved')
    expect(h.chat.decideApprovals).toHaveBeenCalledTimes(2)
    expect(h.say).toHaveBeenCalledTimes(1)
    expect(h.say.mock.calls[0][0]).toMatchObject({ type: 'success', title: 'Approved', message: 'Roll the release' })
    w.unmount()
  })

  it('a deny on the other device says nothing', async () => {
    const w = await pressApprove()
    await answer('denied')
    expect(h.chat.decideApprovals).toHaveBeenCalledTimes(1)
    expect(h.say).not.toHaveBeenCalled()
    w.unmount()
  })

  it('an expired confirmation asks again and says nothing', async () => {
    h.chat.decideApprovals = vi.fn().mockRejectedValueOnce(stepUp428()).mockRejectedValue(stepUp428('lch_8'))
    const w = await pressApprove()
    await answer('approved')
    expect(h.chat.decideApprovals).toHaveBeenCalledTimes(2)
    expect(h.say).not.toHaveBeenCalled()
    w.unmount()
  })

  it.each([
    ['decided before, elsewhere', { decision: 'approved', decided: [], skipped: {}, already: true }],
    ['expired under the decision', { decision: 'approved', decided: [{ ...item, status: 'expired' }], skipped: {}, already: false }],
  ])('an answer that records no approval says nothing: %s', async (_name, answerBody) => {
    h.chat.decideApprovals = vi.fn().mockRejectedValueOnce(stepUp428()).mockResolvedValue(answerBody)
    h.chat.getApproval = vi.fn().mockResolvedValue({ id: 'apr_1' })
    const w = await pressApprove()
    await answer('approved')
    expect(h.chat.decideApprovals).toHaveBeenCalledTimes(2)
    expect(h.say).not.toHaveBeenCalled()
    w.unmount()
  })

  it('control: an approval that needs no confirmation says nothing more than before', async () => {
    h.chat.decideApprovals = vi.fn().mockResolvedValue(decided('approved'))
    const w = await pressApprove()
    expect(w.find('[data-testid="stepup-confirm"]').exists()).toBe(false)
    expect(h.say).not.toHaveBeenCalled()
    w.unmount()
  })
})
