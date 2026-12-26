/**
 * V0685 85-LA3 follow-up (design 5.5): the hover card's status pill says what was measured and when.
 *   probed:      "UP · probed 22:44" (the fleet probe's time, 24-hour), or "UP · probed" when the console has no time;
 *   not probed:  the card's lifecycle state and "not probed" ("ACTIVE · not probed"): a lifecycle state is never shown as if it were measured.
 * The time comes from the console only (the fleet probe's probed_at); no server change.
 * RED on the previous tip: the pill said "UP" or "ACTIVE" bare, so a measured state and a lifecycle state read alike.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import RegistryHoverCard from '@/components/RegistryHoverCard.vue'
import { hoverFacts, probeClock } from '@/services/registryCard/hoverFacts'
import { registryHoverData } from '@/services/registryCard/registryNode'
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
const pill = (registry: Record<string, unknown>) => mount(RegistryHoverCard, { props: { registry: { name: 'asia-registry', ...registry } as any }, ...stubs }).find('[data-testid="rhc-status"]')
// built from local calendar parts, so the expected clock is the same in any time zone the suite runs in
const at = (h: number, m: number) => new Date(2026, 11, 12, h, m, 0).getTime()

afterEach(() => clearTopologyFacts())

describe('the pill says it was probed, and when', () => {
  it('a probed state carries the probe time: "UP · probed 22:44"', () => {
    const p = pill({ status: 'up', statusProbe: { at: at(22, 44) } })
    expect(p.text()).toBe('UP · probed 22:44')
    expect(p.attributes('data-probed')).toBe('true')
  })
  it('the clock is 24-hour with its leading zero ("07:05", not "7:05 AM")', () => {
    expect(pill({ status: 'up', statusProbe: { at: at(7, 5) } }).text()).toBe('UP · probed 07:05')
    expect(pill({ status: 'up', statusProbe: { at: at(0, 9) } }).text()).toBe('UP · probed 00:09')
  })
  it('a probed state with no time says it was probed and invents no time', () => {
    for (const probe of [{}, { at: null }, { at: 0 }, { at: Number.NaN }, { at: -5 }]) {
      const text = pill({ status: 'degraded', statusProbe: probe }).text()
      expect(text.replace(/\s+/g, ' '), JSON.stringify(probe)).toBe('DEGRADED · probed')
      expect(text).not.toMatch(/\d/)
    }
  })
})

describe('a state nobody probed says so', () => {
  it('the card\'s lifecycle state reads "ACTIVE · not probed" and is not marked as measured', () => {
    const p = pill({ status: 'active' })
    expect(p.text()).toBe('ACTIVE · not probed')
    expect(p.attributes('data-probed')).toBe('false')
    expect(p.classes()).toContain('rhc-unprobed')
    expect(p.text()).not.toMatch(/\d/)
  })
  it('a lifecycle word that is also a probe word ("up") is still not probed when no probe stood behind it', () => {
    expect(pill({ status: 'up' }).text()).toBe('UP · not probed')
    expect(pill({ status: 'down' }).text()).toBe('DOWN · not probed')
  })
  it('a probe time with no state is not a probe: the pill reads unknown and not probed', () => {
    expect(pill({ statusProbe: { at: at(22, 44) } }).text()).toBe('UNKNOWN · not probed')
    expect(pill({}).text()).toBe('UNKNOWN · not probed')
  })
  it('a probed pill is not dashed like an unprobed one', () => {
    expect(pill({ status: 'up', statusProbe: { at: at(1, 1) } }).classes()).not.toContain('rhc-unprobed')
  })
})

describe('a probed state wears the colour of its meaning', () => {
  it.each([['up', 'active'], ['degraded', 'pending'], ['down', 'inactive']])('probed %s is drawn as %s', (state, cls) => {
    expect(pill({ status: state, statusProbe: { at: at(1, 1) } }).classes()).toContain(cls)
  })
  it('a lifecycle state keeps its own class (inactive stays inactive, down without a probe gets no colour)', () => {
    expect(pill({ status: 'inactive' }).classes()).toContain('inactive')
    expect(pill({ status: 'down' }).classes()).not.toContain('inactive')
  })
})

describe('what the data carries', () => {
  it('registryHoverData marks the probe only when a measured state was passed, with the time when it is a real one', () => {
    expect(registryHoverData({ name: 'x', status: 'active' }).statusProbe).toBeNull()
    expect(registryHoverData({ name: 'x', status: 'active' }, undefined, null, at(22, 44)).statusProbe).toBeNull()
    expect(registryHoverData({ name: 'x' }, undefined, 'up', at(22, 44)).statusProbe).toEqual({ at: at(22, 44) })
    expect(registryHoverData({ name: 'x' }, undefined, 'up').statusProbe).toEqual({ at: null })
    for (const bad of [0, -1, Number.NaN, Number.POSITIVE_INFINITY, '5' as any]) expect(registryHoverData({ name: 'x' }, undefined, 'up', bad).statusProbe, String(bad)).toEqual({ at: null })
  })
  it('hoverFacts: probed only with a state and a probe; the time only when it is a finite number', () => {
    expect(hoverFacts({ name: 'x', status: 'up', statusProbe: { at: 5 } })).toMatchObject({ probed: true, probedAt: 5 })
    expect(hoverFacts({ name: 'x', status: 'up', statusProbe: {} })).toMatchObject({ probed: true, probedAt: null })
    expect(hoverFacts({ name: 'x', status: 'up' })).toMatchObject({ probed: false, probedAt: null })
    expect(hoverFacts({ name: 'x', statusProbe: { at: 5 } })).toMatchObject({ probed: false, probedAt: null })
    for (const bad of [Number.NaN, Number.POSITIVE_INFINITY, 0, -3]) expect(hoverFacts({ name: 'x', status: 'up', statusProbe: { at: bad } }), String(bad)).toMatchObject({ probed: true, probedAt: null })
  })
  it('probeClock is two digits and two digits', () => {
    expect(probeClock(at(22, 44))).toBe('22:44')
    expect(probeClock(at(7, 5))).toBe('07:05')
  })
  it('the clock reads 24-hour with its leading zero in each of the nine locales (several drop the zero when asked for a bare hour)', () => {
    for (const l of ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']) {
      expect(probeClock(at(7, 5), l), l).toBe('07:05')
      expect(probeClock(at(22, 44), l), l).toBe('22:44')
    }
  })
})

describe('the globe passes only what the fleet probe measured', () => {
  const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../views/AgentWorldCesium.vue'), 'utf8')
  const hoverBlock = src.slice(src.indexOf('const hoveredRegistryData = computed'), src.indexOf('const hoverPos = ref'))
  it('the hover data is built from the probe map and the probe\'s time, not from a demo override', () => {
    expect(hoverBlock).toContain('siteHealthMap.get(r.id)')
    expect(hoverBlock).toContain('siteProbedAtMs')
    expect(hoverBlock).not.toContain('siteHealthOf(')
  })
  it('the poll keeps the probe\'s own time, in ms, only when it is a real number', () => {
    const poll = src.slice(src.indexOf('async function pollFleetHealth'), src.indexOf('// Persistent wrapped-token bridge arc'))
    expect(poll).toMatch(/siteProbedAtMs = typeof fs\.probed_at === 'number' && Number\.isFinite\(fs\.probed_at\) && fs\.probed_at > 0 \? Math\.round\(fs\.probed_at \* 1000\) : null/)
  })
})

describe('the three pill strings are in all nine bundles', () => {
  const bundles = { en, de, es, fr, ja, ko, pt, ru, zh } as Record<string, any>
  it.each(Object.keys(bundles))('%s carries them, probedAt with its {time} slot', (l) => {
    const h = bundles[l].registryHoverCard
    expect(h.probedAt, 'probedAt').toContain('{time}')
    expect(typeof h.probed, 'probed').toBe('string')
    expect(h.probed).not.toContain('{')
    expect(typeof h.notProbed, 'notProbed').toBe('string')
    expect(h.notProbed).not.toContain('{')
    expect(h.notProbed).not.toBe(h.probed)
  })
  it('V0688 G3: the unprobed word does not read as "verified" in any bundle (de, pt, ru, ja and ko said "not verified" for a state nobody measured)', () => {
    expect(de.registryHoverCard.notProbed).not.toMatch(/geprüft/i)
    expect(pt.registryHoverCard.notProbed).not.toMatch(/verificad/i)
    expect(ru.registryHoverCard.notProbed).not.toMatch(/проверен/i)
    expect(ja.registryHoverCard.notProbed).not.toContain('確認')
    expect(ko.registryHoverCard.notProbed).not.toContain('확인')
  })
  it('V0688 G3: the unprobed pill carries a title that says the state is the card\'s own and this page measured nothing; the probed pill does not', () => {
    expect(pill({ status: 'active' }).attributes('title')).toContain('own card declares')
    expect(pill({ status: 'active' }).attributes('title')).toContain('measured nothing')
    expect(pill({ status: 'up', statusProbe: { at: at(1, 1) } }).attributes('title')).toBeUndefined()
  })
  it('the other eight say them in their own language, not in English', () => {
    for (const l of Object.keys(bundles).filter((x) => x !== 'en')) {
      for (const k of ['probedAt', 'probed', 'notProbed']) expect(bundles[l].registryHoverCard[k], `${l}.${k}`).not.toBe((en as any).registryHoverCard[k])
    }
  })
})
