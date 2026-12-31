/**
 * V0691, third cut, point 7: the calls that move units take the request's own key from a caller that may ask again, and send it as
 * the Idempotency-Key header. Without one, each call makes its own.
 */
import { describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ post: vi.fn(async (..._a: any[]) => ({ data: {} })), peer: vi.fn(async (..._a: any[]) => ({})) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => ({ data: {} })), post: h.post, patch: h.post, put: h.post, delete: h.post } }))
vi.mock('./peer', async (importOriginal) => ({ ...(await importOriginal<Record<string, unknown>>()), peerPost: h.peer }))

import { tegApi } from './teg'
import { fundAgentLocal, fundAgentRemote, transferAgentRemote } from './command'

const KEY = 'kept-key-1'
const sent = (call: any[]) => (call[call.length - 1] as { headers: Record<string, string> }).headers['Idempotency-Key']
const p = { target_agent_did: 'did:theprotocol:a', amount: '1' }
const t = { receiver_agent_id: 'did:theprotocol:a', amount: '1' }

describe("a caller's kept key reaches the registry", () => {
  const calls: [string, (key?: string) => Promise<unknown>, () => unknown][] = [
    ['local send', k => tegApi.transfer(t, k ? { idempotencyKey: k } : undefined), () => sent(h.post.mock.lastCall as any[])],
    ['cross-registry send', k => tegApi.transferCrossRegistry({ receiver_did: t.receiver_agent_id, amount: '1' } as any, k ? { idempotencyKey: k } : undefined),
      () => sent(h.post.mock.lastCall as any[])],
    ['fund an agent', k => fundAgentLocal(p, k), () => sent(h.post.mock.lastCall as any[])],
    ['fund an agent at another registry', k => fundAgentRemote('nila', 'tok', p, k), () => (h.peer.mock.lastCall as any[])[4]['Idempotency-Key']],
    ['an agent sends at another registry', k => transferAgentRemote('nila', 'tok', t, k), () => (h.peer.mock.lastCall as any[])[4]['Idempotency-Key']],
  ]
  for (const [name, call, key] of calls) {
    it(name, async () => {
      await call(KEY)
      expect(key()).toBe(KEY)
      await call()
      expect(key(), 'its own where the caller keeps none').toBeTruthy()
      expect(key()).not.toBe(KEY)
    })
  }
})
