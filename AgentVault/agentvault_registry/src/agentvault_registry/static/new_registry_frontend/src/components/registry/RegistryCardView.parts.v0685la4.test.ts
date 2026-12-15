// V0685 85-LA4 follow-up (design 5.6: "the identity block and our view move above the fold"): the card view can draw a named part of the
// card, so the registry card window draws the identity section above its regulation sections and the rest of the card below them.
// `only` draws the named sections and nothing else (no "Other fields", no raw box); `skip` draws the card without them and keeps both.
// Red on f46a6c999 (the first LA4 tip): the view had neither prop and always drew the whole card.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryCardView from './RegistryCardView.vue'
import { cardSections } from '@/services/registryCard/sections'
import card07 from '@/services/registryCard/__fixtures__/card_v07_double.json'

// a card with one field no section claims, so "Other fields" has something to draw (a check over an empty list passes for the wrong reason)
const card = { ...(card07 as Record<string, unknown>), vendor_extension: { note: 'a field no section claims' } } as Record<string, unknown>
const keysOf = (w: ReturnType<typeof mount>) => w.findAll('details.rcv-sec[data-testid^="rcv-section-"]').map((d) => d.attributes('data-testid')!.replace('rcv-section-', ''))
const mountView = (extra: Record<string, unknown> = {}) => mount(RegistryCardView, { props: { card, signatureVerified: true, ...extra } })
const allKeys = cardSections(card).sections.map((s) => s.key)

describe('the card view draws a named part of the card', () => {
  it('with no part named it draws every section, the other fields and the raw box, as before', () => {
    const w = mountView()
    expect(keysOf(w)).toEqual(allKeys)
    expect(allKeys).toContain('identity')
    expect(allKeys.length).toBeGreaterThan(3)
    expect(w.find('[data-testid="rcv-raw"]').exists()).toBe(true)
    expect(w.find('[data-testid="rcv-other"]').exists(), 'the card has an other field to draw: the control for the next test').toBe(true)
  })

  it('`only` draws the named sections and nothing else: no other fields, no raw box', () => {
    const w = mountView({ only: ['identity'] })
    expect(keysOf(w)).toEqual(['identity'])
    expect(w.find('[data-testid="rcv-other"]').exists()).toBe(false)
    expect(w.find('[data-testid="rcv-raw"]').exists()).toBe(false)
    // the identity section keeps its signature row: it is part of the block
    expect(w.find('[data-testid="rcv-section-identity"] [data-testid="rcv-signature"]').exists()).toBe(true)
  })

  it('`skip` draws the card without the named sections and keeps the raw box', () => {
    const w = mountView({ skip: ['identity'] })
    expect(keysOf(w)).toEqual(allKeys.filter((k) => k !== 'identity'))
    expect(w.find('[data-testid="rcv-signature"]').exists(), 'the signature row belongs to the identity section').toBe(false)
    expect(w.find('[data-testid="rcv-raw"]').exists()).toBe(true)
    expect(w.find('[data-testid="rcv-other"]').exists()).toBe(true)
  })

  it('the two parts together draw every field of the card exactly once', () => {
    const rows = (w: ReturnType<typeof mount>) => w.findAll('[data-testid="rcv-field"]').map((r) => r.attributes('data-covers') || r.attributes('data-path'))
    const whole = rows(mountView()).sort()
    const parts = [...rows(mountView({ only: ['identity'] })), ...rows(mountView({ skip: ['identity'] }))].sort()
    expect(whole.length).toBeGreaterThan(20)
    expect(parts).toEqual(whole)
  })

  it('naming a section the card does not have draws nothing for it, not an error', () => {
    expect(keysOf(mountView({ only: ['no-such-section'] }))).toEqual([])
    expect(keysOf(mountView({ skip: ['no-such-section'] }))).toEqual(allKeys)
  })
})
