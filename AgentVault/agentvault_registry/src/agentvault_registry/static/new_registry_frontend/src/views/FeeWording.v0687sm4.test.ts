import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'
import pricingSource from './PricingPage.vue?raw'

/**
 * V0687 87-SM point 4: no page says the transfer fee rises "for high-frequency senders". It rises with the amount
 * somebody moves within an hour (the registry's velocity rule, services/fee_calculator: the fee scales with the
 * sender's volume against the others' in the hour, never with a count of calls), and the pricing page says so in these
 * words (87-PF). Two more pages still said the old thing: the token economy page (the fees step and the "Max fee" row)
 * and the monetization showcase (the transfer fee card). They use the pricing page's words now.
 */
const SENTENCE = 'Whoever moves far more than others within an hour pays more'
const h = vi.hoisted(() => ({ cfg: null as any }))
vi.mock('@/composables/useRegistryConfig', () => ({ useRegistryConfig: () => h.cfg }))
vi.mock('@/composables/useShowcaseServices', async () => {
  const { reactive: r, ref: f } = await import('vue')
  return { useShowcaseServices: () => ({ services: r([]), results: f({}), loading: f(false), call: vi.fn() }) }
})
vi.mock('@/composables/useFrames', async () => {
  const { ref: f } = await import('vue')
  return { useFrames: () => ({ frames: f([]) }) }
})

import TokenEconomyDocs from './TokenEconomyDocs.vue'
import MonetizeShowcase from './MonetizeShowcase.vue'

const CARD = { fees: { intra_registry: { base_rate_percent: 0.5, max_rate_percent: 5 }, cross_registry: { base_rate_percent: 0.5 }, hosting: { enabled: false } } }
const stubs = { RouterLink: { template: '<a><slot /></a>' }, 'router-link': { template: '<a><slot /></a>' }, ServiceCard: true, Icon: true }

beforeEach(() => {
  const config = ref<Record<string, unknown>>({ registry_name: 'x', governance_weight_mode: 'member' })
  h.cfg = { config, loaded: ref(true), readOk: ref(true), readFailed: computed(() => false), reload: vi.fn(), localCurrency: ref('ECU'), trustDomain: ref('eu.theprotocol.cloud') }
  vi.stubGlobal('fetch', vi.fn((url: string) => String(url).endsWith('/.well-known/registry-card.json')
    ? Promise.resolve(new Response(JSON.stringify(CARD), { status: 200 }))
    : Promise.resolve(new Response('{}', { status: 503 }))))
})
afterEach(() => { vi.unstubAllGlobals() })

const OLD = [/high[- ]frequency/i, /\bfrequen/i, /how often/i, /number of (?:calls|transfers|payments)/i]

describe('the fee wording of the token economy page', () => {
  it('the fees step and the Max fee row say what the fee rises with', async () => {
    const w = mount(TokenEconomyDocs, { global: { stubs } })
    await flushPromises()
    const text = w.text().replace(/\s+/g, ' ')
    expect(text).toContain(`0.5% default base. ${SENTENCE}, at most 5%.`)
    const maxFee = w.findAll('.te-detail').find((d) => d.find('.te-detail-label').text() === 'Max fee')
    expect(maxFee, 'the Max fee row').toBeTruthy()
    expect(maxFee!.find('.te-detail-value').text()).toBe('5%, paid by whoever moves far more than others within an hour')
    for (const re of OLD) expect(text, String(re)).not.toMatch(re)
  })
})

describe('the fee wording of the monetization showcase', () => {
  it('the transfer fee card says what the fee rises with', async () => {
    const w = mount(MonetizeShowcase, { global: { stubs } })
    await flushPromises()
    const band = w.find('[data-testid="monetize-fee-band"]')
    expect(band.exists(), 'the fee band is drawn from the card').toBe(true)
    const card = band.findAll('.fx-fee').find((c) => c.find('.fx-fee-name').text() === 'Transfer fee')!
    expect(card.find('.fx-fee-val').text()).toBe('0.5% to 5%')
    expect(card.find('.fx-fee-desc').text()).toBe(`Ordinary use pays the floor. ${SENTENCE}.`)
    for (const re of OLD) expect(w.text(), String(re)).not.toMatch(re)
  })
})

describe('one wording on every page that states it', () => {
  it('the pricing page says it in the same words (87-PF): the other two follow it', () => {
    expect(pricingSource).toContain(SENTENCE)
  })

  it('no view or component says the fee rises for high-frequency senders', () => {
    const sources = {
      ...import.meta.glob('./*.vue', { query: '?raw', import: 'default', eager: true }),
      ...import.meta.glob('../components/**/*.vue', { query: '?raw', import: 'default', eager: true }),
    } as Record<string, string>
    expect(Object.keys(sources).length).toBeGreaterThan(100)
    const found = Object.entries(sources).filter(([, s]) => /high-frequency senders/i.test(s)).map(([f]) => f)
    expect(found).toEqual([])
  })
})

