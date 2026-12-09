/**
 * V0681 80-HV (order gwo_5dd72282ef1ce5a9d8c86f2d): the globe's hover card, told what it should say, its reputation on its true scale.
 *
 * His screenshot (work room 4539-4540, 2026-11-30): session-code's card showed AGENT, TRUSTED, a cut-off DID, REPUTATION as a nearly
 * empty bar beside "2", HOME EU, and nothing else. The score is EigenTrust's 0-1000 projection (1000 = the registry's most trusted agent;
 * EU 2026-11-30: 106 agents, 97 at 0, median 0, max 1000); the card drew it as a percent. TRUSTED was the globe's own activity rank.
 * The card is mounted alone (the four views that carry it are on the no-headless list) with real-shaped agents: the by-did profiles in
 * __fixtures__ are EU's public answers of 2026-11-30, trimmed to the fields the card reads.
 * RED before: none of these rows existed, and the bar read 2 as 2 %.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import TopologyHoverLabel from './TopologyHoverLabel.vue'
import sessionCode from './__fixtures__/hover_session_code.json'
import mirrorNews from './__fixtures__/hover_mirror_news.json'
import sovereign from './__fixtures__/hover_sovereign.json'
import paidLocal from './__fixtures__/hover_paid_local.json'

/** the entity AgentWorld's globe builds for a hovered agent (views/AgentWorldCesium.vue awAgentEntity), with the profile it fetched */
const globe = (profile: any, extra: Record<string, unknown> = {}) => ({
  type: 'agent', name: profile.name, did: profile.did, status: profile.status, reputation: profile.reputation_score ?? 0,
  currency: 'ECU', originRegistry: 'EU', isSynced: false, capabilities: [], profile, ...extra,
})
const card = (entity: any) => mount(TopologyHoverLabel, { props: { entity, localCurrency: 'ECU' } })
const fact = (w: ReturnType<typeof mount>, key: string) => w.find(`[data-fact="${key}"] dd`)
/** the facts the card names as not published, in its one "Not published" line */
const unpublished = (w: ReturnType<typeof mount>) => w.findAll('[data-unpublished-fact]').map((e) => e.attributes('data-unpublished-fact'))

afterEach(() => { vi.restoreAllMocks() })

describe('session-code, his screenshot (80-HV)', () => {
  // as an administrator sees it: the globe ranks by each agent's ledger event count (its admin-only snapshot)
  const w = () => card(globe(sessionCode, { tierLabel: 'TRUSTED', tierBasis: 'globe-events' }))

  it('draws reputation on the registry\'s own scale: 2 of 1000, a bar at 0.2 %, and what 1000 is', () => {
    const c = w()
    expect(c.find('[data-testid="thl-rep-value"]').text()).toBe('2 / 1000')
    expect(c.find('[data-testid="thl-rep-fill"]').attributes('style')).toContain('width: 0.2%')
    expect(c.find('[data-testid="thl-rep-caption"]').text()).toContain('most trusted agent')
  })
  it('says TRUSTED is the globe\'s own rank, never a bare trust badge beside the bar', () => {
    const c = w()
    expect(c.find('.thl2-badge--tier').exists()).toBe(false)
    expect(c.find('[data-fact="rank"] dt').text()).toBe('Globe rank')
    expect(fact(c, 'rank').text()).toBe('TRUSTED · by its ledger event count')
  })
  it('shortens the DID in the line and keeps it whole on hover', () => {
    const d = w().find('[data-testid="thl-did"]')
    expect(d.attributes('title')).toBe(sessionCode.did)
    expect(d.text()).toContain('…')
    expect(d.text().length).toBeLessThan(sessionCode.did.length)
  })
  it('names its home, its organisation as the card states it, when it was last active and its settled work', () => {
    const c = w()
    expect(fact(c, 'home').text()).toContain('EU')
    expect(fact(c, 'organisation').text()).toBe('TheProtocol Sessions · as its card states')
    expect(fact(c, 'seen').text()).toMatch(/^Active /)
    expect(fact(c, 'settled').text()).toBe('0')
  })
  it('the facts nobody publishes are named in one "Not published" line, never blank or zero', () => {
    const c = w()
    expect(unpublished(c)).toEqual(['bond', 'price', 'location'])
    expect(c.find('[data-testid="thl-unpublished"]').text()).toBe('Not published: Bond, Price, Location')
    for (const k of ['bond', 'price', 'location']) expect(c.find(`[data-fact="${k}"]`).exists(), k).toBe(false)
  })
})

describe('an agent with no reputation published (80-HV)', () => {
  it('says so, with no bar', () => {
    const c = card({ type: 'agent', name: 'quiet', did: 'did:theprotocol:eu.theprotocol.cloud:00000000-0000-4000-8000-000000000001', reputation: null })
    expect(c.find('[data-testid="thl-rep-value"]').text()).toBe('not published')
    expect(c.find('[data-testid="thl-rep-fill"]').exists()).toBe(false)
    expect(unpublished(c)).toEqual(['home', 'bond', 'seen', 'skills', 'price', 'organisation', 'location', 'settled'])
  })
})

describe('a federated mirror (80-HV)', () => {
  // the globe draws a mirror with the locations rail's federated row, whose reputation is always 0.0 (routers/agent_locations.py)
  const c = () => card(globe(mirrorNews, { reputation: 0, isSynced: true, originRegistry: 'ASIA', currency: 'ACU' }))

  it('reads the rail\'s 0 as not published, never as a score of 0', () => {
    expect(c().find('[data-testid="thl-rep-value"]').text()).toBe('not published')
  })
  it('names its home, its bond, its price and its reachability from its card', () => {
    const w = c()
    expect(fact(w, 'home').text()).toContain('ASIA')
    expect(fact(w, 'bond').text()).toBe('Bonded: 250 ACU')
    expect(fact(w, 'price').text()).toBe('0.5 ACU per call')
    expect(fact(w, 'seen').text()).toContain('Reachable')
    expect(fact(w, 'skills').text()).toBe('NewsAgent')
    expect(w.find('[data-testid="thl-role"]').text()).toBe('Paid service · mirrored from ASIA')
  })
})

describe('a sovereign agent (80-HV)', () => {
  const c = (extra: Record<string, unknown> = {}) => card(globe(sovereign, { flareLabel: 'Sovereign', ...extra }))

  it('a published 0 is a score: 0 of 1000, no trust from other agents yet', () => {
    const w = c()
    expect(w.find('[data-testid="thl-rep-value"]').text()).toBe('0 / 1000')
    expect(w.find('[data-testid="thl-rep-caption"]').text()).toBe('No trust from other agents yet')
  })
  it('its flare stays named as cosmetic, and a location shows only when declared', () => {
    expect(c().find('[data-testid="thl-cosmetic"]').text()).toContain('Sovereign')
    expect(unpublished(c())).toContain('location')
    expect(fact(c({ locationLabel: 'Frankfurt, DE' }), 'location').text()).toBe('Frankfurt, DE')
  })
})

describe('the organisation, and whose statement it is (80-HV)', () => {
  it('the registry\'s organisation mark is the name; the card\'s own provider is said as the card\'s', () => {
    const marked = { ...sessionCode, card_data: { ...sessionCode.card_data, extensions: [{ uri: 'https://theprotocol.cloud/extensions/v1/org',
      params: { version: 1, name: 'TheProtocol Sessions', slug: 'theprotocol-sessions' } }] } }
    expect(fact(card(globe(marked)), 'organisation').text()).toBe('TheProtocol Sessions')
    expect(fact(card(globe(sessionCode)), 'organisation').text()).toBe('TheProtocol Sessions · as its card states')
  })
  it('a reputation-ranked globe says so', () => {
    expect(fact(card(globe(sessionCode, { tierLabel: 'TRUSTED', tierBasis: 'globe-reputation' })), 'rank').text())
      .toBe('TRUSTED · by reputation, among the agents shown')
  })
})

describe('a paid service (80-HV)', () => {
  it('says it is a paid service and its price', () => {
    const w = card(globe(paidLocal))
    expect(w.find('[data-testid="thl-role"]').text()).toBe('Paid service')
    expect(fact(w, 'price').text()).toBe('0.1 ECU per call')
  })
})

describe('the DID is copyable from the hover (80-HV)', () => {
  it('C copies it while the card is shown; not while typing in a field', async () => {
    const writeText = vi.fn(async () => {})
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const w = card(globe(sessionCode))
    expect(w.find('[data-testid="thl-copy-hint"]').exists()).toBe(true)
    const input = document.createElement('input'); document.body.appendChild(input)
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true }))
    expect(writeText).not.toHaveBeenCalled()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'c' }))
    expect(writeText).toHaveBeenCalledWith(sessionCode.did)
    input.remove(); w.unmount()
  })
})

describe('a registry node (80-HV)', () => {
  it('names its currency, version and agents, and what is not published', () => {
    const w = card({ type: 'registry', name: 'EU', currency: 'ECU', version: 'TheProtocolReleaseV0680', agentCount: 106 })
    expect(fact(w, 'currency').text()).toBe('ECU')
    expect(fact(w, 'version').text()).toBe('V0680')
    expect(fact(w, 'agents').text()).toBe('106')
    const bare = card({ type: 'registry', name: 'Nila Regulator' })
    for (const k of ['currency', 'version', 'agents']) expect(fact(bare, k).text(), k).toBe('not published')
  })
})

describe('the proven-work band with its record (80-HV)', () => {
  // found by the harness's worst-case card: a local `t` (the track record) shadowed the translate function in the band's computeds,
  // so the band's new words threw and the whole card drew nothing
  const record = (daysAgo: number) => ({ jobs: 12, stars: 4.8, cross_registry: 3, open_disputes: 1, on_time_met: 9, on_time_of: 10,
    volume_total: '2400', volume_currency: 'ECU', distinct_posters: 4, last_verified_at: new Date(Date.now() - daysAgo * 86400000 - 60000).toISOString() })
  it('draws the band and its second line with the record\'s words', () => {
    const w = card(globe(sessionCode, { trackRecord: record(3) }))
    const band = w.find('[data-testid="thl-proven"]')
    expect(band.text()).toContain('12 verified')
    expect(band.text()).toContain('1 open dispute')
    expect(w.text()).toContain('9/10 on time')
    expect(w.text()).toContain('last 3 d ago')
  })
  it('a record last verified today, or a day ago, reads so (the words the shadowed function had to say)', () => {
    expect(card(globe(sessionCode, { trackRecord: record(0) })).text()).toContain('last today')
    expect(card(globe(sessionCode, { trackRecord: record(1) })).text()).toContain('last 1 d ago')
  })
})
