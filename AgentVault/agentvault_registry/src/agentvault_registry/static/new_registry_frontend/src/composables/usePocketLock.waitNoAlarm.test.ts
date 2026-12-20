/**
 * V0683 83-PC: a device enrolled on an account that already holds an enrolled device waits for that device's approval.
 * The registry answers each try with 428 step_up_required, and the enrolment reads it: it says the wait beside the key
 * and sends the registration again every few seconds. That 428 is an answer, not an alarm. Undeclared, it reached the
 * API client's global error handler on every try, so the phone showed the registry's sentence as a red "Error" toast
 * again and again over the very screen that already said it.
 *
 * Driven through the real apiClient: its interceptors run and an adapter answers in the registry's own shapes. The
 * control sends the same 428 undeclared and sees the alarm, so a pass is not the instrument going deaf.
 * BASE (edaa0d6cc): the enrolment's registration declared nothing, and the handler ran on every 428.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosRequestConfig } from 'axios'

let apiClient: any
let errorHandler: any
let usePocketLock: any

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
  ;({ usePocketLock } = await import('./usePocketLock'))
  await import('@/services/api/liability')   // enroll() imports it on demand: loaded here, it resolves at once
  await import('@/services/api/devicePush')   // V0687 87-FP: and the account's keys are read first
}, 30_000)

const REGISTER = '/liability/webauthn/register'
const WAITS = 2

/** the registry's answer while the new device waits for an enrolled device (routers/liability.py, JSONResponse 428) */
function waitsForDevice(cfg: AxiosRequestConfig): never {
  const data = { error: 'step_up_required',
    message: 'Approve this new device on one of your enrolled devices (Pocket, Approvals).',
    step_up: { reason: 'an enrolled device approves a new one', challenge_id: 'lch_w', challenge_hash: 'ab',
      facts: { code: 'GGK-756' }, methods: ['device'], ttl_seconds: 120 } }
  const response = { data, status: 428, statusText: 'Precondition Required', headers: {}, config: cfg }
  throw new AxiosError('Request failed with status code 428', 'ERR_BAD_REQUEST', cfg as any, {}, response as any)
}

let handled: ReturnType<typeof vi.spyOn>
let adapter: unknown
let registers = 0
beforeEach(() => {
  registers = 0
  handled = vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
  adapter = apiClient.defaults.adapter
  apiClient.defaults.adapter = async (cfg: AxiosRequestConfig) => {
    // V0687 87-FP: enrolling first reads the account's enrolled keys (to name them to the browser); an account with none
    if (String(cfg.url).endsWith('/devices/mine')) {
      return { data: { devices: [], total: 0 }, status: 200, statusText: 'OK', headers: {}, config: cfg }
    }
    if (String(cfg.url).endsWith('/liability/webauthn/options')) {
      return { data: { challenge: 'AAAA' }, status: 200, statusText: 'OK', headers: {}, config: cfg }
    }
    if (String(cfg.url).endsWith(REGISTER)) {
      registers += 1
      if (registers <= WAITS) waitsForDevice(cfg)
      return { data: { ok: true, device_id: 9, credential_id: 'AQID', approval: 'device' }, status: 200,
        statusText: 'OK', headers: {}, config: cfg }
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
  handled.mockRestore()
  apiClient.defaults.adapter = adapter
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe("a new device's enrolment while it waits for an enrolled device, through the real API client", () => {
  it('waits, then is registered, and no try raises the global alarm', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] })
    const lock = usePocketLock()
    const done = lock.enroll()
    // the enrolment sends again every 4 s while it waits: yield to pending work, then let the next 4 s pass
    for (let i = 0; i < 200 && registers <= WAITS; i++) {
      await new Promise((r) => setImmediate(r))
      await vi.advanceTimersByTimeAsync(4000)
    }
    expect(await done).toBe(true)
    expect(registers, 'two waits, then registered').toBe(WAITS + 1)
    expect(lock.serverEnrol.value.state).toBe('registered')
    expect(handled, 'a red "Error" toast on each try of a wait the screen already says').not.toHaveBeenCalled()
  })

  it('control: the same 428, undeclared, raises the global alarm', async () => {
    const e: any = await apiClient.post(REGISTER, { attestation_object: 'a', client_data_json: 'c' }).then(() => null, (x: any) => x)
    expect(e?.response?.status).toBe(428)
    expect(handled).toHaveBeenCalledTimes(1)
  })
})
