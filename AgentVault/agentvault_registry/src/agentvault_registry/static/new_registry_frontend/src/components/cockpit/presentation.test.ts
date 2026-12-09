/**
 * §SHOWN P0.14b — the presentation hash must be STABLE, or it must not exist.
 *
 * The plan makes this a 🔴 gate before P3 builds on it, for a good reason: a hash
 * that flaps trains everyone to ignore the mismatch that matters, which is strictly
 * worse than having no hash at all. So the properties are asserted BOTH ways —
 * identical inputs must agree, and each thing that SHOULD change it must change it.
 * A determinism test with no sensitivity test would pass for a function that
 * returns a constant.
 */
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createHash } from 'node:crypto'
import {
  buildPresentation, canonicalPresentation, presentationHash, RENDER_VERSION,
} from './presentation'

const t = (_k: string, fb: string) => fb
const V2 = {
  schema: 'facts.v2', verb: 'contracts.engage', action_ref: 'inv-8841',
  mandate_id: 'lm_abc', agent_did: 'did:theprotocol:aaa',
  amount: '42.50', currency: 'BVT', counterparty_did: 'did:theprotocol:acme',
  counterparty_home_registry: null, auto_stepped_up: true, action_type: 'contracts.engage',
}

describe('presentation hash', () => {
  it('is deterministic across repeated builds of the same facts', async () => {
    const a = await presentationHash(buildPresentation(V2, t), 'en')
    const b = await presentationHash(buildPresentation({ ...V2 }, t), 'en')
    expect(a).toBeTruthy()
    expect(a).toBe(b)
  })

  it('does NOT depend on key order in the facts object', async () => {
    const reversed = Object.fromEntries(Object.entries(V2).reverse())
    expect(await presentationHash(buildPresentation(reversed, t), 'en'))
      .toBe(await presentationHash(buildPresentation(V2, t), 'en'))
  })

  it('CHANGES when the unit changes — the §FOREIGNACT case this exists for', async () => {
    const avt = { ...V2, currency: 'AVT' }
    expect(await presentationHash(buildPresentation(avt, t), 'en'))
      .not.toBe(await presentationHash(buildPresentation(V2, t), 'en'))
  })

  it('shows the hand that acts for the agent, and CHANGES when the hand changes (V0683 83-DZ)', async () => {
    const byHand = { ...V2, acting_hand_did: 'did:theprotocol:hand-1' }
    const line = buildPresentation(byHand, t).find(l => l.key === 'hand')
    expect(line).toEqual({ key: 'hand', label: 'Through its hand', value: 'did:theprotocol:hand-1' })
    expect(buildPresentation(V2, t).some(l => l.key === 'hand')).toBe(false)
    const other = { ...V2, acting_hand_did: 'did:theprotocol:hand-2' }
    expect(await presentationHash(buildPresentation(other, t), 'en'))
      .not.toBe(await presentationHash(buildPresentation(byHand, t), 'en'))
  })

  it('CHANGES when the counterparty changes', async () => {
    const other = { ...V2, counterparty_did: 'did:theprotocol:someone-else' }
    expect(await presentationHash(buildPresentation(other, t), 'en'))
      .not.toBe(await presentationHash(buildPresentation(V2, t), 'en'))
  })

  it('CHANGES when the amount loses a significant zero', async () => {
    const rounded = { ...V2, amount: '42.5' }
    expect(await presentationHash(buildPresentation(rounded, t), 'en'))
      .not.toBe(await presentationHash(buildPresentation(V2, t), 'en'))
  })

  it('CHANGES with the locale, because the words on the screen changed', async () => {
    const lines = buildPresentation(V2, t)
    expect(await presentationHash(lines, 'de')).not.toBe(await presentationHash(lines, 'en'))
  })

  it('CHANGES when a translated LABEL changes, not just a value', async () => {
    const de = (_k: string, fb: string) => (fb === 'Amount' ? 'Betrag' : fb)
    expect(await presentationHash(buildPresentation(V2, de), 'de'))
      .not.toBe(await presentationHash(buildPresentation(V2, t), 'de'))
  })

  it('renders a unitless legacy amount as "unit unrecorded", and hashes that', async () => {
    const legacy = { action_type: 'contracts.engage', amount: '7.25', mandate_id: 'lm_x' }
    const lines = buildPresentation(legacy, t)
    const amt = lines.find(l => l.key === 'amount')
    expect(amt?.value).toBe('7.25 unit unrecorded')
    expect(await presentationHash(lines, 'en')).toBeTruthy()
  })

  it('distinguishes "no counterparty at this stage" from a missing key', async () => {
    const declared = buildPresentation({ ...V2, counterparty_did: null }, t)
    const { counterparty_did: _drop, ...absent } = V2
    expect(declared.some(l => l.key === 'counterparty')).toBe(true)
    expect(buildPresentation(absent, t).some(l => l.key === 'counterparty')).toBe(false)
  })

  it('cannot be forged by a value that impersonates a line boundary', async () => {
    // Without control-character separators, a counterparty containing the delimiter
    // could make two different presentations canonicalise identically.
    const sneaky = { ...V2, counterparty_did: `x,Amount,999999 AVT` }
    const c1 = canonicalPresentation(buildPresentation(sneaky, t), 'en')
    const c2 = canonicalPresentation(buildPresentation(V2, t), 'en')
    expect(c1).not.toBe(c2)
    expect(c1.includes(String.fromCharCode(31))).toBe(true)
  })

  it('returns null rather than a fake hash when the platform cannot compute one', async () => {
    const real = globalThis.crypto
    try {
      Object.defineProperty(globalThis, 'crypto', { value: undefined, configurable: true })
      expect(await presentationHash(buildPresentation(V2, t), 'en')).toBeNull()
    } finally {
      Object.defineProperty(globalThis, 'crypto', { value: real, configurable: true })
    }
  })

  it('declares a render version, so a template change is not read as a mismatch', () => {
    expect(RENDER_VERSION).toMatch(/^cockpit-decision\/\d+$/)
  })

  // A change to any of these lists is a change to what a human is shown: move RENDER_VERSION with it and pin the new
  // pair here, so two screens that showed different lines are never read as one showing something else.
  it('moves its render version with the set of lines (V0683 83-DZ: the hand line is /3)', () => {
    const keys = (f: Record<string, any>) => buildPresentation(f, t).map(l => l.key)
    const money = { verb: 'contracts.engage', amount: '1', currency: 'ECU', counterparty_did: 'did:theprotocol:cp',
                    counterparty_home_registry: 'eu.example', action_ref: 'ref-1', agent_did: 'did:theprotocol:a',
                    acting_hand_did: 'did:theprotocol:h', mandate_id: 'lm-1' }
    const chat = { action: 'chat.approval', decision: 'approve', titles: ['a'], artifact_sha256: ['ab'], production_impact: true }
    const vote = { kind: 'governance.vote', proposal_id: 1, proposal_title: 'p', choice: 'for', season_id: 1,
                   total_points: 3, weight: '2', registry: 'eu.example' }
    expect({ version: RENDER_VERSION, money: keys(money), chat: keys(chat), vote: keys(vote) }).toEqual({
      version: 'cockpit-decision/3',
      money: ['verb', 'amount', 'counterparty', 'counterparty_home', 'action_ref', 'agent', 'hand', 'mandate'],
      chat: ['verb', 'decision', 'requests', 'artifacts', 'production'],
      vote: ['proposal', 'choice', 'season', 'points', 'weight', 'registry'],
    })
  })

  it("moves its render version with the words of its lines in every bundle (each line's label is hashed)", () => {
    // every word the renderer puts on a line, read off its own t() calls, as each bundle and the fallback say it
    const src = readFileSync(resolve(__dirname, 'presentation.ts'), 'utf8')
    const start = src.indexOf('export function buildPresentation')
    const end = src.indexOf('\nexport ', start + 1)
    const body = src.slice(start, end === -1 ? undefined : end)
    const keys = [...body.matchAll(/t\('(cockpit\.[A-Za-z.]+)',\s*'([^']*)'\)/g)].map(m => [m[1], m[2]] as const)
    expect(keys.length).toBe(25)
    // every t( call of the renderer is read: one written another way would otherwise drop out of the pin unseen
    expect(keys.length).toBe((body.match(/\bt\(/g) ?? []).length)
    const at = (o: any, path: string) => path.split('.').reduce((v, k) => (v == null ? v : v[k]), o)
    const words: Record<string, Record<string, string>> = { fallback: Object.fromEntries(keys) }
    for (const loc of ['en', 'de', 'es', 'fr', 'pt', 'ru', 'ja', 'ko', 'zh']) {
      const b = JSON.parse(readFileSync(resolve(__dirname, `../../i18n/locales/${loc}.json`), 'utf8'))
      words[loc] = Object.fromEntries(keys.map(([k]) => [k, String(at(b, k) ?? '')]))
    }
    const digest = createHash('sha256').update(JSON.stringify(words)).digest('hex')
    // a changed word, in any bundle, needs a new RENDER_VERSION with this pin: within one version, a phone on the old
    // bundle and a desk on the new one would otherwise hash the same facts differently
    expect({ version: RENDER_VERSION, words: digest }).toEqual({
      version: 'cockpit-decision/3', words: 'd92b5e93abf26584f404e50ebbaf1bb5f83495368ee265a3149fce23a3c81cd7' })
  })
})

/**
 * §MEMBERSHIP (2026-10-02) — a member's binding vote and commons ballot are signed on the phone, so the phone must
 * show what they decide, and the hash must move when what they decide moves. A money decision is untouched.
 */
describe('membership decisions', () => {
  const VOTE = {
    action: 'Cast a governance vote', kind: 'governance.vote', registry: 'Sandbox Alpha',
    proposal_id: 7, proposal_title: 'Lower the transfer fee', choice: 'for', weight: '1.37',
  }
  const BALLOT = { action: 'Cast a commons ballot', kind: 'commons.ballot', registry: 'Sandbox Alpha', season_id: 3,
    season_title: 'Autumn', total_points: 100, submissions: 2, allocation_digest: 'ab12' }

  it('a vote shows its action, proposal, choice, weight and registry, in that order', () => {
    const lines = buildPresentation(VOTE, t)
    expect(lines.map(l => [l.key, l.value])).toEqual([
      ['verb', 'Cast a governance vote'], ['proposal', '#7 Lower the transfer fee'], ['choice', 'For'],
      ['weight', '1.37'], ['registry', 'Sandbox Alpha'],
    ])
  })

  it('a ballot shows its season (number and title, as the server sends them) and the points given', () => {
    const lines = buildPresentation(BALLOT, t)
    expect(lines.map(l => [l.key, l.value])).toEqual([
      ['verb', 'Cast a commons ballot'], ['season', '#3 Autumn'], ['points', '100'], ['registry', 'Sandbox Alpha'],
    ])
    expect(buildPresentation({ ...BALLOT, season_title: '' }, t).find(l => l.key === 'season')?.value).toBe('#3')
  })

  it('CHANGES when the choice or the points change', async () => {
    const a = await presentationHash(buildPresentation(VOTE, t), 'en')
    const b = await presentationHash(buildPresentation({ ...VOTE, choice: 'against' }, t), 'en')
    expect(a).not.toBe(b)
    const c = await presentationHash(buildPresentation(BALLOT, t), 'en')
    const d = await presentationHash(buildPresentation({ ...BALLOT, total_points: 60 }, t), 'en')
    expect(c).not.toBe(d)
  })

  it('control: a money decision renders exactly the lines it had before, even with a stray "registry" key', () => {
    const before = buildPresentation(V2, t)
    const after = buildPresentation({ ...V2, registry: 'Sandbox Alpha', weight: '9', choice: 'for' }, t)
    expect(after).toEqual(before)
  })
})
