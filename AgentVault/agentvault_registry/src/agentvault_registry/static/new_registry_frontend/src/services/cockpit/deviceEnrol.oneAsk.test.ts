/**
 * V0684 84-DA: one press is one ask.
 *
 * A new device that waits for one of the account's enrolled devices to approve it sends its registration again until
 * the ask is answered, and every ask counts toward the registry's hourly limit on new-device asks (three). The registry
 * answers every later send of a press from the ask that press made and never asks again for it: while the ask waits it
 * is answered as it is, an enrolled device's approval is spent by the send that names it, and a send after the ask
 * lapsed is answered 410 (nothing added, nobody asked again). The waiting device keeps sending until the registry ends
 * the ask, on the registry's clock: a first answer that arrives late, or a sleep that runs long (a locked screen), cannot
 * end the press early or leave its ask without the device that caused it, and an ask the registry names while the device
 * waits is the one it then waits on.
 * When the limit refuses, the registry's Retry-After says when a new ask opens, and the console says that time, to the
 * minute after it.
 *
 * BASE (fe0bba062): one press over the console's whole wait asks the enrolled devices three times; `askAgainAt` does not
 * exist. RED on 5764382d3: the late first answer, the long sleep and the ask named mid-press (the console ended the
 * press by its own clock: it stopped while its ask still waited, or threw at the registry's 410), and `shownMinute`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { askAgainAt, registerDeviceCredential, shownMinute } from './deviceEnrol'

const TTL_S = 120   // the registry's prompt lifetime (services/stepup.CHALLENGE_TTL_SECONDS)
const body = { attestation_object: 'att', client_data_json: 'cdj' }
const START = new Date('2026-12-11T12:00:00Z').getTime()

type Ask = { id: string; press: number; at: number; expires: number }

function step(ask: Ask, reason = 'an enrolled device approves a new one') {
  return Object.assign(new Error('Request failed with status code 428'), { response: { status: 428, data: {
    error: 'step_up_required', step_up: { challenge_id: ask.id, reason, challenge_hash: 'ab', facts: { code: 'K7Q-29M' },
      methods: ['device'], expires_at: new Date(ask.expires).toISOString(), ttl_seconds: TTL_S } } } })
}

function refusal(status: number, detail: string) {
  return Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })
}

/** The registry's side of the step (services/device_enrollment.device_approval): a press that has not asked asks once
 *  (a mint: a prompt on every enrolled device); every later send of that press is answered from its newest ask: while
 *  it waits, as it is; approved by an enrolled device, spent by the send that names it; approved with a code, 403;
 *  lapsed, 410. Nothing but a press's first send mints.
 *  `answerAfterMs`: how long after the mint its 428 reaches the device (the registry commits, then tells the enrolled
 *  devices, then answers). `approveAt`: when an enrolled device approves the press's newest ask. `codeAt`: when it is
 *  approved with a code instead. `askAgainAt`: a moment after which the registry names a new ask for the press (whatever
 *  made it), to show what the device then waits on. */
function fakeRegistry(o: { answerAfterMs?: number; approveAt?: number | null; codeAt?: number | null;
  askAgainAt?: number | null } = {}) {
  const mints: Ask[] = []
  const sends: { at: number; confirm: string | undefined; answer: number }[] = []
  let press = 1
  const mint = (now: number): Ask => {
    const ask = { id: `lch_${mints.length + 1}`, press, at: now, expires: now + TTL_S * 1000 }
    mints.push(ask)
    return ask
  }
  const post = vi.fn(async (b: Record<string, unknown>) => {
    const now = Date.now()
    const confirm = b.confirm_challenge_id as string | undefined
    const sent = { at: now, confirm, answer: 0 }
    sends.push(sent)
    const answer = (status: number, e: unknown) => { sent.answer = status; return e }
    let own = [...mints].reverse().find((m) => m.press === press)
    if (!own || (o.askAgainAt != null && now >= o.askAgainAt && own.at < o.askAgainAt)) {
      const fresh = mint(now)
      if (o.answerAfterMs) await new Promise((r) => setTimeout(r, o.answerAfterMs))
      throw answer(428, step(fresh))
    }
    const live = own.expires > now
    if (o.codeAt != null && o.codeAt >= own.at && o.codeAt <= now && o.codeAt < own.expires) {
      throw answer(403, refusal(403, "This new device's ask was answered with totp: a new device needs the fingerprint "
        + 'or screen lock of an enrolled device, not a code. Nothing was added, and nobody was asked again.'))
    }
    const approved = o.approveAt != null && o.approveAt >= own.at && o.approveAt < own.expires && o.approveAt <= now
    if (approved && live && confirm === own.id) { sent.answer = 200; return { ok: true } }
    if (live) throw answer(428, step(own, 'waiting for an enrolled device to approve'))
    throw answer(410, refusal(410, "This new device's ask lapsed before an enrolled device approved it."))
  })
  return { post, mints, sends, nextPress: () => { press += 1 } }
}

describe('a waiting device asks its enrolled devices once per press', () => {
  beforeEach(() => { vi.useFakeTimers({ now: START }) })
  afterEach(() => { vi.useRealTimers() })

  it('one press makes exactly one ask, and the device waits on it until the registry ends it', async () => {
    const reg = fakeRegistry()
    const out = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    await expect(out).resolves.toBe('timed_out')
    expect(reg.mints.map((m) => m.id), 'one ask for one press').toEqual(['lch_1'])
    expect(reg.sends.slice(1).every((s) => s.confirm === 'lch_1'), 'every resend names that ask').toBe(true)
    const last = reg.sends[reg.sends.length - 1]
    expect(last.answer, "the press ends with the registry's word").toBe(410)
    expect(last.at, 'and only after its ask lapsed: never left without its waiter').toBeGreaterThanOrEqual(reg.mints[0].expires)
    expect(reg.sends.filter((s) => s.answer === 410), 'and one send learns it').toHaveLength(1)
  })

  it('a first answer that arrives late (the registry told the enrolled devices first) neither ends the press early nor asks again', async () => {
    const reg = fakeRegistry({ answerAfterMs: 3_000 })
    const out = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    await expect(out).resolves.toBe('timed_out')
    expect(reg.mints.map((m) => m.id)).toEqual(['lch_1'])
    expect(reg.sends[reg.sends.length - 1].answer).toBe(410)
  })

  it('a late first answer still takes an approval given late in the ask', async () => {
    const reg = fakeRegistry({ answerAfterMs: 3_000, approveAt: START + 116_500 })
    const out = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    await expect(out).resolves.toBe('registered')
    expect(reg.mints).toHaveLength(1)
  })

  it('a sleep that overshoots the lapse (a locked screen) ends the press with the registry\'s word, asking nobody again', async () => {
    const reg = fakeRegistry()
    let long = true
    const sleep = (ms: number) => new Promise<void>((r) => { setTimeout(r, long ? ms + 180_000 : ms); long = false })
    const out = registerDeviceCredential(reg.post, body, () => {}, { sleep })
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    await expect(out).resolves.toBe('timed_out')
    expect(reg.mints.map((m) => m.id)).toEqual(['lch_1'])
    expect(reg.sends.map((s) => s.answer)).toEqual([428, 410])
  })

  it('an approval the device slept through is not spent after the lapse, and nobody is asked again', async () => {
    const reg = fakeRegistry({ approveAt: START + 60_000 })
    let long = true
    const sleep = (ms: number) => new Promise<void>((r) => { setTimeout(r, long ? ms + 180_000 : ms); long = false })
    const out = registerDeviceCredential(reg.post, body, () => {}, { sleep })
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    await expect(out).resolves.toBe('timed_out')
    expect(reg.mints).toHaveLength(1)
  })

  it('an ask the registry names while the device waits is the one it waits on, and its approval finishes the press', async () => {
    const reg = fakeRegistry({ askAgainAt: START + 100_000, approveAt: START + 200_000 })
    const out = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    await expect(out).resolves.toBe('registered')
    expect(reg.mints.map((m) => m.id)).toEqual(['lch_1', 'lch_2'])
    const named = reg.sends.filter((s) => s.at > reg.mints[1].at).map((s) => s.confirm)
    expect(named.length > 0 && named.every((c) => c === 'lch_2'), 'every send after it names the new ask').toBe(true)
  })

  it('an ask the registry names while the device waits is waited on to its own end', async () => {
    const reg = fakeRegistry({ askAgainAt: START + 100_000 })
    const out = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    await expect(out).resolves.toBe('timed_out')
    const last = reg.sends[reg.sends.length - 1]
    expect(last.confirm).toBe('lch_2')
    expect(last.at, 'the second ask is not left waiting either').toBeGreaterThanOrEqual(reg.mints[1].expires)
  })

  it('an approval given with a code ends the press with the registry\'s refusal, asking nobody again', async () => {
    const reg = fakeRegistry({ codeAt: START + 30_000 })
    const out = registerDeviceCredential(reg.post, body, () => {})
    const seen = expect(out).rejects.toMatchObject({ response: { status: 403 } })
    await vi.advanceTimersByTimeAsync(3 * 60_000)
    await seen
    expect(reg.mints).toHaveLength(1)
  })

  it('an approval while the ask is open finishes the enrolment, with that one ask', async () => {
    const reg = fakeRegistry({ approveAt: START + 60_000 })
    const out = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(3 * 60_000)
    await expect(out).resolves.toBe('registered')
    expect(reg.mints).toHaveLength(1)
  })

  it('an approval in the ask\'s last seconds is still taken: a send goes just before the lapse', async () => {
    const reg = fakeRegistry({ approveAt: START + 117_000 })
    const out = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(3 * 60_000)
    await expect(out).resolves.toBe('registered')
    expect(reg.mints).toHaveLength(1)
  })

  it('a second press asks once more (the registry counts it), and only once', async () => {
    const reg = fakeRegistry()
    const first = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    await expect(first).resolves.toBe('timed_out')
    reg.nextPress()
    const second = registerDeviceCredential(reg.post, body, () => {})
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    await expect(second).resolves.toBe('timed_out')
    expect(reg.mints.map((m) => m.id)).toEqual(['lch_1', 'lch_2'])
  })

  it('an ask the registry never ends is left after the longest wait', async () => {
    const forever: Ask = { id: 'lch_1', press: 1, at: START, expires: START + 365 * 86_400_000 }
    const post = vi.fn(async () => { throw step(forever, 'waiting for an enrolled device to approve') })
    const out = registerDeviceCredential(post, body, () => {})
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    await expect(out).resolves.toBe('timed_out')
  })
})

describe('the time a new ask opens, as it is shown', () => {
  it('is the minute after the moment, unless the moment falls on a minute', () => {
    expect(shownMinute(new Date('2026-12-11T12:26:30Z')).toISOString()).toBe('2026-12-11T12:27:00.000Z')
    expect(shownMinute(new Date('2026-12-11T12:26:00.001Z')).toISOString()).toBe('2026-12-11T12:27:00.000Z')
    expect(shownMinute(new Date('2026-12-11T12:26:00Z')).toISOString()).toBe('2026-12-11T12:26:00.000Z')
    expect(shownMinute(new Date('2026-12-11T23:59:40Z')).toISOString()).toBe('2026-12-12T00:00:00.000Z')
  })
})

describe('the hourly limit says when a new ask opens', () => {
  const limited = (headers: unknown) => Object.assign(new Error('Request failed with status code 429'),
    { response: { status: 429, headers, data: { detail: 'This account was asked to approve 3 new devices in the last hour' } } })

  it("reads the registry's Retry-After (plain headers, either case, or an axios headers object)", () => {
    const now = START
    expect(askAgainAt(limited({ 'retry-after': '1560' }), now)?.getTime()).toBe(now + 1_560_000)
    expect(askAgainAt(limited({ 'Retry-After': '90' }), now)?.getTime()).toBe(now + 90_000)
    const axiosLike = { get: (k: string) => (k.toLowerCase() === 'retry-after' ? '61' : undefined) }
    expect(askAgainAt(limited(axiosLike), now)?.getTime()).toBe(now + 61_000)
  })

  it('names no time for any other answer, or a limit that names none', () => {
    expect(askAgainAt(limited({}), START)).toBe(null)
    expect(askAgainAt(limited({ 'retry-after': 'soon' }), START)).toBe(null)
    expect(askAgainAt(limited({ 'retry-after': '0' }), START)).toBe(null)
    const declined = Object.assign(new Error('403'), { response: { status: 403, headers: { 'retry-after': '60' } } })
    expect(askAgainAt(declined, START)).toBe(null)
    expect(askAgainAt(new Error('Network Error'), START)).toBe(null)
  })
})
