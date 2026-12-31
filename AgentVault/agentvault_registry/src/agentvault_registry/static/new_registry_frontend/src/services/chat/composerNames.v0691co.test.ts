import { describe, expect, it } from 'vitest'
import { addAt, callables, matchNames, mentionAt, nameWithoutAt, onlyQuoted, speakerAboveBox, withMention, NAMES_MAX } from './composerNames'
import type { RoomMember } from './roomMembers'

const person = (n: number, name: string, handle: string | null): RoomMember => ({ key: `dev:${n}`, name, handle, ptype: 'developer', state: 'active' })
const agent = (did: string, name: string): RoomMember => ({ key: `agt:${did}`, name, ptype: 'agent', state: 'active' })

const TIDE = agent('did:theprotocol:tide', 'Tide Scout')
const ROOM: RoomMember[] = [person(1, 'Tom Vale', 'tom'), person(2, 'Ines Marlow', 'ines'), TIDE, agent('did:theprotocol:tally', 'Tally Bot')]
const ALL = callables(ROOM, 'dev:2')

describe('who can be called', () => {
  it('leaves out the sender, a person with no handle and a seat that left', () => {
    const rows = callables([...ROOM, person(3, 'No Handle', null), { ...person(4, 'Gone Away', 'gone'), state: 'left' }], 'dev:2')
    expect(rows.map((r) => r.name)).toEqual(['Tom Vale', 'Tide Scout', 'Tally Bot'])
  })
  it('writes a person by handle, an agent by its name, and by its DID where two carry the name', () => {
    expect(ALL.map((r) => r.mention)).toEqual(['tom', 'Tide Scout', 'Tally Bot'])
    const twice = callables([TIDE, agent('did:theprotocol:other', 'Tide Scout')], null)
    expect(twice.map((r) => r.mention)).toEqual(['did:theprotocol:tide', 'did:theprotocol:other'])
    expect(twice.map((r) => r.name)).toEqual(['Tide Scout', 'Tide Scout'])
  })
})

describe('the list after @', () => {
  it('opens at @ and one letter, not at a bare @, not inside a word or in code', () => {
    expect(mentionAt('look @t', 7)).toEqual({ from: 5, query: 't' })
    expect(mentionAt('@Tide Sc', 8)).toEqual({ from: 0, query: 'Tide Sc' })
    expect(mentionAt('look @', 6)).toBeNull()
    expect(mentionAt('mail a@t', 8)).toBeNull()
    expect(mentionAt('`@t', 3)).toBeNull()
    expect(mentionAt('```\n@t', 6)).toBeNull()
    expect(mentionAt('one\n@t', 6)).toEqual({ from: 4, query: 't' })
  })
  it('finds by the start of any word, whole starts first, six at most', () => {
    expect(matchNames(ALL, 't').map((r) => r.name)).toEqual(['Tally Bot', 'Tide Scout', 'Tom Vale'])
    expect(matchNames(ALL, 'sc').map((r) => r.name)).toEqual(['Tide Scout'])
    expect(matchNames(ALL, 'Tide Sc').map((r) => r.name)).toEqual(['Tide Scout'])
    expect(matchNames(ALL, 'please look').length).toBe(0)
    const many = callables(Array.from({ length: 9 }, (_, i) => person(10 + i, `Sam ${i}`, `sam${i}`)), null)
    expect(matchNames(many, 'sam').length).toBe(NAMES_MAX)
  })
  it('puts the name where the letters stood and the caret after it', () => {
    expect(withMention('look @ti please', 8, 5, 'Tide Scout')).toEqual({ text: 'look @Tide Scout please', caret: 17 })
    expect(withMention('@t', 2, 0, 'tom')).toEqual({ text: '@tom ', caret: 5 })
  })
})

describe('a name without the @', () => {
  const none = new Set<string>()
  const found = (text: string, closed: ReadonlySet<string> = none) => nameWithoutAt(text, ALL, closed)?.who.name ?? null
  it('finds a whole name, whole words only, in any case', () => {
    expect(found('Tide Scout, please look')).toBe('Tide Scout')
    expect(found('ask tom vale.')).toBe('Tom Vale')
    expect(found('the Tide Scouts are out')).toBeNull()
    expect(found('TideScout')).toBeNull()
  })
  it('keeps quiet in a quote, in code, in an address, in a command, and once the name is called', () => {
    expect(found('> Tide Scout said so\nfine')).toBeNull()
    expect(found('run `Tide Scout` now')).toBeNull()
    expect(found('```\nTide Scout\n```')).toBeNull()
    expect(found('see /agents/Tide Scout')).toBeNull()
    expect(found('/ping Tide Scout')).toBeNull()
    expect(found('@Tide Scout, Tide Scout knows')).toBeNull()
  })
  it('asks for one name at a time, the earliest, and not for one that was closed', () => {
    expect(found('Tally Bot and Tide Scout')).toBe('Tally Bot')
    expect(found('Tally Bot and Tide Scout', new Set(['agt:did:theprotocol:tally']))).toBe('Tide Scout')
  })
  it('puts only the @ there', () => {
    const hit = nameWithoutAt('ask tom vale.', ALL, none)!
    expect(addAt('ask tom vale.', hit)).toBe('ask @tom.')
    const bot = nameWithoutAt('Tide Scout, please', ALL, none)!
    expect(addAt('Tide Scout, please', bot)).toBe('@Tide Scout, please')
  })
  it('never offers a name of two letters', () => {
    expect(nameWithoutAt('hi Al', callables([agent('did:theprotocol:al', 'Al')], null), none)).toBeNull()
  })
})

describe('what the box itself says', () => {
  it('knows a draft that is only a quote', () => {
    expect(onlyQuoted('> one\n> two\n')).toBe(true)
    expect(onlyQuoted('> one\n\nmine')).toBe(false)
    expect(onlyQuoted('a > b')).toBe(false)
    expect(onlyQuoted('')).toBe(false)
  })
  it('moves a name above the box when the chip would take the field under 60 % of its row', () => {
    expect(speakerAboveBox(1000, 184, 215)).toBe(false)     // 601 left
    expect(speakerAboveBox(1000, 184, 217)).toBe(true)
    expect(speakerAboveBox(0, 184, 500)).toBe(false)        // nothing measured yet
  })
})
