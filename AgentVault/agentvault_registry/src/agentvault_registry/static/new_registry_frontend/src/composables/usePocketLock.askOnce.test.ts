/**
 * V0684 84-DA: Pocket's enrolment asks the account's enrolled devices once per press, and the hourly limit says when a
 * new ask opens.
 *
 * - The waiting device sent its registration again for five minutes against an ask that lives two; each resend after
 *   the ask lapsed made the registry ask the enrolled devices again (three asks: the hourly limit, spent by one press).
 *   The registry now answers a press from its one ask and ends it (410) once the ask lapsed; the device waits for that
 *   and says the ask lapsed, and that asking again counts toward the limit.
 * - The limit's refusal (429) raised the client's "Too many requests. Please wait 3600" notice and left the lock's note
 *   at the server's sentence. It is now an answer of this request (no notice), said beside the key with the time a new
 *   ask opens, read from the registry's Retry-After, to the minute after it, in words that are true for an account with
 *   no enrolled device (its first device's code steps count toward the same limit).
 *
 * Driven through the real apiClient: its interceptors run and an adapter answers in the registry's own shape.
 * BASE (fe0bba062): three asks per press, "No enrolled device approved this one in time", and the notice for the 429.
 * RED on 5764382d3: the press's end (the lock stopped before the registry ended its ask), the minute shown (rounded
 * down) and the limit's sentence on an account with no enrolled device (it named the enrolled devices).
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosRequestConfig } from 'axios'

let apiClient: any
let errorHandler: any
let usePocketLock: any
let ui: any

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
  ;({ usePocketLock } = await import('./usePocketLock'))
  await import('@/services/api/liability')
  await import('@/services/api/devicePush')   // V0687 87-FP: enrolling reads the account's keys first (loaded before the fake clock starts)
  const { useUIStore } = await import('@/stores/ui')
  ui = useUIStore()
}, 30_000)

const TTL_S = 120
let register: (cfg: AxiosRequestConfig) => { status: number; data: unknown; headers?: Record<string, string> }
let handled: ReturnType<typeof vi.spyOn>
let warned: ReturnType<typeof vi.spyOn>
let adapter: unknown
beforeEach(() => {
  handled = vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
  warned = vi.spyOn(ui, 'showWarning').mockImplementation(() => {})
  adapter = apiClient.defaults.adapter
  apiClient.defaults.adapter = async (cfg: AxiosRequestConfig) => {
    // V0687 87-FP: enrolling first reads the account's enrolled keys (to name them to the browser); an account with none
    if (String(cfg.url).endsWith('/devices/mine')) {
      return { data: { devices: [], total: 0 }, status: 200, statusText: 'OK', headers: {}, config: cfg }
    }
    if (String(cfg.url).endsWith('/liability/webauthn/options')) {
      return { data: { challenge: 'AAAA' }, status: 200, statusText: 'OK', headers: {}, config: cfg }
    }
    if (String(cfg.url).endsWith('/liability/webauthn/register')) {
      const r = register(cfg)
      const response = { data: r.data, status: r.status, statusText: String(r.status), headers: r.headers ?? {}, config: cfg }
      if (r.status < 300) return response
      throw new AxiosError(`Request failed with status code ${r.status}`, 'ERR_BAD_REQUEST', cfg as any, {}, response as any)
    }
    throw new Error(`unexpected request ${cfg.method} ${cfg.url}`)
  }
  vi.stubGlobal('navigator', { ...navigator, credentials: { create: vi.fn(async () => ({
    rawId: new Uint8Array([1, 2, 3]).buffer,
    response: { attestationObject: new Uint8Array([4]).buffer, clientDataJSON: new Uint8Array([5]).buffer },
    getClientExtensionResults: () => ({}),
  })) } })
})
afterEach(() => {
  vi.useRealTimers()
  handled.mockRestore()
  warned.mockRestore()
  apiClient.defaults.adapter = adapter
  vi.unstubAllGlobals()
})

describe("Pocket's enrolment, against the registry's hourly limit on new-device asks", () => {
  it('one press asks the enrolled devices once, then says the ask lapsed and that asking again counts', async () => {
    // the registry's side: the press's first send asks; every later send is answered from that ask, 410 once it lapsed
    const mints: { id: string; expires: number }[] = []
    const answers: number[] = []
    register = () => {
      const now = Date.now()
      if (mints.length && mints[0].expires <= now) {
        answers.push(410)
        return { status: 410, data: { detail: "This new device's ask lapsed before an enrolled device approved it." } }
      }
      if (!mints.length) mints.push({ id: 'lch_1', expires: now + TTL_S * 1000 })
      answers.push(428)
      return { status: 428, data: { error: 'step_up_required', step_up: { reason: 'a new device', challenge_id: mints[0].id,
        challenge_hash: 'aa', methods: ['device'], facts: { code: 'XZH-VS3' }, expires_at: new Date(mints[0].expires).toISOString(),
        ttl_seconds: TTL_S } } }
    }
    vi.useFakeTimers()
    const lock = usePocketLock()
    const done = lock.enroll()
    await vi.advanceTimersByTimeAsync(6 * 60_000)
    expect(await done).toBe(true)
    expect(mints, 'one ask for one press').toHaveLength(1)
    expect(answers[answers.length - 1], "the press ends with the registry's word, once its ask lapsed").toBe(410)
    expect(handled, 'the 410 is an answer, not an alarm').not.toHaveBeenCalled()
    expect(lock.serverEnrol.value.state).toBe('timed_out')
    expect(lock.serverEnrol.value.note).toContain("This device's ask lapsed")
    expect(lock.serverEnrol.value.note).toContain('each ask counts toward an hourly limit')
  })

  const LIMITED = 'This account was asked to approve 3 new devices in the last hour; a new one can be asked at 12:27 UTC, in 27 minutes.'
  const at1227 = () => new Date('2026-12-11T12:27:00Z').toLocaleTimeString('en', { hour: '2-digit', minute: '2-digit' })

  it("the limit's refusal says when this device can ask again, to the minute after it, with no rate-limit notice", async () => {
    register = () => ({ status: 429, headers: { 'retry-after': '1590' }, data: { error: { detail: LIMITED, status: 429 },
      detail: LIMITED } })
    vi.useFakeTimers({ now: new Date('2026-12-11T12:00:00Z'), toFake: ['Date'] })   // a new ask opens at 12:26:30
    const lock = usePocketLock()
    expect(await lock.enroll()).toBe(true)
    expect(lock.serverEnrol.value.state, 'refused by the limit, said as such').toBe('limited')
    expect(lock.serverEnrol.value.note).toBe(
      `This account asked to add a new device as often as an hour allows. This device can ask again at ${at1227()}.`)
    expect(warned, 'no "Too many requests" notice: the lock says it').not.toHaveBeenCalled()
  })

  it('on an account with no enrolled device, the limit on its first device\'s code steps is said in words true there', async () => {
    // 2FA on and no device enrolled: each press, and each code that is not current, asks again and counts; the fourth
    // in the hour meets the limit
    const sent: Array<Record<string, unknown>> = []
    register = (cfg) => {
      const b = JSON.parse(String(cfg.data || '{}'))
      sent.push(b)
      if (!b.totp_code) {
        return { status: 428, data: { error: 'step_up_required', step_up: { reason: 'a first device takes a code',
          challenge_id: 'lch_9', challenge_hash: 'aa', methods: ['totp'], facts: {}, ttl_seconds: TTL_S } } }
      }
      return { status: 429, headers: { 'retry-after': '1590' }, data: { error: { detail: LIMITED, status: 429 }, detail: LIMITED } }
    }
    vi.stubGlobal('prompt', vi.fn(() => '123456'))
    vi.useFakeTimers({ now: new Date('2026-12-11T12:00:00Z'), toFake: ['Date'] })
    const lock = usePocketLock()
    expect(await lock.enroll()).toBe(true)
    expect(sent.map((b) => b.totp_code ?? null), 'the code step, then the code').toEqual([null, '123456'])
    expect(lock.serverEnrol.value.state).toBe('limited')
    expect(lock.serverEnrol.value.note, 'no enrolled device was asked anything').not.toContain('enrolled devices')
    expect(lock.serverEnrol.value.note).toBe(
      `This account asked to add a new device as often as an hour allows. This device can ask again at ${at1227()}.`)
  })
})
