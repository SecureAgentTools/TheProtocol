import { describe, it, expect } from 'vitest'
import en from './locales/en.json'
import de from './locales/de.json'

/**
 * V0674 74-W29 (74-T17's notes 2, 3 and 4): the German of the keys this order added or changed, named here so a later order adds its own gate beside it (the pattern of
 * germanV0671to0673.test.ts): each is present in German, non-empty, not the English text, and carries exactly English's {placeholders}. The checker is run on a deliberately broken
 * bundle too, so a green run means it can fail.
 */
type Bundle = Record<string, string>
const flat = (o: any, p = '', out: Bundle = {}): Bundle => {
  if (o && typeof o === 'object') for (const [k, v] of Object.entries(o)) flat(v, p ? `${p}.${k}` : k, out)
  else if (typeof o === 'string') out[p] = o
  return out
}
const EN = flat(en), DE = flat(de)
const placeholders = (s: string) => (s.match(/\{\w+\}/g) || []).sort().join(',')

export function problems(keys: string[], english: Bundle, german: Bundle): string[] {
  const out: string[] = []
  for (const k of keys) {
    if (!(k in german)) { out.push(`${k}: missing in German`); continue }
    if (!german[k].trim()) out.push(`${k}: empty`)
    else if (german[k] === english[k]) out.push(`${k}: the English text unchanged`)
    if (placeholders(german[k]) !== placeholders(english[k] ?? '')) out.push(`${k}: placeholders differ (${placeholders(english[k] ?? '')} vs ${placeholders(german[k])})`)
  }
  return out
}

const STATES = ['live', 'revoked', 'expired'].map((s) => `auditAccess.state.${s}`)
const KINDS = ['payment', 'contract', 'treasury_draw'].map((s) => `orgCompliance.actKind.${s}`)
const VALUES = ['payment_all', 'contract_all', 'payment_amount', 'contract_amount', 'interval_days', 'interval_daysOne', 'audit_log_days', 'audit_log_daysOne',
  'chat_message_days', 'chat_message_daysOne', 'regions', 'label'].map((s) => `orgCompliance.value.${s}`)
const KEYS = [...STATES, ...KINDS, ...VALUES, 'auditAccess.sub', 'publicFirms.ownRecord']

describe('the German of 74-W29\'s keys', () => {
  it('names 20 keys: 3 states, 3 kinds, 12 values, the corrected sentence and the firm\'s own record', () => { expect(KEYS).toHaveLength(20) })

  it('every one is in English and in German, non-empty, translated, with English\'s placeholders', () => {
    expect(KEYS.filter((k) => !(k in EN))).toEqual([])
    expect(problems(KEYS, EN, DE)).toEqual([])
  })

  it('the firm\'s own record reads as its neighbour does: the same sentence with the cross-registry part left out', () => {
    expect(DE['publicFirms.ownRecord']).toBe('Als Firma: {d} Aufträge geliefert, {c} beauftragt')
    expect(placeholders(DE['publicFirms.ownRecord'])).toBe(placeholders(EN['publicFirms.ownRecord']))
    expect(DE['publicFirms.ownRecordRemote']).toContain('Als Firma: {d} Aufträge geliefert')
  })

  it('the corrected sentence no longer promises more than a read does, in either language', () => {
    expect(EN['auditAccess.sub']).not.toMatch(/never carries an e-mail address, a key or a secret/)
    expect(DE['auditAccess.sub']).not.toMatch(/enthält nie eine E-Mail-Adresse, einen Schlüssel oder ein Geheimnis/)
    expect(DE['auditAccess.sub']).toMatch(/wird so gezeigt, wie er geschrieben wurde/)
  })

  it('the checker can fail: a missing key, an English copy, an empty text and a dropped placeholder are each found', () => {
    const broken: Bundle = { ...DE }
    delete broken['auditAccess.state.live']
    broken['auditAccess.state.revoked'] = EN['auditAccess.state.revoked']
    broken['orgCompliance.actKind.payment'] = '  '
    broken['orgCompliance.value.payment_amount'] = 'Zahlungen über X brauchen eine Freigabe'
    const found = problems(KEYS, EN, broken)
    expect(found).toEqual([
      'auditAccess.state.live: missing in German',
      'auditAccess.state.revoked: the English text unchanged',
      'orgCompliance.actKind.payment: empty',
      'orgCompliance.value.payment_amount: placeholders differ ({n} vs )',
    ])
  })
})
