/**
 * V0683 83-DX: the queue's answers to a removal's prompt and to an account recovery's.
 *
 * - A device removal's own prompt cannot be declined (the registry refuses it): no Deny, and the note says to leave it
 *   (it expires on its own) or to approve it only for a removal asked by the person. The cancel's prompt keeps its note.
 * - An account recovery's prompt is approved with the code the screen that asked it shows, typed here: the field and its
 *   words name that recovery (the action type alone asks for it, as the list flags it too).
 * - A new device's prompt still offers Deny (an owner declines a device they are not adding).
 * BASE (a089184e7): Deny on a removal's prompt; no code field on a recovery's.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const base = { mandate_id: null, created_at: iso(-10_000), expires_at: iso(600_000), posture: 'swift', methods: ['device'] }
const REMOVE = { ...base, id: 'ch-rm', action_type: 'device_key_remove', action_ref: 'device:7', facts: { device: 'Pixel 9' },
  challenge_hash: 'ab', facts_digest: 'd4', match_code_required: true }
const CANCEL = { ...base, id: 'ch-cx', action_type: 'device_removal.cancel', action_ref: 'removal:drm_1',
  facts: { removal: 'drm_1' }, challenge_hash: 'cd', facts_digest: 'd5' }
const RECOVERY = { ...base, id: 'ch-rc', action_type: 'device_keys.recovery', action_ref: 'recovery:42',
  facts: { action: 'Remove every device key of another account (account recovery)', account: 42 },
  challenge_hash: 'ef', facts_digest: 'd6' }
const NEW_DEVICE = { ...base, id: 'ch-add', action_type: 'device_add', action_ref: 'device_add:wreg_1:aa',
  facts: { device: 'Pixel 9' }, challenge_hash: 'gh', facts_digest: 'd7', match_code_required: true }

const h = vi.hoisted(() => ({ pending: vi.fn(), approve: vi.fn(), deny: vi.fn() }))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending,
    pendingIntents: vi.fn(async () => ({ items: [], available: true })),
    receipts: vi.fn(async () => ({ receipts: [], count: 0 })),
    ackChallenge: vi.fn(async () => ({})),
    approveChallenge: h.approve,
    denyChallenge: h.deny,
  },
}))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({
    posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => false),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}),
  }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: true, platformAvailable: vi.fn(async () => true), register: vi.fn(), sign: vi.fn() }),
}))

import DecisionQueue from './DecisionQueue.vue'

const assertion = { device_id: 4, credential_id: 'c', authenticator_data: 'a', client_data_json: 'j', signature: 's' }
const refusal = (status: number, detail: Record<string, unknown>) => Object.assign(
  new Error(`Request failed with status code ${status}`),
  { response: { status, data: { detail: JSON.stringify(detail), error: { detail: JSON.stringify(detail) } } } })

async function phone(rows: any[]) {
  h.pending.mockReset().mockResolvedValue({ challenges: rows })
  const w = mount(DecisionQueue, { props: { variant: 'phone', signWith: vi.fn(async () => assertion), signReady: true },
                                   global: { stubs: { Icon: true } } })
  await flushPromises()
  await new Promise((r) => setTimeout(r, 1100))
  await flushPromises()
  return w
}
const msgText = (w: ReturnType<typeof mount>) => w.find('[data-testid="dq-msg"]').text()
async function press(w: ReturnType<typeof mount>) {
  await w.find('[data-testid="dq-approve"]').trigger('click')
  await flushPromises()
}

describe("a removal's prompt is never declined, and an account recovery's takes its code", () => {
  beforeEach(() => {
    h.approve.mockReset().mockResolvedValue({ status: 'approved' })
    h.deny.mockReset().mockResolvedValue({ status: 'denied' })
  })

  it("a removal's prompt offers no Deny, and says to leave it or approve only a removal of one's own", async () => {
    const w = await phone([REMOVE])
    expect(w.find('[data-testid="dq-deny"]').exists(), 'no Deny').toBe(false)
    const note = w.find('[data-testid="dq-not-deniable"]').text()
    expect(note).toContain('leave it, and it expires on its own')
    expect(note).toContain('only if you asked this removal yourself')
    expect(w.find('[data-testid="dq-approve"]').exists(), 'Approve stays').toBe(true)
  })

  it("control: the cancel's prompt keeps its own note", async () => {
    const w = await phone([CANCEL])
    expect(w.find('[data-testid="dq-deny"]').exists()).toBe(false)
    expect(w.find('[data-testid="dq-not-deniable"]').text()).toContain('approve it to keep the device')
  })

  it("control: a new device's prompt still offers Deny", async () => {
    const w = await phone([NEW_DEVICE])
    expect(w.find('[data-testid="dq-not-deniable"]').exists()).toBe(false)
    await w.find('[data-testid="dq-deny"]').trigger('click')
    await w.find('[data-testid="dq-deny-not_now"]').trigger('click')
    await flushPromises()
    expect(h.deny).toHaveBeenCalledWith('ch-add', 'not_now')
  })

  it("an account recovery's prompt asks for the code the screen that asked it shows, and sends it", async () => {
    const w = await phone([RECOVERY])
    const field = w.find('[data-testid="dq-match"]')
    expect(field.exists(), 'the type alone asks for the code').toBe(true)
    expect(field.text()).toContain('the screen that asked this account recovery shows')
    expect(field.text()).not.toContain('new device')
    await press(w)
    expect(h.approve).not.toHaveBeenCalled()
    expect(msgText(w)).toBe('Type the code the screen that asked this account recovery shows before you approve it.')
    await w.find('[data-testid="dq-match-code"]').setValue('HWQ-WPH')
    await press(w)
    expect(h.approve).toHaveBeenCalledWith('ch-rc', { ...assertion, match_code: 'HWQ-WPH' })
  })

  it("a wrong code and the last wrong code are said for the account recovery", async () => {
    h.approve.mockRejectedValueOnce(refusal(403, { error: 'match_code_mismatch', tries_left: 2, message: 'x' }))
    const w = await phone([RECOVERY])
    await w.find('[data-testid="dq-match-code"]').setValue('AAA-AAA')
    await press(w)
    expect(msgText(w)).toBe('That is not the code the screen that asked this account recovery shows. 2 tries left.')
    h.approve.mockRejectedValueOnce(refusal(403, { error: 'match_code_refused', message: 'x' }))
    await w.find('[data-testid="dq-match-code"]').setValue('AAA-AAA')
    await press(w)
    expect(msgText(w)).toContain('this account recovery was refused')
  })
})
