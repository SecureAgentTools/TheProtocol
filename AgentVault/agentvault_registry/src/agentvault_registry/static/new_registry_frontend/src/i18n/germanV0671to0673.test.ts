import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0674 74-T17 (order gwo_217e022920cd83581f7b5d44): the German for the console lines V0671 to V0673 added.
 *
 * English gained 110 keys from v0670/cut to v0673/cut (74e4c7063) and German lacked 102 of them (the rest were translated
 * with their feature). A visitor who reads the console in German met English in the middle of a German page: the
 * organization's compliance tab, the audit access panel, the notification catalog's audit lines, and a few more.
 *
 * This gate names every one of those keys and refuses a German bundle that:
 *  - lacks one (a missing key falls back to English silently, which is how the gap stayed for three releases);
 *  - holds an empty string, or the English text unchanged (a pasted copy is not a translation);
 *  - changes the placeholders: every {name} English has must be in the German, and nothing else (a dropped {n} prints a
 *    sentence with a hole; an invented one prints the braces).
 * The list is the 110 keys of those three releases, kept here by name so a later release adds its own gate beside it.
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

/** the placeholders of a string, as a sorted unique list: '{n} of {n} in {host}' -> ['{host}', '{n}'] */
export function placeholders(s: string): string[] {
  return [...new Set(s.match(/\{[^{}]+\}/g) ?? [])].sort()
}

/** English keys that German may repeat letter for letter (a word that is the same in both). Empty on purpose: each entry would be a decision. */
const SAME_IN_GERMAN = new Set<string>([])

/** The problems of a German bundle against the English one, for the named keys. */
export function problems(en: Bundle, de: Bundle, keys: string[]): string[] {
  const out: string[] = []
  for (const k of keys) {
    if (!(k in en)) { out.push(`${k}: the English no longer has this key (the list is stale)`); continue }
    const g = de[k]
    if (g === undefined) { out.push(`${k}: missing in German`); continue }
    if (!g.trim()) { out.push(`${k}: empty in German`); continue }
    if (g === en[k] && !SAME_IN_GERMAN.has(k)) out.push(`${k}: the English text, unchanged`)
    const a = placeholders(en[k]).join(' ')
    const b = placeholders(g).join(' ')
    if (a !== b) out.push(`${k}: placeholders ${b || '(none)'} where English has ${a || '(none)'}`)
  }
  return out
}

/** The keys v0670/cut to v0673/cut added to en.json (110), by namespace. */
export const V0671_TO_V0673_KEYS: string[] = [
  // auditAccess (44)
  'auditAccess.aboutEmpty',
  'auditAccess.aboutTitle',
  'auditAccess.anOrganization',
  'auditAccess.chooseOrg',
  'auditAccess.days',
  'auditAccess.ends',
  'auditAccess.failed',
  'auditAccess.fix',
  'auditAccess.frameCompliance',
  'auditAccess.frameMoney',
  'auditAccess.from',
  'auditAccess.giveTitle',
  'auditAccess.granteePh',
  'auditAccess.heldEmpty',
  'auditAccess.heldTitle',
  'auditAccess.issue',
  'auditAccess.issued',
  'auditAccess.issuedAt',
  'auditAccess.last',
  'auditAccess.loading',
  'auditAccess.loadingReads',
  'auditAccess.myAccount',
  'auditAccess.noReads',
  'auditAccess.purposePh',
  'auditAccess.readsFailed',
  'auditAccess.readsWord',
  'auditAccess.referencePh',
  'auditAccess.remoteAuditor',
  'auditAccess.remoteIdentityPh',
  'auditAccess.remoteRegistryPh',
  'auditAccess.return',
  'auditAccess.revoke',
  'auditAccess.revoked',
  'auditAccess.rows',
  'auditAccess.scopeAccount',
  'auditAccess.scopeFrameCompliance',
  'auditAccess.scopeFrameMoney',
  'auditAccess.scopeOrganization',
  'auditAccess.showReads',
  'auditAccess.sub',
  'auditAccess.title',
  'auditAccess.to',
  'auditAccess.toRemote',
  'auditAccess.totp',
  // notifCatalog (5)
  'notifCatalog.audit_grant_issued.label',
  'notifCatalog.audit_grant_read.label',
  'notifCatalog.audit_grant_received.label',
  'notifCatalog.audit_opening_delivered.label',
  'notifCatalog.audit_opening_requested.label',
  // oracleView (3)
  'oracleView.unknown.body',
  'oracleView.unknown.list',
  'oracleView.unknown.title',
  // orgCompliance (48)
  'orgCompliance.counts',
  'orgCompliance.countsAria',
  'orgCompliance.countsNote',
  'orgCompliance.effective',
  'orgCompliance.failed',
  'orgCompliance.frame.enforce',
  'orgCompliance.frame.off',
  'orgCompliance.frame.shadow',
  'orgCompliance.held',
  'orgCompliance.holds',
  'orgCompliance.lede',
  'orgCompliance.loading',
  'orgCompliance.mode.enforce',
  'orgCompliance.mode.off',
  'orgCompliance.mode.shadow',
  'orgCompliance.noHolds',
  'orgCompliance.noPack',
  'orgCompliance.outcome.held',
  'orgCompliance.outcome.refused',
  'orgCompliance.outcome.released',
  'orgCompliance.outcome.would_hold',
  'orgCompliance.outcome.would_refuse',
  'orgCompliance.own',
  'orgCompliance.released',
  'orgCompliance.reports.download',
  'orgCompliance.reports.downloadFailed',
  'orgCompliance.reports.every',
  'orgCompliance.reports.failed',
  'orgCompliance.reports.last',
  'orgCompliance.reports.none',
  'orgCompliance.reports.noneYet',
  'orgCompliance.reports.overdue',
  'orgCompliance.reports.row',
  'orgCompliance.reports.shadow',
  'orgCompliance.reports.state.current',
  'orgCompliance.reports.state.due',
  'orgCompliance.reports.state.overdue',
  'orgCompliance.reports.state.shadow',
  'orgCompliance.rule.approval_thresholds',
  'orgCompliance.rule.data_residency',
  'orgCompliance.rule.reporting',
  'orgCompliance.rule.retention',
  'orgCompliance.ruleHeader',
  'orgCompliance.rules',
  'orgCompliance.what.approval_thresholds',
  'orgCompliance.what.data_residency',
  'orgCompliance.what.reporting',
  'orgCompliance.what.retention',
  // ourstate (8)
  'ourstate.rooms.row.mtlsOnHeld',
  'ourstate.side.away',
  'ourstate.side.memberHomeTitle',
  'ourstate.side.memberHomedOn',
  'ourstate.thread.callout.decision',
  'ourstate.thread.callout.info',
  'ourstate.thread.callout.tip',
  'ourstate.thread.callout.warn',
  // publicFirms (1)
  'publicFirms.ownRecordRemote',
  // settingsView (1)
  'settingsView.tabs.audit',
]

describe('74-T17: German for the V0671 to V0673 console lines', () => {
  const en = read('en.json')
  const de = read('de.json')

  it('names the 110 keys of those releases, each once, each in English', () => {
    expect(V0671_TO_V0673_KEYS.length).toBe(110)
    expect(new Set(V0671_TO_V0673_KEYS).size).toBe(110)
    expect(V0671_TO_V0673_KEYS.filter((k) => !(k in en))).toEqual([])
  })

  it('has every one of them in de.json, translated, with the placeholders English has', () => {
    expect(problems(en, de, V0671_TO_V0673_KEYS)).toEqual([])
  })

  it('can fail: a German bundle that drops a key, copies English, empties one or changes a placeholder is refused', () => {
    const broken: Bundle = { ...de }
    const [a, b, c, d] = ['orgCompliance.reports.last', 'orgCompliance.reports.every', 'auditAccess.title', 'ourstate.side.memberHomedOn']
    delete broken[a]
    broken[b] = en[b]
    broken[c] = '  '
    broken[d] = 'beheimatet auf {host}'
    const found = problems(en, broken, V0671_TO_V0673_KEYS)
    expect(found.length).toBeGreaterThanOrEqual(4)
    expect(found.join('\n')).toMatch(/orgCompliance\.reports\.last: missing in German/)
    expect(found.join('\n')).toMatch(/orgCompliance\.reports\.every: the English text, unchanged/)
    expect(found.join('\n')).toMatch(/auditAccess\.title: empty in German/)
    expect(found.join('\n')).toMatch(/ourstate\.side\.memberHomedOn: placeholders \{host\} where English has \{registry\}/)
  })

  it('reads placeholders as a set of names', () => {
    expect(placeholders('{n} of {n} in {host}')).toEqual(['{host}', '{n}'])
    expect(placeholders('no holes')).toEqual([])
  })
})
