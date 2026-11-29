/**
 * V0674 74-AM: the agent ops batch reads. Several agents' metrics or deployments in one request (POST /developers/me/agents/metrics and
 * /deployments); more than the registry's 50 is one request per 50, in turn, never one per agent; a failed request rejects (the pane says
 * "unread", never zeros); a DID the registry did not answer for stays in `skipped`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import apiClient from './client'
import { agentOpsApi, MAX_AGENT_BATCH } from './agentOps'

const dids = (n: number) => Array.from({ length: n }, (_, i) => `did:theprotocol:a-${i}`)

describe('the batch reads', () => {
  let posts: Array<{ url: string; body: any }> = []
  beforeEach(() => {
    posts = []
    vi.spyOn(apiClient, 'post').mockImplementation((async (url: string, body: any) => {
      posts.push({ url, body })
      const key = /metrics$/.test(url) ? 'metrics' : 'deployments'
      return { data: { [key]: Object.fromEntries(body.agent_dids.filter((d: string) => d !== 'did:theprotocol:a-gone').map((d: string) => [d, key === 'metrics' ? { agent_id: d, total_requests: 1 } : []])),
        skipped: body.agent_dids.filter((d: string) => d === 'did:theprotocol:a-gone') } }
    }) as any)
  })
  afterEach(() => { vi.restoreAllMocks() })

  it('fifty agents are ONE request; the registry\'s limit is the console\'s chunk', async () => {
    const r = await agentOpsApi.metricsBatch(dids(50))
    expect(MAX_AGENT_BATCH).toBe(50)
    expect(posts).toHaveLength(1)
    expect(posts[0].url).toBe('/developers/me/agents/metrics')
    expect(posts[0].body).toEqual({ agent_dids: dids(50), time_range: '24h' })
    expect(Object.keys(r.metrics)).toHaveLength(50)
  })

  it('a hundred and twenty agents are three requests of at most fifty, in turn, merged', async () => {
    const r = await agentOpsApi.deploymentsBatch(dids(120), 3)
    expect(posts.map((p) => p.body.agent_dids.length)).toEqual([50, 50, 20])
    expect(posts.every((p) => p.url === '/developers/me/agents/deployments' && p.body.limit === 3)).toBe(true)
    expect(Object.keys(r.deployments)).toHaveLength(120)
  })

  it('an agent asked twice is asked once, and none asked is no request', async () => {
    await agentOpsApi.metricsBatch(['did:theprotocol:a-1', 'did:theprotocol:a-1', 'did:theprotocol:a-2'])
    expect(posts[0].body.agent_dids).toEqual(['did:theprotocol:a-1', 'did:theprotocol:a-2'])
    posts = []
    const none = await agentOpsApi.metricsBatch([])
    expect(posts).toHaveLength(0)
    expect(none).toEqual({ metrics: {}, skipped: [] })
  })

  it('a DID the registry did not answer for is named in skipped, and carries no invented zeros', async () => {
    const r = await agentOpsApi.metricsBatch(['did:theprotocol:a-1', 'did:theprotocol:a-gone'])
    expect(r.skipped).toEqual(['did:theprotocol:a-gone'])
    expect(r.metrics['did:theprotocol:a-gone']).toBeUndefined()
  })

  it('a failed request rejects (the caller says unread), it is not an empty answer', async () => {
    ;(apiClient.post as any).mockRejectedValueOnce(new Error('Network Error'))
    await expect(agentOpsApi.metricsBatch(dids(3))).rejects.toThrow('Network Error')
  })
})
