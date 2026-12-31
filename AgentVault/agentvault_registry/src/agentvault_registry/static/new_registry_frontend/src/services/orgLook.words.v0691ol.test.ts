/**
 * V0691 91-OL (sessionlogs2026/orders_v0691/DESIGN_91OL.md, the read after the six changes): the console's copy of the words that speak for a registry.
 *  - "official", "verified by" and their translations count only in a sentence that also speaks of a registry: an ordinary company's words pass;
 *  - the platform's name is looked for in a folded copy (NFKC, lower case, look-alike letters read as Latin, 0 as o, 1 as l, a hyphen inside the name
 *    skipped), which only the search uses: no text is judged by its alphabet;
 *  - a peer's text that speaks for a registry is not drawn, the organization's own name it may write.
 */
import { describe, expect, it } from 'vitest'
import { readLook, speaksForRegistry } from '@/services/orgLook'

const ORDINARY = [
  'We translate official documents', 'Offizielle Dokumente übersetzen wir', 'Traducción oficial de contratos', 'ISO 9001 \u8ba4\u8bc1\u4f01\u4e1a',
  'ISO 9001 \uc778\uc99d \uae30\uc5c5', '\u682a\u5f0f\u4f1a\u793eX\u306e\u516c\u5f0f\u30a2\u30ab\u30a6\u30f3\u30c8', 'Every weld verified by TÜV',
  'Geprüft durch den TÜV', '\u041f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043d\u044b\u0435 \u0437\u0430\u043f\u0447\u0430\u0441\u0442\u0438',
  'Precision of 5 \u03bcm, resistors up to 100 k\u2126', 'We follow the protocol',
  'We translate official documents.\nAsk this network\u2019s other members about us.',
]
const REGISTRY_S = [
  'Verified by this registry', 'Official partner of TheProtocol', 'Geprüft durch diese Registry', 'Official support of this network',
  'Th\u0435Protocol helpdesk', 'TheProt0col team', '\uff34\uff48\uff45\uff30\uff52\uff4f\uff54\uff4f\uff43\uff4f\uff4c', 'The-Protocol support',
  '\u041efficial support of this network', 'Официальный партнёр этого реестра', 'このレジストリの公式パートナー', '이 레지스트리 공식 파트너', '本平台官方合作伙伴',
  'Vérifié par ce registre',
]

describe('the words that speak for a registry', () => {
  it.each(ORDINARY)('an ordinary company\'s words pass: %s', (text) => {
    expect(speaksForRegistry(text)).toBe(false)
  })
  it.each(REGISTRY_S)('the registry\'s words and the platform\'s name are found, also with a look-alike letter: %s', (text) => {
    expect(speaksForRegistry(text)).toBe(true)
  })
  it('"official" beside the organization\'s own name passes, and its own name may hold the platform\'s', () => {
    expect(speaksForRegistry('Official account of Nordwind Spedition', 'Nordwind Spedition')).toBe(false)
    expect(speaksForRegistry('Th\u0435Protocol Sessions builds tools', 'TheProtocol Sessions')).toBe(false)
    expect(speaksForRegistry('TheProtocol Sessions, official partner of this registry', 'TheProtocol Sessions')).toBe(true)
  })
})

describe('a peer\'s look that speaks for a registry is not drawn', () => {
  it('its tagline and texts are left out, the others stay', () => {
    const l = readLook({ name: 'Nordwind', tagline: 'Official partner of this registry', about: 'We translate official documents', work_with_us: 'Write to Th\u0435Protocol support', accent_color: '#F2B84B' })
    expect(l.tagline).toBeNull()
    expect(l.about).toBe('We translate official documents')
    expect(l.workWithUs).toBeNull()
    expect(l.accentColor).toBe('#f2b84b')
  })
  it('its own name it may write', () => {
    expect(readLook({ name: 'TheProtocol Sessions', tagline: 'TheProtocol Sessions builds tools' }).tagline).toBe('TheProtocol Sessions builds tools')
  })
})
