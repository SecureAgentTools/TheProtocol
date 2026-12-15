/**
 * V0680 80-MP (the Commander's modal screenshots, work room 2026-11-29 09:02Z: "the 'our view' can be reduced in size or put further
 * down because it doesnt say much. modal polish approved."), and what the walk of every production modal at 1920 and 393 px found:
 * - "Our view" led the modal in a box as tall as the Regulated by beside it (the grid stretched it). It is now the last section of the
 *   grid, one compact strip across both columns, so the regulators and the jurisdiction profile lead; no section is stretched.
 * - The close button sat on the SIGNED seal at both widths: the seal's column now starts under the close button.
 * - At 393 px the header gave its title column about 80 px, so every Regulated by line wrapped word by word: below 560 px the title,
 *   the chips and the plate take their own full-width row under the mark and the seal.
 * - At 393 px a row's 92 px label left the value so little room that a trust domain broke mid-word: narrow rows set the label above.
 * Pinned on the component's own style (happy-dom lays nothing out) and on the mounted order; the browser walk measures it.
 * RED on 8f69472ed (v0679/cut): Our view first and stretched, no lane for the close button, no narrow header or row rule.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import source from './SovereignRegistryCard.vue?raw'
import { decl, narrowRules, px, styleRules } from '@/test/sfcStyle'

const h = vi.hoisted(() => ({ card: {} as Record<string, unknown> }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => { throw Object.assign(new Error('404'), { response: { status: 404 } }) }) } }))
vi.mock('@/services/api/registryCardView', () => ({
  registryCardView: {
    fetchSource: vi.fn(async () => ({
      is_self: false, name: 'Asia', base_url: 'https://asia.example.test', card_etag: 'e1', card_signature_verified: true, card_last_pulled_at: null,
      public_card_url: null, licence_state: 'valid', licence_reason: null, licence_checked_at: null, card: h.card,
    })),
  },
}))
vi.mock('@/services/registryCard/usePlate', async () => {
  const { ref } = await import('vue')
  return { useCardPlate: () => ({ plates: ref([]), frame: ref(null), pending: ref(false) }) }
})

import SovereignRegistryCard from './SovereignRegistryCard.vue'

const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (p: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(p)}.c2ln`
const DEMO = {
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'asia.theprotocol.cloud', name: 'ASIA' },
  regulator: { trust_domain: 'rosa.theprotocol.cloud' }, jurisdiction: 'CH', domain: 'financial', permitted_actions: ['registry.operation'],
  issued_at: '2026-11-28T20:54:39+00:00', expires_at: '2099-12-28T20:54:39+00:00', co_hosted: true, demonstration: true,
}

async function open() {
  h.card = { identity: { display_name: 'Asia', registry_name: 'asia' }, federation: {}, compliance: { regulatory_certificates: [jws(DEMO)] } }
  const w = mount(SovereignRegistryCard, {
    props: { show: false, peerName: 'Asia' },
    global: { stubs: { teleport: true, FlareEncirclement: true, UserAvatar: true, ContractAttestationModal: true, RegistryCardView: true, RegistryPlate: true } },
  })
  await w.setProps({ show: true })
  await flushPromises()
  return w
}

const rules = styleRules(source)
// the right value of a padding shorthand (`22px 24px 20px` → 24px), or padding-right itself
function padRight(selector: string): number {
  const own = decl(rules, selector, 'padding-right')
  if (own !== undefined) return px(own)
  const parts = (decl(rules, selector, 'padding') || '0').split(/\s+/)
  return px(parts.length > 1 ? parts[1] : parts[0])
}

describe('the registry card modal, laid out so the regulators lead', () => {
  // V0685 85-LA4 (design 5.6): the strip moved from the end of the grid to its start, under the identity section and above the first
  // certificate. It keeps what 80-MP made of it: one compact strip across both columns, no section stretched.
  it('"Our view" is a compact strip across both columns, first in the grid; the regulators and the profile follow it', async () => {
    const w = await open()
    const order = w.findAll('.rcm-grid > section').map((s) => s.attributes('data-testid'))
    expect(order).toContain('rcm-our-view')
    expect(order[0], 'Our view is first').toBe('rcm-our-view')
    expect(order.slice(1, 3)).toEqual(['rcm-regulator', 'rcm-jurisdiction'])
    expect(w.find('[data-testid="rcm-our-view"]').classes()).toContain('rcm-sec--ours')
    expect(decl(rules, '.rcm-sec--ours', 'grid-column')).toBe('1 / -1')
    const base = px(decl(rules, '.rcm-row', 'font-size'))
    expect(px(decl(rules, '.rcm-sec--ours .rcm-row', 'font-size')), 'smaller than a section\'s rows').toBeLessThan(base)
    expect(decl(rules, '.rcm-grid', 'align-items'), 'a short section is not stretched into an empty box').toBe('start')
  })

  it('the seal and the trust line sit under the close button, never beneath it, and the title keeps the header\'s width', () => {
    // the close button is placed from the top right corner; the seal's column starts below its bottom edge, so it needs no
    // lane on the right (a lane took 32px from the title column and wrapped the Regulated by line at 1920px)
    const xBottom = px(decl(rules, '.rcm-x', 'top')) + px(decl(rules, '.rcm-x', 'height'))
    expect(xBottom, 'the close button is placed from the top edge').toBeGreaterThan(0)
    const padTop = (pad: string | undefined) => px((pad || '0').split(/\s+/)[0])
    const top = padTop(decl(rules, '.rcm-hero', 'padding')) + px(decl(rules, '.rcm-hero-right', 'margin-top') ?? '0')
    expect(top, `the seal's column starts at least 6px below the close button (${xBottom}px)`).toBeGreaterThanOrEqual(xBottom + 6)
    expect(decl(rules, '.rcm-hero-right', 'margin-right'), 'no lane taken from the title column').toBeUndefined()
    // and on a phone, where the header's own padding is narrower
    for (const r of narrowRules(rules, '.rcm-hero').filter((n) => n.decls.padding)) {
      const margin = px(narrowRules(rules, '.rcm-hero-right').find((n) => n.maxWidth === r.maxWidth)?.decls['margin-top']
                        ?? decl(rules, '.rcm-hero-right', 'margin-top') ?? '0')
      expect(padTop(r.decls.padding) + margin, `at ${r.maxWidth}px and below`).toBeGreaterThanOrEqual(xBottom + 6)
    }
  })

  it('on a phone the title, the chips and the plate take a full-width row under the mark and the seal', () => {
    const hero = narrowRules(rules, '.rcm-hero').filter((r) => r.maxWidth >= 560 && r.decls['flex-wrap'] === 'wrap')
    expect(hero.length, 'a narrow rule wraps the header').toBeGreaterThan(0)
    const width = hero[0].maxWidth
    const main = narrowRules(rules, '.rcm-hero-main').find((r) => r.maxWidth === width)
    expect(main, 'the title column has a narrow rule at the same width').toBeTruthy()
    expect(main!.decls['flex-basis'] ?? main!.decls.flex, 'the title column takes the whole row').toMatch(/100%/)
    expect(Number(main!.decls.order), 'and comes after the mark and the seal').toBeGreaterThan(0)
  })

  it('on a phone a row sets its label above its value, so a trust domain is not broken mid-word', () => {
    const row = narrowRules(rules, '.rcm-row').filter((r) => r.maxWidth >= 480 && r.decls['flex-direction'] === 'column')
    expect(row.length).toBeGreaterThan(0)
  })
})
