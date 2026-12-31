/**
 * V0667 D5 (order gwo_d238dcda72add8e05b6d657b): the fast lane in words and the proposal built from the form, pure.
 * Red before D5: services/contentChanges/words.ts does not exist.
 */
import { describe, expect, it } from 'vitest'
import { LOOK_PLACES, appliedDiff, ballotLine, checkerLine, contentOf, contentProblems, contentSummary, emptyDraft, isLookKind, kindWord, lookPlaceWord, partsLeft, proposalOf, shownBy, shownLine, stateWord, takenBackLine, takenBackLines, targetLabel } from './words'

const tr = (_k: string, f: string, p?: Record<string, unknown>) => (p ? f.replace(/\{(\w+)\}/g, (_, k) => String(p[k])) : f)
const draft = (over: Record<string, unknown> = {}) => ({ ...emptyDraft('lyceum', 'A change'), problem: 'Because.', ...over }) as any

describe('the words', () => {
  it('names every kind and every state in words, and an unknown one as it is', () => {
    expect(['kit', 'proxy_spec', 'policy_value', 'console_text', 'branding'].map((k) => kindWord(k, tr))).toEqual(['Migration kit', 'Proxy spec', 'Policy value', 'Console text', 'Branding'])
    expect(['balloting', 'applied', 'undone', 'failed', 'apply_failed', 'withdrawn'].map((s) => stateWord(s, tr))).toEqual(['In its ballot', 'Applied', 'Undone', 'Not passed', 'Passed, not applied', 'Withdrawn'])
    expect(kindWord('x', tr)).toBe('x')
  })
  it('says what our checker ran, and "Not checked" without a record', () => {
    expect(checkerLine({ checker: { ok: true, rules: ['schema', 'secrets'], bytes: 42 } }, tr)).toBe('Our checker passed it: schema, secrets (42 bytes).')
    expect(checkerLine({}, tr)).toBe('Not checked.')
  })
  it('words the ballot: how many voted while open, the registry\'s sentence once closed', () => {
    expect(ballotLine({ ballot: { cast: 1, deciders: 3, ends: '2026-11-23T10:00:00+00:00' } }, tr)).toBe('1 of 3 deciders have voted · closes 2026-11-23 10:00 UTC or when all have voted')
    expect(ballotLine({ ballot: { result: { status: 'PASSED', sentence: '2 for, 0 against, of 3 deciders: passed' } } }, tr)).toBe('Passed: 2 for, 0 against, of 3 deciders: passed')
    expect(ballotLine({ ballot: { result: { status: 'FAILED' } } }, tr)).toBe('Not passed')
    expect(ballotLine({}, tr)).toBe('')
  })
  it('summarises each kind\'s content in one line', () => {
    expect(contentSummary({ kind: 'kit', target: 'wtpl_1', content: { files: { a: '1', b: '2' } } }, tr)).toBe('A new version of wtpl_1 with 2 files')
    expect(contentSummary({ kind: 'proxy_spec', target: 'wtpl_1', content: { proxy_yaml: 'a\nb\nc' } }, tr)).toBe('A new proxy.yaml for wtpl_1 (3 lines)')
    expect(contentSummary({ kind: 'policy_value', target: 'liability.mode', content: { value: 'shadow' } }, tr)).toBe('liability.mode set to "shadow"')
    expect(contentSummary({ kind: 'console_text', target: 'landing.tagline', content: { text: 'Hi' } }, tr)).toBe('The console text landing.tagline: Hi')
    expect(contentSummary({ kind: 'branding', target: 'branding', content: { tagline: 'x', accent_color: '#000000' } }, tr)).toBe('Branding: tagline, accent_color')
  })
  it('shows the applied before and after: version numbers for a kit, values for a setting; nothing before it applied', () => {
    expect(appliedDiff({ state: 'applied', kind: 'kit', before: { latest_version: 1 }, after: { version: 2 } })).toEqual({ before: 'v1', after: 'v2' })
    expect(appliedDiff({ state: 'applied', kind: 'policy_value', before: { value: null }, after: { value: 14 } })).toEqual({ before: '', after: '14' })
    expect(appliedDiff({ state: 'undone', kind: 'console_text', before: { value: 'old' }, after: { value: 'new' } })).toEqual({ before: 'old', after: 'new' })
    expect(appliedDiff({ state: 'balloting', kind: 'console_text', before: null, after: null })).toBeNull()
  })
  it('labels the target of each kind', () => {
    expect(targetLabel('kit', tr)).toMatch(/Template id/)
    expect(targetLabel('policy_value', tr)).toMatch(/Setting key/)
    expect(targetLabel('console_text', tr)).toMatch(/Where the text stands/)
  })
})

describe('the proposal built from the form', () => {
  it('builds each kind\'s content, and refuses what cannot be sent', () => {
    expect(contentOf(draft({ kind: 'kit', filesJson: '{"a.txt":"x"}' }))).toEqual({ ok: true, content: { files: { 'a.txt': 'x' } } })
    expect(contentOf(draft({ kind: 'kit', filesJson: '[1]' }))).toEqual({ ok: false, field: 'files' })
    expect(contentOf(draft({ kind: 'kit', filesJson: 'nope' }))).toEqual({ ok: false, field: 'files' })
    expect(contentOf(draft({ kind: 'proxy_spec', proxyYaml: 'version: 1' }))).toEqual({ ok: true, content: { proxy_yaml: 'version: 1' } })
    expect(contentOf(draft({ kind: 'policy_value', valueJson: '14' }))).toEqual({ ok: true, content: { value: 14 } })
    expect(contentOf(draft({ kind: 'policy_value', valueJson: 'shadow' }))).toEqual({ ok: false, field: 'value' })
    expect(contentOf(draft({ kind: 'console_text', text: ' ' }))).toEqual({ ok: false, field: 'text' })
    expect(contentOf(draft({ kind: 'branding', tagline: ' Lyceum ', accent: '#12ab9f' }))).toEqual({ ok: true, content: { tagline: 'Lyceum', accent_color: '#12ab9f' } })
    expect(contentOf(draft({ kind: 'branding' }))).toEqual({ ok: false, field: 'branding' })
  })
  it('lists what is missing, in sentences', () => {
    const p = contentProblems(emptyDraft(), tr)
    expect(p.map((x) => x.field)).toEqual(['line', 'title', 'problem', 'target', 'text'])
    expect(contentProblems(draft({ kind: 'console_text', target: 'about', text: 'ok' }), tr)).toEqual([])
    // V0691 91-OL: three places, no free keys
    expect(contentProblems(draft({ kind: 'console_text', target: 'landing.tagline', text: 'ok' }), tr)).toEqual([{ field: 'target', sentence: 'Choose where the text stands.' }])
  })
  it('a branding change needs no target: its target is the word branding', () => {
    expect(proposalOf(draft({ kind: 'branding', tagline: 'Hi' }))).toEqual({ code_distribution: 'lyceum', kind: 'branding', target: 'branding', title: 'A change', problem: 'Because.', content: { tagline: 'Hi' } })
  })
  it('gives nothing to send while anything is missing', () => {
    expect(proposalOf(draft({ kind: 'console_text', target: '', text: 'x' }))).toBeNull()
    expect(proposalOf(draft({ kind: 'console_text', target: 'about', text: 'x' }))).toEqual({ code_distribution: 'lyceum', kind: 'console_text', target: 'about', title: 'A change', problem: 'Because.', content: { text: 'x' } })
  })
})

describe('V0667 D7: the compliance pack, the sixth kind', () => {
  it('has its word, its summary and its target label', () => {
    expect(kindWord('compliance_pack', tr)).toBe('Compliance pack')
    expect(contentSummary({ kind: 'compliance_pack', target: 'eu-retention', content: { rules: { retention: { audit_log_days: 2555 }, reporting: { interval_days: 90 } } } }, tr)).toBe('The compliance pack eu-retention: retention, reporting')
    expect(targetLabel('compliance_pack', tr)).toMatch(/Pack name/)
  })
  it('builds the pack from the form: a JSON object of rules, nothing else', () => {
    expect(contentOf(draft({ kind: 'compliance_pack', rulesJson: '{"retention":{"audit_log_days":2555}}' }))).toEqual({ ok: true, content: { rules: { retention: { audit_log_days: 2555 } } } })
    expect(contentOf(draft({ kind: 'compliance_pack', rulesJson: '[1]' }))).toEqual({ ok: false, field: 'rules' })
    expect(contentOf(draft({ kind: 'compliance_pack', rulesJson: 'nope' }))).toEqual({ ok: false, field: 'rules' })
    expect(proposalOf(draft({ kind: 'compliance_pack', target: 'eu-retention', rulesJson: '{"reporting":{"interval_days":90}}' }))).toEqual({
      code_distribution: 'lyceum', kind: 'compliance_pack', target: 'eu-retention', title: 'A change', problem: 'Because.', content: { rules: { reporting: { interval_days: 90 } } } })
  })
  it('says what is missing for a pack in a sentence', () => {
    expect(contentProblems(draft({ kind: 'compliance_pack', target: 'eu-retention', rulesJson: '' }), tr).map((p) => p.field)).toEqual(['rules'])
  })
})

describe('V0691 91-OL: a look change\'s places and the registry\'s take-back in words', () => {
  it('only the two look kinds are look changes', () => {
    expect(['branding', 'console_text', 'kit', 'policy_value', 'compliance_pack', 'proxy_spec', undefined].map(isLookKind)).toEqual([true, true, false, false, false, false, false])
  })
  it('a change without places, or without a day, says nothing about them; an unknown place stays as it is', () => {
    expect(shownLine({ kind: 'branding' } as any, tr)).toBe('')
    expect(shownLine({ shown: { places: [], since: '2026-12-27T10:00:00+00:00' } } as any, tr)).toBe('')
    expect(shownLine({ shown: { places: ['page'], since: null } } as any, tr)).toBe('')
    expect(shownLine({ shown: { places: ['page', 'elsewhere'], since: '2026-12-27T10:00:00+00:00', until: null } } as any, tr)).toBe('Shown on the organization’s page, elsewhere since 2026-12-27.')
  })
  it('a take-back names its day and its reason; without a reason or a day it is none', () => {
    expect(takenBackLine({ at: '2026-12-28T09:00:00+00:00', reason: ' Not their mark. ' }, tr)).toBe('The registry took this back on 2026-12-28. Reason: Not their mark.')
    expect(takenBackLine({ at: '2026-12-28T09:00:00+00:00', reason: '  ' }, tr)).toBe('')
    expect(takenBackLine({ reason: 'x' }, tr)).toBe('')
    expect(takenBackLine(null, tr)).toBe('')
  })
  it('91-OL3: a refused proposal names the part, and the day is written in the reader\'s form, at noon of the registry\'s day', () => {
    expect(takenBackLine({ at: '2026-12-28', reason: 'x', part: 'tagline' }, tr)).toBe('The registry took the tagline back on 2026-12-28. Reason: x')
    expect(['logo', 'accent_color', 'text', 'elsewhere'].map((p) => takenBackLine({ at: '2026-12-28', reason: 'x', part: p }, tr).split(' back')[0]))
      .toEqual(['The registry took the logo', 'The registry took the colour', 'The registry took the text', 'The registry took this'])
    const seen: string[] = []
    expect(takenBackLine({ at: '2026-12-28T23:59:00+00:00', reason: 'x' }, tr, (iso) => { seen.push(iso); return '28 Dec' })).toBe('The registry took this back on 28 Dec. Reason: x')
    expect(seen).toEqual(['2026-12-28T12:00:00Z'])
  })
  it('91-OL3: one take of every part says "this"; a take of some parts says each part; partsLeft are those no take took', () => {
    const c = { parts: ['logo', 'tagline', 'accent_color'], taken_back: { parts: ['tagline'], takes: [{ at: '2026-12-27', reason: 'A', parts: ['tagline'] }] } } as any
    expect(takenBackLines(c, tr)).toEqual(['The registry took the tagline back on 2026-12-27. Reason: A'])
    expect(partsLeft(c)).toEqual(['logo', 'accent_color'])
    c.taken_back = { parts: ['logo', 'tagline', 'accent_color'], takes: [c.taken_back.takes[0], { at: '2026-12-28', reason: 'B', parts: ['logo', 'accent_color'] }] }
    expect(takenBackLines(c, tr)).toEqual(['The registry took the tagline back on 2026-12-27. Reason: A', 'The registry took the logo back on 2026-12-28. Reason: B',
      'The registry took the colour back on 2026-12-28. Reason: B'])
    expect(partsLeft(c)).toEqual([])
    expect(takenBackLines({ parts: ['text'], taken_back: { parts: ['text'], takes: [{ at: '2026-12-28', reason: 'C', parts: ['text'] }] } } as any, tr))
      .toEqual(['The registry took this back on 2026-12-28. Reason: C'])
    expect(takenBackLines({ parts: ['text'], undone: { at: '2026-12-28', reason: 'ours' } } as any, tr)).toEqual([])
  })
  it('91-OL2: a draft for an organization alone proposes to it without a line, and only its look', () => {
    const d = { ...emptyDraft('', 'How to hire us', 'org-1'), target: 'about', text: 'We build.', problem: 'So.' }
    expect(contentProblems(d, tr)).toEqual([])
    expect(proposalOf(d)).toEqual({ organization_id: 'org-1', kind: 'console_text', target: 'about', title: 'How to hire us', problem: 'So.', content: { text: 'We build.' } })
    const kit = { ...d, kind: 'kit' as const, target: 'tpl', filesJson: '{"a":"b"}' }
    expect(contentProblems(kit, tr).map((p) => p.field)).toEqual(['kind'])
    expect(proposalOf(kit)).toBe(null)
    expect(contentProblems({ ...d, org: '' }, tr).map((p) => p.field)).toEqual(['line'])
  })
  it('91-OL2: what a place shows comes from the newest applied change that set it and was not taken back', () => {
    const items = [
      { id: 'c4', kind: 'branding', state: 'balloting', parts: ['tagline'] },
      { id: 'c3', kind: 'branding', state: 'applied', parts: ['tagline', 'accent_color'], taken_back: { parts: ['tagline'], takes: [] } },
      { id: 'c2', kind: 'console_text', target: 'about', state: 'applied', parts: ['text'] },
      { id: 'c1', kind: 'branding', state: 'applied', parts: ['logo', 'tagline'] },
      { id: 'c0', kind: 'console_text', target: 'welcome', state: 'undone', parts: ['text'] },
    ] as any[]
    expect(shownBy(items, 'tagline')?.id).toBe('c1')
    expect(shownBy(items, 'mark')?.id).toBe('c3')
    expect(shownBy(items, 'about')?.id).toBe('c2')
    expect(shownBy(items, 'welcome')).toBe(null)
    expect(shownBy(items, 'work_with_us')).toBe(null)
    expect(LOOK_PLACES.map((p) => lookPlaceWord(p, tr))).toEqual(['Logo and colour', 'Tagline', 'Welcome (members)', 'Who we are', 'Work with us'])
  })
})
