/**
 * V0684 84-DA: a decision that only an enrolled device's fingerprint answers, on a device that holds no key to sign it.
 *
 * - A new device's approval on such a device (a desk without a reader, a phone whose key the registry has not
 *   recorded) offered a code field and Approve: the code was taken, and then "cannot sign". Nothing on that device can
 *   answer it. The queue now says which enrolled devices answer it and with what (their fingerprint or screen lock),
 *   offers no code field and no Approve, names the way out where none of them can be reached (a removal by code, which
 *   waits 24 hours) with the time left of a removal that already waits, and keeps Deny.
 * - "Enable signing on this device" is not offered for a decision that manages the account's devices: enabling it would
 *   wait for the same enrolled devices.
 * - The desk's own enrolment asks its enrolled devices once per press (the registry answers the press from its one ask
 *   and ends it, 410, once the ask lapsed; the pane says so), and the hourly limit's refusal says when a new ask opens,
 *   to the minute after it, in words true for an account with or without enrolled devices, in the pane (no rate-limit
 *   notice).
 * - Where the device holds a key, or the decision takes a code, nothing changes.
 * - This device's own approval is said as a wait only while its ask is open, on the pane's clock: once one press is one
 *   ask, a lapsed ask is not asked again, and no code that answers nothing stays beside "ask lapsed".
 * - A browser with no fingerprint or screen lock cannot hold a key: there, "Enable signing on this device" is neither
 *   offered nor suggested (as Pocket says on the same browser), and the way out ends with signing enabled on a device
 *   that has one. Where the browser does not say, the button stays and asks at the press, as before.
 *
 * BASE (fe0bba062): the code field and Approve on a device that cannot sign, no devices named, no way out or time
 * left, "Enable signing" for a new device's approval, three asks per press of the desk's enrolment, the limit's
 * refusal said as the server's sentence, and this device's own wait said until the queue's next read; on a browser
 * with no fingerprint or screen lock, "Enable signing on this device" offered and suggested. RED on 5764382d3: the
 * enrolment's end (the pane stopped before the registry ended its ask) and the limit's sentence (the enrolled devices
 * named, the minute shown rounded down).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const row = (id: string, action_type: string, extra: Record<string, unknown> = {}) => ({
  id, mandate_id: null, action_type, action_ref: `${action_type}:ref`, facts: {}, challenge_hash: 'ab',
  created_at: iso(-10_000), expires_at: iso(600_000), facts_digest: 'd', posture: 'swift', methods: ['device'], ...extra,
})
const ADD = row('ch-add', 'device_add', { action_ref: `device_add:wreg_9:${'f'.repeat(24)}`, match_code_required: true })
const REMOVE = row('ch-rm', 'device_key_remove', { match_code_required: true })
const RECOVER = row('ch-rec', 'device_keys.recovery', { match_code_required: true })
const CHAT = row('ch-chat', 'chat.approval')
const RELEASE = row('ch-rel', 'contract.release', { methods: ['device', 'totp'] })
const DEVICES = [
  { id: 3, label: 'Pixel 9', form: 'phone', webauthn_enrolled: true, webauthn_credential_id: 'P9',
    webauthn_enrolled_at: '2026-12-01T09:00:00Z', last_signed_at: null },
  { id: 4, label: 'Old desk', form: 'desk', webauthn_enrolled: true, webauthn_credential_id: 'D1',
    webauthn_enrolled_at: '2026-11-01T09:00:00Z', last_signed_at: '2026-12-10T18:30:00Z',
    removal: { id: 'rm_1', kind: 'by_code', via: 'totp', requested_at: iso(-3_600_000), due_at: iso((22 * 60 + 5) * 60_000) } },
]

const h = vi.hoisted(() => ({
  pending: vi.fn(), approve: vi.fn(), deny: vi.fn(), options: vi.fn(), register: vi.fn(), selfRegister: vi.fn(),
  listMine: vi.fn(), deskAllowed: true, platform: true as boolean | 'throws',
}))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending,
    pendingIntents: vi.fn(async () => ({ items: [], available: true })),
    receipts: vi.fn(async () => ({ receipts: [], count: 0 })),
    ackChallenge: vi.fn(async () => ({})),
    approveChallenge: h.approve,
    denyChallenge: h.deny,
    webauthnSelfOptions: h.options,
    webauthnSelfRegister: h.selfRegister,
  },
}))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: { listMine: h.listMine } }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({
    posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => h.deskAllowed),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}),
  }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: true, register: h.register, sign: vi.fn(),
    platformAvailable: vi.fn(async () => { if (h.platform === 'throws') throw new Error('not said'); return h.platform }) }),
}))

import DecisionQueue from './DecisionQueue.vue'

async function mounted(rows: any[], props: Record<string, unknown>) {
  h.pending.mockReset().mockResolvedValue({ challenges: rows })
  const w = mount(DecisionQueue, { props, global: { stubs: { Icon: true } } })
  await flushPromises()
  await new Promise((r) => setTimeout(r, 1100))   // the read floor counts from the moment the card was presented
  await flushPromises()
  return w
}
const keylessDesk = (rows: any[]) => mounted(rows, { variant: 'desk' })
const has = (w: ReturnType<typeof mount>, id: string) => w.find(`[data-testid="${id}"]`).exists()
const text = (w: ReturnType<typeof mount>, id: string) => w.find(`[data-testid="${id}"]`).text()

beforeEach(() => {
  localStorage.clear()
  h.deskAllowed = true
  h.platform = true
  h.approve.mockReset().mockResolvedValue({ status: 'approved' })
  h.deny.mockReset().mockResolvedValue({ status: 'denied' })
  h.listMine.mockReset().mockResolvedValue({ devices: DEVICES, total: DEVICES.length })
})

describe('a decision only an enrolled device answers, on a device with no key', () => {
  it("a desk with no key, a new device's approval: which devices answer it, with what, and the way out; no code field, no Approve", async () => {
    const w = await keylessDesk([ADD])
    expect(has(w, 'dq-sign-elsewhere'), 'where it is answered').toBe(true)
    const why = text(w, 'dq-cannot-sign')
    expect(why).toContain('This desk holds no signing key.')
    expect(why).toContain("Approve this new device on one of your enrolled devices, with that device's fingerprint or screen lock")
    expect(why).toContain('A device that is not enrolled cannot approve it.')
    const approvers = w.findAll('[data-testid="dq-sign-elsewhere-approvers"] li').map((li) => li.text())
    expect(approvers).toHaveLength(2)
    expect(approvers[0].startsWith('Pixel 9 · phone · enrolled ')).toBe(true)
    expect(approvers[1].startsWith('Old desk · desk · enrolled ')).toBe(true)
    const out = text(w, 'dq-sign-elsewhere-way-out')
    expect(out).toContain('Pocket Frame')
    expect(out).toContain('waits 24 hours')
    expect(out).toContain('the new device enrols as your account\'s first device')
    expect(text(w, 'dq-removal-left-rm_1')).toContain('A removal already waits: Old desk, due ')
    expect(text(w, 'dq-removal-left-rm_1')).toContain('(22 h 5 min left)')
    expect(w.find('[data-testid="dq-sign-elsewhere-door"]').attributes('href')).toBe('#/pocket-frame')
    expect(has(w, 'dq-match'), 'no code field that cannot work').toBe(false)
    expect(has(w, 'dq-approve'), 'no Approve that cannot work').toBe(false)
    expect(has(w, 'dq-enrol'), 'enabling signing here would wait for the same devices').toBe(false)
    expect(has(w, 'dq-deny'), 'refusing needs no key').toBe(true)
    w.unmount()
  })

  it("a phone whose key the registry has not recorded: the same, with the devices the surface passed", async () => {
    const approvers = [{ id: 3, name: 'Pixel 9', form: 'phone', enrolledAt: '2026-12-01T09:00:00Z', lastUsedAt: null }]
    const w = await mounted([ADD], { variant: 'phone', signWith: vi.fn(), signReady: false,
      signBlocked: 'This device has no signing key yet.', approvers, removals: [] })
    expect(text(w, 'dq-cannot-sign')).toContain('This device has no signing key yet. Approve this new device on one of your enrolled devices')
    expect(w.findAll('[data-testid="dq-sign-elsewhere-approvers"] li').map((li) => li.text())[0]).toContain('Pixel 9 · phone')
    expect(has(w, 'dq-match')).toBe(false)
    expect(has(w, 'dq-approve')).toBe(false)
    expect(h.listMine, 'the surface read them already').not.toHaveBeenCalled()
    w.unmount()
  })

  it("a key's removal and an account recovery: where they are approved, without the way out (they are that way)", async () => {
    const rm = await keylessDesk([REMOVE])
    expect(text(rm, 'dq-cannot-sign')).toContain("Approve this removal on one of your enrolled devices, with that device's fingerprint or screen lock")
    expect(has(rm, 'dq-sign-elsewhere-way-out')).toBe(false)
    expect(has(rm, 'dq-match')).toBe(false)
    expect(has(rm, 'dq-approve')).toBe(false)
    rm.unmount()
    const rec = await keylessDesk([RECOVER])
    expect(text(rec, 'dq-cannot-sign')).toContain('Approve this account recovery on one of your enrolled devices')
    expect(has(rec, 'dq-sign-elsewhere-way-out')).toBe(false)
    expect(has(rec, 'dq-deny'), 'a recovery can be declined here').toBe(true)
    rec.unmount()
  })

  it('a chat approval on a desk with no key: why and where, the way out, and Enable signing stays', async () => {
    const w = await keylessDesk([CHAT])
    expect(text(w, 'dq-cannot-sign')).toContain('This desk holds no signing key. This decision takes the fingerprint of an enrolled device')
    expect(text(w, 'dq-sign-elsewhere-way-out')).toContain('enable signing on this device')
    expect(has(w, 'dq-approve')).toBe(false)
    expect(has(w, 'dq-enrol')).toBe(true)
    w.unmount()
  })

  it('a failed read of the devices still says where and with what; the devices are read once per decision', async () => {
    h.listMine.mockRejectedValue(Object.assign(new Error('502'), { response: { status: 502 } }))
    const w = await keylessDesk([ADD])
    expect(text(w, 'dq-cannot-sign')).toContain("with that device's fingerprint or screen lock")
    expect(has(w, 'dq-sign-elsewhere-approvers')).toBe(false)
    await new Promise((r) => setTimeout(r, 1100))
    await flushPromises()
    expect(h.listMine).toHaveBeenCalledTimes(1)
    w.unmount()
  })
})

describe('a browser with no fingerprint or screen lock: enabling signing here is neither offered nor suggested', () => {
  it('a chat approval on such a desk: no Enable signing; the why and the way out point to a device that has one', async () => {
    h.platform = false
    const w = await keylessDesk([CHAT])
    expect(has(w, 'dq-enrol'), 'no Enable signing that cannot work on this browser').toBe(false)
    const why = text(w, 'dq-cannot-sign')
    expect(why).toContain('This desk holds no signing key. This browser has no fingerprint or screen lock, so it cannot hold a signing key')
    expect(why).toContain("confirm this decision on one of your enrolled devices, with that device's fingerprint or screen lock")
    expect(why).not.toContain('enable signing on this device')
    const out = text(w, 'dq-sign-elsewhere-way-out')
    expect(out).toContain('waits 24 hours')
    expect(out).toContain('enable signing on a device with a fingerprint or screen lock (on a phone, Pocket, then Approvals)')
    expect(out).not.toContain('enable signing on this device')
    expect(has(w, 'dq-approve')).toBe(false)
    expect(has(w, 'dq-deny'), 'refusing needs no key').toBe(true)
    w.unmount()
  })

  it('such a phone, whose key the registry has not recorded: the why does not suggest enabling signing there', async () => {
    h.platform = false
    const approvers = [{ id: 3, name: 'Pixel 9', form: 'phone', enrolledAt: '2026-12-01T09:00:00Z', lastUsedAt: null }]
    const w = await mounted([CHAT], { variant: 'phone', signWith: vi.fn(), signReady: false,
      signBlocked: 'This device has no signing key yet.', approvers, removals: [] })
    const why = text(w, 'dq-cannot-sign')
    expect(why).toContain('This device has no signing key yet. This browser has no fingerprint or screen lock')
    expect(why).not.toContain('enable signing on this device')
    w.unmount()
  })

  it('control: a browser that does not say keeps Enable signing on the desk, which asks at the press as before', async () => {
    h.platform = 'throws'
    const w = await keylessDesk([CHAT])
    expect(has(w, 'dq-enrol')).toBe(true)
    w.unmount()
  })
})

describe('nothing changes where this device can answer, or the decision takes a code', () => {
  it('a desk that holds a key: the code field and Approve, as before', async () => {
    localStorage.setItem('ckd_desk_signer', JSON.stringify({ device_id: 9, credential_id: 'DESK9' }))
    const w = await keylessDesk([ADD])
    expect(has(w, 'dq-sign-elsewhere')).toBe(false)
    expect(has(w, 'dq-match')).toBe(true)
    expect(has(w, 'dq-approve')).toBe(true)
    expect(h.listMine).not.toHaveBeenCalled()
    w.unmount()
  })

  it('a phone that holds a key whose signer gave nothing (a cancelled fingerprint): Approve stays, to try again', async () => {
    const w = await mounted([CHAT], { variant: 'phone', signWith: vi.fn(async () => null), signReady: true })
    await w.find('[data-testid="dq-approve"]').trigger('click')
    await flushPromises()
    expect(text(w, 'dq-cannot-sign'), 'why it did not sign').toContain('fingerprint of an enrolled device')
    expect(has(w, 'dq-sign-elsewhere'), 'this device holds a key: nothing to send elsewhere').toBe(false)
    expect(has(w, 'dq-approve'), 'the press can be tried again').toBe(true)
    expect(h.listMine).not.toHaveBeenCalled()
    expect(h.approve).not.toHaveBeenCalled()
    w.unmount()
  })

  it('a phone that cannot sign a decision that takes a code: the code, as before', async () => {
    const w = await mounted([RELEASE], { variant: 'phone', signWith: vi.fn(), signReady: false,
      signBlocked: 'This device has no signing key yet.', approvers: [], removals: [] })
    expect(has(w, 'dq-sign-elsewhere')).toBe(false)
    expect(has(w, 'dq-totp')).toBe(true)
    expect(has(w, 'dq-approve')).toBe(true)
    w.unmount()
  })
})

describe("the desk's own enrolment: one ask per press, and the hourly limit's time", () => {
  const TTL_S = 120
  /** the registry's side (services/device_enrollment.device_approval): the press's first send asks (a prompt on every
   *  enrolled device); every later send is answered from that ask: while it waits, as it is; once it lapsed, 410 */
  function fakeRegistry() {
    const mints: { id: string; expires: number }[] = []
    const answers: number[] = []
    h.selfRegister.mockReset().mockImplementation(async () => {
      const now = Date.now()
      if (mints.length && mints[0].expires <= now) {
        answers.push(410)
        throw Object.assign(new Error('Request failed with status code 410'), { response: { status: 410, data: {
          detail: "This new device's ask lapsed before an enrolled device approved it." } } })
      }
      if (!mints.length) mints.push({ id: 'lch_1', expires: now + TTL_S * 1000 })
      answers.push(428)
      throw Object.assign(new Error('Request failed with status code 428'), { response: { status: 428, data: {
        error: 'step_up_required', step_up: { reason: 'a new device', challenge_id: mints[0].id, challenge_hash: 'aa',
          methods: ['device'], facts: { code: 'XZH-VS3' }, expires_at: new Date(mints[0].expires).toISOString(),
          ttl_seconds: TTL_S } } } })
    })
    return { mints, answers }
  }
  beforeEach(() => {
    h.options.mockReset().mockResolvedValue({ challenge: 'c' })
    h.register.mockReset().mockResolvedValue({ attestation_object: 'att', client_data_json: 'cdj' })
  })
  afterEach(() => { vi.useRealTimers() })

  it('one press asks the enrolled devices once, then says the ask lapsed and that asking again counts', async () => {
    const { mints, answers } = fakeRegistry()
    const w = await keylessDesk([CHAT])
    vi.useFakeTimers()
    await w.find('[data-testid="dq-enrol"]').trigger('click')
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    expect(mints, 'one ask for one press').toHaveLength(1)
    expect(answers[answers.length - 1], "the press ends with the registry's word, once its ask lapsed").toBe(410)
    expect(answers.filter((a) => a === 410)).toHaveLength(1)
    const said = text(w, 'dq-msg')
    expect(said).toContain("This desk's ask lapsed")
    expect(said).toContain('each ask counts toward an hourly limit')
    w.unmount()
  })

  it("the limit's refusal says when this desk can ask again, to the minute after it, in the pane, as a quiet answer", async () => {
    // a new ask opens 30 seconds into a minute about 26 minutes from now: said as the minute after it
    const before = Date.now()
    const opens = Math.floor((before + 1_560_000) / 60_000) * 60_000 + 30_000
    h.selfRegister.mockReset().mockRejectedValue(Object.assign(new Error('Request failed with status code 429'), {
      response: { status: 429, headers: { 'retry-after': String(Math.ceil((opens - before) / 1000)) },
        data: { detail: 'This account was asked to approve 3 new devices in the last hour' } } }))
    const w = await keylessDesk([CHAT])
    await w.find('[data-testid="dq-enrol"]').trigger('click')
    await flushPromises()
    const at = new Date(Math.floor(opens / 60_000) * 60_000 + 60_000).toLocaleTimeString('en', { hour: '2-digit', minute: '2-digit' })
    const said = text(w, 'dq-msg')
    expect(said).toBe(`This account asked to add a new device as often as an hour allows. This desk can ask again at ${at}.`)
    expect(said, 'true for an account with no enrolled device too').not.toContain('enrolled devices')
    expect(h.selfRegister.mock.calls[0][1]).toEqual({ expectedStatuses: [410, 428, 429], quietRateLimit: true })
    w.unmount()
  })
})

describe("this device's own approval: said as a wait while its ask is open, and no longer once it lapsed", () => {
  afterEach(() => { vi.useRealTimers() })

  it('a lapsed ask leaves no wait and no code beside it, before the next read of the queue', async () => {
    // timers that move with real time (the mount's own pauses), and jump when told to
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const own = 'e'.repeat(24)
    const ask = row('ch-own', 'device_add', { action_ref: `device_add:wreg_7:${own}`, match_code_required: true,
      created_at: new Date(Date.now() - 100_000).toISOString(), expires_at: new Date(Date.now() + 15_000).toISOString() })
    const w = await mounted([ask], { variant: 'phone', signWith: vi.fn(async () => null), signReady: false,
      ownDeviceRef: own, ownDeviceCode: 'XZH-VS3' })
    expect(text(w, 'dq-own-device-add'), 'while its ask is open: the wait, with the code').toContain('XZH-VS3')
    const reads = h.pending.mock.calls.length
    // past the ask's expiry, short of the queue's next read (every 20 s), which would leave it out
    await vi.advanceTimersByTimeAsync(16_000)
    expect(h.pending.mock.calls.length, 'no new read of the queue: the pane says it on its own clock').toBe(reads)
    expect(has(w, 'dq-own-device-add'), 'once it lapsed: no wait, and no code that answers nothing').toBe(false)
    w.unmount()
  })
})
