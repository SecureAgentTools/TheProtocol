import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0683 83-PC: a room that asks for presence before an approval counts opened "CONFIRM THIS DECISION ... On your phone:
 * open Pocket, then Approvals. Waiting for your phone..." on the very phone that holds the key, with no way to confirm
 * there. Where THIS device holds a key the registry honours, the dialog now confirms it in place (the same consent as
 * Pocket's Approvals) and sends the decision again with the approved challenge; where it cannot, Pocket offers its
 * Approvals screen, which says why. The desk keeps waiting for the phone.
 * BASE (V0682 cut 2, a5ab1de62): the dialog is mounted without a way to sign, and without a door.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  canSign: false,
  known: true,
  devApprove: vi.fn(),
  check: vi.fn(),
  bus: [] as Array<Record<string, (d: any) => void>>,
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 6 } }) }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: (m: Record<string, (d: any) => void>) => { h.bus.push(m) } }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: vi.fn().mockResolvedValue({ challenges: [] }) } }))
vi.mock('@/composables/useThisDeviceApproval', async () => {
  const { ref } = await import('vue')
  return {
    useThisDeviceApproval: () => {
      const canSign = ref(false)
      const known = ref(false)
      return {
        canSign,
        known,
        mayHoldKey: ref(false),
        check: h.check.mockImplementation(async () => { canSign.value = h.canSign; known.value = h.known; return h.canSign }),
        approve: h.devApprove,
      }
    },
  }
})

import OurChatApprovals from './OurChatApprovals.vue'

const item = {
  id: 'apr_1', conversation_id: 'room1', status: 'pending', title: 'Roll the release', unlocks: 'the production roll',
  requester: { agent_did: 'did:theprotocol:eu:00000000aaaaaa', name: 'session-release' },
  created_at: new Date(Date.now() - 60_000).toISOString(), expires_at: new Date(Date.now() + 3_600_000).toISOString(),
}
const stepUp428 = () => Object.assign(new Error('428'), {
  status: 428,
  body: { error: 'step_up_required', step_up: {
    reason: 'presence', challenge_id: 'lch_7', challenge_hash: 'ab12', ttl_seconds: 120,
    expires_at: new Date(Date.now() + 120_000).toISOString(), methods: ['device'],
    facts: { action: 'Approve a request in this room', title: 'Roll the release' },
  } },
})
const opts = (inPocket: boolean) => ({
  props: { conversationId: 'room1', token: 'dev-tok', inPocket },
  global: { stubs: { Icon: true, teleport: true, Teleport: true } },
})

async function pressApprove(inPocket: boolean) {
  const w = mount(OurChatApprovals, opts(inPocket))
  await flushPromises()
  await w.find('[data-testid="oca-approve-apr_1"]').trigger('click')
  await flushPromises()
  expect(w.find('[data-testid="stepup-confirm"]').exists(), 'the room asks for a confirmation').toBe(true)
  return w
}

describe("a room's confirmation on the device that holds the key", () => {
  beforeEach(() => {
    h.chat = {}
    h.chat.listApprovals = vi.fn().mockResolvedValue({ items: [item], can_decide: true, presence: 'all' })
    h.chat.decideApprovals = vi.fn().mockRejectedValueOnce(stepUp428()).mockResolvedValue({ results: [] })
    h.devApprove.mockReset().mockResolvedValue(undefined)
    h.check.mockClear()
    h.canSign = false
    h.known = true
    h.bus = []
    sessionStorage.clear()
  })

  it('a device list that could not be read sends nobody elsewhere: no door, no sign-here', async () => {
    h.known = false
    const w = await pressApprove(true)
    expect(w.find('[data-testid="stepup-approvals-door"]').exists()).toBe(false)
    expect(w.find('[data-testid="stepup-sign-here"]').exists()).toBe(false)
    w.unmount()
  })

  it('back from Approvals, the confirmation waits again and the decision is sent once it is approved', async () => {
    const first = await pressApprove(true)
    first.unmount()   // the door: Pocket's Approvals replaces the room
    h.bus = []
    const back = mount(OurChatApprovals, opts(true))
    await flushPromises()
    expect(back.find('[data-testid="stepup-confirm"]').exists(), 'the dialog is back, waiting').toBe(true)
    // the challenge was approved on this device, in Approvals: the registry's cue
    for (const m of h.bus) m['liability.resolved']?.({ challenge_id: 'lch_7', status: 'approved' })
    await flushPromises()
    expect(h.chat.decideApprovals).toHaveBeenCalledTimes(2)
    expect(h.chat.decideApprovals.mock.calls[1][2]).toMatchObject({ decision: 'approve', approval_ids: ['apr_1'], challenge_id: 'lch_7' })
    expect(back.find('[data-testid="stepup-confirm"]').exists(), 'decided: the dialog closed').toBe(false)
    back.unmount()
    const again = mount(OurChatApprovals, opts(true))
    await flushPromises()
    expect(again.find('[data-testid="stepup-confirm"]').exists(), 'nothing is kept once decided').toBe(false)
    again.unmount()
  })

  it('control: a dialog closed by the person does not come back', async () => {
    const first = await pressApprove(true)
    first.findComponent({ name: 'StepUpConfirm' }).vm.$emit('update:show', false)
    await flushPromises()
    first.unmount()
    const back = mount(OurChatApprovals, opts(true))
    await flushPromises()
    expect(back.find('[data-testid="stepup-confirm"]').exists()).toBe(false)
    back.unmount()
  })

  it('confirms it right here, then sends the decision again with the approved challenge', async () => {
    h.canSign = true
    const w = await pressApprove(true)
    expect(h.check, 'the dialog asks whether this device can sign').toHaveBeenCalled()
    expect(w.find('[data-testid="stepup-phone"]').exists(), 'no "On your phone" on the phone that signs').toBe(false)
    const sign = w.find('[data-testid="stepup-sign-here"]')
    expect(sign.exists(), 'Confirm with this device').toBe(true)
    await sign.trigger('click')
    await flushPromises()
    expect(h.devApprove).toHaveBeenCalledWith(expect.objectContaining({ challengeId: 'lch_7', challengeHash: 'ab12' }))
    expect(h.chat.decideApprovals).toHaveBeenCalledTimes(2)
    expect(h.chat.decideApprovals.mock.calls[1][2]).toMatchObject({ decision: 'approve', approval_ids: ['apr_1'], challenge_id: 'lch_7' })
    expect(w.find('[data-testid="stepup-confirm"]').exists(), 'decided: the dialog closed').toBe(false)
    w.unmount()
  })

  it('a fingerprint not given decides nothing and says so', async () => {
    h.canSign = true
    h.devApprove.mockRejectedValue(Object.assign(new Error('The operation either timed out or was not allowed.'), { name: 'NotAllowedError' }))
    const w = await pressApprove(true)
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(h.chat.decideApprovals).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="stepup-error"]').text()).toContain('Nothing was decided')
    w.unmount()
  })

  it('in Pocket, a device that cannot sign it gets the door to its Approvals, which says why', async () => {
    const w = await pressApprove(true)
    expect(w.find('[data-testid="stepup-sign-here"]').exists()).toBe(false)
    const door = w.find('[data-testid="stepup-approvals-door"]')
    expect(door.exists(), 'the door to Approvals on this device').toBe(true)
    expect(door.attributes('href')).toBe('#/pocket/approvals')
    w.unmount()
  })

  it('the desk room does not sign even where this browser holds an enrolled key: it waits for the phone, as before', async () => {
    h.canSign = true
    const w = await pressApprove(false)
    expect(w.find('[data-testid="stepup-sign-here"]').exists(), 'no sign-here in the desk room').toBe(false)
    expect(w.find('[data-testid="stepup-phone"]').exists(), 'the desk waits for the phone').toBe(true)
    expect(h.check, 'the desk room reads no device list for it').not.toHaveBeenCalled()
    w.unmount()
  })

  it('control: the desk waits for the phone as before, with no door', async () => {
    const w = await pressApprove(false)
    expect(w.find('[data-testid="stepup-phone"]').exists()).toBe(true)
    expect(w.find('[data-testid="stepup-approvals-door"]').exists()).toBe(false)
    expect(w.find('[data-testid="stepup-sign-here"]').exists()).toBe(false)
    w.unmount()
  })
})
