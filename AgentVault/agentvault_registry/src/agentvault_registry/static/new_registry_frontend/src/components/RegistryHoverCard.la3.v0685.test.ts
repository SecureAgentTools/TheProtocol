/**
 * V0685 85-LA3 (gwo_4e2d65a618aeb2f88bc29d77; design 5.5, C52-C55): the globe's hover card.
 *   C53 the software version is on the topology row (the registry's own signed card publishes it), so the hover says it without a click;
 *   C52 no "Health unknown" beside a green ACTIVE: the row is there only when a number was measured;
 *   C54 the unit is on one badge: the AGORA badge says the market and holds the unit and the passport in its title;
 *   C55 the HOP badge and the flare overlay badge say what they are in their titles.
 * RED on the previous tip: "not published" for a row that carries the version, "Health unknown" on every card, the unit twice
 * (the unit badge and the AGORA badge's currency), and two badges with no title.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryHoverCard from '@/components/RegistryHoverCard.vue'
import { clearTopologyFacts, rememberTopologyFacts, topologyFacts } from '@/services/registryCard/topologyFacts'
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
const hover = (registry: Record<string, unknown>) => mount(RegistryHoverCard, { props: { registry: { name: 'asia-registry', ...registry } as any }, ...stubs })
const ROW = { name: 'asia-registry', trust_domain: 'asia.theprotocol.cloud', display_name: 'ASIA', unit: 'ACU', regulated_by: [], software_version: 'TheProtocolReleaseV0684' }

afterEach(() => clearTopologyFacts())

describe('the software version, without a click (C53)', () => {
  it('a topology row that carries the version is what the hover says, shortened to V0684 with the full text on hover', () => {
    rememberTopologyFacts([ROW])
    const sw = hover({}).find('[data-testid="rhc-software"]')
    expect(sw.text()).toBe('V0684')
    expect(sw.attributes('title')).toBe('TheProtocolReleaseV0684')
    expect(sw.classes()).not.toContain('rhc-np')
  })

  it('the memory keeps it by name and by trust domain, and a row that has only a version still counts as a row', () => {
    rememberTopologyFacts([ROW, { name: 'only-version', software_version: 'V0001' }])
    expect(topologyFacts({ name: 'asia-registry' })?.softwareVersion).toBe('TheProtocolReleaseV0684')
    expect(topologyFacts({ trustDomain: 'asia.theprotocol.cloud' })?.softwareVersion).toBe('TheProtocolReleaseV0684')
    expect(topologyFacts({ name: 'only-version' })?.softwareVersion).toBe('V0001')
  })

  it('a card the globe has read says its own version first; a row without one says "not published", as before', () => {
    rememberTopologyFacts([ROW])
    expect(hover({ softwareVersion: 'TheProtocolReleaseV0690' }).find('[data-testid="rhc-software"]').text()).toBe('V0690')
    clearTopologyFacts()
    rememberTopologyFacts([{ ...ROW, software_version: null }])
    const sw = hover({}).find('[data-testid="rhc-software"]')
    expect(sw.text()).toBe('not published')
    expect(sw.classes()).toContain('rhc-np')
  })
})

describe('no health row that says unknown (C52)', () => {
  it('a registry with nothing measured draws no health row and never the word', () => {
    const w = hover({ status: 'active' })
    expect(w.find('[data-testid="rhc-health"]').exists()).toBe(false)
    expect(w.text()).not.toMatch(/health/i)
    expect(w.text()).not.toMatch(/unknown/i)
    expect(w.find('[data-testid="rhc-status"]').text()).toBe('ACTIVE · not probed')
  })

  it('control: a measured number still reads as one', () => {
    const w = hover({ status: 'active', health: 97.6 })
    expect(w.find('[data-testid="rhc-health"]').text()).toBe('98%')
  })
})

describe('the unit once (C54)', () => {
  const agora = { enabled: true, currency: 'ACU', passport_enabled: true }

  it('the unit badge carries it and the AGORA badge says AGORA, with the unit and the passport in its title', () => {
    rememberTopologyFacts([ROW])
    const w = hover({ exchange: agora })
    expect(w.find('[data-testid="rhc-unit"]').text()).toContain('ACU')
    const a = w.find('[data-testid="rhc-agora"]')
    expect(a.text()).toBe('AGORA')
    expect(a.attributes('title')).toBe('AGORA market · ACU · accepts Passport')
    // the badges carry the unit once; the currency row below them is the one place it is stated as a fact
    expect(w.find('.rhc-name-wrap').text().match(/ACU/g)?.length).toBe(1)
  })

  it('without the passport the title says only the market and the unit; with no currency, only the market', () => {
    expect(hover({ exchange: { enabled: true, currency: 'ACU', passport_enabled: false } }).find('[data-testid="rhc-agora"]').attributes('title')).toBe('AGORA market · ACU')
    const bare = hover({ exchange: { enabled: true } }).find('[data-testid="rhc-agora"]')
    expect(bare.attributes('title')).toBe('AGORA market')
    expect(bare.attributes('title')).not.toMatch(/null|undefined/)
  })

  it('a venue that is not enabled draws no AGORA badge', () => {
    expect(hover({ exchange: { enabled: false, currency: 'ACU' } }).find('[data-testid="rhc-agora"]').exists()).toBe(false)
  })
})

describe('the two small badges say what they are (C55)', () => {
  it('HOP carries how far it is, in a sentence; one hop is singular', () => {
    expect(hover({ hopDepth: 2 }).find('[data-testid="rhc-hop"]').attributes('title')).toBe('2 federation hops from this registry')
    expect(hover({ hopDepth: 1 }).find('[data-testid="rhc-hop"]').attributes('title')).toBe('1 federation hop from this registry')
    expect(hover({ hopDepth: 0 }).find('[data-testid="rhc-hop"]').exists()).toBe(false)
  })

  it('the flare overlay badge names the overlay as a name, whatever slug it carries', () => {
    const o = (overlay: string) => hover({ visual: { flareEncirclementOverlay: overlay } }).find('[data-testid="rhc-overlay"]')
    expect(o('manifold').attributes('title')).toBe('Flare: Manifold')
    expect(o('rug_pull').attributes('title')).toBe('Flare: Rug pull')
    expect(o('manifold').text()).toContain('MANIFOLD')
    expect(hover({}).find('[data-testid="rhc-overlay"]').exists()).toBe(false)
  })
})

describe('the three title strings are in all nine bundles', () => {
  const bundles = { en, de, es, fr, ja, ko, pt, ru, zh } as Record<string, any>
  it.each(Object.keys(bundles))('%s carries them, each with the slots its text needs', (l) => {
    const h = bundles[l].registryHoverCard
    expect(typeof h.hopTitleOne, 'hopTitleOne').toBe('string')
    expect(h.hopTitleOne).not.toContain('{')
    expect(h.hopTitle).toContain('{n}')
    expect(h.overlayTitle).toContain('{name}')
  })

  it('the other eight say the hop titles in their own language, not in English', () => {
    for (const l of Object.keys(bundles).filter((x) => x !== 'en')) {
      expect(bundles[l].registryHoverCard.hopTitle, l).not.toBe(en.registryHoverCard.hopTitle)
      expect(bundles[l].registryHoverCard.hopTitleOne, l).not.toBe(en.registryHoverCard.hopTitleOne)
    }
  })
})
