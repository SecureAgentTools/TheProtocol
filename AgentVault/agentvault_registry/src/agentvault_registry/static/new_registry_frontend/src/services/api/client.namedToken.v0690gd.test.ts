/**
 * V0690 90-GD: a token the caller named, which is not the acting agent's own, stays with this registry's address. An organization's act by one of
 * your agents of this registry goes here, also while the header holds an agent that lives on another registry (the call moved there before).
 */
import { afterEach, beforeAll, describe, expect, it } from 'vitest'
import type { AxiosRequestConfig } from 'axios'

let apiClient: any
let organizationService: any
let auth: any

const jwt = (who: string) => {
  const b = (d: unknown) => btoa(JSON.stringify(d)).replace(/=+$/, '')
  return `${b({ alg: 'HS256' })}.${b({ sub: who, exp: Math.floor(Date.now() / 1000) + 3600 })}.sig`
}
const AWAY = jwt('agent-of-asia')
const MINE = jwt('my-local-agent')

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ organizationService } = await import('@/services/api/organizationService'))
  const { useAuthStore } = await import('@/stores/auth')
  auth = useAuthStore()
  auth.token = jwt('developer')
  auth.activeAgent = { did: 'did:theprotocol:asia.test:away', registry_url: 'https://asia.test' }
  auth.agentToken = AWAY
}, 30_000)

const undo: Array<() => void> = []
afterEach(() => { while (undo.length) undo.pop()!() })

/** where a call went and with which token, as the transport was handed it */
async function sentBy(call: () => Promise<unknown>) {
  const sent: AxiosRequestConfig[] = []
  const saved = apiClient.defaults.adapter
  apiClient.defaults.adapter = async (cfg: AxiosRequestConfig) => { sent.push(cfg); return { data: {}, status: 200, statusText: 'OK', headers: {}, config: cfg } }
  undo.push(() => { apiClient.defaults.adapter = saved })
  await call()
  const h: any = sent[0].headers
  return { base: String(sent[0].baseURL), token: String(h.get ? h.get('Authorization') : h.Authorization), url: sent[0].url }
}
const asia = 'https://asia.test/api/v1'

describe('a named token while the header holds an agent of another registry', () => {
  it('keeps the organization\'s award by a local agent at this registry, with that agent\'s token', async () => {
    expect(auth.activeAgentRegistryUrl).toBe('https://asia.test')
    const got = await sentBy(() => organizationService.awardAsAgent('org-1', 'gwo_1', 3, 1, MINE))
    expect(got.url).toBe('/org-orders/org-1/gwo_1/award')
    expect(got.base).not.toBe(asia)
    expect(got.token).toBe(`Bearer ${MINE}`)
  })

  it('keeps the accept there too', async () => {
    const got = await sentBy(() => organizationService.verifyAsAgent('org-1', 'gwo_1', { accept: true }, MINE))
    expect(got.base).not.toBe(asia)
    expect(got.token).toBe(`Bearer ${MINE}`)
  })

  it('still sends a call that names the acting agent\'s own token to that agent\'s registry (the control)', async () => {
    const got = await sentBy(() => apiClient.post('/org-orders/org-1/gwo_1/award', {}, { headers: { Authorization: `Bearer ${AWAY}` } }))
    expect(got.base).toBe(asia)
    expect(got.token).toBe(`Bearer ${AWAY}`)
  })

  it('counts the token the caller named as the acting agent\'s also when it is re-minted on the way', async () => {
    const saved = auth.ensureFreshAgentToken
    auth.ensureFreshAgentToken = async () => { auth.agentToken = jwt('agent-of-asia-again') }
    undo.push(() => { auth.ensureFreshAgentToken = saved; auth.agentToken = AWAY })
    const got = await sentBy(() => apiClient.post('/org-orders/org-1/gwo_1/award', {}, { headers: { Authorization: `Bearer ${AWAY}` } }))
    expect(got.base).toBe(asia)
    expect(got.token).not.toBe(`Bearer ${AWAY}`)
  })

  it('still sends a call that names no token there, with the acting agent\'s (the control)', async () => {
    const got = await sentBy(() => apiClient.post('/org-orders/org-1/gwo_1/award', {}))
    expect(got.base).toBe(asia)
    expect(got.token).toBe(`Bearer ${AWAY}`)
  })
})
