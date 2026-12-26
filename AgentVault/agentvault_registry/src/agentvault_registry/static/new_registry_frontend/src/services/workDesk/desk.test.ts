// V0677 77-W2a (sessionlogs2026/DESIGN_2026-11-25_WORK_DESK.md, design 6, part W2, its list half): the work desk's pure rules.
import { describe, expect, it } from 'vitest'
import { DESK_ITEM, NETWORK } from '../guild/otherNetwork.fixture'
import { contractsRedirect, deskWanted, filtersFromQuery, itemRef, otherParty, partyWords, savedFilters, tabQuery } from './desk'

describe('each tab is an address that asks the work-items read one question', () => {
  it('maps the six tabs', () => {
    expect(tabQuery('board')).toEqual({ scope: 'board' })
    expect(tabQuery('my-work')).toEqual({ scope: 'mine', role: 'provider' })
    expect(tabQuery('my-orders')).toEqual({ scope: 'mine', role: 'payer' })
    expect(tabQuery('contracts')).toEqual({ scope: 'mine', kind: 'contract' })
    expect(tabQuery('settled')).toEqual({ scope: 'mine', state: ['settled'] })
    expect(tabQuery('all')).toEqual({ scope: 'all' })
  })
  it('the filters in the address join the tab, a filter the tab fixes is not overridden', () => {
    expect(filtersFromQuery('my-work', { state: 'agreed,delivered', in_dispute: '1', registry: 'elsewhere', item: 'gwo_x' }))
      .toEqual({ scope: 'mine', role: 'provider', state: ['agreed', 'delivered'], in_dispute: true, registry: 'elsewhere' })
    expect(filtersFromQuery('my-orders', { role: 'provider' })).toEqual({ scope: 'mine', role: 'payer' })
    expect(filtersFromQuery('board', { has_test: 'true', agent: 'did:x', org: 'org_1', kind: 'order' }))
      .toEqual({ scope: 'board', has_test: true, agent: 'did:x', org: 'org_1', kind: 'order' })
  })
})

describe('the other party, by name, never by an address', () => {
  const payer = { did: 'did:theprotocol:a', name: 'Treasury', firm: { id: 'o1', name: 'TheProtocol Sessions' }, home: { here: true, name: 'EU' } }
  const provider = { did: 'did:theprotocol:b', name: null, firm: null, home: { here: false, name: null } }
  it("is the provider for the one who pays, the payer for the one who works, the poster on the board (W1's my_role words)", () => {
    expect(otherParty({ my_role: 'payer', parties: { payer, provider } } as any)).toBe(provider)
    expect(otherParty({ my_role: 'both', parties: { payer, provider } } as any)).toBe(provider)
    expect(otherParty({ my_role: 'provider', parties: { payer, provider } } as any)).toBe(payer)
    expect(otherParty({ my_role: null, parties: { payer, provider } } as any)).toBe(payer)
  })
  it('says the name, the firm and the home registry, and an unnamed party as unnamed', () => {
    expect(partyWords(payer as any)).toEqual({ name: 'Treasury', firm: 'TheProtocol Sessions', home: 'EU', named: true, elsewhere: false })
    const w = partyWords(provider as any)
    expect(w.named).toBe(false)
    expect(JSON.stringify(w)).not.toContain('did:')
    expect(partyWords(null).named).toBe(false)
  })
  it('names the network of a party on another one beside its registry, and alone when nothing names the registry (V0687 87-TG)', () => {
    const { payer: us, provider: them } = DESK_ITEM.parties
    expect([partyWords(us as any).home, partyWords(them as any).home]).toEqual(['AgentVault Registry', `Partner Frame (${NETWORK})`])
    expect(partyWords({ ...them, home: { ...them.home, name: null } } as any).home).toBe(NETWORK)
  })
})

describe('width decides: the board below 1,100 px, the desk from it', () => {
  it('keeps the phone board for the Board tab, and the desk for every other tab at any width', () => {
    expect(deskWanted(1440, 'board')).toBe(true)
    expect(deskWanted(1100, 'board')).toBe(true)
    expect(deskWanted(1099, 'board')).toBe(false)
    expect(deskWanted(390, 'contracts')).toBe(true)
  })
})

describe('the old addresses land on their row', () => {
  it('a contract link (?ref=) and a dispute link (#contract-) open the row on the Contracts tab, keeping the rest', () => {
    expect(contractsRedirect({ query: { ref: 'ctr_abc', from: 'chat' }, hash: '' } as any))
      .toEqual({ name: 'guild-tab', params: { tab: 'contracts' }, query: { from: 'chat', item: 'ctr_abc' }, hash: '' })
    expect(contractsRedirect({ query: {}, hash: '#contract-42' } as any))
      .toEqual({ name: 'guild-tab', params: { tab: 'contracts' }, query: { item: '42' }, hash: '' })
    // V0677 77-W4: the legacy grid is retired, so a bare /contracts lands on the Contracts tab too, keeping its parameters
    expect(contractsRedirect({ query: { id: '12' }, hash: '' } as any)).toEqual({ name: 'guild-tab', params: { tab: 'contracts' }, query: { item: '12' }, hash: '' })
    expect(contractsRedirect({ query: { view: 'templates' }, hash: '' } as any)).toEqual({ name: 'guild-tab', params: { tab: 'contracts' }, query: { view: 'templates' }, hash: '' })
  })
  it('the desk reads its row from item, or from the board\'s order link', () => {
    expect(itemRef({ item: 'ctr_a' })).toBe('ctr_a')
    expect(itemRef({ order: 'gwo_b' })).toBe('gwo_b')
    expect(itemRef({ item: ['x'] })).toBe(null)
    expect(itemRef({})).toBe(null)
  })
})

describe('saved filters', () => {
  it('keeps named filter sets per person, replaces one by name, forgets one', () => {
    const mem: Record<string, string> = {}
    const store = { getItem: (k: string) => mem[k] ?? null, setItem: (k: string, v: string) => { mem[k] = v } }
    const s = savedFilters(store, 7)
    expect(s.list()).toEqual([])
    s.save('Mine in dispute', { tab: 'my-work', query: { in_dispute: '1' } })
    s.save('Elsewhere', { tab: 'board', query: { registry: 'elsewhere' } })
    s.save('Mine in dispute', { tab: 'my-orders', query: { in_dispute: '1' } })
    expect(s.list().map((x) => [x.name, x.tab])).toEqual([['Mine in dispute', 'my-orders'], ['Elsewhere', 'board']])
    s.remove('Elsewhere')
    expect(s.list()).toHaveLength(1)
    expect(savedFilters(store, 8).list()).toEqual([])                      // another person's are not mine
    const broken = { getItem: () => '{not json', setItem: () => {} }
    expect(savedFilters(broken, 7).list()).toEqual([])
  })
})
