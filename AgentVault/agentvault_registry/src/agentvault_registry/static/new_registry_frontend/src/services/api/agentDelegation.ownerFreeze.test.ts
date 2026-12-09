import { describe, it, expect, vi, beforeEach } from 'vitest'

/**
 * V0683 83-PH: the owner's freeze from Pocket. The request carries the confirm and a reason, and names 409 as an answer
 * the caller reads (the registry does not offer the freeze, or it already stopped the agent): no general error notice
 * then shows over Pocket's own sentence.
 */
const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('./client', () => ({ apiClient: { post: h.post } }))

import { agentDelegationApi } from './agentDelegation'

const DID = 'did:theprotocol:0f0e0d0c-0b0a-4000-8000-000000000002'

beforeEach(() => { h.post.mockReset(); h.post.mockResolvedValue({ data: { frozen: true, agent_did: DID } }) })

describe('agentDelegationApi.ownerFreeze', () => {
  it('posts the confirm and the reason to the agent\'s freeze, and returns the answer', async () => {
    const out = await agentDelegationApi.ownerFreeze(DID, 'Pocket freeze')
    expect(out).toEqual({ frozen: true, agent_did: DID })
    const [url, body, config] = h.post.mock.calls[0]
    expect(url).toBe(`/agents/${encodeURIComponent(DID)}/owner-freeze`)
    expect(body).toEqual({ confirm: true, reason: 'Pocket freeze' })
    expect(config?.expectedStatuses).toEqual([409])
  })
})
