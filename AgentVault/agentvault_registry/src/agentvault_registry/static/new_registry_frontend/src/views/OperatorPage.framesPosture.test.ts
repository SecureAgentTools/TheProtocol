import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * §FRAMES posture (2026-10-06): no "frames are not buyable ... we may say no" passage; a frame can be run by anyone
 * eligible under the Federation Operator Terms, which the fine print links.
 * V0685 85-OP: the page states the licence model as this deployment runs it, from its own reads (useLicenceModel): a
 * frame's licence comes from the network's root, an operator's from its frame, each on its issuer's terms; the offers
 * (applications, frame requests, the frame kit) show only where this registry takes them; a contact address only where
 * the legal configuration names one. No price is stated as a global claim.
 */
const h = vi.hoisted(() => ({
  model: null as Record<string, unknown> | null,
  kit: false,
  tab: 'overview',
}))
vi.mock('@/composables/useFrameManifest', async () => {
  const { computed } = await import('vue')
  return { useFrameManifest: () => ({ manifest: computed(() => null), settled: computed(() => true), frames: computed(() => []) }) }
})
vi.mock('@/composables/useLicenceModel', async () => {
  const { computed } = await import('vue')
  return { useLicenceModel: () => ({ model: computed(() => h.model), frameKit: computed(() => h.kit) }) }
})
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useRoute: () => ({ query: { tab: h.tab } }) }))

import OperatorPage from './OperatorPage.vue'

const opts = { global: { stubs: { Icon: true, RouterLink: true, 'router-link': true, Teleport: true, teleport: true } } }
const ROOT = {
  role: 'frame', isRoot: true, selfName: 'EU', frameName: 'EU', frameUrl: null, rootName: 'EU', takesApplications: true,
  operatorPlan: { plan: 'operator-free', days: null }, contact: 'legal@example.test',
}
const OPERATOR = {
  role: 'operator', isRoot: false, selfName: 'Lisbon', frameName: 'EU', frameUrl: 'https://eu.example.test', rootName: 'EU',
  takesApplications: false, operatorPlan: null, contact: null,
}
const cells = (w: ReturnType<typeof mount>, row: string) =>
  w.findAll(`[data-testid="op-model-${row}"] th, [data-testid="op-model-${row}"] td`).map((c) => c.text())

describe('the operator page states the licence model as this deployment runs it', () => {
  beforeEach(() => { h.model = { ...ROOT }; h.kit = false; h.tab = 'overview'; vi.stubGlobal('IntersectionObserver', undefined) })
  afterEach(() => { vi.unstubAllGlobals() })

  it("on the network's root: who issues, which trust, which limits, the terms here", async () => {
    const w = mount(OperatorPage, opts)
    await flushPromises()
    expect(w.find('.op-model-title').text()).toBe('Licenses on EU')
    expect(cells(w, 'operator')).toEqual(['Operator, cloud-hosted or self-hosted', 'EU (this frame)', "The frame's trust root", "The frame's", 'Free, no end date'])
    expect(cells(w, 'frame')).toEqual(['Frame', "EU (this frame, the network's root)", 'Its own trust root', "The network's",
      'Private, Educational, Research and Non-profit: no end date. Enterprise and Government: a year at a time.'])
    const note = w.find('.op-model-note')
    expect(note.text()).toContain("The network's root sets no price for operator licenses.")
    expect(note.find('a[href="#/legal/operators"]').text()).toBe('Federation Operator Terms')
    expect(w.find('[data-testid="op-offer"]').text()).toContain('This registry takes applications for cloud-hosted and self-hosted operators, and frame requests.')
    expect(w.find('[data-testid="op-offer"]').text()).not.toContain('frame kit')
    expect(w.find('[data-testid="op-cta-cloud"]').exists()).toBe(true)
    w.unmount()
  })

  it('a term in days, and the frame kit where it is offered', async () => {
    h.model = { ...ROOT, operatorPlan: { plan: 'operator-annual', days: 365 } }
    h.kit = true
    const w = mount(OperatorPage, opts)
    await flushPromises()
    expect(cells(w, 'operator')[4]).toBe('operator-annual plan, 365 days at a time')
    expect(w.find('[data-testid="op-offer"]').text()).toContain('It offers the frame kit, for a frame on your own servers.')
    w.unmount()
    // the built-in free plan reads in words, with or without a term; any other id as the frame names it (above)
    h.model = { ...ROOT, operatorPlan: { plan: 'operator-free', days: 30 } }
    const w2 = mount(OperatorPage, opts)
    await flushPromises()
    expect(cells(w2, 'operator')[4]).toBe('Free, 30 days at a time')
    w2.unmount()
  })

  it('on an operator: no application here, the way to its frame instead', async () => {
    h.model = { ...OPERATOR }
    h.tab = 'cloud'
    const w = mount(OperatorPage, opts)
    await flushPromises()
    expect(w.find('[data-testid="op-cta-cloud"]').exists()).toBe(false)
    const closed = w.find('[data-testid="op-closed-cloud"]')
    expect(closed.text()).toContain('This registry is an operator. Operators apply to a frame:')
    expect(closed.find('a').attributes('href')).toBe('https://eu.example.test/#/operator')
    expect((w.find('#op-apply').element as HTMLElement).style.display).toBe('none')
    expect(cells(w, 'operator').slice(1)).toEqual(['EU', "The frame's trust root", "The frame's", 'Set by the frame'])
    expect(w.find('[data-testid="op-offer"]').exists()).toBe(false)
    expect(w.find('[data-testid="op-no-requests"]').text()).toBe('This registry takes no frame requests.')
    w.unmount()
  })

  it("the frames tab's fine print links the terms and names the root as the frame licence's issuer; the contact comes from the legal configuration", async () => {
    h.tab = 'frames'
    const w = mount(OperatorPage, opts)
    await flushPromises()
    const fine = w.find('.op-callout--gold .op-fineprint')
    expect(fine.text()).toContain('Anyone eligible under the Federation Operator Terms can run a frame on the network')
    expect(fine.text()).toContain("A frame's license comes from the network's root, on the root's terms")
    expect(fine.find('a[href="#/legal/operators"]').text()).toBe('Federation Operator Terms')
    expect(w.find('[data-testid="op-contact"] a').attributes('href')).toBe('mailto:legal@example.test')
    const page = w.text()
    expect(page).toContain('Yours can be the next one: anyone eligible under the federation terms can run a frame.')
    for (const gone of ['not buyable', 'Not buyable', 'We may say no', 'referrals program', 'when we say yes to your form']) expect(page).not.toContain(gone)
    expect(page).not.toMatch(/sub-second/i)
    w.unmount()
    h.model = { ...ROOT, contact: null }
    const w2 = mount(OperatorPage, opts)
    await flushPromises()
    expect(w2.find('[data-testid="op-contact"]').exists()).toBe(false)
    w2.unmount()
  })

  it('no tab states a price or an offer as a global claim', async () => {
    const w = mount(OperatorPage, opts)
    await flushPromises()
    const page = w.text()
    for (const claim of [/free for testing/i, /free while you test/i, /free, always/i, /always free/i, /accept the loss/i,
      /not buyable/i, /(?<!Frame )Commander/, /no share of your fees/i, /\bLater\b/, /commander@/, /\bFREE\b/]) expect(page).not.toMatch(claim)
    w.unmount()
  })
})
