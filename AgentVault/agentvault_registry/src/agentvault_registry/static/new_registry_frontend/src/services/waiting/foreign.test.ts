/**
 * 91-IN: what waits at other registries. A registry that did not answer is named, never counted as nothing; one that
 * refuses the rail answered "none"; and each is asked with its own agent's sign-in there.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ ensure: null as any }))
vi.mock('@/stores/sessions', () => ({ useSessionHub: () => ({ ensureAgentToken: (...a: unknown[]) => h.ensure(...a), lastAgentError: {} }) }))
vi.mock('@/composables/useFrameManifest', () => ({ currentFrameManifest: () => null }))
vi.mock('@/services/frameManifest', () => ({ entryByOrigin: () => null }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { getAllCredentials: () => ({}) } }))

import { readForeign } from './foreign'

const group = (host: string) => ({ origin: `https://${host}`, host, agents: [{ did: 'did:me', client_id: 'c', client_secret: 's' }] })
const answer = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body })
const OFFER = { items: [{ id: 'c1', status: 'offered', provider_did: 'did:me' }] }
const BIDS = { orders: [{ id: 'g', status: 'open', poster_did: 'did:me', bid_count: 2 }] }

let fetched: { url: string; auth: string }[] = []
function serve(by: Record<string, (url: string) => unknown>) {
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: any) => {
    fetched.push({ url, auth: init?.headers?.Authorization })
    return by[new URL(url).host](url)
  }))
}
beforeEach(() => { fetched = []; h.ensure = vi.fn(async (key: string) => `tok-${new URL(key).host}`) })
afterEach(() => { vi.unstubAllGlobals() })

describe('91-IN: other registries', () => {
  it('counts what waits there, asking each with its own sign-in', async () => {
    serve({ 'a.example': url => answer(200, url.includes('/contracts/') ? OFFER : BIDS), 'b.example': () => answer(200, { items: [] }) })
    const got = await readForeign([group('a.example'), group('b.example')])
    expect(got).toEqual({ rows: [{ host: 'a.example', count: 2 }], failed: [] })
    expect(fetched.find(f => f.url.startsWith('https://a.example'))?.auth).toBe('Bearer tok-a.example')
    expect(fetched.find(f => f.url.startsWith('https://b.example'))?.auth).toBe('Bearer tok-b.example')
  })

  it('a registry that answered 502, a page instead of an answer, or nothing at all is named', async () => {
    serve({
      'down.example': () => answer(502, {}),
      'page.example': () => ({ ok: true, status: 200, json: async () => { throw new Error('<html>') } }),
      'gone.example': () => { throw new TypeError('network') },
    })
    const got = await readForeign([group('down.example'), group('page.example'), group('gone.example')])
    expect(got.rows).toEqual([])
    expect(got.failed.sort()).toEqual(['down.example', 'gone.example', 'page.example'])
  })

  it('a registry that does not serve the rail (404) answered none', async () => {
    serve({ 'old.example': () => answer(404, {}) })
    expect(await readForeign([group('old.example')])).toEqual({ rows: [], failed: [] })
  })

  it('a sign-in that is refused is a failure too, never a nothing', async () => {
    h.ensure = vi.fn(async () => null)
    serve({})
    expect((await readForeign([group('a.example')])).failed).toEqual(['a.example'])
    expect(fetched).toEqual([])
  })
})
