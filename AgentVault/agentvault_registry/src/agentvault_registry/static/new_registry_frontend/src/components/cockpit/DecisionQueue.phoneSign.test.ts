/**
 * V0683 83-PC: the phone's queue ends every confirmation approved, or with its reason on screen.
 *
 * - A phone whose key the registry does not honour could not sign, yet the queue took any phone with a signer for one
 *   that signs: the code field (shown only where a surface cannot sign) never rendered there.
 * - A signer that gave nothing left "Enter your code, or enable signing on this device." with no field to enter it in.
 *   Now the reason stands beside the decision, with the code only where the decision takes one (the registry labels
 *   each row's `methods`: a chat approval's presence takes only an enrolled device).
 * - A new device's approval waited behind the decision it would unblock (oldest first). It now goes first, and the
 *   approval of THIS device's own key, which only another enrolled device can give, is said as a wait with its code.
 *
 * BASE (V0682 cut 2, a5ab1de62): no code field on such a phone, the dead-end sentence after a press, oldest first, and
 * no notice for this device's own approval.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const OWN_TAIL = 'a1b2c3d4e5f6a7b8c9d0e1f2'
const RELEASE = {
  id: 'ch-1', mandate_id: 'm-1', action_type: 'contract.release', action_ref: 'ctr-1',
  facts: { note: 'release a milestone' }, challenge_hash: 'ab', created_at: iso(-30_000), expires_at: iso(600_000),
  facts_digest: 'd1', posture: 'swift', methods: ['device', 'totp'],
}
const CHAT = {
  id: 'ch-2', mandate_id: null, action_type: 'chat.approval', action_ref: 'apr_1',
  facts: { title: 'Roll the release' }, challenge_hash: 'cd', created_at: iso(-60_000), expires_at: iso(600_000),
  facts_digest: 'd2', posture: 'swift', methods: ['device'],
}
// V0683 83-DW: the registry no longer sends the new device's code with the row (its approver types it)
const deviceAdd = (tail: string, at: number) => ({
  id: `ch-add-${tail.slice(0, 4)}`, mandate_id: null, action_type: 'device_add', action_ref: `device_add:wreg_9:${tail}`,
  facts: {}, challenge_hash: 'ef', created_at: iso(at), expires_at: iso(600_000),
  facts_digest: 'd3', posture: 'swift', methods: ['device'], match_code_required: true,
})

const h = vi.hoisted(() => ({ pending: vi.fn(), approve: vi.fn(), floor: 'totp' }))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending,
    pendingIntents: vi.fn(async () => ({ items: [], available: true })),
    receipts: vi.fn(async () => ({ receipts: [], count: 0 })),
    ackChallenge: vi.fn(async () => ({})),
    approveChallenge: h.approve,
    denyChallenge: vi.fn(async () => ({ status: 'denied' })),
  },
}))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({
    posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => false),
    methodFloor: computed(() => h.floor), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}),
  }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: false, platformAvailable: ref(false), register: vi.fn(), sign: vi.fn() }),
}))

import DecisionQueue from './DecisionQueue.vue'

const assertion = { device_id: 4, credential_id: 'c', authenticator_data: 'a', client_data_json: 'j', signature: 's' }
const UNRECORDED = 'This device holds a key the registry has not recorded (or has revoked), so it cannot sign yet.'

async function phone(rows: any[], props: Record<string, unknown>) {
  h.pending.mockReset().mockResolvedValue({ challenges: rows })
  const w = mount(DecisionQueue, { props: { variant: 'phone', ...props } })
  await flushPromises()
  // the read floor counts from the moment the card was presented: one tick of the queue's clock passes it (floor 0)
  await new Promise((r) => setTimeout(r, 1100))
  await flushPromises()
  return w
}

describe("the phone's queue when this device cannot sign", () => {
  beforeEach(() => {
    h.floor = 'totp'
    h.approve.mockReset().mockResolvedValue({ status: 'approved' })
  })

  it('a key the registry does not honour: the reason shows, and the code field where the decision takes one', async () => {
    const signWith = vi.fn(async () => assertion)
    const w = await phone([RELEASE], { signWith, signReady: false, signBlocked: UNRECORDED })
    expect(w.find('[data-testid="dq-cannot-sign"]').text()).toContain(UNRECORDED)
    const code = w.find('[data-testid="dq-totp"]')
    expect(code.exists(), 'the code field, since this phone cannot sign').toBe(true)
    await code.setValue('123456')
    await w.find('[data-testid="dq-approve"]').trigger('click')
    await flushPromises()
    expect(signWith, 'no signature asked of a key that cannot sign').not.toHaveBeenCalled()
    expect(h.approve).toHaveBeenCalledWith('ch-1', { totp_code: '123456' })
  })

  it('control: a key the registry honours signs, and no code field is offered', async () => {
    const signWith = vi.fn(async () => assertion)
    const w = await phone([RELEASE], { signWith, signReady: true })
    expect(w.find('[data-testid="dq-totp"]').exists()).toBe(false)
    expect(w.find('[data-testid="dq-cannot-sign"]').exists()).toBe(false)
    await w.find('[data-testid="dq-approve"]').trigger('click')
    await flushPromises()
    expect(h.approve).toHaveBeenCalledWith('ch-1', assertion)
  })

  it('a signer that gives nothing, on a decision only a device can answer: why, and no code asked', async () => {
    const w = await phone([CHAT], { signWith: vi.fn(async () => null) })
    await w.find('[data-testid="dq-approve"]').trigger('click')
    await flushPromises()
    const why = w.find('[data-testid="dq-cannot-sign"]')
    expect(why.exists(), 'the reason stands beside the decision').toBe(true)
    expect(why.text()).toContain('fingerprint of an enrolled device')
    expect(w.find('[data-testid="dq-totp"]').exists(), 'a code would be refused, so none is asked').toBe(false)
    expect(w.find('[data-testid="dq-msg"]').exists() ? w.find('[data-testid="dq-msg"]').text() : '')
      .not.toContain('Enter your code')
    expect(h.approve).not.toHaveBeenCalled()
  })

  it('a signer that gives nothing, on a decision that takes a code: the field opens and the code answers it', async () => {
    const w = await phone([RELEASE], { signWith: vi.fn(async () => null) })
    await w.find('[data-testid="dq-approve"]').trigger('click')
    await flushPromises()
    const code = w.find('[data-testid="dq-totp"]')
    expect(code.exists(), 'the code field after the signer gave nothing').toBe(true)
    await code.setValue('654321')
    await w.find('[data-testid="dq-approve"]').trigger('click')
    await flushPromises()
    expect(h.approve).toHaveBeenCalledWith('ch-1', { totp_code: '654321' })
  })
})

describe("a new device's approval in the phone's queue", () => {
  beforeEach(() => {
    h.floor = 'totp'
    h.approve.mockReset().mockResolvedValue({ status: 'approved' })
  })

  it('the count is what can be answered here: this device\'s own approval is not counted', async () => {
    const w = await phone([CHAT, deviceAdd(OWN_TAIL, -10_000)], {
      signWith: vi.fn(async () => null), signReady: false, signBlocked: UNRECORDED, ownDeviceRef: OWN_TAIL,
    })
    const counts = w.emitted('count')!
    expect(counts[counts.length - 1]).toEqual([1])
  })

  it('on a phone that cannot sign, another device\'s approval does not jump ahead of a decision it can answer', async () => {
    const w = await phone([RELEASE, deviceAdd('f'.repeat(24), -10_000)], { signWith: vi.fn(async () => assertion), signReady: false,
      signBlocked: UNRECORDED })
    expect(w.find('[data-testid="dq-presentable"] .dq-verb').text(), 'oldest first: the decision a code answers').toBe('contract.release')
    expect(w.find('[data-testid="dq-totp"]').exists(), 'and it can be answered with a code').toBe(true)
  })

  it('goes first, never behind the decision it would unblock', async () => {
    const w = await phone([CHAT, deviceAdd('f'.repeat(24), -10_000)], { signWith: vi.fn(async () => assertion), signReady: true })
    expect(w.find('[data-testid="dq-presentable"] .dq-verb').text()).toBe('device_add')
    expect(w.find('[data-testid="dq-queue"]').text()).toContain('chat.approval')
  })

  it("this device's own approval is said as a wait, with its code, and never offered here", async () => {
    const w = await phone([CHAT, deviceAdd(OWN_TAIL, -10_000)], {
      signWith: vi.fn(async () => null), signReady: false, signBlocked: UNRECORDED, ownDeviceRef: OWN_TAIL,
      ownDeviceCode: 'XZH-VS3',
    })
    const wait = w.find('[data-testid="dq-own-device-add"]')
    expect(wait.exists(), 'the wait is said').toBe(true)
    expect(wait.text(), 'with the code this device shows (V0683 83-DW: from the device, not the row)').toContain('XZH-VS3')
    expect(w.find('[data-testid="dq-presentable"] .dq-verb').text(), 'the answerable decision is the chat approval').toBe('chat.approval')
    expect(w.find('[data-testid="dq-queue"]').exists(), 'nothing else waits behind it').toBe(false)
  })

  it('once the registry holds this device\'s key, its own approval is no longer said as a wait', async () => {
    // the other device approved it a moment ago: this phone signs now, and the queue reads the approval as done at
    // its next read; until then it must not say "Until then this device cannot sign" beside a key that signs
    const w = await phone([CHAT, deviceAdd(OWN_TAIL, -10_000)], {
      signWith: vi.fn(async () => assertion), signReady: true, ownDeviceRef: OWN_TAIL,
    })
    expect(w.find('[data-testid="dq-own-device-add"]').exists(), 'no wait beside a key that signs').toBe(false)
    expect(w.find('[data-testid="dq-presentable"] .dq-verb').text(), 'and the decision it waited for is answerable')
      .toBe('chat.approval')
  })

  it('names the enrolled devices that can approve it, and the way out where none can be reached', async () => {
    const approvers = [
      { id: 5, name: 'Chrome on Linux', form: 'desk', enrolledAt: '2026-12-01T09:00:00Z', lastUsedAt: '2026-12-05T18:30:00Z' },
      { id: 6, name: null, form: null, enrolledAt: '2026-10-02T08:00:00Z', lastUsedAt: null },
    ]
    const w = await phone([CHAT, deviceAdd(OWN_TAIL, -10_000)], {
      signWith: vi.fn(async () => null), signReady: false, signBlocked: UNRECORDED, ownDeviceRef: OWN_TAIL, approvers,
    })
    const wait = w.find('[data-testid="dq-own-device-add"]')
    expect(wait.text(), 'no "there" without saying where').not.toContain('open Approvals there')
    const items = w.findAll('[data-testid="dq-approvers"] li')
    expect(items.length).toBe(2)
    expect(items[0].text()).toContain('Chrome on Linux')
    expect(items[0].text()).toContain('desk')
    expect(items[0].text()).toContain('enrolled')
    expect(items[0].text()).toContain('2026')
    expect(items[0].text()).toContain('last used')
    // V0684 84-DA: a device, as the removal lines and the device list name it
    expect(items[1].text()).toContain('A device with no name')
    expect(items[1].text()).toContain('phone or desk')
    expect(items[1].text()).toContain('no use recorded')
    const out = w.find('[data-testid="dq-way-out"]')
    expect(out.exists(), 'the way out, in words').toBe(true)
    expect(out.text()).toContain('Pocket Frame')
    expect(out.text()).toContain('authenticator app')
    expect(out.text()).toContain('first device')
    expect(w.find('[data-testid="dq-way-out-door"]').attributes('href')).toBe('#/pocket-frame')
  })
})
