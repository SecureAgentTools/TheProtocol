/**
 * V0683 83-DW: the queue's answers to a device removal's prompts.
 *
 * - A device removal's prompt is approved with the code the screen that asked it shows, typed here, as a new device's
 *   is: the field and its words name that screen, never a new device (the registry lists the prompt with
 *   match_code_required; the action type alone asks for it too).
 * - The prompt that cancels a waiting removal cannot be declined: no Deny, and the queue says what to do instead.
 * - A refusal the registry sends as an object is said in its words, never as the encoded object.
 * BASE (4b8942a6a): the removal's field spoke of a new device, the cancel's prompt offered Deny, a refused deny showed
 * the registry's JSON text.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const REMOVE = {
  id: 'ch-rm', mandate_id: null, action_type: 'device_key_remove', action_ref: 'device_key_remove:7',
  facts: { device: 'Pixel 9' }, challenge_hash: 'ab', created_at: iso(-10_000), expires_at: iso(600_000),
  facts_digest: 'd4', posture: 'swift', methods: ['device'], match_code_required: true,
}
const CANCEL = {
  id: 'ch-cx', mandate_id: null, action_type: 'device_removal.cancel', action_ref: 'device_removal.cancel:drm_1',
  facts: { removal: 'drm_1' }, challenge_hash: 'cd', created_at: iso(-10_000), expires_at: iso(600_000),
  facts_digest: 'd5', posture: 'swift', methods: ['device'],
}
const CHAT = {
  id: 'ch-2', mandate_id: null, action_type: 'chat.approval', action_ref: 'apr_1',
  facts: { title: 'Roll the release' }, challenge_hash: 'ef', created_at: iso(-60_000), expires_at: iso(600_000),
  facts_digest: 'd2', posture: 'swift', methods: ['device'],
}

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
/** the registry's error handler sends an object detail as JSON text (errors.py) */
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

describe("a device removal's prompt takes the code the screen that asked it shows", () => {
  beforeEach(() => {
    h.approve.mockReset().mockResolvedValue({ status: 'approved' })
    h.deny.mockReset().mockResolvedValue({ status: 'denied' })
  })

  it('the field names the screen that asked the removal, and the code rides the approval', async () => {
    const w = await phone([REMOVE])
    expect(w.find('[data-testid="dq-match"]').text()).toContain('the screen that asked this removal shows')
    expect(w.find('[data-testid="dq-match"]').text()).not.toContain('new device')
    await press(w)
    expect(h.approve).not.toHaveBeenCalled()
    expect(msgText(w)).toContain('Type the code the screen that asked this removal shows before you approve it.')
    await w.find('[data-testid="dq-match-code"]').setValue('HWQ-WPH')
    await press(w)
    expect(h.approve).toHaveBeenCalledWith('ch-rm', { ...assertion, match_code: 'HWQ-WPH' })
  })

  it('the action type alone asks for the code (a list that does not flag it)', async () => {
    const w = await phone([{ ...REMOVE, match_code_required: undefined }])
    expect(w.find('[data-testid="dq-match-code"]').exists()).toBe(true)
  })

  it('a wrong code and the last wrong code are said for the removal', async () => {
    h.approve.mockRejectedValueOnce(refusal(403, { error: 'match_code_mismatch', tries_left: 2, message: 'x' }))
    const w = await phone([REMOVE])
    await w.find('[data-testid="dq-match-code"]').setValue('AAA-AAA')
    await press(w)
    expect(msgText(w)).toBe('That is not the code the screen that asked this removal shows. 2 tries left.')
    h.approve.mockRejectedValueOnce(refusal(403, { error: 'match_code_refused', message: 'x' }))
    await w.find('[data-testid="dq-match-code"]').setValue('AAA-AAA')
    await press(w)
    expect(msgText(w)).toContain('this removal was refused')
  })

  it("the cancel's prompt offers no Deny, and says what to do instead", async () => {
    const w = await phone([CANCEL])
    expect(w.find('[data-testid="dq-deny"]').exists(), 'no Deny').toBe(false)
    expect(w.find('[data-testid="dq-not-deniable"]').text()).toContain('cannot be declined')
    expect(w.find('[data-testid="dq-approve"]').exists(), 'Approve stays').toBe(true)
  })

  it('control: any other prompt is denied as before, with no note', async () => {
    const w = await phone([CHAT])
    expect(w.find('[data-testid="dq-not-deniable"]').exists()).toBe(false)
    await w.find('[data-testid="dq-deny"]').trigger('click')
    await w.find('[data-testid="dq-deny-not_now"]').trigger('click')
    await flushPromises()
    expect(h.deny).toHaveBeenCalledWith('ch-2', 'not_now')
  })

  it('a refused deny is said in its words, never as the encoded object', async () => {
    h.deny.mockRejectedValue(refusal(409, { error: 'not_deniable', message: 'This prompt cannot be declined.' }))
    const w = await phone([CHAT])
    await w.find('[data-testid="dq-deny"]').trigger('click')
    await w.find('[data-testid="dq-deny-never"]').trigger('click')
    await flushPromises()
    expect(msgText(w)).toBe('This prompt cannot be declined.')
  })
})
