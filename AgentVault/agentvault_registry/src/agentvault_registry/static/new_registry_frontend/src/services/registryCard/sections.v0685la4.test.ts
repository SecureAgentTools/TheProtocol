// V0685 85-LA4 (order gwo_09a6db5618fc164a2e9a7595; design 84-LP section 5.6, C57): a registry's latitude and longitude are one place, so one row
// ("22.54° N, 114.06° E"), and a field the card leaves empty is counted and folded, not drawn as a dash. Nothing leaves the page: the coordinates row
// covers both leaves, and the folded fields are still every leaf of the card. Red on d05c824a8 (main): two rows of raw numbers, a dash per empty field.
import { describe, expect, it } from 'vitest'
import { cardLeaves, cardSections, formatCoordinates, splitEmpty, type CardField } from './sections'
import card07 from './__fixtures__/card_v07_double.json'

const withPlace = (lat: unknown, lng: unknown) => ({ ...card07, operator: { ...(card07 as any).operator, latitude: lat, longitude: lng } })
const operator = (card: unknown) => cardSections(card).sections.find((s) => s.key === 'operator')!.fields
const shownPaths = (card: unknown): string[] => {
  const s = cardSections(card)
  return [...s.sections.flatMap((x) => x.fields.flatMap((f) => f.covers ?? [f.path])), ...s.other.flatMap((f) => f.covers ?? [f.path])]
}

describe('coordinates as one row', () => {
  it('formats a place the way a person says it', () => {
    expect(formatCoordinates(22.5431, 114.0579)).toBe('22.54° N, 114.06° E')
    expect(formatCoordinates(-33.8688, -151.2093)).toBe('33.87° S, 151.21° W')
    expect(formatCoordinates(0, 0)).toBe('0.00° N, 0.00° E')
    expect(formatCoordinates(90, 180)).toBe('90.00° N, 180.00° E')
  })

  it('the card\'s latitude and longitude are ONE row in the operator section, with the card\'s own digits on hover', () => {
    const f = operator(card07)
    const rows = f.filter((x) => x.path === 'operator.coordinates')
    expect(rows).toHaveLength(1)
    expect(rows[0].value).toBe('50.85° N, 4.35° E')
    expect(rows[0].full).toBe('50.8503, 4.3517')
    expect(rows[0].kind).toBe('text')
    expect(rows[0].covers).toEqual(['operator.latitude', 'operator.longitude'])
    expect(rows[0].label).toBe('Coordinates')
    expect(f.find((x) => x.path === 'operator.latitude')).toBeUndefined()
    expect(f.find((x) => x.path === 'operator.longitude')).toBeUndefined()
  })

  it('the one row stands where the first of the two stood, and the other leaves keep their order', () => {
    const paths = operator(card07).map((x) => x.path)
    const at = paths.indexOf('operator.coordinates')
    expect(at).toBeGreaterThan(-1)
    expect(paths[at - 1]).toBe('operator.github_url')
    expect(paths[at + 1]).toBe('operator.location_label')
  })

  it('south and west read S and W', () => {
    expect(operator(withPlace(-33.8688, -151.2093)).find((x) => x.path === 'operator.coordinates')?.value).toBe('33.87° S, 151.21° W')
  })

  it('both blank is one empty row (it folds), not two', () => {
    for (const blank of [null, '']) {
      const rows = operator(withPlace(blank, blank)).filter((x) => /latitude|longitude|coordinates/.test(x.path))
      expect(rows.map((x) => x.path)).toEqual(['operator.coordinates'])
      expect(rows[0].kind).toBe('empty')
      expect(rows[0].value).toBe('—')
    }
  })

  it('is not put together when it cannot be read as a place: each leaf keeps its own row and shows what the card says', () => {
    for (const [lat, lng, why] of [[50.85, null, 'one missing'], [91, 4.35, 'latitude out of range'], [50.85, 181, 'longitude out of range'],
      ['50.85', '4.35', 'text'], [Number.NaN, 4.35, 'not a number']] as const) {
      const f = operator(withPlace(lat as any, lng as any))
      expect(f.find((x) => x.path === 'operator.coordinates'), why).toBeUndefined()
      expect(f.find((x) => x.path === 'operator.latitude'), why).toBeDefined()
      expect(f.find((x) => x.path === 'operator.longitude'), why).toBeDefined()
    }
    expect(operator(withPlace(91, 4.35)).find((x) => x.path === 'operator.latitude')?.value).toBe('91')
  })

  it('a card without the two leaves gets no coordinates row', () => {
    const { latitude: _a, longitude: _b, ...rest } = (card07 as any).operator
    expect(operator({ ...card07, operator: rest }).find((x) => x.path === 'operator.coordinates')).toBeUndefined()
    expect(operator({ ...card07, operator: { ...rest, latitude: 50.85 } }).find((x) => x.path === 'operator.latitude')).toBeDefined()
  })

  it('every leaf of the card is still on the page exactly once', () => {
    for (const card of [card07, withPlace(-33.8688, -151.2093), withPlace(null, null), withPlace(50.85, null), withPlace(91, 4)]) {
      expect(shownPaths(card).sort()).toEqual(cardLeaves(card).map(([p]) => p).sort())
    }
  })
})

describe('empty fields are counted and folded', () => {
  const f = (path: string, kind: CardField['kind']): CardField => ({ path, labelKey: path, label: path, value: kind === 'empty' ? '—' : 'x', kind, origin: 'derived' })

  it('splits by kind, keeps each side\'s order and loses nothing', () => {
    const all = [f('a', 'text'), f('b', 'empty'), f('c', 'mono'), f('d', 'empty'), f('e', 'yesno')]
    const { shown, empty } = splitEmpty(all)
    expect(shown.map((x) => x.path)).toEqual(['a', 'c', 'e'])
    expect(empty.map((x) => x.path)).toEqual(['b', 'd'])
    expect([...shown, ...empty].sort((x, y) => x.path.localeCompare(y.path))).toEqual([...all].sort((x, y) => x.path.localeCompare(y.path)))
  })

  it('nothing empty, nothing folded; all empty, nothing shown', () => {
    expect(splitEmpty([f('a', 'text')]).empty).toEqual([])
    expect(splitEmpty([f('a', 'empty'), f('b', 'empty')]).shown).toEqual([])
    expect(splitEmpty([])).toEqual({ shown: [], empty: [] })
  })

  it('the fixture\'s operator section really has empty fields to fold (the test is not vacuous)', () => {
    const { shown, empty } = splitEmpty(operator(card07))
    expect(empty.map((x) => x.path)).toEqual(expect.arrayContaining(['operator.bio', 'operator.contact_email', 'operator.github_url']))
    expect(shown.find((x) => x.path === 'operator.coordinates')).toBeDefined()
    expect(shown.some((x) => x.kind === 'empty')).toBe(false)
  })
})
