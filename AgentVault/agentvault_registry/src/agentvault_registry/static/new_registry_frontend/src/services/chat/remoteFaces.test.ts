import { describe, it, expect } from 'vitest'
import { remoteAgentDid, statedUser, remoteFace } from './remoteFaces'

/**
 * V0670 70-C9 (order gwo_30073540709833a1f37853cd): a line from another registry draws its sender's face. BASE (cut 21b0b4572): OurStateIdentity answered every
 * remote principal with no lookup at all (a bare initial); the helper did not exist.
 */
describe('the face of a principal on another registry', () => {
  it('finds the DID in an agent address and nothing in a person address', () => {
    expect(remoteAgentDid('did:theprotocol:eu.theprotocol.cloud:8db7b75e@https://eu.theprotocol.cloud')).toBe('did:theprotocol:eu.theprotocol.cloud:8db7b75e')
    expect(remoteAgentDid('commander@https://eu.theprotocol.cloud')).toBeNull()
    expect(remoteAgentDid('dev:6@https://eu.theprotocol.cloud')).toBeNull()
    for (const nothing of [null, undefined, 5, '', '@']) expect(remoteAgentDid(nothing)).toBeNull()
  })

  it('an agent is drawn from its mirrored card, by the DID', () => {
    expect(remoteFace('did:theprotocol:eu.theprotocol.cloud:8db7@https://eu.theprotocol.cloud', null)).toEqual({ kind: 'agent', did: 'did:theprotocol:eu.theprotocol.cloud:8db7' })
  })

  it('a person is drawn by the flare their home stated, in the shape the avatar takes, and never from an image address', () => {
    const f = remoteFace('commander@https://eu.theprotocol.cloud', { flare_tier: 'blackhole', flare_encirclement_variant: 'event-horizon',
      flare_logo_url: 'https://evil.example/x.png', flare_link_url: 'https://evil.example' })
    expect(f.kind).toBe('person')
    const user = (f as any).user
    expect(user.flare_tier).toBe('blackhole')
    expect(user.flare_encirclement_variant).toBe('event-horizon')
    expect(user.flare_corner_variant).toBeNull()
    expect(Object.keys(user).some((k) => /logo|link|url/.test(k))).toBe(false)
  })

  it('a person with nothing stated, or no tier, keeps the initial (the third state)', () => {
    for (const stated of [null, undefined, {}, { flare_display_name: 'x' }, { flare_tier: '  ' }, 'x', 7]) {
      expect(remoteFace('commander@https://eu.theprotocol.cloud', stated)).toEqual({ kind: 'initial' })
    }
    expect(statedUser({ flare_tier: 5 })).toBeNull()
  })
})
