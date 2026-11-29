import { describe, it, expect } from 'vitest'
import { LEGAL_SUITE_V2 } from './suiteV2'
import { LEGAL_SUITE_V2_DE } from './suiteV2.de'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'

/**
 * V0674 74-W29 (74-T17's note 1): § 4.11 of the privacy policy tells a person where to open an audit grant: "Settings, <the tab>". It named the tab in English in the German text
 * ("Audit access") while the German console calls it "Prüfzugriff". The name is read from the console's own bundle of the language, never typed again, so the legal text and the
 * screen cannot disagree. The English text is held to the English tab the same way.
 */
const findSection = (node: any, title: RegExp): any => {
  if (!node || typeof node !== 'object') return null
  if (typeof node.title === 'string' && title.test(node.title) && typeof node.content === 'string') return node
  for (const v of Object.values(node)) { const f = findSection(v, title); if (f) return f }
  return null
}
const tab = (bundle: any): string => bundle.settingsView.tabs.audit

describe('§ 4.11 names the tab as the console of that language does', () => {
  it('the German text says Prüfzugriff, the German console\'s own tab, and not the English name', () => {
    const s = findSection(LEGAL_SUITE_V2_DE, /^4\.11 /)
    expect(s, '§ 4.11 is in the German suite').not.toBeNull()
    expect(tab(de)).toBe('Prüfzugriff')
    expect(s.content).toContain(`(Einstellungen, "${tab(de)}")`)
    expect(s.content).not.toContain('"Audit access"')
  })

  it('the English text names the English console\'s tab', () => {
    const s = findSection(LEGAL_SUITE_V2, /^4\.11 /)
    expect(s, '§ 4.11 is in the English suite').not.toBeNull()
    expect(s.content).toContain(`(Settings, ${tab(en)})`)
  })
})
