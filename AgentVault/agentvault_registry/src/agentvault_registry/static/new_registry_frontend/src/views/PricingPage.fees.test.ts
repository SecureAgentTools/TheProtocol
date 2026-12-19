/**
 * 87-PF (V0687): the pricing page says which fees exist, as the docs and the registry's signed card have them. Four sentences did not match:
 * the title ("The only fees that exist": the Guild keeps a share of an accepted bounty, AGORA charges for a listing and on each trade), the
 * transfer fee (the rate follows how much somebody moves within an hour, not how often), the cross-registry fee (it is for registries with
 * the same unit) and the L2 card (inside one registry the caller pays the fee on top, the agent gets its full price). Two rows are new: the
 * exchange fee (a transfer that changes units; docs 05) and Guild and AGORA. No number is typed: the four figures come from the card, a
 * figure the card does not carry is left out of its sentence (never shown as 0%), and without a card no row shows one.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({
    t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k),
    tp: (_k: string, fb: string, p: Record<string, string>) => fb.replace(/\{(\w+)\}/g, (_m, n) => p[n] ?? ''),
  }),
}))

import PricingPage from './PricingPage.vue'
import viewSource from './PricingPage.vue?raw'

// numbers no default of the page carries, so a figure typed into the page could not pass for one read from the card
const CARD = { fees: { intra_registry: { base_rate_percent: 0.37, max_rate_percent: 6.25 }, cross_registry: { base_rate_percent: 0.41 }, fx: { fee_pct: 0.73, fee_split: { pool_retained_pct: 100 } } } }
const withFees = (fees: Record<string, unknown>) => ({ fees: { ...CARD.fees, ...fees } })
const without = (...keys: string[]) => ({ fees: Object.fromEntries(Object.entries(CARD.fees).filter(([k]) => !keys.includes(k))) })

type Answer = unknown | 'down' | 'refused' | 'not-json'
async function page(card: Answer) {
  vi.stubGlobal('fetch', vi.fn(async () => {
    if (card === 'down') throw new Error('network down')
    if (card === 'refused') return { ok: false, json: async () => ({}) }
    if (card === 'not-json') return { ok: true, json: async () => { throw new SyntaxError('Unexpected token <') } }
    return { ok: true, json: async () => card }
  }))
  const w = mount(PricingPage, { global: { stubs: { 'router-link': { template: '<a><slot /></a>' } } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const rows = (w: Awaited<ReturnType<typeof page>>) => new Map(w.findAll('.gs-layer').map((l) => [l.find('.gs-layer-title').text(), l.find('.gs-layer-text').text()]))
const l2 = (w: Awaited<ReturnType<typeof page>>) => w.findAll('.gs-own-card').find((c) => c.find('.gs-own-title').text() === 'L2: Build and get paid')?.find('.gs-own-desc').text()

const TRANSFER = 'Transfer fee'
const XREG = 'Cross-registry fee'
const FX = 'Exchange fee'
const GUILD = 'Guild and AGORA'
const SERVICES = 'Service prices'

const SENTENCES = {
  transfer: '0.37% on top of each transfer inside a registry. Whoever moves far more than others within an hour pays more, at most 6.25%. It goes to the registry’s own fee account.',
  xreg: '0.41% of a transfer between registries with the same unit. It goes to the registry that receives the transfer.',
  fx: '0.73% when a transfer changes units, for example between EU and ASIA. It stays with the frame that receives the transfer.',
  guild: 'Guild (paid tasks): a share of the bounty, once the work is accepted; the task shows the rate. AGORA (the market for organization points): a fee for a listing and a fee on each trade.',
  l2: 'Deploy service agents with the SDK on existing registries and set a price per call. You receive your price. Only if the caller is on another registry does a small transfer fee come out of it.',
}

afterEach(() => { vi.unstubAllGlobals() })

describe('the pricing page says which fees exist', () => {
  it('the part is titled "The fees": the Guild and AGORA charge too, so these are not the only ones', async () => {
    const w = await page(CARD)
    const heads = w.findAll('.gs-h2').map((h) => h.text())
    expect(heads).toContain('The fees')
    expect(heads, 'the old title is still there').not.toContain('The only fees that exist')
  })

  it('transfer fee: the rate follows how much somebody moves within an hour, and the numbers are the card\'s', async () => {
    expect(rows(await page(CARD)).get(TRANSFER)).toBe(SENTENCES.transfer)
  })

  it('cross-registry fee: it is for registries with the same unit, and goes to the registry that receives', async () => {
    expect(rows(await page(CARD)).get(XREG)).toBe(SENTENCES.xreg)
  })

  it('exchange fee: its own row, for a transfer that changes units, with the card\'s figure', async () => {
    expect(rows(await page(CARD)).get(FX)).toBe(SENTENCES.fx)
  })

  it('Guild and AGORA: its own row, a share of the accepted bounty, and a fee for a listing and on each trade', async () => {
    expect(rows(await page(CARD)).get(GUILD)).toBe(SENTENCES.guild)
  })

  it('L2: inside one registry the agent gets its price, and only a caller on another registry brings a transfer fee out of it', async () => {
    const w = await page(CARD)
    expect(l2(w)).toBe(SENTENCES.l2)
    expect(l2(w), 'the old sentence is still there').not.toMatch(/less the fees the frame and the operator publish|takes no share/)
  })

  it('the rows run transfer, cross-registry, exchange, Guild and AGORA, and the service prices come last', async () => {
    const w = await page(CARD)
    expect([...rows(w).keys()]).toEqual([TRANSFER, XREG, FX, GUILD, SERVICES])
    expect(w.findAll('.gs-layer-num').map((n) => n.text())).toEqual(['1', '2', '3', '4', '5'])
    expect(rows(w).get(SERVICES), 'the service prices row changed').toMatch(/^Agents set their own per-call prices\./)
  })

  it('numbers are shown as the card has them, whatever they are', async () => {
    const t = rows(await page(withFees({ intra_registry: { base_rate_percent: 0.5, max_rate_percent: 5 }, cross_registry: { base_rate_percent: 0.5 }, fx: { fee_pct: 0.5 } })))
    expect(t.get(TRANSFER)).toMatch(/^0\.5% on top of each transfer .* at most 5%\./)
    expect(t.get(XREG)).toMatch(/^0\.5% of a transfer between registries with the same unit\./)
    expect(t.get(FX)).toMatch(/^0\.5% when a transfer changes units/)
    const u = rows(await page(withFees({ intra_registry: { base_rate_percent: 1.234, max_rate_percent: 12 }, fx: { fee_pct: 0.125 } })))
    expect(u.get(TRANSFER)).toMatch(/^1\.23% on top .* at most 12%\./)
    expect(u.get(FX)).toMatch(/^0\.13% when|^0\.12% when/)
  })

  it('a card without an exchange fee: that row reads without a number and the other rows keep theirs', async () => {
    const t = rows(await page(without('fx')))
    expect(t.get(FX)).toMatch(/^A fee when a transfer changes units, for example between EU and ASIA\./)
    expect(t.get(FX), 'a number in a sentence the card gave none for').not.toMatch(/\d|%/)
    expect(t.get(TRANSFER)).toBe(SENTENCES.transfer)
    expect(t.get(XREG)).toBe(SENTENCES.xreg)
  })

  it('a card that carries an exchange block with no figure reads the same way', async () => {
    const t = rows(await page(withFees({ fx: { fee_split: { pool_retained_pct: 100 } } })))
    expect(t.get(FX)).toMatch(/^A fee when a transfer changes units/)
    expect(t.get(FX)).not.toMatch(/\d|%/)
  })

  it('a registry with no exchange booth (its card\'s fx block is only enabled false and route_enabled) shows no figure for it', async () => {
    const t = rows(await page(withFees({ fx: { enabled: false, route_enabled: true, route_gateway_registry_id: 'eu' } })))
    expect(t.get(FX)).toMatch(/^A fee when a transfer changes units/)
    expect(t.get(FX)).not.toMatch(/\d|%/)
    expect(t.get(TRANSFER)).toBe(SENTENCES.transfer)
  })

  it('a card without a cross-registry rate does not say 0%', async () => {
    const t = rows(await page(without('cross_registry')))
    expect(t.get(XREG)).toMatch(/^A small fee on a transfer between registries with the same unit/)
    expect(t.get(XREG), 'a missing rate was shown as a number').not.toMatch(/\d|%/)
    expect(t.get(TRANSFER)).toBe(SENTENCES.transfer)
    expect(t.get(FX)).toBe(SENTENCES.fx)
  })

  it('a rate the card really sets at zero is shown as 0%', async () => {
    const t = rows(await page(withFees({ cross_registry: { base_rate_percent: 0 } })))
    expect(t.get(XREG)).toMatch(/^0% of a transfer between registries with the same unit/)
  })

  it('a card with no maximum: the transfer row reads without numbers and the other rows keep theirs', async () => {
    const t = rows(await page(withFees({ intra_registry: { base_rate_percent: 0.37 } })))
    expect(t.get(TRANSFER)).toMatch(/^A small fee on top of each transfer inside a registry/)
    expect(t.get(TRANSFER)).not.toMatch(/\d|%/)
    expect(t.get(XREG)).toBe(SENTENCES.xreg)
    expect(t.get(FX)).toBe(SENTENCES.fx)
  })

  it.each([['the network is down', 'down'], ['the card is refused', 'refused'], ['the answer is not JSON', 'not-json'], ['the answer has no fees', {}]] as [string, Answer][])(
    'without a card (%s) every row shows a sentence without a number', async (_why, card) => {
      const w = await page(card)
      const t = rows(w)
      expect([...t.keys()], 'a row is missing').toEqual([TRANSFER, XREG, FX, GUILD, SERVICES])
      for (const [title, text] of t) expect(text, `${title} shows a number without a card`).not.toMatch(/\d|%/)
      expect(l2(w)).toBe(SENTENCES.l2)
    })

  it('the new text keeps the vocabulary: no dash, units are never money, no euro price, nothing about high-frequency senders', async () => {
    const texts: string[] = []
    for (const card of [CARD, without('fx'), 'down'] as Answer[]) {
      const w = await page(card)
      const t = rows(w)
      texts.push(t.get(TRANSFER) ?? '', t.get(XREG) ?? '', t.get(FX) ?? '', t.get(GUILD) ?? '', l2(w) ?? '')
    }
    for (const x of texts) {
      expect(x.length).toBeGreaterThan(40)
      expect(x, x).not.toMatch(/[—–]|\bmoney\b|€|\bEUR\b|\bhigh-frequency\b|\bfrequency\b/i)
      expect(x, x).not.toMatch(/\b(?:un)?stak(?:e|ed|es|er|ers|ing)?\b|\btokens?\b/i)
    }
  })

  it('the hero lead no longer calls the charges "the network\'s fees": the Guild and AGORA fees are fees paid in units too', async () => {
    const lead = (await page(CARD)).find('.gs-lead').text()
    expect(lead).toContain('The only charges on the platform itself are fees paid in units, and those stay inside the network.')
    expect(lead, 'the old wording is still there').not.toMatch(/are the network’s fees/)
    expect(lead, 'the rest of the lead changed').toContain('A registry that joins a network does so under a license, on its issuer’s terms')
  })

  it('the license sentence the static page list looks for is still on the page', async () => {
    const w = await page(CARD)
    expect(w.text()).toContain('A registry that joins a network does so under a license')
  })

  it('no figure is typed into the view: every percentage on the page comes through a placeholder', () => {
    const code = viewSource.replace(/<style[\s\S]*?<\/style>/g, '') // CSS widths and keyframes are not fees
    expect(code.length, 'the template and script were not read').toBeGreaterThan(2000)
    expect(code.match(/\d(?:\.\d+)?\s?%/g) ?? [], 'a typed percentage').toEqual([])
    expect(code).not.toMatch(/€|\bEUR\b/)
  })
})
