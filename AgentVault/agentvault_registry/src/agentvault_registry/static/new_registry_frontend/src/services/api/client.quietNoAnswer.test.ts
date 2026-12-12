/**
 * V0683 83-TU: a caller that says itself that no answer came back (a tutorial step) asks the client for no global toast
 * (`quietNoAnswer`): not for a request with no response, nor for a 502 or 504 of a gateway. Through the real apiClient
 * (its interceptors run, an adapter stands in for the network). Controls: without it the handler runs as before, and a
 * refusal that did come back still reaches the handler. RED on fe0bba062: the handler runs for all of them.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosRequestConfig, type InternalAxiosRequestConfig } from 'axios'

let apiClient: any
let errorHandler: any

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
}, 30_000)

const noResponse = async (cfg: AxiosRequestConfig) => { throw new AxiosError('Network Error', 'ERR_NETWORK', cfg as InternalAxiosRequestConfig, {}) }
const status = (code: number) => async (cfg: AxiosRequestConfig) => {
  throw new AxiosError(`Request failed with status code ${code}`, 'ERR_BAD_RESPONSE', cfg as InternalAxiosRequestConfig, {},
    { data: {}, status: code, statusText: '', headers: {}, config: cfg as InternalAxiosRequestConfig })
}

let handled: ReturnType<typeof vi.spyOn>
beforeEach(() => { handled = vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {}) })
afterEach(() => { vi.restoreAllMocks() })

const send = async (adapter: unknown, config: Record<string, unknown>) => {
  await expect(apiClient.post('/admin/tutorial/execute', {}, { adapter, ...config })).rejects.toBeTruthy()
}

describe('a request whose caller says itself that no answer came back', () => {
  it('raises no global toast for no response, a 502 or a 504', async () => {
    for (const adapter of [noResponse, status(502), status(504)]) await send(adapter, { quietNoAnswer: true })
    expect(handled).not.toHaveBeenCalled()
  })

  it('control: without it, and for a refusal that did come back, the handler runs as before', async () => {
    await send(noResponse, {})
    await send(status(500), { quietNoAnswer: true })
    expect(handled).toHaveBeenCalledTimes(2)
  })
})
