import { describe, it, expect, vi, beforeEach } from 'vitest'

/**
 * 84-NT: the physical read asks with optional=true, and the registry then answers 200 "none" for a DID with no profile.
 *
 * V0683 83-PB: a machine's physical profile and an agent's compute workload, read through the API client. A 404 is an
 * answer (no card, or no extension on it): the request names it as one, so the client shows no general notice over the
 * page (client.quietRateLimit.test.ts holds the client's side), and the read gives 'none'. Any other failure gives
 * 'failed' and is asked again on the next read.
 */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get } }))

import { readPhysicalAgent, readComputeAgent, _resetExtensionReads } from './physical'

const DID = 'did:theprotocol:0f0e0d0c-0b0a-4000-8000-000000000003'

function refusal(status: number) {
  return Object.assign(new Error(`Request failed with status code ${status}`), { response: { status } })
}

beforeEach(() => { h.get.mockReset(); _resetExtensionReads() })

describe('an ordinary agent (84-NT)', () => {
  it('asks for "none" as an answer, and reads it as none', async () => {
    h.get.mockResolvedValue({ data: { agent_did: DID, profile: 'none' } })
    expect(await readPhysicalAgent(DID)).toEqual({ state: 'none' })
    expect(h.get.mock.calls[0][1]?.params).toEqual({ optional: true })
    expect(await readPhysicalAgent(DID)).toEqual({ state: 'none' })
    expect(h.get, 'kept for the page: no second ask').toHaveBeenCalledTimes(1)
  })

  it('control: the compute read asks as before', async () => {
    h.get.mockResolvedValueOnce({ data: { agent_did: DID } })
    await readComputeAgent(DID)
    expect(h.get.mock.calls[0][1]?.params).toBeUndefined()
  })
})

describe.each([
  ['readPhysicalAgent', readPhysicalAgent, '/physical/agents'],
  ['readComputeAgent', readComputeAgent, '/compute/agents'],
] as const)('%s', (_name, read, path) => {
  it('names 404 as an answer, and a 404 gives none', async () => {
    h.get.mockRejectedValueOnce(refusal(404))
    expect(await read(DID)).toEqual({ state: 'none' })
    const [url, config] = h.get.mock.calls[0]
    expect(url).toBe(`${path}/${encodeURIComponent(DID)}`)
    expect(config?.expectedStatuses).toEqual([404])
    expect(await read(DID)).toEqual({ state: 'none' })
    expect(h.get, 'a 404 is kept for the page: no second ask').toHaveBeenCalledTimes(1)
  })

  it('names no other status: a 500 gives failed, and the next read asks again', async () => {
    h.get.mockRejectedValueOnce(refusal(500))
    expect(await read(DID)).toEqual({ state: 'failed' })
    h.get.mockResolvedValueOnce({ data: { agent_did: DID } })
    expect(await read(DID)).toEqual({ state: 'ok', read: { agent_did: DID } })
    expect(h.get).toHaveBeenCalledTimes(2)
    expect(h.get.mock.calls[1][1]?.expectedStatuses).toEqual([404])
  })

  it('a value that is not a DID asks nothing', async () => {
    expect(await read('not-a-did')).toEqual({ state: 'none' })
    expect(h.get).not.toHaveBeenCalled()
  })
})
