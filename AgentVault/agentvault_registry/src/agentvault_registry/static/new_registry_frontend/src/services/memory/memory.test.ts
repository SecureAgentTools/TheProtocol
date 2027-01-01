/**
 * V0692 92-M4: the plain functions of the memory's page: what differs between two texts, the words under an entry, the
 * refusals by their code.
 */
import { describe, expect, it } from 'vitest'
import { wordDiff } from './worddiff'
import { ago, chipsOf, dateValue, endOfDay, holdsWords, metaWords, ownTitle, whoName } from './words'
import { codeOf, refusalWords } from './refusals'
import type { MemoryEntry } from '@/services/api/memory'

const t = (_k: string, fb: string) => fb
const tp = (_k: string, fb: string, p: Record<string, any>) => fb.replace(/\{(\w+)\}/g, (_m, n) => String(p[n]))

const marked = (pieces: { text: string; changed: boolean }[]) => pieces.filter(p => p.changed).map(p => p.text)
const whole = (pieces: { text: string }[]) => pieces.map(p => p.text).join('')

const entry = (over: Partial<MemoryEntry> = {}): MemoryEntry => ({
  id: 'me_1', lane: 'eu-release', kind: 'rule', title: 'Tags first', text: 'Tags first, then build.', by: 'agent', source: null,
  version: 1, status: 'in force', finished: false, marked: false, marks: [], replaces: null, updated_at: '2026-12-29T10:00:00Z',
  role: 'writer', author: { did: 'did:x:wren0001', owner: false, name: 'Wren' }, confirmed: { did: null, owner: true, name: null },
  confirmed_at: '2026-12-29T11:00:00Z', written_at: '2026-12-29T10:00:00Z', expires_at: null, check_first: false, rests: [], line: null, ...over,
})

describe('92-M4: what differs between the text in force and the proposed one', () => {
  it('marks only the words that are in one text, and keeps both texts whole', () => {
    const before = 'Reply within a day to every customer.'
    const after = 'Reply within two working days to every customer.'
    const d = wordDiff(before, after)
    expect(whole(d.old)).toBe(before)
    expect(whole(d.new)).toBe(after)
    expect(marked(d.old)).toEqual(['a day'])
    expect(marked(d.new)).toEqual(['two working days'])
  })

  it('marks nothing where nothing differs, and a space never stands marked alone', () => {
    expect(marked(wordDiff('one two', 'one two').new)).toEqual([])
    expect(marked(wordDiff('one two', 'one three two').new).every(s => s.trim().length > 0)).toBe(true)
    expect(whole(wordDiff('a\n\nb', 'a b').old)).toBe('a\n\nb')
  })

  it('takes an empty text on either side', () => {
    expect(marked(wordDiff('', 'new words here').new)).toEqual(['new words here'])
    expect(marked(wordDiff('gone now', '').old)).toEqual(['gone now'])
  })
})

describe('92-M4: the words under an entry', () => {
  it('counts the kinds a lane holds and leaves out those with none', () => {
    expect(holdsWords({ rule: 4, decision: 1, state: 0, lesson: 2 }, t, tp)).toBe('4 rules · 1 decision · 2 lessons')
    expect(holdsWords({ rule: 0, decision: 0, state: 0, lesson: 0 }, t, tp)).toBe('nothing yet')
  })

  it('names the owner "you" and an agent by its name and role', () => {
    expect(whoName({ did: null, owner: true, name: null }, t)).toBe('you')
    expect(whoName({ did: 'did:x:wren0001', owner: false, name: 'Wren' }, t, 'writer')).toBe('Wren (writer)')
    expect(whoName({ did: 'did:x:abcd12345678', owner: false, name: null }, t)).toBe('…12345678')
  })

  it('says who wrote and who said yes, and only once where both are the owner', () => {
    expect(metaWords(entry(), t, tp)).toContain('by Wren (writer) · yes by you')
    const own = metaWords(entry({ author: { did: null, owner: true, name: null }, role: null }), t, tp)
    expect(own).toContain('by you')
    expect(own).not.toContain('yes by')
    expect(own).toContain('confirmed ')
  })

  it('says why an entry wants a look: its age, or what it rests on', () => {
    expect(metaWords(entry({ kind: 'state', check_first: true }), t, tp, 30)).toContain('older than 30 days')
    const rests = metaWords(entry({ check_first: true, rests: [{ id: 'me_0', title: 'The plan', marked: false, stands: false }] }), t, tp, 30)
    expect(rests).toContain('rests on something that no longer stands')
    expect(rests).toContain('rests on: The plan')
    expect(rests).not.toContain('older than')
  })

  it('gives the chip "binds" to a confirmed rule that is in force and not a stranger\'s', () => {
    const words = (e: MemoryEntry) => chipsOf(e, t).map(c => c.words)
    expect(words(entry())).toEqual(['binds'])
    expect(words(entry({ kind: 'decision' }))).toEqual([])
    expect(words(entry({ confirmed: null }))).toEqual([])
    expect(words(entry({ marked: true }))).toEqual(['words of a stranger'])
    expect(words(entry({ status: 'waits' }))).toEqual(['waits for a yes'])
  })

  it('shows a title only where somebody gave one: a title made from the first line is not shown twice', () => {
    expect(ownTitle({ title: 'Tags first', text: 'Tags first, then build.' })).toBe(false)
    expect(ownTitle({ title: 'Release order', text: 'Tags first, then build.' })).toBe(true)
    expect(ownTitle({ title: null, text: 'x' })).toBe(false)
  })

  it('says how long ago in the largest unit, and a date field keeps its day', () => {
    const now = Date.parse('2026-12-30T12:00:00Z')
    expect(ago('2026-12-30T10:00:00Z', now)).toBe('2 hours ago')
    expect(ago('2026-12-27T12:00:00Z', now)).toBe('3 days ago')
    expect(dateValue(endOfDay('2027-01-15'))).toBe('2027-01-15')
  })
})

describe('92-M4: a refusal in the page\'s words', () => {
  const refused = (detail: unknown) => ({ response: { status: 409, data: { detail } } })

  it('knows a code, keeps the registry\'s own sentence for another, and says so where there is nothing', () => {
    expect(refusalWords(refused({ error: 'changed_since' }), t)).toBe('It changed since you read it. Nothing happened; the page shows the new text.')
    expect(refusalWords(refused('{"error":"memory_off"}'), t)).toBe('A memory is not offered on this registry.')
    expect(refusalWords(refused('The registry said this.'), t)).toBe('The registry said this.')
    expect(refusalWords(new Error('network'), t)).toBe('The registry did not answer as expected. Nothing was changed.')
    expect(codeOf(refused({ error: 'no_entry' }))).toBe('no_entry')
    expect(codeOf(refused('plain words'))).toBe('')
  })
})
