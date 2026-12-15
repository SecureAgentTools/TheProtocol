// V0685 85-LA4 (order gwo_09a6db5618fc164a2e9a7595; design 84-LP section 5.6, C57): the card view shows what the card says and folds what it leaves
// empty: each section draws its filled fields, then one fold, "Show empty fields (N)", with the empty ones inside; no dash sits among the filled ones.
// Every leaf is still on the page once (the fold is a drawer, not a deletion). Red on d05c824a8 (main): a dash on its own row for every empty field.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryCardView from './RegistryCardView.vue'
import source from './RegistryCardView.vue?raw'
import { cardLeaves, cardSections } from '@/services/registryCard/sections'
import card07 from '@/services/registryCard/__fixtures__/card_v07_double.json'

const view = (card: unknown = card07) => mount(RegistryCardView, { props: { card: card as Record<string, unknown>, signatureVerified: true } })
const rowPaths = (rows: ReturnType<ReturnType<typeof view>['findAll']>) => rows.flatMap((r) => (r.attributes('data-covers') || r.attributes('data-path') || '').split(' '))

describe('empty fields sit behind one fold per section', () => {
  it('each section with empty fields has one fold that counts them and holds exactly them', () => {
    const w = view()
    const sections = cardSections(card07).sections
    let folded = 0
    for (const sec of sections) {
      const empties = sec.fields.filter((f) => f.kind === 'empty')
      const fold = w.find(`[data-testid="rcv-empty-${sec.key}"]`)
      if (!empties.length) { expect(fold.exists(), sec.key).toBe(false); continue }
      folded += empties.length
      expect(fold.exists(), sec.key).toBe(true)
      expect(fold.find('summary').text(), sec.key).toBe(`Show empty fields (${empties.length})`)
      expect(rowPaths(fold.findAll('[data-testid="rcv-field"]')), sec.key).toEqual(empties.flatMap((f) => f.covers ?? [f.path]))
      expect((fold.element as HTMLDetailsElement).open, 'closed until asked').toBe(false)
    }
    expect(folded, 'the fixture has empty fields to fold').toBeGreaterThan(5)
  })

  it('no dash sits among the filled fields: every empty value is inside a fold', () => {
    const w = view()
    const empties = w.findAll('.rcv-v--empty')
    expect(empties.length).toBeGreaterThan(5)
    expect(empties.filter((e) => !e.element.closest('.rcv-fold'))).toHaveLength(0)
  })

  it('the filled rows are the card\'s filled fields, in the section\'s order, and the section count still counts every leaf', () => {
    const w = view()
    const op = cardSections(card07).sections.find((s) => s.key === 'operator')!
    const dl = w.find('[data-testid="rcv-section-operator"] > dl')
    expect(rowPaths(dl.findAll('[data-testid="rcv-field"]'))).toEqual(op.fields.filter((f) => f.kind !== 'empty').flatMap((f) => f.covers ?? [f.path]))
    expect(w.find('[data-testid="rcv-section-operator"] > summary .rcv-count').text()).toBe(String(op.fields.length))
  })

  it('every leaf of the card is still on the page exactly once, folded or not', () => {
    const w = view()
    expect(rowPaths(w.findAll('[data-testid="rcv-field"]')).sort()).toEqual(cardLeaves(card07).map(([p]) => p).sort())
  })

  it('the coordinates are one row on the page', () => {
    const w = view()
    const row = w.find('[data-testid="rcv-field"][data-path="operator.coordinates"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('50.85° N, 4.35° E')
    expect(row.attributes('data-covers')).toBe('operator.latitude operator.longitude')
    expect(row.element.closest('.rcv-fold')).toBeNull()
    expect(w.findAll('[data-path="operator.latitude"]')).toHaveLength(0)
  })

  it('"Other fields" folds its empty ones too', () => {
    const card = { ...card07, a_block_from_a_newer_release: { filled: 'x', blank: null, list: [] } }
    const w = view(card)
    const other = w.find('[data-testid="rcv-other"]')
    const fold = other.find('[data-testid="rcv-empty-other"]')
    expect(fold.exists()).toBe(true)
    expect(fold.find('summary').text()).toBe('Show empty fields (2)')
    expect(rowPaths(fold.findAll('[data-testid="rcv-field"]')).sort()).toEqual(['a_block_from_a_newer_release.blank', 'a_block_from_a_newer_release.list'])
    expect(other.findAll('.rcv-v--empty').filter((e) => !e.element.closest('.rcv-fold'))).toHaveLength(0)
    expect(rowPaths(w.findAll('[data-testid="rcv-field"]')).sort()).toEqual(cardLeaves(card).map(([p]) => p).sort())
  })

  it('a card with nothing empty draws no fold', () => {
    const w = view({ registry_card_version: '0.8', identity: { display_name: 'EU', registry_name: 'eu' } })
    expect(w.findAll('.rcv-fold')).toHaveLength(0)
  })

  it('the fold\'s English fallback is the English bundle\'s text', async () => {
    const en = (await import('@/i18n/locales/en.json')).default as any
    // the sections' fold and Other fields' fold: every use reads the same fallback, and it is the bundle's English text
    const fallbacks = [...source.matchAll(/'registryCardView\.showEmpty', '([^']*)'/g)].map((m) => m[1])
    expect(fallbacks).toHaveLength(2)
    expect(fallbacks.every((f) => f === en.registryCardView.showEmpty)).toBe(true)
  })
})
