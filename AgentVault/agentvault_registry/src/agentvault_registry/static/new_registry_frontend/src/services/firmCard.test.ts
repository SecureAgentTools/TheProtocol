// V0670 70-V5 (gwo_72832a7b): the ONE rule a firm's card follows, in Discovery's Firms strip and in the directory beside the open books.
import { describe, it, expect } from 'vitest'
import { firmFromDirectory, firmFromLocal, foldFirms, firmDoors, settledBlock, countLine, byAgentsNotStated } from './firmCard'

const MINE = { name: 'EU', origin: 'https://eu.theprotocol.cloud' }

const remote = (over: Record<string, unknown> = {}) => ({
  id: 'org-sz', slug: 'sessions-shenzhen', name: 'Sessions Shenzhen', description: 'A contractor', website: null, logo: null,
  page: 'https://shenzhen.op.theprotocol.cloud/ui/#/firms?org=sessions-shenzhen', memberCount: 1, agentCount: 4, settledWork: 0,
  source: 'shenzhen', home: { name: 'shenzhen', origin: 'https://shenzhen.op.theprotocol.cloud', console: null }, ...over,
}) as any

const local = (over: Record<string, unknown> = {}) => ({
  org_id: 'org-a', name: 'Reach Limited', slug: 'reach', description: 'd', logo: '/api/v1/organizations/org-a/logo?v=1', transparency: true,
  verified_jobs: 3, commissioned: 2, stars_avg: 4.5, stars_n: 2, engage_available: true, intake_agent_did: 'did:x:1', engage_reason: null,
  member_work: { jobs: 5, commissioned: 1 }, ...over,
}) as any

describe('a firm from the Directory', () => {
  it('names its home, never claims to be local, and shows only what the index carries', () => {
    const f = firmFromDirectory(remote())
    expect(f.remote).toBe(true)
    expect(f.homeName).toBe('shenzhen')
    expect(f.members).toBe(1); expect(f.agents).toBe(4); expect(f.settled).toBe(0)
    expect(f.logo).toBeNull()                       // no logo at its home: the placeholder, never a guessed address
    expect(f.website).toBeNull()
    expect(f.byAgents).toBeNull()                   // the index does not say: unknown is not zero
    expect(f.openBooks).toBeNull()
  })
  it('draws the logo from its HOME address and links its page and website only when they are web addresses', () => {
    const f = firmFromDirectory(remote({ logo: 'https://shenzhen.op.theprotocol.cloud/api/v1/organizations/org-sz/logo?v=1', website: 'https://firm.example', page: 'javascript:alert(1)' }))
    expect(f.logo).toBe('https://shenzhen.op.theprotocol.cloud/api/v1/organizations/org-sz/logo?v=1')
    expect(f.website).toBe('https://firm.example/')
    expect(f.pageUrl).toBeNull()
  })
})

describe('foldFirms', () => {
  it('puts the federation beside this registry\'s firms, ranked by settled work, local first on a tie', () => {
    const cards = foldFirms([firmFromLocal(local({ verified_jobs: 1 }), MINE)], [firmFromDirectory(remote({ settledWork: 7 })), firmFromDirectory(remote({ id: 'o2', slug: 's2', name: 'Two', settledWork: 1 }))], MINE).cards
    expect(cards.map((c) => c.name)).toEqual(['Sessions Shenzhen', 'Reach Limited', 'Two'])      // 7, then local 1 before remote 1
  })
  it('lists a firm that is both local and indexed once, as the local one', () => {
    const l = firmFromLocal(local({ org_id: 'same' }), MINE)
    const r = firmFromDirectory(remote({ id: 'same', name: 'Reach Limited', home: { name: 'EU', origin: 'https://eu.theprotocol.cloud', console: null } }))
    const out = foldFirms([l], [r], MINE)
    expect(out.cards).toHaveLength(1)
    expect(out.cards[0].remote).toBe(false)
  })
  it('drops an indexed firm whose home is this registry (it is already listed from the registry itself)', () => {
    const r = firmFromDirectory(remote({ id: 'x', home: { name: 'EU', origin: 'https://eu.theprotocol.cloud', console: null }, source: 'EU' }))
    expect(foldFirms([], [r], MINE).cards).toHaveLength(0)
  })
  it('keeps two firms of different homes that share an id', () => {
    const a = firmFromDirectory(remote({ id: 'same' })); const b = firmFromDirectory(remote({ id: 'same', source: 'lisbon', home: { name: 'lisbon', origin: 'https://lisbon.op.theprotocol.cloud', console: null } }))
    expect(foldFirms([], [a, b], MINE).cards).toHaveLength(2)
  })
})

describe('a local firm', () => {
  it('carries what this registry answers: the firm\'s own work, its agents\' work apart, open books, the engage door', () => {
    const f = firmFromLocal(local(), MINE)
    expect(f.remote).toBe(false)
    expect(f.settled).toBe(3); expect(f.commissioned).toBe(2)
    expect(f.byAgents).toEqual({ jobs: 5, commissioned: 1 })
    expect(f.openBooks).toBe(true)
    expect(f.engage).toEqual({ available: true, did: 'did:x:1', reason: null })
  })
})

describe('settledBlock: each count said once', () => {
  it('says the firm\'s own work and its agents\' work once each, and nothing for what the registry did not say', () => {
    expect(settledBlock(firmFromLocal(local(), MINE))).toEqual({ asFirm: { delivered: 3, commissioned: 2 }, byAgents: { delivered: 5, commissioned: 1 } })
    const r = settledBlock(firmFromDirectory(remote({ settledWork: 4 })))
    expect(r.asFirm).toEqual({ delivered: 4, commissioned: null })     // the index carries one number, the settled jobs; commissioned is not known
    expect(r.byAgents).toBeNull()
  })
})

describe('the doors', () => {
  it('a local firm: Engage only with an intake agent (no disabled button), and the bounty form', () => {
    expect(firmDoors(firmFromLocal(local(), MINE))).toEqual({ engage: { did: 'did:x:1' }, bounty: { kind: 'local' }, why: null })
    expect(firmDoors(firmFromLocal(local({ engage_available: false, intake_agent_did: null, engage_reason: 'no intake agent' }), MINE)).engage).toBeNull()
  })
  it('a remote firm: no Engage, no bounty button: a sentence naming its home and the link to it (never a dead button)', () => {
    const d = firmDoors(firmFromDirectory(remote()))
    expect(d.engage).toBeNull()
    expect(d.bounty).toEqual({ kind: 'remote', home: 'shenzhen', url: 'https://shenzhen.op.theprotocol.cloud/ui/#/firms?org=sessions-shenzhen' })
    expect(d.why).toMatch(/shenzhen/)
  })
  it('a remote firm with no page address still says where it lives', () => {
    const d = firmDoors(firmFromDirectory(remote({ page: null })))
    expect(d.bounty).toEqual({ kind: 'remote', home: 'shenzhen', url: null })
  })
})

describe('countLine', () => {
  const t = (_k: string, fb: string) => fb
  const tp = (_k: string, fb: string, p: Record<string, unknown>) => fb.replace('{n}', String(p.n))
  it('uses the singular for one and leaves out a count the answer did not give', () => {
    expect(countLine({ members: 1, agents: 1 }, t, tp)).toBe('1 member · 1 agent')
    expect(countLine({ members: 5, agents: 0 }, t, tp)).toBe('5 members · 0 agents')
    expect(countLine({ members: null, agents: 4 }, t, tp)).toBe('4 agents')
    expect(countLine({ members: null, agents: null }, t, tp)).toBe('')
  })
})

// V0674 74-X5: a remote firm's record by its agents and its open books, as its HOME states them through the index.
describe('a remote firm\'s record by its agents and its open books (V0674 74-X5)', () => {
  it('shows the work its agents did and posted as themselves, apart from the firm\'s own count and never added into it', () => {
    const f = firmFromDirectory(remote({ settledWork: 2, memberWork: { jobs: 9, commissioned: 4 } }))
    expect(f.byAgents).toEqual({ jobs: 9, commissioned: 4 })
    expect(f.settled).toBe(2)
    expect(settledBlock(f)).toEqual({ asFirm: { delivered: 2, commissioned: null }, byAgents: { delivered: 9, commissioned: 4 } })
    expect(byAgentsNotStated(f)).toBe(false)
  })
  it('an honest zero is a zero, and says so as the local card does (it is stated, not "not stated")', () => {
    const f = firmFromDirectory(remote({ memberWork: { jobs: 0, commissioned: 0 } }))
    expect(f.byAgents).toEqual({ jobs: 0, commissioned: 0 })
    expect(byAgentsNotStated(f)).toBe(false)
  })
  it('a home that does not state them reads "not stated", never zero: null in the model, a named state for the card', () => {
    for (const none of [undefined, null, 'x', 5, {}, { jobs: 'a' }]) {
      const f = firmFromDirectory(remote({ memberWork: none }))
      expect(f.byAgents).toBeNull()
      expect(byAgentsNotStated(f)).toBe(true)
    }
  })
  it('"not stated" is a remote firm\'s state: a firm of this registry has its own answer or nothing, never a claim about another home', () => {
    expect(byAgentsNotStated(firmFromLocal(local({ member_work: undefined }), MINE))).toBe(false)
    expect(byAgentsNotStated(firmFromLocal(local(), MINE))).toBe(false)
  })
  it('open books is the home\'s boolean: true and false are stated, anything else is not stated (null), never "closed"', () => {
    expect(firmFromDirectory(remote({ openBooks: true })).openBooks).toBe(true)
    expect(firmFromDirectory(remote({ openBooks: false })).openBooks).toBe(false)
    for (const none of [undefined, null, 'true', 1, 0, {}]) expect(firmFromDirectory(remote({ openBooks: none })).openBooks).toBeNull()
  })
})

