/**
 * V0685 85-LA1 (design 5.2; C1-C4, C10, C26): each live counter of the landing page, against a mocked source answer.
 * The events counter is the rule of ledgerEvents.ts (the store's per-type counts over the types whose policy row emits from the registry or the
 * TEG; total_events and skip_in_projection are never read; a stored type with no row is left out). Registries and services are counted from the
 * stack-health answer WITH its frames. Every slot is the dash until its source has answered, and digits in the reader's locale.
 * RED on the previous tip: the module did not exist; the page counted the operators alone ("4 federated registries" where eight stand) and
 * wrote the count as an English word inside every language.
 */
import { describe, expect, it } from 'vitest'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import es from '@/i18n/locales/es.json'
import fr from '@/i18n/locales/fr.json'
import ja from '@/i18n/locales/ja.json'
import ko from '@/i18n/locales/ko.json'
import pt from '@/i18n/locales/pt.json'
import ru from '@/i18n/locales/ru.json'
import zh from '@/i18n/locales/zh.json'
import {
  NOT_READ, feeRates, formatCount, formatPercent, landingNumbers, ledgerTypeCount, registriesLive, servicesUp, stackProbes, supplyDriftText,
} from './liveCounts'

const probe = (name: string, group: string, status = 'healthy') => ({ name, group, status, ms: 12 })
// stack health as EU answered it on 2026-12-12: four core services, four operators, three frames
const EU = {
  services: [
    probe('EU Registry', 'core'), probe('EU TEG', 'core'), probe('EU Event Store', 'core'), probe('EU OPA', 'core'),
    probe('amsterdam', 'operator'), probe('hochiminh', 'operator'), probe('lisbon', 'operator'), probe('shenzhen', 'operator'),
    probe('asia', 'frame'), probe('nila', 'frame'), probe('rosa', 'frame'),
  ],
}
const withProbe = (name: string, status: string) => ({ services: EU.services.map((p) => (p.name === name ? { ...p, status } : p)) })

describe('services up: every counted probe, the frames among them', () => {
  it('11 of 11 on the answer EU gave: the three frames count (they were dropped)', () => {
    expect(servicesUp(EU)).toEqual({ up: 11, total: 11 })
  })
  it('a probe that is down lowers the up count and not the total', () => {
    expect(servicesUp(withProbe('rosa', 'down'))).toEqual({ up: 10, total: 11 })
    expect(servicesUp(withProbe('EU TEG', 'down'))).toEqual({ up: 10, total: 11 })
  })
  it('a sandbox replica and a group the page does not count are left out', () => {
    const a = { services: [...EU.services, probe('Sandbox alpha', 'core'), probe('sbx-x', 'sandbox'), probe('x', 'other')] }
    expect(servicesUp(a)).toEqual({ up: 11, total: 11 })
    expect(stackProbes(a)).toHaveLength(11)
  })
  it('null until an answer with a counted probe: nothing, a non-answer or an empty list reads as not read', () => {
    for (const a of [null, undefined, 'x', 3, {}, { services: 'x' }, { services: [] }, { services: [{ group: 'other', name: 'x' }] }]) expect(servicesUp(a), JSON.stringify(a)).toBeNull()
  })
})

describe('registries live: this one and every frame and operator the answer has up', () => {
  it('eight on the answer EU gave (itself, three frames, four operators)', () => {
    expect(registriesLive(EU)).toBe(8)
  })
  it('a peer that is down is not counted; a core service that is down is not a registry', () => {
    expect(registriesLive(withProbe('rosa', 'down'))).toBe(7)
    expect(registriesLive(withProbe('lisbon', 'down'))).toBe(7)
    expect(registriesLive(withProbe('EU TEG', 'down'))).toBe(8)
  })
  it('a peer named twice (any case) counts once', () => {
    expect(registriesLive({ services: [probe('lisbon', 'operator'), probe('Lisbon', 'operator'), probe('rosa', 'frame')] })).toBe(3)
  })
  it('a registry with no peers is one registry', () => {
    expect(registriesLive({ services: [probe('x', 'core')] })).toBe(1)
  })
  it('null before the answer', () => {
    for (const a of [null, undefined, {}, { services: 'x' }]) expect(registriesLive(a), JSON.stringify(a)).toBeNull()
  })
})

describe('digits in the reader\'s locale, the dash for what was not read', () => {
  it('a count is grouped as the locale groups it', () => {
    expect(formatCount(1822160, 'en')).toBe('1,822,160')
    expect(formatCount(1822160, 'de')).toBe('1.822.160')
    expect(formatCount(8, 'de')).toBe('8')
  })
  it('anything that is not a finite number is the dash, 0 is a zero', () => {
    for (const v of [null, undefined, NaN, Infinity, '8', {}]) expect(formatCount(v, 'en'), String(v)).toBe(NOT_READ)
    expect(formatCount(0, 'en')).toBe('0')
  })
  it('a percent is the locale\'s (0,5 % in German), with one decimal at least', () => {
    expect(formatPercent(0.5, 'en')).toBe('0.5%')
    expect(formatPercent(5, 'en')).toBe('5.0%')
    expect(formatPercent(0.5, 'de').replace(/\s/g, ' ')).toBe('0,5 %')
    expect(formatPercent(null, 'en')).toBe(NOT_READ)
    expect(formatPercent('5', 'en')).toBe(NOT_READ)
  })
})

describe('supply drift: the delta the audit read', () => {
  it('reads 0.0 as "Δ 0.0" and a breach as its own number', () => {
    expect(supplyDriftText({ delta: 0.0, status: 'OK' }, 'en')).toBe('Δ 0.0')
    expect(supplyDriftText({ delta: 2.5, status: 'BREACH' }, 'en')).toBe('Δ 2.5')
    expect(supplyDriftText({ delta: -0.000001 }, 'en')).toBe('Δ -0.000001')
    expect(supplyDriftText({ delta: 0 }, 'de')).toBe('Δ 0,0')
  })
  it('the dash until the audit answered, or when it answered something else', () => {
    for (const a of [null, undefined, {}, { delta: null }, { delta: '0.0' }, { delta: NaN }, 'x']) expect(supplyDriftText(a, 'en'), JSON.stringify(a)).toBe(NOT_READ)
  })
})

describe('event types: the store\'s per-type list', () => {
  it('counts the types the store holds, null when it holds none or has not answered', () => {
    expect(ledgerTypeCount({ event_counts: { A: 1, B: 2, C: 0 } })).toBe(3)
    for (const s of [null, {}, { event_counts: {} }, { event_counts: [] }, { event_counts: 'x' }]) expect(ledgerTypeCount(s), JSON.stringify(s)).toBeNull()
  })
})

describe('the fee bounds are the frame\'s own card', () => {
  const card = (i: unknown) => ({ fees: { intra_registry: i } })
  it('base and ceiling in percent', () => {
    expect(feeRates(card({ base_rate_percent: 0.5, max_rate_percent: 5.0 }))).toEqual({ base: 0.5, max: 5 })
    expect(feeRates(card({ base_rate_percent: 0, max_rate_percent: 0 }))).toEqual({ base: 0, max: 0 })
  })
  it('a frame that sets other bounds states those', () => {
    expect(feeRates(card({ base_rate_percent: 0.2, max_rate_percent: 2 }))).toEqual({ base: 0.2, max: 2 })
  })
  it('null unless both are numbers and the ceiling is not below the base', () => {
    for (const i of [{}, { base_rate_percent: 0.5 }, { max_rate_percent: 5 }, { base_rate_percent: '0.5', max_rate_percent: 5 }, { base_rate_percent: 5, max_rate_percent: 0.5 }, { base_rate_percent: -1, max_rate_percent: 5 }, { base_rate_percent: NaN, max_rate_percent: 5 }, null]) {
      expect(feeRates(card(i)), JSON.stringify(i)).toBeNull()
    }
    for (const c of [null, undefined, {}, { fees: null }, { fees: {} }, 'x']) expect(feeRates(c), JSON.stringify(c)).toBeNull()
  })
})

describe('the hero\'s slots, from mocked sources', () => {
  // what EU's store and policy said on 2026-12-12 (shape only): 1,000 heartbeats and 300 transfers; a type with no policy row; a type no side emits
  const STATS = { total_events: 999999, unique_agents: 92, event_counts: { AgentHeartbeat: 1000, TokensTransferred: 300, NoRowType: 50, SnapshotOnly: 20 } }
  const POLICIES = { policies: [
    { event_type: 'AgentHeartbeat', emit_from_registry: true, emit_from_teg: false, skip_in_projection: true },
    { event_type: 'TokensTransferred', emit_from_registry: false, emit_from_teg: true, skip_in_projection: false },
    { event_type: 'SnapshotOnly', emit_from_registry: false, emit_from_teg: false, skip_in_projection: false },
  ] }
  const SUPPLY = { delta: 0.0, status: 'OK', checked_at: '2026-12-13T04:30:43Z' }
  const all = (loc = 'en') => landingNumbers({ stack: EU, stats: STATS, policies: POLICIES, supply: SUPPLY }, loc)

  it('every slot is the source\'s number', () => {
    expect(all()).toEqual({ servicesLive: '11/11', registries: '8', eventsOnLedger: '1,300', agents: '92', eventTypes: '4', supplyDrift: 'Δ 0.0' })
  })
  it('the events counter is the rule: emitting types only; total_events, skip_in_projection, a type with no row and a type no side emits do not count', () => {
    // 1000 (registry emits, though skip_in_projection) + 300 (the TEG emits) = 1300; not 999999, not 1370, not 1320
    expect(all().eventsOnLedger).toBe('1,300')
  })
  it('a German reader gets German digits and no English count word anywhere', () => {
    const n = all('de')
    expect(n.eventsOnLedger).toBe('1.300')
    expect(n.supplyDrift).toBe('Δ 0,0')
    for (const v of Object.values(n)) expect(v, v).not.toMatch(/[A-Za-z]/)
  })
  it('the hero lead\'s count slot takes the digits in every bundle: no English count word in a non-English line', () => {
    const bundles: Record<string, any> = { en, de, es, fr, ja, ko, pt, ru, zh }
    for (const [loc, b] of Object.entries(bundles)) {
      const lead = b.landingPage.hero.lead as string
      expect(lead, loc).toContain('{count}')
      const line = lead.replace('{count}', all(loc).registries)
      expect(line, loc).toContain('8')
      if (loc !== 'en') expect(line, loc).not.toMatch(/\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|sixteen|twenty)\b/i)
    }
  })
  it('each slot is the dash while its own source has not answered, and only that slot', () => {
    expect(landingNumbers({ stack: null, stats: STATS, policies: POLICIES, supply: SUPPLY })).toMatchObject({ servicesLive: NOT_READ, registries: NOT_READ, eventsOnLedger: '1,300', agents: '92', supplyDrift: 'Δ 0.0' })
    expect(landingNumbers({ stack: EU, stats: null, policies: POLICIES, supply: SUPPLY })).toMatchObject({ eventsOnLedger: NOT_READ, agents: NOT_READ, eventTypes: NOT_READ, servicesLive: '11/11', registries: '8' })
    expect(landingNumbers({ stack: EU, stats: STATS, policies: null, supply: SUPPLY })).toMatchObject({ eventsOnLedger: NOT_READ, agents: '92', eventTypes: '4' })
    expect(landingNumbers({ stack: EU, stats: STATS, policies: POLICIES, supply: null })).toMatchObject({ supplyDrift: NOT_READ, eventsOnLedger: '1,300' })
    const none = landingNumbers({ stack: null, stats: null, policies: null, supply: null })
    for (const v of Object.values(none)) expect(v).toBe(NOT_READ)
  })
  it('a store that answered and counts nothing the policy emits reads a zero, not the dash', () => {
    expect(landingNumbers({ stack: EU, stats: { event_counts: { Other: 5 } }, policies: POLICIES, supply: SUPPLY }).eventsOnLedger).toBe('0')
  })
})
