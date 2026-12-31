import { describe, it, expect } from 'vitest'
import { coerceContracts, offersAwaiting, milestonesAwaiting } from './attention'

const ME = 'did:theprotocol:me'
const THEM = 'did:theprotocol:them'

describe('attention derivation', () => {
  it('THE BUG: accepts the real {items:[...]} envelope, not just an array', () => {
    // `/contracts/v2/mine` returns { items: [...] }. Passing that envelope to
    // `.filter` threw inside a computed and the error boundary blanked the
    // WHOLE bridge on the live canary. This is that defect, pinned.
    const real = { items: [{ id: 'c1', status: 'offered', provider_did: ME, title: 'T', total_amount: '5', currency: 'BVT' }] }
    expect(coerceContracts(real)).toHaveLength(1)
    expect(offersAwaiting(real, ME)).toHaveLength(1)
  })

  it('never throws on any shape, because throwing here destroys the view', () => {
    for (const junk of [null, undefined, 0, '', 'nope', 42, {}, { items: 'no' }, { items: null }, [null, undefined]]) {
      expect(() => coerceContracts(junk)).not.toThrow()
      expect(() => offersAwaiting(junk, ME)).not.toThrow()
      expect(() => milestonesAwaiting(junk, ME)).not.toThrow()
    }
    expect(coerceContracts('nope')).toEqual([])
  })

  it('offers: only OFFERED, only where I am the provider', () => {
    const rows = { items: [
      { id: 'a', status: 'offered',     provider_did: ME,   title: 'mine' },
      { id: 'b', status: 'offered',     provider_did: THEM, title: 'theirs' },
      { id: 'c', status: 'in_progress', provider_did: ME,   title: 'running' },
    ] }
    expect(offersAwaiting(rows, ME).map(o => o.id)).toEqual(['a'])
  })

  it('milestones: only SUBMITTED, only where I am the client', () => {
    const rows = { items: [
      { id: 'a', client_did: ME, currency: 'BVT', title: 'C-A', milestones: [
        { seq: 1, status: 'submitted', title: 'm1', amount: '10' },
        { seq: 2, status: 'released',  title: 'm2', amount: '20' } ] },
      { id: 'b', client_did: THEM, currency: 'BVT', title: 'C-B', milestones: [
        { seq: 1, status: 'submitted', title: 'not mine', amount: '30' } ] },
      { id: 'c', client_did: ME, currency: 'BVT', title: 'C-C' },   // no milestones key at all
    ] }
    const got = milestonesAwaiting(rows, ME)
    expect(got).toHaveLength(1)
    expect(got[0]).toMatchObject({ contractId: 'a', seq: 1, amount: '10', currency: 'BVT' })
  })

  it('an absent acting agent yields nothing rather than everything', () => {
    const rows = { items: [{ id: 'a', status: 'offered', provider_did: ME }] }
    expect(offersAwaiting(rows, null)).toEqual([])
    expect(milestonesAwaiting(rows, null)).toEqual([])
  })
})

// ── §BRIDGE R15.1 — the command-queue derivations ───────────────────────────
import { guildAwaiting, humanLeft } from './attention'

describe('guildAwaiting', () => {
  const ME = 'did:theprotocol:me', OTHER = 'did:theprotocol:other'
  const orders = {
    orders: [
      { id: 'g1', title: 'bids in',      status: 'open',      poster_did: ME,    bid_count: 3 },
      { id: 'g2', title: 'no bids yet',  status: 'open',      poster_did: ME,    bid_count: 0 },
      { id: 'g3', title: 'mine to do',   status: 'awarded',   worker_did: ME, bounty: '50', currency: 'BVT' },
      { id: 'g4', title: 'to verify',    status: 'submitted', poster_did: ME, bounty: '80', currency: 'BVT' },
      { id: 'g5', title: 'not mine',     status: 'submitted', poster_did: OTHER },
    ],
  }
  it('separates the two states that wait for the person', () => {
    const g = guildAwaiting(orders, ME)
    expect(g.bidsToAward.map(x => x.id)).toEqual(['g1'])   // g2 has no bids: nothing to decide
    expect(Object.keys(g), "work awarded to your agent is the agent's to do, not a decision").toEqual(['bidsToAward', 'toVerify'])
    expect(g.toVerify.map(x => x.id)).toEqual(['g4'])      // g5 is someone else's
  })
  it('without an acting agent it claims nothing', () => {
    const g = guildAwaiting(orders, null)
    expect(g.bidsToAward.concat(g.toVerify as any)).toEqual([])
  })
})

describe('the derivations never throw', () => {
  it('survives every junk shape', () => {
    for (const j of [null, undefined, 0, '', 'no', 42, {}, { items: 'x' }, [null], { orders: 3 }]) {
      expect(() => guildAwaiting(j, 'did:x')).not.toThrow()
    }
  })
})

describe('humanLeft', () => {
  it('states a deadline the way a person would', () => {
    expect(humanLeft(30 * 60000)).toBe('30m')
    expect(humanLeft(5 * 3600_000)).toBe('5h')
    expect(humanLeft(50 * 3600_000)).toBe('2d 2h')
  })
  it('says nothing rather than something false when there is no deadline', () => {
    for (const v of [null, undefined, 0, -1, NaN]) expect(humanLeft(v as any)).toBe('')
  })
})

// ── §BRIDGE R15.4 — the cross-registry fan-out ──────────────────────────────
import { foreignRegistryGroups, foreignNeedsCount } from './attention'

describe('foreignRegistryGroups', () => {
  const HERE = 'https://frame-c.theprotocol.cloud'
  const creds = {
    a: { did: 'a', client_id: 'ca', client_secret: 's', registry_url: HERE },                      // same origin
    b: { did: 'b', client_id: 'cb', client_secret: 's', registry_url: 'https://op-berlin.op.x/' },
    c: { did: 'c', client_id: 'cc', client_secret: 's', registry_url: 'https://op-berlin.op.x/ui' },
    d: { did: 'd', client_id: 'cd', client_secret: 's', registry_url: 'https://op-tokyo.op.x' },
    e: { did: 'e', client_id: 'ce', registry_url: 'https://op-paris.op.x' },                        // no secret
    f: { did: 'f', client_id: 'cf', client_secret: 's', registry_url: 'not a url' },
    g: { did: 'g', client_id: 'cg', client_secret: 's' },                                           // no url
  }
  it('groups by ORIGIN and excludes this origin', () => {
    const g = foreignRegistryGroups(creds, HERE)
    expect(g.map(x => x.host)).toEqual(['op-berlin.op.x', 'op-tokyo.op.x'])
    expect(g[0].agents.map((a: any) => a.did)).toEqual(['b', 'c'])   // same origin, two paths
  })
  it('drops anything it could not act on: no secret, no url, bad url', () => {
    const hosts = foreignRegistryGroups(creds, HERE).map(x => x.host)
    expect(hosts).not.toContain('op-paris.op.x')
  })
  it('is bounded, because each group costs real requests', () => {
    const many: any = {}
    for (let i = 0; i < 20; i++) many[`k${i}`] = { did: `d${i}`, client_id: 'c', client_secret: 's', registry_url: `https://r${i}.x` }
    expect(foreignRegistryGroups(many, HERE).length).toBe(6)
    expect(foreignRegistryGroups(many, HERE, 2).length).toBe(2)
  })
  it('never throws on junk', () => {
    for (const j of [null, undefined, 0, 'x', [], { a: null }]) {
      expect(() => foreignRegistryGroups(j, HERE)).not.toThrow()
    }
  })
})

describe('foreignNeedsCount', () => {
  it('counts the offer, the handed-in part and the bids; not the work the agent has to do', () => {
    const ME = 'did:me'
    const contracts = { items: [
      { id: 'c1', status: 'offered', provider_did: ME },
      { id: 'c2', client_did: ME, milestones: [{ seq: 1, status: 'submitted' }] },
    ] }
    const guild = { orders: [{ id: 'g', status: 'open', poster_did: ME, bid_count: 2 }, { id: 'w', status: 'awarded', worker_did: ME }] }
    expect(foreignNeedsCount(contracts, guild, ME)).toBe(3)
  })
  it('is zero without an agent, never everything', () => {
    expect(foreignNeedsCount({ items: [{ status: 'offered', provider_did: 'x' }] }, null, null)).toBe(0)
  })
})
