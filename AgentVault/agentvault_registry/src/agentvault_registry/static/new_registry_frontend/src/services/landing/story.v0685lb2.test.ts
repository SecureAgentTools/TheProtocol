import { describe, expect, it } from 'vitest'
import en from '@/i18n/locales/en.json'
import {
  agentsOnLedger, checkedAgo, formatDrift, frameStage, latestReleaseLine, registriesLive, runYourOwnDoors, serviceCounts,
  statSlotValues, supplyDrift, utcClock, verifyLinks,
} from './story'

// V0685 85-LB2: sections 1, 2 and 7 of the story landing page on live sources: the pure parts. Every value comes from
// a public answer of the frame serving the page, and one that has not answered is null (the page shows a dash). RED on
// 43a92ea8f: none of these existed.

const svc = (publicUrl: string | null, status = 'healthy') => ({ name: 'x', status, group: 'frame', tier: 'federation', publicUrl })

describe('registries live (V0685 85-LB2)', () => {
  it('the frame serving the page plus each published peer the stack health has up', () => {
    const cfg = { peers: [
      { key: 'asia', public_url: 'https://asia.theprotocol.cloud' },
      { key: 'rosa', public_url: 'https://rosa.theprotocol.cloud' },
      { key: 'lisbon', public_url: 'https://lisbon.op.theprotocol.cloud/' },
      { key: 'nameless', public_url: '' },
    ] }
    const health = { services: [
      svc('https://ASIA.theprotocol.cloud'),
      svc('https://rosa.theprotocol.cloud', 'down'),
      svc('https://lisbon.op.theprotocol.cloud'),
      svc(null),
    ] }
    expect(registriesLive(cfg, health)).toBe(3)
  })

  it('a peer the stack health does not list is not counted', () => {
    expect(registriesLive({ peers: [{ public_url: 'https://nila.theprotocol.cloud' }] }, { services: [svc('https://eu.theprotocol.cloud')] })).toBe(1)
  })

  it('a peer published twice counts once', () => {
    const cfg = { peers: [{ key: 'op-old', public_url: 'https://op.theprotocol.cloud' }, { key: 'op-new', public_url: 'https://op.theprotocol.cloud' }] }
    expect(registriesLive(cfg, { services: [svc('https://op.theprotocol.cloud')] })).toBe(2)
  })

  it('the frame alone where it publishes no peers', () => {
    expect(registriesLive({ peers: [] }, { services: [] })).toBe(1)
  })

  it('null until both the registry-config and the stack health have answered', () => {
    expect(registriesLive({}, { services: [] })).toBeNull()
    expect(registriesLive({ peers: [] }, null)).toBeNull()
    expect(registriesLive({ peers: [] }, { healthy: 3, total: 3 })).toBeNull()
  })
})

describe('the hero sources (V0685 85-LB2)', () => {
  it("agents on the ledger: the event store's unique_agents", () => {
    expect(agentsOnLedger({ unique_agents: 92, total_events: 5 })).toBe(92)
    expect(agentsOnLedger({ total_events: 5 })).toBeNull()
    expect(agentsOnLedger({ unique_agents: '92' })).toBeNull()
    expect(agentsOnLedger({ unique_agents: -1 })).toBeNull()
    expect(agentsOnLedger(null)).toBeNull()
  })

  it("supply drift: the supply invariant's delta and when it was checked", () => {
    expect(supplyDrift({ delta: 0, status: 'OK', checked_at: '2026-12-13T02:49:12Z' })).toEqual({ delta: 0, checkedAt: '2026-12-13T02:49:12Z' })
    expect(supplyDrift({ delta: 0.5 })).toEqual({ delta: 0.5, checkedAt: null })
    expect(supplyDrift({ delta: '0', checked_at: '2026-12-13T02:49:12Z' })).toBeNull()
    expect(supplyDrift({ status: 'OK' })).toBeNull()
    expect(supplyDrift(null)).toBeNull()
  })

  it('the status line counts what its verdict reads: the scored services', () => {
    expect(serviceCounts({ healthy: 12, total: 13, scored_healthy: 10, scored_total: 11 })).toEqual({ up: 10, total: 11 })
    expect(serviceCounts({ healthy: 4, total: 4 })).toEqual({ up: 4, total: 4 })
    expect(serviceCounts({ services: [] })).toBeNull()
    expect(serviceCounts(null)).toBeNull()
  })
})

describe('the stat slots (V0685 85-LB2)', () => {
  const read = { registries: 8, agents: 1_843_354, events: 326_514, drift: { delta: 0, checkedAt: '2026-12-13T02:49:12Z' } }

  it("each slot shows its source's value as digits in the reader's locale", () => {
    expect(statSlotValues(read, 'en', '–')).toEqual({ registries: '8', agents: '1,843,354', events: '326,514' })
    expect(statSlotValues(read, 'de', '–')).toEqual({ registries: '8', agents: '1.843.354', events: '326.514' })
  })

  it('a slot whose source has not answered shows the dash, the others their values', () => {
    expect(statSlotValues({ registries: null, agents: null, events: null, drift: null }, 'en', '–'))
      .toEqual({ registries: '–', agents: '–', events: '–' })
    expect(statSlotValues({ ...read, events: null }, 'en', '–').events).toBe('–')
    expect(statSlotValues({ ...read, events: null }, 'en', '–').agents).toBe('1,843,354')
  })

  it('a small drift is not rounded away', () => {
    expect(formatDrift(0.000002, 'en')).toBe('0.000002')
    expect(formatDrift(2, 'en')).toBe('2.0')
  })
})

describe('the times the page states (V0685 85-LB2)', () => {
  it("when the supply was checked, as HH:MM in UTC, whatever the reader's own time zone", () => {
    const zone = process.env.TZ
    try {
      for (const tz of ['UTC', 'Asia/Tokyo', 'America/New_York']) {
        process.env.TZ = tz
        expect(utcClock('2026-12-13T22:49:31Z', 'en')).toBe('22:49')
        expect(utcClock('2026-12-13T23:49:31+01:00', 'en')).toBe('22:49')
        expect(utcClock('2026-12-13T00:05:00Z', 'en')).toBe('00:05')
      }
    } finally {
      if (zone === undefined) delete process.env.TZ
      else process.env.TZ = zone
    }
    expect(utcClock(null, 'en')).toBeNull()
    expect(utcClock('not a time', 'en')).toBeNull()
  })

  it('how long ago the stack health answered: seconds under a minute, minutes after', () => {
    const at = 1_000_000
    expect(checkedAgo(at, at + 12_400)).toEqual({ n: 12, unit: 's' })
    expect(checkedAgo(at, at + 59_999)).toEqual({ n: 59, unit: 's' })
    expect(checkedAgo(at, at + 60_000)).toEqual({ n: 1, unit: 'min' })
    expect(checkedAgo(at, at + 185_000)).toEqual({ n: 3, unit: 'min' })
    expect(checkedAgo(at, at - 5_000)).toEqual({ n: 0, unit: 's' })
    expect(checkedAgo(null, at)).toBeNull()
  })
})

describe('the latest release line (V0685 85-LB2)', () => {
  const news = { version: 'V0684', items: [{ title: 'Work rooms' }, { title: 'Second' }] }

  it("the card's release, with the notes' first line when the notes' newest release is that release", () => {
    expect(latestReleaseLine('V0684', news)).toEqual({ release: 'V0684', title: 'Work rooms' })
  })

  it("the release alone when the notes' newest release is another, or the notes are unread or empty", () => {
    expect(latestReleaseLine('V0685', news)).toEqual({ release: 'V0685', title: null })
    expect(latestReleaseLine('V0684', null)).toEqual({ release: 'V0684', title: null })
    expect(latestReleaseLine('V0684', { version: 'V0684', items: [] })).toEqual({ release: 'V0684', title: null })
  })

  it('no line until the card has been read', () => {
    expect(latestReleaseLine(null, news)).toBeNull()
  })
})

describe('verify it yourself (V0685 85-LB2)', () => {
  it("the frame's own public reads: the supply invariant, the signed card, the proof circuits; the track record on /explore", () => {
    expect(verifyLinks('https://eu.theprotocol.cloud/').map((l) => [l.id, l.href ?? l.to])).toEqual([
      ['supply', 'https://eu.theprotocol.cloud/api/v1/public/supply-invariant'],
      ['card', 'https://eu.theprotocol.cloud/.well-known/registry-card.json'],
      ['circuits', 'https://eu.theprotocol.cloud/api/v1/circuits/'],
      ['track', '/explore'],
    ])
  })
})

describe('run your own: the doors this frame offers (V0685 85-LB2)', () => {
  const ids = (cfg: Parameters<typeof runYourOwnDoors>[0]) => runYourOwnDoors(cfg).map((d) => [d.id, d.to])
  it.each([
    [{ is_federated_operator: false, frame_kit_enabled: true }, [['operator', '/operator?tab=cloud'], ['frame', '/frame-commander']]],
    [{ is_federated_operator: false, frame_kit_enabled: false }, [['operator', '/operator?tab=cloud']]],
    [{ is_federated_operator: false }, [['operator', '/operator?tab=cloud']]],
    [{ is_federated_operator: true, frame_kit_enabled: true }, [['frame', '/frame-commander']]],
    [{ is_federated_operator: true, frame_kit_enabled: false }, []],
    [{}, []],
    [null, []],
  ])('%j -> %j', (cfg, want) => {
    expect(ids(cfg)).toEqual(want)
  })
})

describe('the stage the frame states (V0685 85-LB2)', () => {
  it('production or sandbox, nothing for any other word', () => {
    expect(frameStage({ environment: ' Production ' })).toBe('production')
    expect(frameStage({ environment: 'sandbox' })).toBe('sandbox')
    expect(frameStage({ environment: 'staging' })).toBeNull()
    expect(frameStage({})).toBeNull()
    expect(frameStage(null)).toBeNull()
  })
})

describe('the English strings (V0685 85-LB2)', () => {
  const get = (key: string): unknown => key.split('.').reduce<any>((o, k) => (o == null ? o : o[k]), en)

  it('each link and door reads the same English from the bundle as its fallback', () => {
    const doors = runYourOwnDoors({ is_federated_operator: false, frame_kit_enabled: true })
    expect(doors).toHaveLength(2)
    for (const v of verifyLinks('')) expect(get(v.labelKey)).toBe(v.fallback)
    for (const d of doors) {
      expect(get(d.labelKey)).toBe(d.fallback)
      expect(get(d.noteKey)).toBe(d.note)
    }
  })

  it.each([
    ['landingStory.stats.checked', 'checked {time} UTC'],
    ['landingStory.status.wait', 'Reading the services'],
    ['landingStory.status.up', 'All {total} services up'],
    ['landingStory.status.partial', '{up} of {total} services up'],
    ['landingStory.status.checkedSeconds', 'checked {n} s ago'],
    ['landingStory.status.checkedMinutes', 'checked {n} min ago'],
    ['landingStory.release.label', 'Latest release'],
    ['landingStory.release.notes', 'Release notes'],
    ['landingStory.verify.label', 'Verify it yourself'],
    ['landingStory.s7.active', 'Active development'],
  ])('%s', (key, text) => {
    expect(get(key)).toBe(text)
  })
})
