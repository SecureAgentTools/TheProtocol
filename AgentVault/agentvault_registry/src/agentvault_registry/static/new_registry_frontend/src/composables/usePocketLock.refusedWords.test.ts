/**
 * V0683 83-DW: a registration the registry refuses is said in its words. The registry sends a refusal's detail object
 * as JSON text (its error handler); the lock's note says the object's message (a first device while a removal of the
 * account waits is refused with when it can be added), never the braces.
 *
 * Driven through the real apiClient: its interceptors run and an adapter answers in the registry's own shape.
 * BASE (4b8942a6a): the note was the JSON text as it came.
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
  await import('@/services/api/liability')
}, 30_000)

const MESSAGE = 'A device removal on this account waits until 7 Dec 2026, 10:00 UTC. A first device can be added once it is complete; until then any of the account\'s enrolled devices can cancel it.'

let handled: ReturnType<typeof vi.spyOn>
let adapter: unknown
beforeEach(() => {
  handled = vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
  adapter = apiClient.defaults.adapter
  apiClient.defaults.adapter = async (cfg: AxiosRequestConfig) => {
    if (String(cfg.url).endsWith('/liability/webauthn/options')) {
      return { data: { challenge: 'AAAA' }, status: 200, statusText: 'OK', headers: {}, config: cfg }
    }
    if (String(cfg.url).endsWith('/liability/webauthn/register')) {
      const detail = JSON.stringify({ error: 'device_removal_waiting', due_at: '2026-12-07T10:00:00+00:00', removals: ['drm_1'], message: MESSAGE })
      const data = { error: { detail, status: 409 }, type: 'about:blank', title: 'Conflict', status: 409, detail, instance: '/api/v1/liability/webauthn/register' }
      const response = { data, status: 409, statusText: 'Conflict', headers: {}, config: cfg }
      throw new AxiosError('Request failed with status code 409', 'ERR_BAD_REQUEST', cfg as any, {}, response as any)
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
})

describe("the lock's note on a registration the registry refuses", () => {
  it("says the refusal's message, never its JSON text", async () => {
    const lock = usePocketLock()
    expect(await lock.enroll()).toBe(true)
    expect(lock.serverEnrol.value.state).toBe('refused')
    expect(lock.serverEnrol.value.note).toBe(MESSAGE)
  })
})
