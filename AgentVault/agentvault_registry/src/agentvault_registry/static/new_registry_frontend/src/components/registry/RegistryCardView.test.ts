// V0677 77-KC: the one card view shows every field once, folds the lesser sections and states the card's own versions.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryCardView from './RegistryCardView.vue'
import { cardLeaves } from '@/services/registryCard/sections'
import card06 from '@/services/registryCard/__fixtures__/card_v06.json'
import card07 from '@/services/registryCard/__fixtures__/card_v07_double.json'

function paths(w: ReturnType<typeof mount>): string[] {
  // V0681 80-RF: a declared act's row shows its fields (data-covers)
  return w.findAll('[data-testid="rcv-field"]').flatMap(r => (r.attributes('data-covers') || r.attributes('data-path') as string).split(' '))
}

describe('RegistryCardView', () => {
  it('draws every leaf of the card exactly once, a new field included', () => {
    const card = { ...card06, a_block_from_a_newer_release: { first: 1 } }
    const w = mount(RegistryCardView, { props: { card, signatureVerified: true } })
    const shown = paths(w).sort()
    expect(shown).toEqual(cardLeaves(card).map(([p]) => p).sort())
    expect(w.find('[data-testid="rcv-other"]').text()).toContain('a_block_from_a_newer_release.first')
  })

  it('opens identity, operator, money and federation, and folds the rest', () => {
    const w = mount(RegistryCardView, { props: { card: card07 } })
    const open = (k: string) => (w.find(`[data-testid="rcv-section-${k}"]`).element as HTMLDetailsElement).open
    for (const k of ['identity', 'operator', 'money', 'federation']) expect(open(k)).toBe(true)
    for (const k of ['posture', 'policy', 'endpoints', 'links', 'capabilities', 'signature']) expect(open(k)).toBe(false)
  })

  it('reads both versions from the card, never from the page', () => {
    const w = mount(RegistryCardView, { props: { card: { ...card07, registry_card_version: '0.9' } } })
    const id = w.find('[data-testid="rcv-section-identity"]').text()
    expect(id).toContain('0.9')
    expect(id).toContain(String((card07 as any).identity.software_version))
  })

  it('says whether the signature verified, and says it does not know when nobody checked', () => {
    const state = (v: boolean | null) => mount(RegistryCardView, { props: { card: card06, signatureVerified: v } })
      .find('[data-testid="rcv-signature"]').attributes('data-state')
    expect(state(true)).toBe('verified')
    expect(state(false)).toBe('unverified')
    expect(state(null)).toBe('unknown')
  })

  it('marks each field with its origin', () => {
    const w = mount(RegistryCardView, { props: { card: card06 } })
    const origin = (p: string) => w.find(`[data-testid="rcv-field"][data-path="${p}"]`).attributes('data-origin')
    expect(origin('identity.display_name')).toBe('operator')
    expect(origin('identity.software_version')).toBe('derived')
    expect(origin('signature.alg')).toBe('signature')
  })

  it('carries the raw card with a copy button, drawn only when opened, and says so when there is no card', async () => {
    const w = mount(RegistryCardView, { props: { card: card06 } })
    expect(w.find('[data-testid="rcv-raw-text"]').exists()).toBe(false)
    const d = w.find('[data-testid="rcv-raw"]')
    ;(d.element as HTMLDetailsElement).open = true
    await d.trigger('toggle')
    expect(w.find('[data-testid="rcv-raw-text"]').text()).toContain('"registry_card_version"')
    expect(w.find('[data-testid="rcv-copy"]').exists()).toBe(true)
    expect(mount(RegistryCardView, { props: { card: null } }).find('[data-testid="rcv-empty"]').exists()).toBe(true)
  })

  it('shows regulatory certificates as a count, never their text', () => {
    const card = { ...card06, compliance: { regulatory_certificates: ['aaa.bbb.ccc', 'garbage'] } }
    const w = mount(RegistryCardView, { props: { card } })
    expect(w.find('[data-testid="rcv-field"][data-path="compliance.regulatory_certificates"] dd').text()).toBe('2')
    expect(w.text()).not.toContain('garbage')
  })
})

// V0678 (the console proof fes-20261128T102442Z-b90d, route_sweep_admin under Firefox on /admin/registry-card): each field's
// name carried its path as its whole tooltip (title="operator.bio"), which reads as an untranslated key to a person and to
// the sweep's raw-key check (support/pages.ts rawKeys, whose pattern is copied here). The tooltip says what the path is.
describe('a field\'s path is named as the card\'s field, never shown as a bare dotted word', () => {
  const RAW_KEY = /^[a-z][a-zA-Z0-9]*(\.[A-Za-z][A-Za-z0-9]*)+$/

  it('no title on the page is a bare path, and every field row still names its path', () => {
    const card = { ...card07, a_block_from_a_newer_release: { first: 1 } }
    const w = mount(RegistryCardView, { props: { card, signatureVerified: true } })
    const rows = w.findAll('[data-testid="rcv-field"]')
    expect(rows.length).toBeGreaterThan(20)
    for (const r of rows) {
      const p = r.attributes('data-path') as string
      const title = r.find('dt').attributes('title') || ''
      expect(title, `${p}: its name's tooltip`).toContain(p)
      expect(RAW_KEY.test(title.trim()), `${p}: the tooltip "${title}" reads as a raw key`).toBe(false)
    }
    for (const el of w.findAll('[title]')) expect(RAW_KEY.test((el.attributes('title') || '').trim()), el.attributes('title')).toBe(false)
  })

  it('a path shown as the field\'s name (Other fields) is marked as an identifier, not text to translate', () => {
    const card = { ...card07, a_block_from_a_newer_release: { first: 1 } }
    const w = mount(RegistryCardView, { props: { card } })
    const dt = w.find('[data-testid="rcv-other"] [data-path="a_block_from_a_newer_release.first"] dt')
    expect(dt.text()).toBe('a_block_from_a_newer_release.first')
    expect(dt.attributes('translate')).toBe('no')
  })
})
