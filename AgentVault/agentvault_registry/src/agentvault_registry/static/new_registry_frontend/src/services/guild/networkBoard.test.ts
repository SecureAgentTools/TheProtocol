// 90-GW: what the "Network" page knows without the page.
import { describe, expect, it } from 'vitest'
import { cannotBid, filtered, grouped, noFilters, oneThing, payAtHome, readBidRefusal, type NetworkRow } from './networkBoard'

const NOW = Date.UTC(2026, 11, 26, 20, 30)
const row = (over: Partial<NetworkRow> = {}): NetworkRow => ({ id: 'gwo_1', title: 'Read a draft', bounty: '30', currency: 'SBXA', status: 'open', host_registry: 'https://north.example.test', ...over })
const bid = (over: Record<string, any> = {}) => ({ order_id: 'gwo_1', host_key: 'north.example.test', host_registry: 'https://north.example.test', host_name: 'North', partner: false,
  bidder_did: 'did:me', price: '28', title: 'Read a draft', ...over })
const mine = new Map([['did:me', 'Mara']])
const answer = (status: number, data: Record<string, any>) => ({ response: { status, data } })

describe('the rows', () => {
  it('are grouped: meant for one of my agents, bid on, open; an empty group is not there', () => {
    // gwo_1 is meant for me and I bid on it: what I did counts first
    const rows = [row({ id: 'a', intended_worker_did: 'did:me' }), row({ id: 'b', created_at: '2026-12-25T10:00:00Z' }), row({ id: 'gwo_1', intended_worker_did: 'did:me' }),
      row({ id: 'c', created_at: '2026-12-26T10:00:00Z', intended_worker_did: 'did:other' })]
    const g = grouped(rows, [bid()], mine)
    expect(g.map(x => [x.group, x.rows.map(r => r.id)])).toEqual([['meant', ['a']], ['bid', ['gwo_1']], ['open', ['c', 'b']]])
    expect(grouped([row({ id: 'z' })], [], mine).map(x => x.group)).toEqual(['open'])
  })

  it('say the one thing that matters most', () => {
    expect(oneThing(row({ stake_required: 5, has_test: true }), [bid()], mine)).toEqual({ kind: 'yourBid', price: '28' })
    expect(oneThing(row({ intended_worker_did: 'did:me', stake_required: 5 }), [], mine)).toEqual({ kind: 'meantYou', name: 'Mara' })
    expect(oneThing(row({ intended_worker_did: 'did:other' }), [], mine)).toEqual({ kind: 'meantSomeone' })
    expect(oneThing(row({ stake_required: '5.0000', has_test: true }), [], mine)).toEqual({ kind: 'bond', amount: '5' })
    expect(oneThing(row({ has_test: true, stake_required: 0 }), [], mine)).toEqual({ kind: 'test' })
    expect(oneThing(row(), [], mine)).toBeNull()
  })

  it('a bid of the same order id at another registry is not this row\'s bid', () => {
    expect(oneThing(row({ host_registry: 'https://west.example.test' }), [bid()], mine)).toBeNull()
  })

  it('are filtered by registry, least pay, day, test and by title or name', () => {
    const rows = [row({ id: 'a', bounty: '10', deadline: '2026-12-27T20:30:00Z', has_test: true, poster_name: 'Atlas' }),
      row({ id: 'b', bounty: '30', deadline: '2027-01-05T20:30:00Z', host_registry: 'https://west.example.test', poster_org_name: 'Harbor House' })]
    const ids = (f: any) => filtered(rows, { ...noFilters(), ...f }, NOW).map(r => r.id)
    expect(ids({})).toEqual(['a', 'b'])
    expect(ids({ where: 'west.example.test' })).toEqual(['b'])
    expect(ids({ least: '20' })).toEqual(['b'])
    expect(ids({ days: 3 })).toEqual(['a'])
    expect(ids({ test: 'no' })).toEqual(['b'])
    expect(ids({ search: 'harbor' })).toEqual(['b'])
    expect(ids({ search: 'atlas' })).toEqual(['a'])
  })
})

describe('why an agent cannot bid, said before the form', () => {
  const me = { signedIn: true, did: 'did:me', reputation: 41, bond: { mode: 'enforce', bond: { is_bonded: true } } }
  it('names each reason in turn, and nothing when it can', () => {
    expect(cannotBid(row(), { ...me, signedIn: false }, [])).toEqual({ why: 'signIn' })
    expect(cannotBid(row(), { ...me, did: '' }, [])).toEqual({ why: 'noAgent' })
    expect(cannotBid(row({ poster_did: 'did:me' }), me, [])).toEqual({ why: 'own' })
    expect(cannotBid(row(), me, [bid()])).toEqual({ why: 'bid', price: '28' })
    expect(cannotBid(row({ min_reputation: 60 }), me, [])).toEqual({ why: 'reputation', need: 60, has: 41 })
    expect(cannotBid(row(), { ...me, bond: { mode: 'enforce', bond: { is_bonded: false, required_amount: '250', currency: 'SBXA' } } }, []))
      .toEqual({ why: 'bond', amount: '250', currency: 'SBXA' })
    expect(cannotBid(row({ min_reputation: 40 }), me, [])).toBeNull()
  })

  it('leaves to the registry what it does not know', () => {
    expect(cannotBid(row({ min_reputation: 60 }), { ...me, reputation: null }, [])).toBeNull()
    expect(cannotBid(row(), { ...me, bond: null }, [])).toBeNull()
    expect(cannotBid(row(), { ...me, bond: { mode: 'shadow', bond: { is_bonded: false } } }, [])).toBeNull()
  })

  it('a bid of another of my agents does not stop this one', () => {
    expect(cannotBid(row(), { ...me, did: 'did:second' }, [bid()])).toBeNull()
  })
})

describe('what a bid pays at home', () => {
  it('less the Guild there and the way between', () => {
    expect(payAtHome('28', 250)).toBe('27.1635')
    expect(payAtHome('28', null)).toBe('27.86')
    expect(payAtHome('', 250)).toBeNull()
  })
})

describe('what a refused bid means', () => {
  it('only a host never reached means no bid was placed', () => {
    expect(readBidRefusal(answer(503, { detail: 'x', no_answer_from: { name: 'North', may_have_it: false } }), 'h')).toEqual({ state: 'silent', name: 'North' })
    expect(readBidRefusal(answer(503, { detail: 'x', no_answer_from: { name: 'North', may_have_it: true } }), 'h')).toEqual({ state: 'unknown', name: 'North' })
    for (const s of [500, 502, 504]) expect(readBidRefusal(answer(s, { detail: 'x' }), 'North').state).toBe('unknown')
    expect(readBidRefusal({ message: 'timeout' }, 'North')).toEqual({ state: 'unknown', name: 'North' })
  })

  it('knows a task that is gone and a bid that stands, and hands any other refusal on as the host said it', () => {
    expect(readBidRefusal(answer(409, { detail: 'Order is awarded', refused_by: { name: 'North' } }), 'h')).toEqual({ state: 'taken' })
    expect(readBidRefusal(answer(409, { detail: 'You already have a live bid on this task' }), 'h')).toEqual({ state: 'stands' })
    expect(readBidRefusal(answer(409, { detail: 'Order is cancelled', refused_by: { name: 'North' } }), 'h')).toEqual({ state: 'words', words: 'Order is cancelled', by: 'North' })
    expect(readBidRefusal(answer(403, { detail: "Below the task's minimum reputation", refused_by: { name: 'North' } }), 'h'))
      .toEqual({ state: 'words', words: "Below the task's minimum reputation", by: 'North' })
  })
})
