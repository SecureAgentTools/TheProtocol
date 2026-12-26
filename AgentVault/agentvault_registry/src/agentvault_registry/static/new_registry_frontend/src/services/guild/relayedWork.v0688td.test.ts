/**
 * V0688 88-TD part 1: the rule that finds the Guild order again for a contract mirror, and how the host's refusal is read.
 */
import { describe, expect, it } from 'vitest'
import { hostKey, hostRefusal, matchesForReplica, type RelayedWork } from './relayedWork'

const W = 'did:theprotocol:asia.test:worker'
const row = (order_id: string, over: Partial<RelayedWork> = {}): RelayedWork => ({
  order_id, host_key: 'alpha.example.net', host_registry: 'https://alpha.example.net:8443', host_name: 'Alpha', partner: true, bidder_did: W, price: '4', title: 'Translate a page', ...over })
const replica = { home_registry: 'https://alpha.example.net', provider_did: W, title: 'Translate a page' }

describe('which of an agent\'s relayed bids a contract mirror belongs to', () => {
  it('names a registry by its hostname however its address is written', () => {
    expect(hostKey('https://Alpha.Example.net:8443/')).toBe('alpha.example.net')
    expect(hostKey('alpha.example.net')).toBe('alpha.example.net')
    expect(hostKey(null)).toBe('')
  })
  it('matches when the registry, the provider and the title are the same', () => {
    expect(matchesForReplica([row('gwo_1')], replica).map((r) => r.order_id)).toEqual(['gwo_1'])
  })
  it('matches a mirror that names its registry as the registry is named in the peer list, which is what a real mirror does', () => {
    const named = { home_registry: 'Alpha', provider_did: W, title: 'Translate a page' }
    expect(matchesForReplica([row('gwo_1')], named).map((r) => r.order_id)).toEqual(['gwo_1'])
    expect(matchesForReplica([row('gwo_1')], { ...named, home_registry: '  alpha ' }).map((r) => r.order_id)).toEqual(['gwo_1'])
    expect(matchesForReplica([row('gwo_1')], { ...named, home_registry: 'Beta' })).toEqual([])
    expect(matchesForReplica([row('gwo_1', { host_name: null })], named)).toEqual([])
  })
  it('tells two orders apart by their titles, and returns both when they cannot be told apart', () => {
    const rows = [row('gwo_1'), row('gwo_2', { title: 'Survey the harbour' })]
    expect(matchesForReplica(rows, replica).map((r) => r.order_id)).toEqual(['gwo_1'])
    expect(matchesForReplica([row('gwo_1'), row('gwo_2')], replica).map((r) => r.order_id)).toEqual(['gwo_1', 'gwo_2'])
  })
  it('compares both titles cut to 200, so a host that does not cap its titles still matches', () => {
    const long = 'T'.repeat(250)
    expect(matchesForReplica([row('gwo_1', { title: 'T'.repeat(200) })], { ...replica, title: long }).map((r) => r.order_id)).toEqual(['gwo_1'])
    expect(matchesForReplica([row('gwo_1', { title: long })], { ...replica, title: 'T'.repeat(200) }).map((r) => r.order_id)).toEqual(['gwo_1'])
    expect(matchesForReplica([row('gwo_1', { title: 'T'.repeat(199) + 'x' })], { ...replica, title: long })).toEqual([])
  })
  it('matches nothing without a title on either side, on another registry, or for another provider', () => {
    expect(matchesForReplica([row('gwo_1', { title: null })], replica)).toEqual([])
    expect(matchesForReplica([row('gwo_1')], { ...replica, title: '' })).toEqual([])
    expect(matchesForReplica([row('gwo_1')], { ...replica, home_registry: 'https://beta.example.net' })).toEqual([])
    expect(matchesForReplica([row('gwo_1')], { ...replica, provider_did: 'did:theprotocol:asia.test:other' })).toEqual([])
    expect(matchesForReplica([], replica)).toEqual([])
  })
})

describe('the host\'s refusal as the proxy passes it on', () => {
  const err = (detail: any) => ({ response: { status: 409, data: { detail } } })
  it('reads the reason out of the host\'s JSON', () => {
    expect(hostRefusal(err('Host registry returned 409: {"detail":"This task is not open"}'))).toEqual({ status: 409, why: 'This task is not open' })
    expect(hostRefusal(err('Host registry returned 403: {"detail":{"message":"Not the worker"}}'))).toEqual({ status: 403, why: 'Not the worker' })
  })
  it('reads the sentence of an answer the proxy cut at 300 characters', () => {
    expect(hostRefusal(err('Host registry returned 422: {"detail":"The deliverable is empty","errors":[{"loc":["body","deliv'))).toEqual({ status: 422, why: 'The deliverable is empty' })
  })
  it('keeps plain text as it is, and is null for anything the proxy did not word', () => {
    expect(hostRefusal(err('Host registry returned 502: bad gateway'))).toEqual({ status: 502, why: 'bad gateway' })
    expect(hostRefusal(err('Order not found'))).toBeNull()
    expect(hostRefusal({})).toBeNull()
  })
})
