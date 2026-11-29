/**
 * V0674 74-AM (Guild gwo_b05e831aef584442955a642d): the agents pane reads a page of agents in TWO requests, never one per agent.
 *
 * CrowdSec banned his phone on 2026-11-24 at 00:06Z (http-crawl-non_statics): 55 GET /api/v1/agent-metrics/<did> in one burst, all
 * answered 200 (the same ban as 2026-11-08, which the V0662 one-pass-at-a-time rule shortened but could not end: a pass over a
 * 24-row page still sent 24 metrics reads and 24 deployments reads, and two passes in a burst were 96). A page now costs one batch
 * read of its metrics and one of its deployments, however many rows it shows.
 *
 * Counted at the HTTP layer (the real apiClient, its get and post recorded), so a per-agent read hidden behind any helper is
 * counted too. RED on the cut (15387a53f): 24 GET /agent-metrics/<did> and 24 GET /agents/<did>/deployments for the first page.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ mine: [] as any[] }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: vi.fn(async () => h.mine) } }))
vi.mock('@/composables/useFillCount', () => ({ useFillCount: () => ({ count: ref(24) }) }))
vi.mock('@/services/cockpit/pollJitter', () => ({ setJitteredInterval: () => 0 }))
vi.mock('@/services/cockpit/agentDoor', () => ({ openDeployment: vi.fn(), openAgent: vi.fn(), isOpenable: () => false }))

import apiClient from '@/services/api/client'
import PaneAgentOps from './PaneAgentOps.vue'

const settle = async () => { for (let i = 0; i < 40; i++) { await new Promise((r) => setTimeout(r, 2)); await flushPromises() } }

interface Seen { method: 'get' | 'post'; url: string; body?: any }

describe('the agents pane reads a page of a 50-agent fleet', () => {
  let seen: Seen[] = []
  beforeEach(() => {
    localStorage.clear()
    seen = []
    h.mine = Array.from({ length: 50 }, (_, i) => ({ did: `did:theprotocol:fleet-${i}`, name: `Fleet ${i}`, status: 'active' }))
    vi.spyOn(apiClient, 'get').mockImplementation((async (url: string) => {
      seen.push({ method: 'get', url })
      if (/\/agents\/[^/]+\/deployments/.test(url)) return { data: { deployments: [] } }
      return { data: { total_requests: 0, success_rate: 0, last_active: null } }
    }) as any)
    vi.spyOn(apiClient, 'post').mockImplementation((async (url: string, body: any) => {
      seen.push({ method: 'post', url, body })
      if (/\/me\/agents\/metrics$/.test(url)) {
        return { data: { metrics: Object.fromEntries(body.agent_dids.map((d: string) => [d, { total_requests: 3, success_rate: 100, last_active: '2026-11-24T00:00:00Z' }])), skipped: [] } }
      }
      if (/\/me\/agents\/deployments$/.test(url)) {
        return { data: { deployments: Object.fromEntries(body.agent_dids.map((d: string) => [d, []])), skipped: [] } }
      }
      return { data: {} }
    }) as any)
  })
  afterEach(() => { vi.restoreAllMocks() })

  const reads = () => seen.filter((s) => /agent-metrics|\/me\/agents\/(metrics|deployments)|\/agents\/[^/]+\/deployments/.test(s.url))

  it('sends one metrics request and one deployments request for the whole page, and no per-agent read', async () => {
    const w = mount(PaneAgentOps, { global: { stubs: { AgentLink: true } } })
    try {
      await settle()
      const perAgent = reads().filter((s) => s.method === 'get')
      expect(perAgent.map((s) => s.url).slice(0, 3), 'no GET /agent-metrics/<did> and no GET /agents/<did>/deployments').toEqual([])
      const metrics = reads().filter((s) => s.method === 'post' && /\/me\/agents\/metrics$/.test(s.url))
      const deployments = reads().filter((s) => s.method === 'post' && /\/me\/agents\/deployments$/.test(s.url))
      expect(metrics).toHaveLength(1)
      expect(deployments).toHaveLength(1)
      expect(metrics[0].body.agent_dids).toHaveLength(24)
      expect(metrics[0].body.time_range).toBe('24h')
      expect(deployments[0].body.limit).toBe(5)
      expect(reads().length, 'a page of 24 agents is 2 requests').toBe(2)
    } finally { w.unmount() }
  })

  it('draws each row from the batch answer (the traffic is read, not "unread")', async () => {
    const w = mount(PaneAgentOps, { global: { stubs: { AgentLink: true } } })
    try {
      await settle()
      const rows = w.findAll('[data-testid="rat-row"]')
      expect(rows.length).toBe(24)
      expect(w.text()).not.toMatch(/unread/i)
    } finally { w.unmount() }
  })
})
