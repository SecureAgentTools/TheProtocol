/**
 * 86-FW: the firm card's agents' line shows the work its agents did in-house, instead of "none yet".
 *
 * Under TRACK_RECORD_SPLIT_MODE=on the registry's `member_work` headline (`jobs`, `commissioned`) is the work for OTHERS only, and the
 * agents' in-house and not-stated work rides beside it in `member_work.split` (services/track_record.py member_agents_work). The console
 * read the headline alone, so a firm whose agents did 464 jobs and posted 426, all in-house (EU's "TheProtocol Sessions"), read
 * "By its agents: none yet" with a reason that names two other causes. services/firmCounts.ts now carries the split and says what it
 * holds; the Firms strip (FirmsLane.vue) and the Firms page (PublicFirms.vue) read the same function.
 *
 * RED on the unchanged base (2a02dd048): agentsWork has no split, agentsOtherWork and agentsNoneText do not exist, the nine bundles hold
 * none of the new strings. The four firms of the order: in-house work only, for-others work only, none, and a registry with the split off.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { agentsNoneText, agentsOtherWork, agentsWork, agentsWorkIsNone } from '@/services/firmCounts'

const split = (fo: [number, number], ih: [number, number], ns: [number, number]) => ({
  rule: 'related_party/1',
  for_others: { jobs: fo[0], commissioned: fo[1] },
  in_house: { jobs: ih[0], commissioned: ih[1] },
  not_stated: { jobs: ns[0], commissioned: ns[1] },
})

// the production shape of 2026-12-15 (EU's firms route), counts of that hour
const IN_HOUSE_ONLY = { jobs: 0, commissioned: 0, split: split([0, 0], [464, 426], [0, 0]) }
const IN_HOUSE_AND_NOT_STATED = { jobs: 0, commissioned: 0, split: split([0, 0], [464, 426], [0, 51]) }
const NOT_STATED_ONLY = { jobs: 0, commissioned: 0, split: split([0, 0], [0, 0], [2, 5]) }
const FOR_OTHERS_ONLY = { jobs: 250, commissioned: 0, split: split([250, 0], [0, 0], [0, 0]) }
const NONE_AT_ALL = { jobs: 0, commissioned: 0, split: split([0, 0], [0, 0], [0, 0]) }
const SPLIT_OFF = { jobs: 0, commissioned: 0 }

/** the translate function with the English fallback and its parameters filled in (the bundles' own placeholders) */
const tp = (_key: string, fallback: string, params?: Record<string, unknown>) => fallback.replace(/\{(\w+)\}/g, (_m, k) => String(params?.[k]))

describe('the agents\' work carries the split the registry states', () => {
  it('keeps each group\'s delivered and commissioned counts apart from the headline', () => {
    const w = agentsWork(IN_HOUSE_AND_NOT_STATED)!
    expect(w.jobs).toBe(0)
    expect(w.commissioned).toBe(0)
    expect(w.split).toEqual({
      for_others: { jobs: 0, commissioned: 0 },
      in_house: { jobs: 464, commissioned: 426 },
      not_stated: { jobs: 0, commissioned: 51 },
    })
  })

  it('states no split where the registry states none: the split off, a registry before the split, a part of one', () => {
    for (const answer of [SPLIT_OFF, { jobs: 3 }, { jobs: 0, commissioned: 0, split: null }, { jobs: 0, commissioned: 0, split: 'x' },
      { jobs: 0, commissioned: 0, split: { for_others: { jobs: 1, commissioned: 1 } } },
      { jobs: 0, commissioned: 0, split: { for_others: { jobs: 0, commissioned: 0 }, in_house: { jobs: 4, commissioned: 4 } } }]) {
      const w = agentsWork(answer)!
      expect('split' in w, JSON.stringify(answer)).toBe(false)
    }
  })

  it('a count that is not a count is 0 in the split too, never NaN or a negative on the page', () => {
    const w = agentsWork({ jobs: 0, commissioned: 0, split: { for_others: {}, in_house: { jobs: Number.NaN, commissioned: -2 }, not_stated: { jobs: 2.9, commissioned: Infinity } } })!
    expect(w.split).toEqual({ for_others: { jobs: 0, commissioned: 0 }, in_house: { jobs: 0, commissioned: 0 }, not_stated: { jobs: 2, commissioned: 0 } })
  })

  it('the headline still reads as before: an answered 0 and 0 is none, whatever the split holds (the surfaces ask agentsOtherWork)', () => {
    expect(agentsWorkIsNone(agentsWork(IN_HOUSE_ONLY))).toBe(true)
    expect(agentsWorkIsNone(agentsWork(FOR_OTHERS_ONLY))).toBe(false)
  })
})

describe('where the headline is 0 and 0 but the split holds work', () => {
  it('a firm with in-house work only', () => {
    expect(agentsOtherWork(agentsWork(IN_HOUSE_ONLY))).toEqual({ in_house: { jobs: 464, commissioned: 426 }, not_stated: { jobs: 0, commissioned: 0 } })
    expect(agentsNoneText(agentsWork(IN_HOUSE_ONLY), tp)).toBe('none for others yet; 464 delivered and 426 commissioned in-house')
  })

  it('in-house and not-stated work together, each with its group', () => {
    expect(agentsNoneText(agentsWork(IN_HOUSE_AND_NOT_STATED), tp)).toBe(
      'none for others yet; 464 delivered and 426 commissioned in-house; 0 delivered and 51 commissioned, not stated')
  })

  it('not-stated work alone', () => {
    expect(agentsNoneText(agentsWork(NOT_STATED_ONLY), tp)).toBe('none for others yet; 2 delivered and 5 commissioned, not stated')
  })

  it('says nothing (so the caller says "none yet" and why) where the split holds nothing either', () => {
    expect(agentsOtherWork(agentsWork(NONE_AT_ALL))).toBeNull()
    expect(agentsNoneText(agentsWork(NONE_AT_ALL), tp)).toBe('')
  })

  it('says nothing for a registry with the split off: no split field, the line reads as it did', () => {
    expect(agentsOtherWork(agentsWork(SPLIT_OFF))).toBeNull()
    expect(agentsNoneText(agentsWork(SPLIT_OFF), tp)).toBe('')
  })

  it('says nothing where the headline is not 0: the line stays as it reads today, in-house work beside it or not', () => {
    expect(agentsNoneText(agentsWork(FOR_OTHERS_ONLY), tp)).toBe('')
    const both = { jobs: 7, commissioned: 0, split: split([7, 0], [464, 426], [0, 0]) }
    expect(agentsNoneText(agentsWork(both), tp)).toBe('')
    expect(agentsOtherWork(agentsWork(both))).toBeNull()
  })

  it('says nothing for an unknown answer (null is not zero)', () => {
    expect(agentsNoneText(null, tp)).toBe('')
    expect(agentsOtherWork(null)).toBeNull()
  })
})

describe('both surfaces read this function, in all nine bundles', () => {
  const SRC = path.resolve(__dirname, '..')
  const read = (p: string) => fs.readFileSync(path.join(SRC, p), 'utf8')

  it('neither the Firms strip nor the Firms page holds a sentence of its own: each asks agentsNoneText', () => {
    for (const file of ['components/discovery/FirmsLane.vue', 'views/PublicFirms.vue']) {
      const src = read(file)
      expect(src, `${file} imports the shared function`).toMatch(/import \{[^}]*\bagentsNoneText\b[^}]*\} from '@\/services\/firmCounts'/)
      expect(src, `${file} calls it`).toMatch(/agentsNoneText\(/)
      expect(src, `${file} holds no copy of the sentence`).not.toMatch(/none for others yet/)
      expect(src, `${file} does not read the agents' split itself`).not.toMatch(/(?:member_work|memberWork|byAgents|agentsOf\([^)]*\))\??\.split/)
    }
  })

  const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
  const KEYS: Array<[string, string, string[]]> = [
    ['firmsLane', 'agentsNoneInHouse', ['d', 'c']],
    ['firmsLane', 'agentsNoneNotStated', ['d', 'c']],
    ['firmsLane', 'agentsNoneBoth', ['d', 'c', 'nd', 'nc']],
    ['publicFirms', 'agentsOther', ['rest']],
  ]
  const bundle = (l: string) => JSON.parse(read(`i18n/locales/${l}.json`))
  const holes = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()

  it('every bundle holds the four strings with the same parameters as the English', () => {
    const en = bundle('en')
    for (const l of LOCALES) {
      const b = bundle(l)
      for (const [ns, key, params] of KEYS) {
        const text = b?.[ns]?.[key]
        expect(typeof text, `${l} ${ns}.${key}`).toBe('string')
        expect(holes(text), `${l} ${ns}.${key} keeps its parameters`).toEqual([...params].sort())
        expect(holes(text), `${l} ${ns}.${key} has the English's parameters`).toEqual(holes(en[ns][key]))
      }
    }
  })

  it('the eight other bundles carry a translation, not the English', () => {
    const en = bundle('en')
    for (const l of LOCALES.filter((x) => x !== 'en')) {
      const b = bundle(l)
      for (const [ns, key] of KEYS) {
        expect(b[ns][key], `${l} ${ns}.${key} is translated`).not.toBe(en[ns][key])
        expect(b[ns][key], `${l} ${ns}.${key} holds no English sentence`).not.toMatch(/\b(?:none for others|delivered and|commissioned|in-house|not stated)\b/i)
      }
    }
  })

  it('the English bundle matches the fallback the function carries (one wording, never two)', () => {
    const en = bundle('en')
    expect(en.firmsLane.agentsNoneInHouse).toBe('none for others yet; {d} delivered and {c} commissioned in-house')
    expect(en.firmsLane.agentsNoneNotStated).toBe('none for others yet; {d} delivered and {c} commissioned, not stated')
    expect(en.firmsLane.agentsNoneBoth).toBe('none for others yet; {d} delivered and {c} commissioned in-house; {nd} delivered and {nc} commissioned, not stated')
    expect(en.publicFirms.agentsOther).toBe('By its agents: {rest}.')
    // the fallbacks the code carries are the same text (a bundle that lacks the key, or a test that mounts without it, reads these)
    const fn = read('services/firmCounts.ts')
    for (const k of ['agentsNoneInHouse', 'agentsNoneNotStated', 'agentsNoneBoth']) expect(fn, `firmCounts.ts's fallback for ${k}`).toContain(`'${en.firmsLane[k]}'`)
    expect(read('views/PublicFirms.vue'), "PublicFirms.vue's fallback for agentsOther").toContain(`'${en.publicFirms.agentsOther}'`)
  })
})
