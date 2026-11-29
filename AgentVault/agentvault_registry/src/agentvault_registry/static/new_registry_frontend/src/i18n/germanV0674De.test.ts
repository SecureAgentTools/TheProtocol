import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import SOURCE from './germanV0674De.source.json'

/**
 * V0674 74-DE (order gwo_f3ae880be467798e0a7bb142): the German for the console lines V0674 adds on its open branches.
 *
 * 74-T17 and 74-W29 translated the lines of V0671 to V0673; the rest of V0674's English lives on branches that are not merged yet
 * (the regulator console and its licence check, the certificates view, the audit openings, the fleet-held split, the room files
 * and the federation discovery index). This file's German is carried ahead of them: `de.json` holds 312 keys whose English arrives
 * with those branches, and `germanV0674De.source.json` holds the English each one was translated FROM.
 *
 * The gate:
 *  - every key has a German text, not empty, not the English unchanged (the words that are the same in both languages are named below);
 *  - the placeholders equal the English source's: every {name} and nothing else;
 *  - WHEN the English bundle holds the key (its branch merged), its text must still be the source the German was written from.
 *    A branch that rewords a line after this translation fails here by name, so the German is reread instead of going stale;
 *  - the count of keys whose English has arrived and of those still waiting is stated, and they add up to the 312.
 * The pure checker is exercised on a deliberately broken bundle too, so a green run means the check can fail.
 */

const LOCALES = path.resolve(__dirname, 'locales')
type Bundle = Record<string, string>

function flat(o: unknown, p = '', out: Bundle = {}): Bundle {
  if (o && typeof o === 'object') {
    for (const [k, v] of Object.entries(o as Record<string, unknown>)) flat(v, p ? `${p}.${k}` : k, out)
  } else if (typeof o === 'string') out[p] = o
  return out
}
const read = (f: string): Bundle => flat(JSON.parse(fs.readFileSync(path.join(LOCALES, f), 'utf-8')))
const placeholders = (s: string): string => [...new Set(s.match(/\{[^{}]+\}/g) ?? [])].sort().join(',')

/** Words that read the same in German: "live" and "Status" (each a status word the console uses in both languages). Each entry is a decision. */
const SAME_IN_GERMAN = new Set<string>(['adminCertificates.live', 'regulator.state.live', 'regulator.issue.status'])

const SRC = SOURCE as Bundle
const KEYS = Object.keys(SRC).sort()
const EN = read('en.json')
const DE = read('de.json')

export function problems(keys: string[], source: Bundle, en: Bundle, de: Bundle): string[] {
  const out: string[] = []
  for (const k of keys) {
    const g = de[k]
    if (g === undefined) { out.push(`${k}: missing in German`); continue }
    if (!g.trim()) { out.push(`${k}: empty`); continue }
    if (g.trim() === source[k].trim() && !SAME_IN_GERMAN.has(k)) out.push(`${k}: the English text unchanged`)
    if (placeholders(g) !== placeholders(source[k])) out.push(`${k}: placeholders differ (${placeholders(source[k]) || 'none'} vs ${placeholders(g) || 'none'})`)
    if (k in en && en[k] !== source[k]) out.push(`${k}: the English changed since this was translated`)
  }
  return out
}

describe('the German for V0674\'s lines on the open branches', () => {
  it('names 312 keys, and every one has a sound German text', () => {
    expect(KEYS.length).toBe(312)
    expect(problems(KEYS, SRC, EN, DE)).toEqual([])
  })

  it('counts the keys whose English has arrived and those still waiting for their branch', () => {
    const arrived = KEYS.filter((k) => k in EN)
    const waiting = KEYS.filter((k) => !(k in EN))
    expect(arrived.length + waiting.length).toBe(312)
    // every arrived key was checked for drift above; before the merge the regulator console's 205 and the rest are all waiting
    for (const k of arrived) expect(EN[k]).toBe(SRC[k])
  })

  it('keeps the vocabulary the console promises: no stake or token word in the German either', () => {
    const hits = KEYS.filter((k) => /\b(stake|staking|token|tokens)\b/i.test(DE[k]))
    expect(hits).toEqual([])
  })

  it('the checker can fail: a missing key, an English copy, an empty text, a dropped placeholder and a changed English are each found', () => {
    const broken: Bundle = { ...DE }
    delete broken['regulator.admin.title']
    broken['regulator.check.run'] = SRC['regulator.check.run']
    broken['regulator.loading'] = '  '
    broken['regulator.list.some'] = 'Zertifikate zurückgezogen.'
    const changedEn: Bundle = { ...EN, 'regulator.public.title': 'Regulator, reworded' }
    const found = problems(['regulator.admin.title', 'regulator.check.run', 'regulator.loading', 'regulator.list.some', 'regulator.public.title'], SRC, changedEn, broken)
    expect(found).toEqual([
      'regulator.admin.title: missing in German',
      'regulator.check.run: the English text unchanged',
      'regulator.loading: empty',
      'regulator.list.some: placeholders differ ({n} vs none)',
      'regulator.public.title: the English changed since this was translated',
    ])
  })
})
