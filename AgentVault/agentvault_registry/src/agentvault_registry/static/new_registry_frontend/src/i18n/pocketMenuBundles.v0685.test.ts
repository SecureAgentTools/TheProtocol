/**
 * V0685 85-PM / 85-PM2: the Pocket menu's words are in all nine bundles, each as a person of that language would say it. 85-PM added 145
 * keys in English only (the eight other bundles fell back to English at runtime); this order carries them and its own, and the capability
 * search words (pocket.menu.words.<id>). The gate: a key under these namespaces exists in every bundle with the same placeholders, is not
 * the English sentence left in place, and every capability of the Menu has its search words in each bundle.
 */
import { describe, expect, it } from 'vitest'
import en from './locales/en.json'
import de from './locales/de.json'
import es from './locales/es.json'
import fr from './locales/fr.json'
import ja from './locales/ja.json'
import ko from './locales/ko.json'
import pt from './locales/pt.json'
import ru from './locales/ru.json'
import zh from './locales/zh.json'
import { CAPABILITIES } from '@/services/pocket/pocketHomes'

type Bundle = Record<string, string>
function flat(o: unknown, p = '', out: Bundle = {}): Bundle {
  if (o && typeof o === 'object') for (const [k, v] of Object.entries(o as Record<string, unknown>)) flat(v, p ? `${p}.${k}` : k, out)
  else if (typeof o === 'string') out[p] = o
  return out
}
const LOCALES: Record<string, unknown> = { de, es, fr, ja, ko, pt, ru, zh }
const E = flat(en)
const SCOPE = [/^pocket\.menu\./, /^pocket\.tabs\./, /^pocket\.needs\./, /^pocket\.settings\./, /^pocket\.shell\.assistant$/, /^pocket\.home\.(recentActivity|allActivity|stake|viaSession)$/,
  /^pocket\.send\.askRegistry/, /^pocket\.agents\.fullConsole$/, /^pocket\.activity\.(openLedgerConsole|to|from|fromTo|between|wallet)$/, /^bridge\.attention\./]
const keys = Object.keys(E).filter((k) => SCOPE.some((r) => r.test(k)))
const ph = (s: string) => (s.match(/\{[a-zA-Z]+\}/g) || []).sort().join(',')
// words that read the same in these languages (names of places, loanwords the bundles already use)
const SAME = new Set(['Desk', 'Chat', 'App', 'Orgs', 'Menu', 'Governance', 'Assistant', 'Basic', 'Agents'])
const sameInEnglish = (s: string) => s.split(', ').every((part) => SAME.has(part))

describe('the Pocket menu keys in the eight other bundles', () => {
  it('the scope is real: the menu, the tabs, Needs you, Settings and the new Home keys', () => {
    expect(keys.length).toBeGreaterThan(200)
    for (const k of ['pocket.menu.cap.send', 'pocket.tabs.needsYou', 'pocket.home.recentActivity', 'pocket.send.askRegistry', 'bridge.attention.codeVote']) expect(keys).toContain(k)
  })

  for (const [loc, raw] of Object.entries(LOCALES)) {
    const B = flat(raw)
    it(`${loc}: every key is there, keeps its placeholders and is not left in English`, () => {
      const missing = keys.filter((k) => !(k in B))
      const broken = keys.filter((k) => k in B && ph(B[k]) !== ph(E[k]))
      const english = keys.filter((k) => k in B && B[k] === E[k] && !sameInEnglish(E[k]))
      expect({ missing, broken, english }).toEqual({ missing: [], broken: [], english: [] })
    })

    it(`${loc}: every capability has search words, and the English words are not the only ones`, () => {
      const without = CAPABILITIES.filter((c) => !B[`pocket.menu.words.${c.id}`]).map((c) => c.id)
      expect(without).toEqual([])
      const same = CAPABILITIES.filter((c) => B[`pocket.menu.words.${c.id}`] === c.words).map((c) => c.id)
      expect(same).toEqual([])
    })
  }

  it('en carries the words the table carries (one copy of each, the bundle is the search words\' English fallback)', () => {
    for (const c of CAPABILITIES) expect(E[`pocket.menu.words.${c.id}`], c.id).toBe(c.words)
  })

  it('a locale\'s tab words and capability names agree where they name the same place (Market, Work, Agents)', () => {
    for (const [loc, raw] of Object.entries(LOCALES)) {
      const B = flat(raw)
      expect(B['pocket.menu.cap.market'], loc).toContain(B['pocket.tabs.market'])
      expect(B['pocket.menu.cap.work'], loc).toContain(B['pocket.tabs.work'])
    }
  })
})
