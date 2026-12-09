/**
 * V0683 83-DX: the API client on a page a person opens from a mail without a session (the device removal's cancel link).
 * Through the real apiClient (its interceptors run, an adapter stands in for the network):
 *  - a request asked on such a page carries no credential, whatever the tab holds (a revoked session's token, a default
 *    header), and goes out as a public call;
 *  - a 401 answered while the tab shows such a page asks nothing about the session: nothing ends, nobody is sent to sign
 *    in; a tab that moved to such a page while its session was asked stays there;
 *  - control: on any other page the developer's token rides, and a refused session ends and goes to sign-in as before.
 * BASE (a089184e7): the link page's request carried the stored token; a 401 there asked about the session, ended it and
 * sent the tab to sign-in.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosRequestConfig, type InternalAxiosRequestConfig } from 'axios'

let apiClient: any
let errorHandler: any
let authService: any
let auth: any
let ui: any

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
  ;({ authService } = await import('@/services/auth'))
  auth = (await import('@/stores/auth')).useAuthStore()
  ui = (await import('@/stores/ui')).useUIStore()
}, 30_000)

const b64 = (o: unknown) => btoa(JSON.stringify(o)).replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_')
const JWT = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: '7', exp: Math.floor(Date.now() / 1000) + 3600 })}.sig`
const LINK = '/liability/device-removals/cancel-with-link'
const authOf = (cfg: AxiosRequestConfig) => (cfg.headers as any)?.get?.('Authorization') ?? (cfg.headers as any)?.Authorization
const ok = async (cfg: AxiosRequestConfig) => ({ data: {}, status: 200, statusText: '', headers: {}, config: cfg })
const unauthorized = (cfg: AxiosRequestConfig) => new AxiosError('Request failed with status code 401', 'ERR_BAD_REQUEST',
  cfg as InternalAxiosRequestConfig, null,
  { data: { detail: 'Not authenticated' }, status: 401, statusText: 'Unauthorized', headers: {}, config: cfg as InternalAxiosRequestConfig })

const asked: string[] = []
let defaultAdapter: unknown
beforeEach(() => {
  asked.length = 0
  auth.token = JWT
  vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
  vi.spyOn(ui, 'showError').mockImplementation(() => {})
  vi.spyOn(authService, 'getAccessToken').mockReturnValue(JWT)
  vi.spyOn(authService, 'getRefreshToken').mockReturnValue(null)
  vi.spyOn(authService, 'clearAuth').mockImplementation(() => {})
  defaultAdapter = apiClient.defaults.adapter
  // the session's own question (GET /developers/me with no refresh token) is answered 401: the session is refused
  apiClient.defaults.adapter = async (cfg: AxiosRequestConfig) => { asked.push(String(cfg.url)); throw unauthorized(cfg) }
})
afterEach(() => {
  apiClient.defaults.adapter = defaultAdapter
  delete apiClient.defaults.headers.common.Authorization
  vi.restoreAllMocks()
  auth.token = null
  window.location.hash = ''
})

describe('a request asked on a session-free page', () => {
  it('carries no credential and goes out as a public call', async () => {
    window.location.hash = '#/device-removal/cancel'
    apiClient.defaults.headers.common.Authorization = 'Bearer from-a-default'
    const seen: any[] = []
    await apiClient.post(LINK, { token: 't' }, { adapter: async (cfg: any) => { seen.push(cfg); return ok(cfg) } })
    expect(authOf(seen[0]), 'no token rides').toBeFalsy()
    expect(seen[0]._tpSent).toBe('public')
  })

  it("control: on any other page the developer's token rides", async () => {
    window.location.hash = '#/mission-control'
    const seen: any[] = []
    await apiClient.post(LINK, { token: 't' }, { adapter: async (cfg: any) => { seen.push(cfg); return ok(cfg) } })
    expect(authOf(seen[0])).toBe(`Bearer ${JWT}`)
    expect(seen[0]._tpSent).toBe('developer')
  })
})

describe('a 401 and the session', () => {
  it('answered while the tab shows a session-free page, asks nothing about the session and sends nobody away', async () => {
    window.location.hash = '#/mission-control'
    const moved = async (cfg: any) => { window.location.hash = '#/device-removal/cancel'; throw unauthorized(cfg) }
    const e = await apiClient.get('/developers/me/agents', { adapter: moved }).then(() => null, (x: any) => x)
    expect(e?.response?.status).toBe(401)
    expect(asked, 'the session is not asked').toEqual([])
    expect(auth.token, 'nothing ends').toBe(JWT)
    expect(window.location.hash).toBe('#/device-removal/cancel')
    expect(ui.showError).not.toHaveBeenCalled()
  })

  it('a tab that moved to a session-free page while its session was asked ends it here and stays', async () => {
    window.location.hash = '#/mission-control'
    apiClient.defaults.adapter = async (cfg: AxiosRequestConfig) => {
      asked.push(String(cfg.url)); window.location.hash = '#/device-removal/cancel'; throw unauthorized(cfg)
    }
    const e = await apiClient.get('/developers/me/agents', { adapter: async (cfg: any) => { throw unauthorized(cfg) } })
      .then(() => null, (x: any) => x)
    expect(e?.response?.status).toBe(401)
    expect(asked).toEqual(['/developers/me'])
    expect(auth.token, 'the refused session ended').toBeNull()
    expect(window.location.hash).toBe('#/device-removal/cancel')
    expect(ui.showError).not.toHaveBeenCalled()
  })

  it('control: on any other page a refused session ends and goes to sign-in', async () => {
    window.location.hash = '#/mission-control'
    const e = await apiClient.get('/developers/me/agents', { adapter: async (cfg: any) => { throw unauthorized(cfg) } })
      .then(() => null, (x: any) => x)
    expect(e?.response?.status).toBe(401)
    expect(asked).toEqual(['/developers/me'])
    expect(auth.token).toBeNull()
    expect(window.location.hash).toBe('#/login')
    expect(ui.showError).toHaveBeenCalled()
  })
})
