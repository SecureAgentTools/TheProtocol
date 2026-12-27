// V0689 89-CP: what one contract shows, taken from the read.
import { describe, expect, it } from 'vitest'
import { deliveryOfPart, nameUnnamed, partState, partsLine, recordOf, termsOf } from './block'

const part = (status: string, extra: Record<string, unknown> = {}) => ({ seq: 1, title: 't', amount: '1', status, ...extra }) as any

describe('how a part stands', () => {
  it('its own end counts first, then the contract\'s dispute, then the hold', () => {
    expect(partState(part('released'), 'disputed').key).toBe('contracts.part.paid')
    expect(partState(part('submitted'), 'disputed').key).toBe('contracts.part.disputed')
    expect(partState(part('submitted', { on_hold: true }), 'in_progress').key).toBe('contracts.part.onHold')
    expect(partState(part('pending'), 'agreed').key).toBe('contracts.part.pending')
  })
})

describe('what was handed in and agreed', () => {
  it('reads the replica door\'s link as the link and hides what the registry writes into the terms', () => {
    expect(deliveryOfPart(part('submitted', { deliverable: { pr_url: 'https://x.example/1' } }))).toEqual({ uri: 'https://x.example/1' })
    expect(deliveryOfPart(part('submitted', { deliverable: {} }))).toBeNull()
    const t = termsOf({ scope_description: 'Draw it', client_message: 'soon', via: 'x', fee: 1, format: 'svg', nested: { a: 1 } })
    expect(t.words).toBe('Draw it\n\nsoon')
    expect(t.lines.map(l => l.value)).toEqual(['svg'])
  })
})

describe('the other side', () => {
  it('has a name or is said to have none, and a record or no jobs yet', () => {
    const c = nameUnnamed({ parties: { payer: { did: 'did:a', name: '' }, provider: { did: 'did:b', name: 'B' } } } as any, 'No name')
    expect(c.parties!.payer!.name).toBe('No name')
    expect(c.parties!.provider!.name).toBe('B')
    expect(recordOf({ did: 'd', name: 'n' } as any).map(r => r.key)).toEqual(['contracts.with.noJobs'])
    expect(recordOf({ record: { jobs: 1, stars: 4.5 } } as any).map(r => [r.key, r.params])).toEqual([['contracts.with.job', undefined], ['contracts.with.stars', { n: '4.5' }]])
  })
})

describe('the line under the bar', () => {
  it('gives paid and held only when the read does', () => {
    const num = (v: string | number) => String(v)
    expect(partsLine({ total_amount: '10', currency: 'ECU', paid: '4', held: '6' } as any, num).params).toEqual({ paid: '4', held: '6', total: '10 ECU' })
    expect(partsLine({ total_amount: '10', currency: 'ECU', paid: null } as any, num).key).toBe('contracts.parts.total')
  })
})
