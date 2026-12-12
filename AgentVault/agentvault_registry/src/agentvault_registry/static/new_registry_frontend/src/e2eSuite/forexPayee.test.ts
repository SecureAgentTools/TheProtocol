/**
 * V0684 84-PR: the payee 23-forex quotes is one THIS frame can resolve, not merely one native to the peer. On the sandbox
 * pair 16 of the peer's 989 native cards sit here inactive with no federation source and answer 400 "Cannot resolve the home
 * frame"; the pick took the first listed card, and the V0683 console proof went red when that was one of them.
 */
import { describe, expect, it } from 'vitest'
import { peerNativeDid } from '../../e2e/suite/support/commerce'

const MIRRORED = { federation_metadata: { source_registry: 'spiffe://other.example/registry/x' } }
const card = (did: string, extra: Record<string, unknown> = {}) => ({ agent_did: did, is_active: true, card_data: {}, ...extra })

function pair(listing: unknown[], quotes: Record<string, { status: number; body: unknown }>) {
  const asked: Array<{ did: string; token: string; amount: string }> = []
  const peer = { async json() { return { status: 200, body: { items: listing } } } }
  const local = {
    async json(method: string, path: string, o: any) {
      expect(`${method} ${path}`).toBe('POST /api/v1/teg/fx/quote')
      asked.push({ did: o.body.receiver_did, token: o.token, amount: o.body.amount })
      return quotes[o.body.receiver_did] ?? { status: 200, body: { same_currency: false } }
    },
  }
  return { peer: peer as any, local: local as any, asked }
}
const unresolved = { status: 400, body: { detail: 'Cannot resolve the home frame for receiver did:x:stale' } }
const sameUnit = { status: 200, body: { same_currency: true } }

describe('the cross-currency payee the forex lifecycle quotes (84-PR)', () => {
  it('passes over a peer-native card this frame cannot resolve', async () => {
    const { peer, local, asked } = pair([card('did:x:stale'), card('did:x:good')], { 'did:x:stale': unresolved })
    expect(await peerNativeDid(peer, local, 'tok')).toBe('did:x:good')
    expect(asked).toEqual([{ did: 'did:x:stale', token: 'tok', amount: '1' }, { did: 'did:x:good', token: 'tok', amount: '1' }])
  })

  it('passes over a payee in this frame\'s own currency', async () => {
    const { peer, local } = pair([card('did:x:same'), card('did:x:good')], { 'did:x:same': sameUnit })
    expect(await peerNativeDid(peer, local, 'tok')).toBe('did:x:good')
  })

  it('asks only about cards native to the peer and active there', async () => {
    const { peer, local, asked } = pair(
      [card('did:x:mirror', { card_data: MIRRORED }), card('did:x:off', { is_active: false }), card('', {}), card('did:x:good')], {})
    expect(await peerNativeDid(peer, local, 'tok')).toBe('did:x:good')
    expect(asked.map((a) => a.did)).toEqual(['did:x:good'])
  })

  it('takes the first one this frame quotes and asks no further', async () => {
    const { peer, local, asked } = pair([card('did:x:a'), card('did:x:b')], {})
    expect(await peerNativeDid(peer, local, 'tok')).toBe('did:x:a')
    expect(asked).toHaveLength(1)
  })

  it('fails naming the last refusal, after a bounded number of asks', async () => {
    const listing = Array.from({ length: 8 }, (_, n) => card(`did:x:${n}`))
    const refusals = Object.fromEntries(listing.map((c) => [c.agent_did, unresolved]))
    const { peer, local, asked } = pair(listing, refusals)
    await expect(peerNativeDid(peer, local, 'tok', 3)).rejects.toThrow(/3 asked; last: 400 .*Cannot resolve the home frame/)
    expect(asked).toHaveLength(3)
  })

  it('fails saying so when the peer lists no native card', async () => {
    const { peer, local } = pair([card('did:x:mirror', { card_data: MIRRORED })], {})
    await expect(peerNativeDid(peer, local, 'tok')).rejects.toThrow(/0 asked; last: the peer's listing answered 200 with no native card/)
  })
})
