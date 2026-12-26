/**
 * V0688 G2 and G3 on the shared hover card:
 *   G2  it names the registry's network: "Our network", or the partner root's public name and "treaty network"; a treaty registry shows its marks
 *       (flare, sovereign mark, orb colour) exactly as ours are shown, and has no "click for the full card" hint (the globe opens no card for it);
 *   G3  the pill of a state nobody probed carries a title: the state is the registry card's own and this page measured nothing; the German
 *       word no longer reads as "not verified" and the new text exists in all nine bundles.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryHoverCard from '@/components/RegistryHoverCard.vue'
import { clearTopologyFacts } from '@/services/registryCard/topologyFacts'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import es from '@/i18n/locales/es.json'
import fr from '@/i18n/locales/fr.json'
import ja from '@/i18n/locales/ja.json'
import ko from '@/i18n/locales/ko.json'
import pt from '@/i18n/locales/pt.json'
import ru from '@/i18n/locales/ru.json'
import zh from '@/i18n/locales/zh.json'

const stubs = { global: { stubs: { RegistryPlate: true, FlareEncirclement: true, UserAvatar: true } } }
const card = (registry: Record<string, unknown>) => mount(RegistryHoverCard, { props: { registry: { name: 'pframe', ...registry } as any }, ...stubs })
const BUNDLES: Record<string, any> = { en, de, es, fr, ja, ko, pt, ru, zh }

afterEach(() => clearTopologyFacts())

describe('G2: the card names its network', () => {
  it('a registry of this registry\'s own network says so, also when the caller says nothing about it', () => {
    for (const registry of [{}, { network: null }, { network: { name: 'Washington Network', treaty: false } }]) {
      const w = card({ status: 'active', ...registry })
      expect(w.find('[data-testid="rhc-network"]').text()).toBe('Our network')
      expect(w.find('[data-testid="rhc-network"]').attributes('data-treaty')).toBe('false')
    }
  })
  it('a registry of a treaty network says the partner root\'s name and "treaty network"', () => {
    const w = card({ status: 'active', network: { name: 'Washington Network', treaty: true } })
    expect(w.find('[data-testid="rhc-network"]').text()).toBe('Washington Network treaty network')
    expect(w.find('[data-testid="rhc-network"]').attributes('data-treaty')).toBe('true')
  })
  it('a treaty registry shows its marks as ours are shown (the sovereign mark, the flare overlay, the orb colour on the accent)', () => {
    const visual = { orbColor: '#ff8800', orbGlowColor: '#ffaa44', sovereignVariant: 'inferno', flareEncirclementVariant: 'inferno', flareEncirclementOverlay: 'manifold' }
    const ours = card({ status: 'active', visual })
    const theirs = card({ status: 'active', visual, network: { name: 'W', treaty: true } })
    for (const w of [ours, theirs]) {
      expect(w.text()).toContain('★ INFERNO')
      expect(w.find('[data-testid="rhc-overlay"]').text()).toContain('MANIFOLD')
      expect(w.findComponent({ name: 'FlareEncirclement' }).exists() || w.find('flare-encirclement-stub').exists()).toBe(true)
      expect(w.find('.rhc-accent').attributes('style')).toContain('#ff8800'.replace('#', '')) // the orb colour paints the accent bar
    }
  })
  it('a treaty registry has no "click for the full registry card" hint (the globe opens no card for it); ours has', () => {
    expect(card({ status: 'active' }).find('.rhc-hint').exists()).toBe(true)
    expect(card({ status: 'active', network: { name: 'W', treaty: true } }).find('.rhc-hint').exists()).toBe(false)
  })
  it('a treaty registry is no federation hop', () => {
    expect(card({ status: 'active', hopDepth: null, network: { name: 'W', treaty: true } }).find('[data-testid="rhc-hop"]').exists()).toBe(false)
  })
})

describe('G3: a state nobody probed says whose state it is', () => {
  it('the unprobed pill carries a title that names the card and says nothing was measured', () => {
    const t = card({ status: 'active' }).find('[data-testid="rhc-status"]').attributes('title')
    expect(t).toBe("The state shown is the one this registry's own card declares. This page measured nothing, so it does not say the registry is up.")
  })
  it('a probed pill carries no such title', () => {
    expect(card({ status: 'up', statusProbe: { at: 1 } }).find('[data-testid="rhc-status"]').attributes('title')).toBeUndefined()
  })
})

describe('G3 and G2 texts in all nine bundles', () => {
  const NEW = ['ownNetwork', 'treatyNetwork', 'notProbedTitle']
  it.each(Object.keys(BUNDLES))('%s carries the hover card keys, the treaty name slot and the three globe texts', (l) => {
    const h = BUNDLES[l].registryHoverCard
    for (const k of NEW) expect(typeof h[k] === 'string' && h[k].length > 3, `${l}.${k}`).toBe(true)
    expect(h.treatyNetwork).toContain('{name}')
    expect(h.ownNetwork).not.toContain('{')
    expect(h.notProbedTitle).not.toContain('{')
    const g = BUNDLES[l].globeTreaty
    for (const k of ['switch', 'switchTitle', 'legend']) expect(typeof g[k] === 'string' && g[k].length > 3, `${l}.globeTreaty.${k}`).toBe(true)
  })
  it('the other eight say them in their own language', () => {
    for (const l of Object.keys(BUNDLES).filter((x) => x !== 'en')) {
      for (const k of NEW) expect(BUNDLES[l].registryHoverCard[k], `${l}.${k}`).not.toBe((en as any).registryHoverCard[k])
      for (const k of ['switch', 'switchTitle', 'legend']) expect(BUNDLES[l].globeTreaty[k], `${l}.globeTreaty.${k}`).not.toBe((en as any).globeTreaty[k])
    }
  })
  it('the German pill no longer reads as "not verified": nothing says "geprüft" and the unprobed word says it was not measured live', () => {
    const h = de.registryHoverCard
    expect(h.notProbed).toBe('nicht live gemessen')
    for (const k of ['probedAt', 'probed', 'notProbed']) expect((h as any)[k], k).not.toMatch(/geprüft|verifiziert/i)
  })
  it('no bundle says "verified" or "checked" for a state nobody measured (pt, ru, ja and ko used the word for verified)', () => {
    expect(pt.registryHoverCard.notProbed).not.toMatch(/verificad/i)
    expect(ru.registryHoverCard.notProbed).not.toMatch(/проверен/i)
    expect(ja.registryHoverCard.notProbed).not.toContain('確認')
    expect(ko.registryHoverCard.notProbed).not.toContain('확인')
  })
  it('the pill words are one pair in each bundle: the probed word and the unprobed word are not the same text', () => {
    for (const l of Object.keys(BUNDLES)) {
      const h = BUNDLES[l].registryHoverCard
      expect(h.notProbed, l).not.toBe(h.probed)
      expect(h.probedAt, l).toContain('{time}')
    }
  })
})
