// V0689 89-CP: a dispute waits for the side that has said nothing; the registry's cap is ten pieces a side.
import { describe, expect, it } from 'vitest'
import { mySides, piecesBy, waitsForYou, webLink } from './sides'

const d = (status: string, by: string[] = []) => ({ status, claimant_did: 'did:a', respondent_did: 'did:b', evidence: by.map((did, i) => ({ id: String(i), submitted_by: did })) }) as any

describe('the sides of a dispute', () => {
  it('waits for the side that has said nothing, and for nobody once it has ended', () => {
    expect(waitsForYou(d('open', ['did:b']), ['did:a'])).toBe(true)
    expect(waitsForYou(d('open', ['did:a']), ['did:a'])).toBe(false)
    expect(waitsForYou(d('resolved'), ['did:a'])).toBe(false)
    expect(waitsForYou(d('dismissed'), ['did:a'])).toBe(false)
    expect(waitsForYou(d('open'), ['did:c'])).toBe(false)
  })

  it('counts each side\'s pieces on their own, both sides when both are yours', () => {
    const x = d('open', ['did:a', 'did:b', 'did:b'])
    expect(piecesBy(x, 'did:a')).toBe(1)
    expect(piecesBy(x, 'did:b')).toBe(2)
    expect(mySides(x, ['did:a', 'did:b', 'did:z'])).toEqual(['did:a', 'did:b'])
  })

  it('offers only a web address as a link', () => {
    expect(webLink(' https://example.org/x ')).toBe('https://example.org/x')
    for (const no of ['javascript:alert(1)', 'data:text/html,x', 'see https://example.org', 'ftp://x', '']) expect(webLink(no)).toBeNull()
  })
})
