/**
 * V0683 83-DW: a new device is approved with the code it shows, typed on the approving device.
 *
 * - The approving screen never shows the code (the registry no longer sends it): the person types the code the new
 *   device shows, asked before any fingerprint, and it rides the approval (`match_code`). A wrong one is said with the
 *   tries left; the last refuses the new device. Every other decision takes no code.
 * - The desk's own enrolment takes the registry's steps: an enrolled device's approval (it waits, with the code the
 *   registry names for this desk) and, for the account's first device with two-factor sign-in, a code asked in this pane.
 * - The way out where no enrolled device can be reached names the day a removal by code waits.
 * BASE (V0683 83-PC, 12c6a3c84): no code field and no `match_code`; the desk's enrolment stops at the first 428.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const OWN_TAIL = 'a1b2c3d4e5f6a7b8c9d0e1f2'
const ADD = {
  id: 'ch-add', mandate_id: null, action_type: 'device_add', action_ref: `device_add:wreg_9:${'f'.repeat(24)}`,
  facts: { device: 'Pixel 9' }, challenge_hash: 'ef', created_at: iso(-10_000), expires_at: iso(600_000),
  facts_digest: 'd3', posture: 'swift', methods: ['device'], match_code_required: true,
}
const CHAT = {
  id: 'ch-2', mandate_id: null, action_type: 'chat.approval', action_ref: 'apr_1',
  facts: { title: 'Roll the release' }, challenge_hash: 'cd', created_at: iso(-60_000), expires_at: iso(600_000),
  facts_digest: 'd2', posture: 'swift', methods: ['device'],
}

const h = vi.hoisted(() => ({
  pending: vi.fn(), approve: vi.fn(), options: vi.fn(), register: vi.fn(), selfRegister: vi.fn(), sign: vi.fn(),
  deskAllowed: false,
}))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending,
    pendingIntents: vi.fn(async () => ({ items: [], available: true })),
    receipts: vi.fn(async () => ({ receipts: [], count: 0 })),
    ackChallenge: vi.fn(async () => ({})),
    approveChallenge: h.approve,
    denyChallenge: vi.fn(async () => ({ status: 'denied' })),
    webauthnSelfOptions: h.options,
    webauthnSelfRegister: h.selfRegister,
  },
}))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({
    posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => h.deskAllowed),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}),
  }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: true, platformAvailable: vi.fn(async () => true), register: h.register, sign: h.sign }),
}))

import DecisionQueue from './DecisionQueue.vue'

const assertion = { device_id: 4, credential_id: 'c', authenticator_data: 'a', client_data_json: 'j', signature: 's' }
const refusal = (detail: Record<string, unknown>) => Object.assign(new Error('Request failed with status code 403'), {
  response: { status: 403, data: { detail } },
})
const stepUp = (methods: string[], facts: Record<string, unknown> = {}) => Object.assign(
  new Error('Request failed with status code 428'), { response: { status: 428, data: { error: 'step_up_required', step_up: {
    reason: 'a new device', challenge_id: 'lch_e', challenge_hash: 'aa', methods, facts,
    expires_at: iso(600_000) } } } })

async function mounted(rows: any[], props: Record<string, unknown>) {
  h.pending.mockReset().mockResolvedValue({ challenges: rows })
  const w = mount(DecisionQueue, { props, global: { stubs: { Icon: true } } })
  await flushPromises()
  // the read floor counts from the moment the card was presented: one tick of the queue's clock passes it (floor 0)
  await new Promise((r) => setTimeout(r, 1100))
  await flushPromises()
  return w
}
const phone = (rows: any[], extra: Record<string, unknown> = {}) =>
  mounted(rows, { variant: 'phone', signWith: vi.fn(async () => assertion), signReady: true, ...extra })
const msgText = (w: ReturnType<typeof mount>) => w.find('[data-testid="dq-msg"]').text()
async function press(w: ReturnType<typeof mount>) {
  await w.find('[data-testid="dq-approve"]').trigger('click')
  await flushPromises()
}

describe("a new device's approval takes the code that device shows", () => {
  beforeEach(() => {
    h.deskAllowed = false
    h.approve.mockReset().mockResolvedValue({ status: 'approved' })
  })

  it('asks for the code before any fingerprint, and sends it with the signature', async () => {
    const signWith = vi.fn(async () => assertion)
    const w = await phone([ADD], { signWith })
    expect(w.find('[data-testid="dq-match-code"]').exists(), 'the field').toBe(true)
    expect(w.text(), 'the row carries no code to show').not.toMatch(/[2-9A-Z]{3}-[2-9A-Z]{3}/)
    await press(w)
    expect(signWith, 'no fingerprint asked before the code').not.toHaveBeenCalled()
    expect(h.approve).not.toHaveBeenCalled()
    expect(msgText(w)).toContain('Type the code the new device shows')
    await w.find('[data-testid="dq-match-code"]').setValue('xzh vs3')
    await press(w)
    expect(signWith).toHaveBeenCalledTimes(1)
    expect(h.approve).toHaveBeenCalledWith('ch-add', { ...assertion, match_code: 'xzh vs3' })
  })

  it('a wrong code: the tries left are said, and the field is emptied for the next', async () => {
    h.approve.mockRejectedValue(refusal({ error: 'match_code_mismatch', tries_left: 2, message: 'x' }))
    const w = await phone([ADD])
    await w.find('[data-testid="dq-match-code"]').setValue('AAA-AAA')
    await press(w)
    expect(msgText(w)).toContain('That is not the code the new device shows. 2 tries left.')
    expect((w.find('[data-testid="dq-match-code"]').element as HTMLInputElement).value).toBe('')
  })

  it('the last wrong code: the new device is refused, said so, and the queue reads again', async () => {
    h.approve.mockRejectedValue(refusal({ error: 'match_code_refused', message: 'x' }))
    const w = await phone([ADD])
    const reads = h.pending.mock.calls.length
    await w.find('[data-testid="dq-match-code"]').setValue('AAA-AAA')
    await press(w)
    expect(msgText(w)).toContain('the new device was refused')
    expect(h.pending.mock.calls.length, 'read again').toBeGreaterThan(reads)
  })

  it('control: any other decision takes no code', async () => {
    const w = await phone([CHAT])
    expect(w.find('[data-testid="dq-match-code"]').exists()).toBe(false)
    await press(w)
    expect(h.approve).toHaveBeenCalledWith('ch-2', assertion)
  })

  it("this device's own approval names the code this device shows, and the way out names the day a removal by code waits", async () => {
    const own = { ...ADD, id: 'ch-own', action_ref: `device_add:wreg_9:${OWN_TAIL}` }
    const w = await phone([CHAT, own], { signWith: vi.fn(async () => null), signReady: false, ownDeviceRef: OWN_TAIL,
                                         ownDeviceCode: 'XZH-VS3' })
    const wait = w.find('[data-testid="dq-own-device-add"]')
    expect(wait.text()).toContain('XZH-VS3')
    expect(wait.text(), 'where Approvals is on a desk').toContain('Pocket mode, then Approvals')
    const out = w.find('[data-testid="dq-way-out"]').text()
    expect(out).toContain('24 hours')
    expect(out).toContain('cancel')
  })
})

describe("the desk's own enrolment takes the registry's steps", () => {
  beforeEach(() => {
    localStorage.clear()
    h.deskAllowed = true
    h.options.mockReset().mockResolvedValue({ challenge: 'c' })
    h.register.mockReset().mockResolvedValue({ attestation_object: 'ao', client_data_json: 'cj' })
    h.selfRegister.mockReset()
  })

  it('waits for an enrolled device, saying the code the registry names for this desk, and finishes once approved', async () => {
    h.selfRegister.mockRejectedValueOnce(stepUp(['device'], { code: 'XZH-VS3' }))
      .mockResolvedValue({ ok: true, device_id: 8, credential_id: 'cred-8' })
    const w = await mounted([CHAT], { variant: 'desk' })
    await w.find('[data-testid="dq-enrol"]').trigger('click')
    await flushPromises()
    // V0684 84-DA: and the hourly limit's 429, said in the queue's own words (no rate-limit notice)
    expect(h.selfRegister.mock.calls[0][1], 'the 428 is an answer, not an alarm')
      .toEqual({ expectedStatuses: [410, 428, 429], quietRateLimit: true })
    expect(msgText(w)).toContain('XZH-VS3')
    await vi.waitFor(() => expect(h.selfRegister).toHaveBeenCalledTimes(2), { timeout: 6000, interval: 100 })
    await flushPromises()
    expect(h.selfRegister.mock.calls[1][0]).toEqual({ attestation_object: 'ao', client_data_json: 'cj', confirm_challenge_id: 'lch_e' })
    expect(JSON.parse(localStorage.getItem('ckd_desk_signer') || 'null')).toEqual({ device_id: 8, credential_id: 'cred-8' })
    expect(msgText(w)).toContain('can now sign')
  }, 15_000)

  it("the account's first device with two-factor sign-in: the code is asked in this pane, never the browser's prompt", async () => {
    const prompt = vi.fn(() => '999999'); vi.stubGlobal('prompt', prompt)
    h.selfRegister.mockRejectedValueOnce(stepUp(['totp'])).mockResolvedValue({ ok: true, device_id: 9, credential_id: 'cred-9' })
    const w = await mounted([CHAT], { variant: 'desk' })
    await w.find('[data-testid="dq-enrol"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="dq-enrol-ask"]').exists(), 'asked here').toBe(true)
    await w.find('[data-testid="dq-enrol-code"]').setValue('123456')
    await w.find('[data-testid="dq-enrol-ask"]').trigger('submit')
    await flushPromises()
    expect(prompt).not.toHaveBeenCalled()
    expect(h.selfRegister.mock.calls[1][0]).toEqual({ attestation_object: 'ao', client_data_json: 'cj', totp_code: '123456' })
    expect(JSON.parse(localStorage.getItem('ckd_desk_signer') || 'null')).toEqual({ device_id: 9, credential_id: 'cred-9' })
    vi.unstubAllGlobals()
  })
})
