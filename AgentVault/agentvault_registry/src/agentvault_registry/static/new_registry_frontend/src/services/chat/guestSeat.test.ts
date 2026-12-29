import { describe, it, expect } from 'vitest'
import { canSeatGuests, guestTarget } from './guestSeat'

/** V0662 (OurChat lane): guest seat, the console's rules. BASE (2d8181416): the module does not exist. */

describe('whom the search named', () => {
  it('an agent by its key', () => {
    expect(guestTarget('agt:did:theprotocol:eu.test:quantum-session')).toEqual({ agent_did: 'did:theprotocol:eu.test:quantum-session' })
  })
  it('a person by their key', () => {
    expect(guestTarget('dev:42')).toEqual({ developer_id: 42 })
  })
  it('nothing for anything else: a typed id or name, another registry\'s address, zero, empty', () => {
    for (const bad of ['42', 'did:cos:453d4a48', 'Mira', 'dev:0', 'dev:x', 'agt:', 'agt:Mira', 'lena@https://b.example', '', null, undefined]) {
      expect(guestTarget(bad as any), String(bad)).toBeNull()
    }
  })
})

describe('who is offered the controls', () => {
  it('the room\'s operator only', () => {
    expect(canSeatGuests({ my_is_operator: true })).toBe(true)
    expect(canSeatGuests({ my_is_operator: false })).toBe(false)
    expect(canSeatGuests({})).toBe(false)
    expect(canSeatGuests(null)).toBe(false)
  })
})
