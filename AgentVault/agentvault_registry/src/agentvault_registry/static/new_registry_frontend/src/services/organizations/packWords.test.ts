import { describe, it, expect } from 'vitest'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import { grantStateLabel, holdKindLabel, ruleValuesText, type Tr, type TrP } from './packWords'

/**
 * V0674 74-W29: the words the Audit access and Compliance panels printed raw (a grant's state, a hold's kind, a rule's own values: `payment_amount: 100 · interval_days: 30`) map to keys,
 * so each reads in the person's language. The values are the CLOSED sets the server can send (services/audit_grants.state_of; services/pack_rules HOLD_FIELD; services/compliance_packs
 * rules): anything outside them falls back to what the server sent, never to a blank. A recording translator holds the mapping to BOTH bundles: every key it asks for exists in
 * English and in German, and German is not the English text.
 */
const flat = (o: any, p = ''): Record<string, string> => Object.entries(o).reduce((a, [k, v]) => (typeof v === 'object' && v ? { ...a, ...flat(v, p ? `${p}.${k}` : k) } : { ...a, [p ? `${p}.${k}` : k]: String(v) }), {})
const EN = flat(en), DE = flat(de)

function translators(bundle: Record<string, string> | null, asked: Set<string>): { t: Tr; tp: TrP } {
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return {
    t: (key, fallback) => { asked.add(key); return bundle ? (bundle[key] ?? fallback) : fallback },
    tp: (key, fallback, params) => { asked.add(key); return fill(bundle ? (bundle[key] ?? fallback) : fallback, params) },
  }
}
const run = <R,>(f: (t: Tr, tp: TrP) => R, bundle: Record<string, string> | null = null): { out: R; asked: Set<string> } => {
  const asked = new Set<string>()
  const { t, tp } = translators(bundle, asked)
  return { out: f(t, tp), asked }
}

describe('a grant\'s state', () => {
  it.each([['live', 'live'], ['revoked', 'revoked'], ['expired', 'expired']])('%s reads as a word, not the server\'s code', (state, word) => {
    expect(run((t) => grantStateLabel(state, t)).out).toBe(word)
  })
  it('a state outside the three falls back to what the server sent', () => { expect(run((t) => grantStateLabel('suspended', t)).out).toBe('suspended') })
})

describe('a hold\'s kind', () => {
  it.each([['payment', 'payment'], ['contract', 'contract'], ['treasury_draw', 'treasury draw']])('%s', (kind, word) => { expect(run((t) => holdKindLabel(kind, t)).out).toBe(word) })
  it('an unknown kind keeps its own words, with the underscores out', () => { expect(run((t) => holdKindLabel('new_thing', t)).out).toBe('new thing') })
  it('nothing sent is nothing shown', () => { expect(run((t) => holdKindLabel(undefined, t)).out).toBe('') })
})

describe('a rule\'s values', () => {
  const text = (v: Record<string, unknown>, locale = 'en') => run((t, tp) => ruleValuesText(v, t, tp, locale)).out

  it('each key of the closed set reads as a phrase and none keeps its snake_case name', () => {
    const all = { regions: ['de', 'de-by'], audit_log_days: 90, chat_message_days: 30, payment_amount: 100, contract_amount: 1000, interval_days: 30, label: 'Quarterly review' }
    const s = text(all)
    expect(s).toBe('regions: DE, DE-BY · audit log kept 90 days · chat messages kept 30 days · payments above 100 need approval · contracts above 1,000 need approval · report every 30 days · label: Quarterly review')
    expect(s).not.toMatch(/[a-z]+_[a-z]+/)
  })
  it('a threshold of 0 says every one needs approval (the checker\'s own meaning of 0)', () => {
    expect(text({ payment_amount: 0 })).toBe('every payment needs approval')
    expect(text({ contract_amount: 0 })).toBe('every contract needs approval')
  })
  it('one day is "1 day", never "1 days"', () => {
    expect(text({ chat_message_days: 1 })).toBe('chat messages kept 1 day')
    expect(text({ audit_log_days: 1 })).toBe('audit log kept 1 day')
  })
  it('numbers follow the locale, text the person wrote is shown as written', () => {
    expect(text({ contract_amount: 1000000 }, 'de')).toBe('contracts above 1.000.000 need approval')
    expect(text({ label: 'Q3 <review> & co' })).toBe('label: Q3 <review> & co')
  })
  it('a key outside the set is shown as the server sent it, so nothing is hidden', () => {
    expect(text({ a_new_rule: 7, payment_amount: 5 })).toBe('a_new_rule: 7 · payments above 5 need approval')
    expect(text({ regions: 'de' })).toBe('regions: DE')
    expect(text({})).toBe('')
  })
})

describe('the keys: in both bundles, and German is German', () => {
  const VALUES = { regions: ['de'], audit_log_days: 90, chat_message_days: 1, payment_amount: 100, contract_amount: 1000, interval_days: 30, label: 'x' }
  const keys = (): string[] => {
    const a = new Set<string>()
    const { t, tp } = translators(null, a)
    for (const s of ['live', 'revoked', 'expired']) grantStateLabel(s, t)
    for (const k of ['payment', 'contract', 'treasury_draw']) holdKindLabel(k, t)
    ruleValuesText(VALUES, t, tp, 'en'); ruleValuesText({ ...VALUES, payment_amount: 0, contract_amount: 0, audit_log_days: 1, chat_message_days: 30, interval_days: 1 }, t, tp, 'en')
    return [...a].sort()
  }
  it('asks for a dozen or more keys (a mapping that asks for none maps nothing)', () => { expect(keys().length).toBeGreaterThanOrEqual(14) })
  it('every key is in English', () => { expect(keys().filter((k) => !(k in EN))).toEqual([]) })
  it('every key is in German, and its German text is not the English text', () => {
    expect(keys().filter((k) => !(k in DE))).toEqual([])
    expect(keys().filter((k) => k in DE && DE[k] === EN[k])).toEqual([])
  })
  it('in German the phrases carry the same placeholders as English', () => {
    const ph = (s: string) => (s.match(/\{\w+\}/g) || []).sort().join(',')
    expect(keys().filter((k) => k in DE && k in EN && ph(DE[k]) !== ph(EN[k]))).toEqual([])
  })
  it('the English fallback written in the code equals the English bundle, key for key (the two cannot drift)', () => {
    const pairs = new Map<string, string>()
    const t: Tr = (k, fb) => { pairs.set(k, fb); return fb }
    const tp: TrP = (k, fb) => { pairs.set(k, fb); return fb }
    for (const s of ['live', 'revoked', 'expired']) grantStateLabel(s, t)
    for (const k of ['payment', 'contract', 'treasury_draw']) holdKindLabel(k, t)
    ruleValuesText(VALUES, t, tp, 'en'); ruleValuesText({ ...VALUES, payment_amount: 0, contract_amount: 0, audit_log_days: 1, chat_message_days: 30, interval_days: 1 }, t, tp, 'en')
    expect([...pairs].filter(([k, fb]) => EN[k] !== fb)).toEqual([])
    expect(pairs.size).toBeGreaterThanOrEqual(14)
  })

  it('in German a whole row of values reads as German (no English phrase is left)', () => {
    const s = run((t, tp) => ruleValuesText({ payment_amount: 100, interval_days: 30 }, t, tp, 'de'), DE).out
    expect(s).not.toMatch(/payments|report every|need approval/)
    expect(s).toMatch(/Zahlungen/)
  })
})
