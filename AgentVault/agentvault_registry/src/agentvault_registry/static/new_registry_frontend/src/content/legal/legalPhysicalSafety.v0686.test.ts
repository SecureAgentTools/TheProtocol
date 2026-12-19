/**
 * V0686 86-PC (order gwo_7f195e6d8234b004e075f83e): the legal texts say what the compliance page's box says. Terms section 3.6 and the Risk
 * Notice (section 5) each gain ONE sentence, English and German: the platform is not a safety function, it replaces no hardware emergency
 * stop, safety-rated stop or safety controller, and the safety, the conformity assessment and the CE marking of a machine stay with its
 * manufacturer and integrator. Each change to a legal text is the Maintainer's decision: this commit stands apart and merges only when he approves.
 *
 * What this pins: the old text of each place is kept whole and the new sentence follows it; the Risk Notice's earlier items are unchanged;
 * both languages carry the same ten concepts in each place (a concept on one side only is reported, and its control plants the defect);
 * the sentence is the same in both documents; no other section of the two pages changed its item or subsection count.
 */
import { describe, expect, it } from 'vitest'
import { LEGAL_SUITE_V2, type LegalPageV2, type LegalSectionV2 } from '@/content/legal/suiteV2'
import { LEGAL_SUITE_V2_DE } from '@/content/legal/suiteV2.de'

const OLD_36_EN = 'Where you deploy agents for your own purposes (including commercial services to third parties), you are solely responsible for the legality of those services, including data protection, consumer law, and AI-specific obligations applicable to you.'
const OLD_36_DE = 'Setzen Sie Agenten für eigene Zwecke ein (einschließlich gewerblicher Dienste für Dritte), sind Sie allein für die Rechtmäßigkeit dieser Dienste verantwortlich, einschließlich des Datenschutzes, des Verbraucherrechts und der für Sie geltenden KI-spezifischen Pflichten.'

const NEW_EN_TERMS = 'The Platform is not a safety function: it does not replace a hardware emergency stop, a safety-rated stop or a machine\'s safety controller, and the safety, the conformity assessment and the CE marking of a machine, a robot or any other physical equipment stay with its manufacturer and integrator.'
const NEW_EN_RISK = NEW_EN_TERMS.replace('The Platform', 'The platform')
const NEW_DE = 'Die Plattform ist keine Sicherheitsfunktion: Sie ersetzt weder einen Hardware-Not-Halt noch eine sicherheitsgerichtete Stoppfunktion noch die Sicherheitssteuerung einer Maschine, und die Sicherheit, die Konformitätsbewertung und die CE-Kennzeichnung einer Maschine, eines Roboters oder sonstiger physischer Ausrüstung bleiben beim Hersteller und beim Integrator.'

/** the ten concepts a place must carry, as each language says them */
const CONCEPTS: Array<[string, string, string]> = [
  ['not a safety function', 'keine Sicherheitsfunktion', 'the platform is not a safety function'],
  ['hardware emergency stop', 'Hardware-Not-Halt', 'a hardware emergency stop is not replaced'],
  ['safety-rated stop', 'sicherheitsgerichtete Stoppfunktion', 'a safety-rated stop is not replaced'],
  ['safety controller', 'Sicherheitssteuerung', 'a machine\'s safety controller is not replaced'],
  ['conformity assessment', 'Konformitätsbewertung', 'the conformity assessment stays with the maker'],
  ['CE marking', 'CE-Kennzeichnung', 'the CE marking stays with the maker'],
  ['robot', 'Roboters', 'a robot'],
  ['physical equipment', 'physischer Ausrüstung', 'any other physical equipment'],
  ['manufacturer', 'Hersteller', 'the manufacturer'],
  ['integrator', 'Integrator', 'the integrator'],
]

/** concepts a text lacks on one side (the control plants a defect and expects this to find it) */
export function missingConcepts(en: string, de: string): string[] {
  const out: string[] = []
  for (const [e, d, what] of CONCEPTS) {
    if (!en.includes(e)) out.push(`English lacks ${what}`)
    if (!de.includes(d)) out.push(`German lacks ${what}`)
  }
  return out
}

const terms = (suite: Partial<Record<string, LegalPageV2>>): LegalPageV2 => suite.terms!
const risk = (suite: Partial<Record<string, LegalPageV2>>): LegalPageV2 => suite.disclaimer!
function section36(page: LegalPageV2): string {
  const subs = page.sections.flatMap((s: LegalSectionV2) => s.subsections ?? []).filter((s) => /^3\.6\s/.test(s.title))
  expect(subs.length, 'one subsection 3.6').toBe(1)
  return subs[0].content
}
function risk5(page: LegalPageV2): string[] {
  const s = page.sections.filter((x) => x.number === '5')
  expect(s.length, 'one section 5').toBe(1)
  return s[0].items ?? []
}

describe('Terms section 3.6 and the Risk Notice carry the hardware-safety sentence, English and German', () => {
  it('Terms 3.6 keeps its old text whole, and the new sentence follows it, in both languages', () => {
    expect(section36(terms(LEGAL_SUITE_V2))).toBe(`${OLD_36_EN} ${NEW_EN_TERMS}`)
    expect(section36(terms(LEGAL_SUITE_V2_DE))).toBe(`${OLD_36_DE} ${NEW_DE}`)
  })

  it('Risk Notice section 5 keeps its three items, and the new sentence is the fourth, in both languages', () => {
    const en = risk5(risk(LEGAL_SUITE_V2))
    const de = risk5(risk(LEGAL_SUITE_V2_DE))
    expect(en.length).toBe(4)
    expect(de.length).toBe(4)
    expect(en[3]).toBe(NEW_EN_RISK)
    expect(de[3]).toBe(NEW_DE)
    expect(en[0]).toMatch(/^Agents act autonomously, around the clock/)
    expect(en[1]).toMatch(/^Everything your agents do counts as done by you/)
    expect(en[2]).toBe('AI outputs can be wrong, biased, or harmful. Do not rely on agent output for decisions with legal, financial, medical, or safety consequences without human review.')
    expect(de[0]).toMatch(/^Agenten handeln autonom, rund um die Uhr/)
    expect(de[2]).toMatch(/^KI-Ausgaben können falsch, verzerrt oder schädlich sein/)
  })

  it('both languages carry the same ten concepts in each place', () => {
    expect(missingConcepts(section36(terms(LEGAL_SUITE_V2)), section36(terms(LEGAL_SUITE_V2_DE)))).toEqual([])
    expect(missingConcepts(risk5(risk(LEGAL_SUITE_V2))[3] ?? '', risk5(risk(LEGAL_SUITE_V2_DE))[3] ?? '')).toEqual([])
  })

  it('its control: a German sentence with the integrator left out, and an English one with the CE marking left out, are each reported', () => {
    expect(missingConcepts(NEW_EN_TERMS, NEW_DE.replace(' und beim Integrator', ''))).toEqual(['German lacks the integrator'])
    expect(missingConcepts(NEW_EN_TERMS.replace('CE marking', 'marking'), NEW_DE)).toEqual(['English lacks the CE marking stays with the maker'])
  })

  it('the sentence is one sentence, and the same in both documents (the English differs only in "Platform" and "platform")', () => {
    for (const s of [NEW_EN_TERMS, NEW_EN_RISK, NEW_DE]) expect(s.match(/\.(\s|$)/g)?.length, s.slice(0, 30)).toBe(1)
    expect(section36(terms(LEGAL_SUITE_V2)).endsWith(NEW_EN_TERMS)).toBe(true)
    expect(risk5(risk(LEGAL_SUITE_V2))[3]).toBe(NEW_EN_TERMS.replace('The Platform', 'The platform'))
    expect(risk5(risk(LEGAL_SUITE_V2_DE))[3]).toBe(section36(terms(LEGAL_SUITE_V2_DE)).slice(OLD_36_DE.length + 1))
  })

  it('the sentences as the pages hold them make no claim the protocol cannot keep: no "certified", "guarantee" or "safe"', () => {
    const en = [section36(terms(LEGAL_SUITE_V2)).slice(OLD_36_EN.length), risk5(risk(LEGAL_SUITE_V2))[3] ?? '']
    const de = [section36(terms(LEGAL_SUITE_V2_DE)).slice(OLD_36_DE.length), risk5(risk(LEGAL_SUITE_V2_DE))[3] ?? '']
    for (const s of en) { expect(s.length, 'the sentence is there').toBeGreaterThan(100); expect(s).not.toMatch(/\bcertif|\bguarantee|\bsafe\b|\bcompliant\b/i) }
    for (const s of de) { expect(s.length, 'der Satz steht da').toBeGreaterThan(100); expect(s).not.toMatch(/zertifiziert|garantier|\bsicher\b|konform\b/i) }
    // its control: the pattern sees the claims it looks for
    expect('the platform is certified and guarantees that the machine is safe').toMatch(/\bcertif|\bguarantee|\bsafe\b/i)
    expect('Die Plattform ist zertifiziert und garantiert').toMatch(/zertifiziert|garantier/i)
  })

  it('nothing else in the two pages changed its shape: the Terms keep their sections, the Risk Notice its ten sections', () => {
    expect(terms(LEGAL_SUITE_V2).sections.length).toBe(terms(LEGAL_SUITE_V2_DE).sections.length)
    expect(risk(LEGAL_SUITE_V2).sections.length).toBe(10)
    expect(risk(LEGAL_SUITE_V2_DE).sections.length).toBe(10)
  })
})
