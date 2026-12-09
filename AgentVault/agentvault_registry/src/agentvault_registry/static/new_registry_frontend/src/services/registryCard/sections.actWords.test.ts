/**
 * V0680 80-MP item 5: the card view drew a regulated act's API id as a value (an authorization's `action`, exchange.listing). With
 * an `act` formatter (the console passes the regulatedAct label map), a value that is exactly a regulated act's id is drawn in its
 * words and keeps the id as its full text (on hover); a list of acts likewise, item by item. Without one (PLAIN_FORMATTERS), and for
 * any other text, nothing changes. RED on 8f69472ed (v0679/cut): the formatter has no act words.
 */
import { describe, expect, it } from 'vitest'
import { cardSections, PLAIN_FORMATTERS } from './sections'
import { regulatedActWords } from '@/services/permissionLabel'

// V0680 80-RC: the console's own formatter (RegistryCardView), which reads exchange.ipo, the launch act's id until V0680, as that act
const words = (id: string) => regulatedActWords(id)?.[1] ?? null
const FMT = { ...PLAIN_FORMATTERS, act: words }
const CARD = { compliance: {
  regulatory_authorizations: [{ action: 'exchange.listing', reference_id: 'REF-1' }],
  acts_listed: ['exchange.ipo', 'fiat.lane'],
  note: 'exchange.listing is an id inside a sentence',
} }
const field = (fmt: typeof PLAIN_FORMATTERS, path: string) =>
  cardSections(CARD, undefined, fmt).sections.flatMap((s) => s.fields).find((f) => f.path === path)!

describe('the card view draws a regulated act in words', () => {
  it('an authorization\'s act reads in words, its id kept as the full text', () => {
    const f = field(FMT, 'compliance.regulatory_authorizations[0].action')
    expect(f.value).toBe('AGORA listing')
    expect(f.full).toBe('exchange.listing')
    expect(f.kind).toBe('text')
  })
  it('a list of acts reads in words, item by item, with the ids as the full text', () => {
    const f = field(FMT, 'compliance.acts_listed')
    expect(f.value).toBe('AGORA launch, the purchase lane')
    expect(f.full).toBe('exchange.ipo, fiat.lane')
  })
  it('other text, and a card drawn without the formatter, are unchanged', () => {
    expect(field(FMT, 'compliance.note').value).toBe('exchange.listing is an id inside a sentence')
    expect(field(FMT, 'compliance.regulatory_authorizations[0].reference_id').value).toBe('REF-1')
    expect(field(PLAIN_FORMATTERS, 'compliance.regulatory_authorizations[0].action').value).toBe('exchange.listing')
  })
})
