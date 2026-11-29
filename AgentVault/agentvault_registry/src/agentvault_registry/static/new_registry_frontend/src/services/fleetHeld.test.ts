import { describe, it, expect } from 'vitest'
import { agentHeld, fleetHeld, fleetTotal, heldLines, liquidInTreasuries, liquidLines } from './fleetHeld'

/** V0674 74-HB: LOCKED is everything held (bonds, AGORA buy escrow, own Guild escrow, contract escrow, voting locks), TOTAL is liquid plus
 *  held, an open payment authorization is named beside and never added, LIQUID names its part in the organizations' treasuries; a registry
 *  before V0674 falls back to the voting locks and says so. */
const summary = {
  total_liquid_balance: '1810', total_staked_balance: '5', total_balance: '1815',
  held: { voting_locks: '5', bonds: '600', agora_buy_orders: '70', guild_escrow: '62', contract_escrow: '120', total: '857' },
  total_held_balance: '857', total_with_held: '2667', authorized_open: '33',
  held_by_agent: { 'did:a': { voting_locks: '5', bonds: '350', agora_buy_orders: '70', guild_escrow: '40', contract_escrow: '120', total: '585', authorized_open: '33' } },
  liquid_in_treasuries: '300', treasuries: [{ organization: 'Firm A', agent_did: 'did:t', liquid: '300' }],
}
const fmt = (n: number) => n.toLocaleString('en-US')
const tp = (_k: string, f: string, p: Record<string, any>) => f.replace(/\{(\w+)\}/g, (_, k) => String(p?.[k] ?? ''))

describe('fleetHeld', () => {
  it('LOCKED is the held total and its split, largest first; TOTAL is liquid plus held', () => {
    const h = fleetHeld(summary)
    expect(h.total).toBe(857)
    expect(h.parts.map(p => p.kind)).toEqual(['bonds', 'contract_escrow', 'agora_buy_orders', 'guild_escrow', 'voting_locks'])
    expect(h.authorizedOpen).toBe(33)
    expect(fleetTotal(summary)).toBe(2667)
    expect(fleetTotal({ ...summary, total_with_held: undefined })).toBe(1810 + 857)
  })

  it('an open payment authorization is named beside LOCKED and never added to it', () => {
    const lines = heldLines(fleetHeld(summary), fmt, 'ECU', tp)
    expect(lines[0]).toBe('Bonds: 600 ECU')
    expect(lines[lines.length - 1]).toBe('Promised to open payments (still liquid, not counted here): 33 ECU')
    expect(fleetHeld(summary).total).toBe(857)
  })

  it('an agent reads its own row; an agent holding nothing reads zero, not the fleet', () => {
    expect(agentHeld(summary, 'did:a').total).toBe(585)
    expect(agentHeld(summary, 'did:a').authorizedOpen).toBe(33)
    expect(agentHeld(summary, 'did:b', '12')).toEqual({ total: 0, parts: [], authorizedOpen: 0, fromServer: true })
  })

  it('a registry before V0674 falls back to the voting locks and says it reports only those', () => {
    const old = { total_liquid_balance: '100', total_staked_balance: '7', total_balance: '107' }
    const h = fleetHeld(old)
    expect(h).toEqual({ total: 7, parts: [{ kind: 'voting_locks', amount: 7 }], authorizedOpen: 0, fromServer: false })
    const oldLines = heldLines(h, fmt, 'ECU', tp)
    expect(oldLines[oldLines.length - 1]).toBe('This registry reports only the voting locks.')
    expect(fleetTotal(old)).toBe(107)
    expect(agentHeld(old, 'did:x', '3').total).toBe(3)
  })

  it('nothing held says so', () => {
    const none = { ...summary, held: { voting_locks: '0', bonds: '0', agora_buy_orders: '0', guild_escrow: '0', contract_escrow: '0', total: '0' },
                   authorized_open: '0' }
    expect(heldLines(fleetHeld(none), fmt, 'ECU', tp)).toEqual(['Nothing held'])
  })

  it('LIQUID names its part in the organizations\' treasuries', () => {
    expect(liquidInTreasuries(summary)).toEqual({ total: 300, parts: [{ organization: 'Firm A', amount: 300 }] })
    expect(liquidLines(summary, fmt, 'ECU', tp)).toEqual(["300 ECU of it in Firm A's treasury"])
    expect(liquidLines({ total_liquid_balance: '1' }, fmt, 'ECU', tp)).toEqual([])
  })
})
