/**
 * V0687 87-FP2 (point 1): removing a device that holds a key answers 428 and names a challenge (the account's second
 * factor); the page opens its step-up dialog on it. The API client shows a global notice for every failed call that does not
 * name its status as expected, so the registry's own text lay over the dialog and covered its code line and its door.
 * Through the real apiClient (its interceptors run, an adapter stands in for the network):
 *  - the removal names 428 as an answer the caller reads: no global notice, and the caller still receives the refusal with
 *    its challenge (the first press and the press that carries the code);
 *  - control: any other refusal of the same call (a 500, a 403) still shows the notice.
 * BASE (cbf2f5eb0): the call named no expected status, so the 428 showed the notice.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosRequestConfig, type InternalAxiosRequestConfig } from 'axios'

let apiClient: any
let errorHandler: any
let devicePushApi: any

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
  ;({ devicePushApi } = await import('@/services/api/devicePush'))
}, 30_000)

const refusing = (status: number, data: unknown) => async (cfg: AxiosRequestConfig) => {
  throw new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', cfg as InternalAxiosRequestConfig, null,
    { data, status, statusText: String(status), headers: {}, config: cfg as InternalAxiosRequestConfig })
}
const CHALLENGE = { detail: { error: 'step_up_required', challenge_id: 'chl_1', methods: ['webauthn', 'totp'] } }

let before: unknown
beforeEach(() => {
  before = apiClient.defaults.adapter
  vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
})
afterEach(() => {
  apiClient.defaults.adapter = before
  vi.restoreAllMocks()
})

async function removal(status: number, data: unknown, proof?: { challenge_id?: string; totp_code?: string }) {
  apiClient.defaults.adapter = refusing(status, data)
  try {
    await devicePushApi.remove(30, proof)
  } catch (e: any) {
    return e
  }
  throw new Error('the refusal did not reach the caller')
}

describe('removing a device that holds a key', () => {
  it('a 428 shows no global notice, and the caller still receives it with its challenge', async () => {
    const e = await removal(428, CHALLENGE)
    expect(e?.response?.status).toBe(428)
    expect(e?.response?.data).toEqual(CHALLENGE)
    expect(errorHandler.handleError).not.toHaveBeenCalled()
  })

  it('the press that carries the proof asks the same way: its 428 (a code not accepted) shows no notice either', async () => {
    const e = await removal(428, CHALLENGE, { totp_code: '000000' })
    expect(e?.response?.status).toBe(428)
    expect(errorHandler.handleError).not.toHaveBeenCalled()
  })

  it('control: a refusal that is not the registry\'s question still shows the notice', async () => {
    await removal(500, { detail: 'boom' })
    await removal(403, { detail: 'Not your device' })
    expect(errorHandler.handleError).toHaveBeenCalledTimes(2)
  })
})
