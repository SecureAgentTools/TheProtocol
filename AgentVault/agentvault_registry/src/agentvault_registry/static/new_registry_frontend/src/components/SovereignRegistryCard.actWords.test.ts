/**
 * V0680 80-MP items 5 and 6 (the Commander's word, work room 2026-11-29 09:25Z, through session-lead: "arent ipo and listing banned
 * words? if possible also replace them with the legal alternatives we have used. also in the regulator frame it names it like this.
 * i dont want trouble."): the modal named the regulated acts by their API ids beside the words: exchange.listing and exchange.ipo in
 * the jurisdiction profile's "What can be regulated here" and in every certificate box's "Permits" line, and an authorization's act.
 * Now every regulated act is drawn in words from the one label map (regulatedAct.*, services/permissionLabel.ts REGULATED_ACT_WORDS),
 * and its API id is only on hover, as 77-RW ruled for the regulator pages. Should the map's words change, this test holds unchanged.
 * Read on the modal's visible text, the whole card view included (a collapsed section is not visible text, as in a browser).
 * RED on 8f69472ed (v0679/cut): the ids are drawn in the profile's lines and the Permits line.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { REGULATED_ACT_WORDS } from '@/services/permissionLabel'
import { REGULATED_ACTIONS } from '@/services/registryCard/regulation'

const h = vi.hoisted(() => ({ card: {} as Record<string, unknown> }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => { throw Object.assign(new Error('404'), { response: { status: 404 } }) }) } }))
vi.mock('@/services/api/registryCardView', () => ({
  registryCardView: {
    fetchSource: vi.fn(async () => ({
      is_self: false, name: 'EU', base_url: 'https://eu.example.test', card_etag: 'e1', card_signature_verified: true, card_last_pulled_at: null,
      public_card_url: null, licence_state: 'valid', licence_reason: null, licence_checked_at: null, card: h.card,
    })),
  },
}))
vi.mock('@/services/registryCard/usePlate', async () => {
  const { ref } = await import('vue')
  return { useCardPlate: () => ({ plates: ref([]), frame: ref(null), pending: ref(false) }) }
})

import SovereignRegistryCard from './SovereignRegistryCard.vue'

const ACTS = [...new Set([...Object.keys(REGULATED_ACT_WORDS), ...REGULATED_ACTIONS.map((a) => a.action)])]
const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (p: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(p)}.c2ln`
// EU's certificate from Rosa as its card published it on 2026-11-29 (every act), with a far end so the test does not age
const CERT = {
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'eu.theprotocol.cloud', name: 'EU' },
  regulator: { trust_domain: 'rosa.theprotocol.cloud' }, jurisdiction: 'EU', domain: 'financial', permitted_actions: ACTS,
  issued_at: '2026-11-29T10:19:18+00:00', expires_at: '2099-12-29T10:19:18+00:00', co_hosted: true, demonstration: true,
}
const CARD = {
  identity: { display_name: 'EU', registry_name: 'eu' }, federation: {},
  compliance: {
    regulatory_certificates: [jws(CERT)],
    jurisdiction_profile: { name: 'eu-provider-no-fiat', features_denied: ['fiat'],
      regulated_actions: { 'fiat.lane': { authority: 'None held', scope: 'registry', mode: 'enforce' } } },
    regulatory_authorizations: [{ action: 'exchange.listing', authority: 'Sample Authority', jurisdiction: 'CH', reference_id: 'REF-1' }],
  },
}

async function open() {
  h.card = CARD
  const w = mount(SovereignRegistryCard, {
    props: { show: false, peerName: 'EU' },
    global: { stubs: { teleport: true, FlareEncirclement: true, UserAvatar: true, ContractAttestationModal: true } },
  })
  await w.setProps({ show: true })
  await flushPromises()
  return w
}

// what a reader sees: the text, without a collapsed section's body (as a browser draws it) and without any attribute
function visibleText(el: Element): string {
  const c = el.cloneNode(true) as Element
  for (const d of c.querySelectorAll('details:not([open])')) for (const k of [...d.children]) if (k.tagName !== 'SUMMARY') k.remove()
  return c.textContent || ''
}

describe('the regulated acts, in words only, in the whole modal', () => {
  it('no raw act id is drawn anywhere a reader can see it', async () => {
    const w = await open()
    expect(w.findAll('[data-testid="rcm-regline"]').length, 'the profile lists the acts').toBeGreaterThan(0)
    expect(w.find('[data-testid="rcm-regulator-row"]').exists(), 'a certificate box is drawn').toBe(true)
    expect(w.find('[data-testid="rcm-regauths"]').exists(), 'an authorization is drawn').toBe(true)
    const text = visibleText(w.element)
    const seen = ACTS.filter((id) => text.includes(id))
    expect(seen, 'raw act ids in the visible text').toEqual([])
  })

  it('each act reads in the label map\'s words, and its API id is on hover', async () => {
    const w = await open()
    for (const [id, [, words]] of Object.entries(REGULATED_ACT_WORDS)) {
      const line = w.find(`[data-testid="rcm-regline"][data-action="${id}"] .rcm-regline-label`)
      // session-lead's review: where the words head a line, their first letter is a capital ("The purchase lane")
      expect(line.text(), id).toBe(words.charAt(0).toUpperCase() + words.slice(1))
      expect(line.attributes('title'), id).toContain(id)
    }
    const permits = w.findAll('[data-testid="rcm-regulator-row"] [data-act]')
    expect(permits.map((s) => s.attributes('data-act'))).toEqual(ACTS)
    for (const s of permits) {
      const id = s.attributes('data-act')!
      if (REGULATED_ACT_WORDS[id]) expect(s.text()).toBe(REGULATED_ACT_WORDS[id][1])
      expect(s.attributes('title'), id).toContain(id)
    }
    const auth = w.find('[data-testid="rcm-regauths"] [data-act="exchange.listing"]')
    expect(auth.text()).toBe(REGULATED_ACT_WORDS['exchange.listing'][1])
    expect(auth.attributes('title')).toContain('exchange.listing')
  })

  it('every act the profile can list has words in the label map, so none falls back to its id', () => {
    expect(REGULATED_ACTIONS.map((a) => a.action).filter((id) => !REGULATED_ACT_WORDS[id])).toEqual([])
  })
})
