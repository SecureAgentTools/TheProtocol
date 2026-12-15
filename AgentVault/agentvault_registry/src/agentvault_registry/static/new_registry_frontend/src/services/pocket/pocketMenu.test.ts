import { describe, it, expect } from 'vitest'
import {
  BASIC_CHOICE, MENU_FORMAT, MODULES, PRESETS, PRESET_IDS, addPlace, addableOf, barOf, choiceOfPreset, goToOf, isBasic, isFull, moduleOf,
  oneHomeProblems, presetOf, readChoice, removePlace, sameChoice, swapPlaces, toSaved, type MenuChoice, type Offered, type PlaceId,
} from './pocketMenu'

/**
 * V0685 85-PM (design 84-PM sections 4 to 7): Pocket's menu, Basic and Custom. These hold the logic the tab bar, the Menu's Go to list,
 * the search and the editor all draw from: ONE module list, so a place has exactly one home in Basic and in every preset.
 */
const NO_DESK: Offered = { desk: false }
const ids = (l: { id: string }[]) => l.map((m) => m.id)
const choice = (a: PlaceId | null, b: PlaceId | null): MenuChoice => ({ v: MENU_FORMAT, places: [a, b] })

describe('Basic: Home, Needs you, Chat, Menu', () => {
  it('the bar is four tabs, Chat the only place', () => {
    expect(ids(barOf(BASIC_CHOICE))).toEqual(['home', 'needs', 'chat', 'menu'])
    expect(isBasic(BASIC_CHOICE)).toBe(true)
  })

  it('Go to holds every other place, in the list order, and Chat is not among them', () => {
    expect(ids(goToOf(BASIC_CHOICE))).toEqual(['market', 'work', 'agents', 'orgs', 'governance', 'desk'])
  })

  it('the desk is in the list only where the registry serves one', () => {
    expect(ids(goToOf(BASIC_CHOICE, NO_DESK))).toEqual(['market', 'work', 'agents', 'orgs', 'governance'])
    expect(ids(barOf(choice('desk', 'chat'), NO_DESK))).toEqual(['home', 'needs', 'chat', 'menu'])
  })
})

describe('the five presets', () => {
  const EXPECT: Record<string, string[]> = {
    basic: ['home', 'needs', 'chat', 'menu'],
    trading: ['home', 'needs', 'market', 'chat', 'menu'],
    guild: ['home', 'needs', 'work', 'chat', 'menu'],
    agents: ['home', 'needs', 'agents', 'chat', 'menu'],
    org: ['home', 'needs', 'orgs', 'chat', 'menu'],
  }
  it.each(PRESET_IDS)('%s puts the places the design names on the bar', (id) => {
    expect(ids(barOf(choiceOfPreset(id)))).toEqual(EXPECT[id])
  })
  it('there are exactly five, Basic among them', () => { expect(PRESET_IDS).toEqual(['basic', 'trading', 'guild', 'agents', 'org']) })
  it('a preset is recognised by its places, and a choice of the person\'s own is none', () => {
    expect(presetOf(PRESETS.trading.places)).toBe('trading')
    expect(presetOf(['governance', 'chat'])).toBeNull()
  })
})

describe('one home: each place is on the bar or in Go to, never both, never neither (Basic and every preset)', () => {
  it.each(PRESET_IDS)('%s', (id) => {
    expect(oneHomeProblems(choiceOfPreset(id))).toEqual([])
    expect(oneHomeProblems(choiceOfPreset(id), NO_DESK)).toEqual([])
  })
  it('every pair a person can build holds it too', () => {
    const places = MODULES.filter((m) => m.place).map((m) => m.id as PlaceId)
    for (const a of [null, ...places]) for (const b of [null, ...places]) {
      if (a !== null && a === b) continue
      expect(oneHomeProblems(choice(a, b)), `${a},${b}`).toEqual([])
    }
  })
  it('the check itself fails a bar that lost its core (a control: it can fail)', () => {
    const broken = { v: MENU_FORMAT, places: ['home', null] } as unknown as MenuChoice
    expect(oneHomeProblems(broken).length).toBeGreaterThan(0)
  })
})

describe('reading what is saved', () => {
  it('nothing saved is Basic and silent', () => {
    expect(readChoice(null)).toEqual({ kind: 'basic' })
    expect(readChoice(undefined)).toEqual({ kind: 'basic' })
  })
  it('a saved choice is read as it is', () => {
    expect(readChoice({ v: 1, places: ['market', 'chat'] })).toEqual({ kind: 'ok', choice: choice('market', 'chat') })
    expect(readChoice({ v: 1, places: ['agents', null] })).toEqual({ kind: 'ok', choice: choice('agents', null) })
  })
  it('a format number this app does not know falls back to Basic and says so', () => {
    expect(readChoice({ v: 2, places: ['market', 'chat'] })).toEqual({ kind: 'repaired', choice: BASIC_CHOICE, what: 'format' })
    expect(readChoice({ places: ['market', 'chat'] })).toMatchObject({ kind: 'repaired', what: 'format' })
  })
  it.each([['a string', 'trading'], ['an array', ['market', 'chat']], ['a number', 7], ['places of the wrong length', { v: 1, places: ['chat'] }], ['places not a list', { v: 1, places: 'chat' }]])(
    'a value that is %s falls back to Basic and never throws', (_n, raw) => {
      expect(readChoice(raw)).toEqual({ kind: 'repaired', choice: BASIC_CHOICE, what: 'format' })
    })
  it('a place this registry does not offer goes back to what Basic has in that spot', () => {
    expect(readChoice({ v: 1, places: ['desk', 'market'] }, NO_DESK)).toEqual({ kind: 'repaired', choice: choice('chat', 'market'), what: 'place' })
    expect(readChoice({ v: 1, places: ['market', 'desk'] }, NO_DESK)).toEqual({ kind: 'repaired', choice: choice('market', null), what: 'place' })
  })
  it('a name that is not a place at all, a fixed module, or a repeat, is repaired the same way', () => {
    expect(readChoice({ v: 1, places: ['nonsense', 'market'] })).toEqual({ kind: 'repaired', choice: choice('chat', 'market'), what: 'place' })
    // a fixed module cannot be a place: its spot goes back to Basic's (Chat), which the other spot already holds, so the first is empty
    expect(readChoice({ v: 1, places: ['home', 'chat'] })).toEqual({ kind: 'repaired', choice: choice(null, 'chat'), what: 'place' })
    const dup = readChoice({ v: 1, places: ['market', 'market'] })
    expect(dup).toMatchObject({ kind: 'repaired', what: 'place' })
    if (dup.kind === 'repaired') expect(dup.choice.places[0] !== dup.choice.places[1] || dup.choice.places[0] === null).toBe(true)
  })
  it('a repaired choice always holds one home each', () => {
    for (const raw of [{ v: 1, places: ['desk', 'chat'] }, { v: 1, places: ['chat', 'chat'] }, { v: 1, places: ['x', 'y'] }]) {
      const r = readChoice(raw, NO_DESK)
      expect(r.kind).toBe('repaired')
      if (r.kind === 'repaired') expect(oneHomeProblems(r.choice, NO_DESK)).toEqual([])
    }
  })
})

describe('editing', () => {
  it('add fills the first empty spot; a full bar, a repeat and a place not offered change nothing', () => {
    expect(addPlace(BASIC_CHOICE, 'market').places).toEqual(['chat', 'market'])
    expect(addPlace(choice(null, null), 'agents').places).toEqual(['agents', null])
    const full = choice('market', 'chat')
    expect(addPlace(full, 'agents')).toBe(full)
    expect(addPlace(BASIC_CHOICE, 'chat')).toBe(BASIC_CHOICE)
    expect(addPlace(BASIC_CHOICE, 'desk', NO_DESK)).toBe(BASIC_CHOICE)
  })
  it('both add buttons are closed once both places are taken', () => {
    expect(isFull(choice('market', 'chat'))).toBe(true)
    expect(isFull(BASIC_CHOICE)).toBe(false)
    expect(ids(addableOf(choice('market', 'chat')))).toEqual(['work', 'agents', 'orgs', 'governance', 'desk'])
  })
  it('remove keeps the other place and makes it the first', () => {
    expect(removePlace(choice('market', 'chat'), 0).places).toEqual(['chat', null])
    expect(removePlace(choice('market', 'chat'), 1).places).toEqual(['market', null])
    expect(removePlace(BASIC_CHOICE, 0).places).toEqual([null, null])
  })
  it('swap puts the two places the other way round', () => {
    expect(swapPlaces(choice('market', 'chat')).places).toEqual(['chat', 'market'])
  })
  it('fewer is fine: no place, one place, two places', () => {
    expect(ids(barOf(choice(null, null)))).toEqual(['home', 'needs', 'menu'])
    expect(ids(barOf(choice('work', null)))).toEqual(['home', 'needs', 'work', 'menu'])
  })
})

describe('what is saved', () => {
  it('is the places, never the preset\'s name (a later change to a preset moves nobody\'s tabs)', () => {
    expect(toSaved(choiceOfPreset('trading'))).toEqual({ v: 1, places: ['market', 'chat'] })
    expect(JSON.stringify(toSaved(choiceOfPreset('guild')))).not.toMatch(/guild|trading|basic/)
  })
  it('compares by places', () => {
    expect(sameChoice(choice('chat', null), BASIC_CHOICE)).toBe(true)
    expect(sameChoice(choice('market', 'chat'), choice('chat', 'market'))).toBe(false)
  })
  it('a module is found by its id', () => {
    expect(moduleOf('orgs')?.path).toBe('/pocket/orgs')
    expect(moduleOf('nope')).toBeUndefined()
  })
})
