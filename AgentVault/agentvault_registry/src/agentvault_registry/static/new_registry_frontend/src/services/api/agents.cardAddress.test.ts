// V0677 77-CA: a new agent's card never carries an invented address. Without an endpoint the console sent
// http://localhost:8000/agents/<id> (a loopback address nobody else can reach) and named the network's apex as the provider;
// it now sends no address and the registry names this frame's own (POST /onboard/create_agent).
import { describe, it, expect } from 'vitest'
import { AgentApi } from './agents'

function fakeClient() {
  const posts: Array<{ url: string, body: any }> = []
  const client: any = {
    post: async (url: string, body: any) => {
      posts.push({ url, body })
      if (url.includes('bootstrap')) return { data: { bootstrap_token: 'bt-test' } }
      return { data: { agent_did: 'did:theprotocol:test', client_id: 'c', client_secret: 's' } }
    },
    get: async () => ({ data: {} }),
    put: async () => ({ data: {} }),
    defaults: { headers: { common: {} } },
    interceptors: { request: { use: () => 0 }, response: { use: () => 0 } },
  }
  return { client, posts }
}

async function sentCard(dto: any) {
  const { client, posts } = fakeClient()
  await new AgentApi(client).create(dto).catch(() => undefined)
  const call = posts.find(p => p.url === '/onboard/create_agent')
  expect(call, 'the create call was sent').toBeTruthy()
  return call!.body.agent_card
}

describe('a new agent card names no invented address (77-CA)', () => {
  it('without an endpoint: no loopback and no apex, the registry fills its own', async () => {
    const card = await sentCard({ name: 'Greta Official', description: 'd' })
    const text = JSON.stringify(card)
    expect(text).not.toMatch(/localhost|127\.0\.0\.1/)
    expect(text).not.toContain('theprotocol.cloud/agents')
    expect(card.url).toBe('')
    expect(card.supportedInterfaces[0].url).toBe('')
    expect(card.provider.url).toBe('')
  })

  it('an endpoint the person gave is sent as given', async () => {
    const card = await sentCard({ name: 'Mine', description: 'd', endpoint: 'https://agents.example.org/mine' })
    expect(card.url).toBe('https://agents.example.org/mine')
    expect(card.supportedInterfaces[0].url).toBe('https://agents.example.org/mine')
  })
})
