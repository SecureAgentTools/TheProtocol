/**
 * V0683 83-DY: a request may ask the API client not to show its global rate-limit notice (`quietRateLimit`), for a page
 * that says the 429 in its own sentence (the device removal's link page). Through the real apiClient (its interceptors
 * run, an adapter stands in for the network):
 *  - a 429 asked quietly shows no global notice, and the caller still receives the refusal;
 *  - control: a 429 asked without it shows the notice as before, even when the caller expects the status (the onboarding
 *    and the agent creation keep their notice).
 * And the link page's call asks for it.
 * BASE (39efdda7c): the client showed its notice for every 429; the link page's call did not expect a 429.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosRequestConfig, type InternalAxiosRequestConfig } from 'axios'

let apiClient: any
let errorHandler: any
let ui: any

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
  ui = (await import('@/stores/ui')).useUIStore()
}, 30_000)

const LINK = '/liability/device-removals/cancel-with-link'
const limited = async (cfg: AxiosRequestConfig) => {
  throw new AxiosError('Request failed with status code 429', 'ERR_BAD_REQUEST', cfg as InternalAxiosRequestConfig, null,
    { data: { error: 'Rate limit exceeded: 5 per 1 minute' }, status: 429, statusText: 'Too Many Requests',
      headers: { 'retry-after': '60' }, config: cfg as InternalAxiosRequestConfig })
}

beforeEach(() => {
  vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
  vi.spyOn(ui, 'showWarning').mockImplementation(() => {})
  vi.spyOn(ui, 'showError').mockImplementation(() => {})
})
afterEach(() => {
  vi.restoreAllMocks()
  window.location.hash = ''
})

async function refusal(config: Record<string, unknown>) {
  try {
    await apiClient.post(LINK, { token: 't' }, { adapter: limited, ...config })
  } catch (e: any) {
    return e
  }
  throw new Error('the 429 did not reach the caller')
}

describe('a 429 the caller says in its own words', () => {
  it('asked quietly, the client shows no global notice, and the caller still receives the refusal', async () => {
    const e = await refusal({ expectedStatuses: [404, 429], quietRateLimit: true })
    expect(e?.response?.status).toBe(429)
    expect(ui.showWarning).not.toHaveBeenCalled()
  })

  it('control: asked without it, the notice shows as before, even for an expected 429', async () => {
    await refusal({ expectedStatuses: [429] })
    expect(ui.showWarning).toHaveBeenCalledTimes(1)
  })

  it("the link page's call asks for it, and expects the 429", async () => {
    const { liabilityApi } = await import('@/services/api/liability')
    const seen: any[] = []
    const spy = vi.spyOn(apiClient, 'post').mockImplementation(async (...a: any[]) => { seen.push(a); return { data: {} } })
    await liabilityApi.cancelDeviceRemovalWithLink('tok_abcdefghijklmnopqrstuvwxyz')
    expect(spy).toHaveBeenCalledTimes(1)
    expect(seen[0][0]).toBe(LINK)
    expect(seen[0][2]).toMatchObject({ quietRateLimit: true })
    expect(seen[0][2].expectedStatuses).toEqual(expect.arrayContaining([404, 429]))
  })
})
