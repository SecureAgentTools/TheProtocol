// V0686 (86-BP): a chamber's `related` list is drawn under its non-claims as links to /blueprints/<id>, each named from the chamber it
// points to. Red on 60a86699b: the section draws no related block and the data has no such list.
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'

vi.mock('@/composables/useRegistryConfig', () => ({ useRegistryConfig: () => ({ workflowTemplatesEnabled: ref(false) }) }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f?: string) => f ?? _k }) }))

import BlueprintSection from './BlueprintSection.vue'
import { BLUEPRINTS, type Blueprint } from '@/data/blueprints'
import en from '@/i18n/locales/en.json'

const RouterLinkStub = { props: ['to'], template: '<a :data-to="to"><slot /></a>' }
const stubs = { Icon: true, FlowLoom: true, RouterLink: RouterLinkStub, 'router-link': RouterLinkStub }
const bp = (id: string) => BLUEPRINTS.find((b) => b.id === id)!
const draw = (b: Blueprint) => mount(BlueprintSection, { props: { bp: b }, global: { stubs } })

describe('the related block', () => {
  it('FOUNDRY LINE draws DYNAMO and CRUCIBLE FIELD, each a link to its chamber, named from that chamber, with the data\'s line', () => {
    const w = draw(bp('foundry'))
    const block = w.find('[data-testid="bp-related"]')
    expect(block.exists()).toBe(true)
    expect(block.text()).toContain('See also')
    expect(block.find('[data-testid="bp-related-dynamo"]').attributes('data-to')).toBe('/blueprints/dynamo')
    expect(block.find('[data-testid="bp-related-dynamo"]').text()).toBe(bp('dynamo').systemName)
    expect(block.find('[data-testid="bp-related-crucible"]').attributes('data-to')).toBe('/blueprints/crucible')
    expect(block.find('[data-testid="bp-related-crucible"]').text()).toBe('CRUCIBLE FIELD')
    for (const r of bp('foundry').related!) expect(block.text()).toContain(r.line)
    expect(block.findAll('li')).toHaveLength(2)
  })

  it('every chamber with a list draws one row per entry, and a chamber without one draws no block', () => {
    for (const b of BLUEPRINTS) {
      const block = draw(b).find('[data-testid="bp-related"]')
      if (b.related?.length) expect(block.findAll('li'), b.id).toHaveLength(b.related.length)
      else expect(block.exists(), b.id).toBe(false)
    }
  })

  it('an id the data does not hold draws nothing, and neither does a chamber\'s link to itself', () => {
    const base = bp('dynamo')
    const none = draw({ ...base, related: [{ id: 'no-such-chamber', line: 'Points nowhere at all, so nothing is drawn for it.' }] })
    expect(none.find('[data-testid="bp-related"]').exists()).toBe(false)
    const self = draw({ ...base, related: [{ id: 'dynamo', line: 'Points to itself, so nothing is drawn for it either.' }, { id: 'foundry', line: 'Points to FOUNDRY LINE, which is drawn.' }] })
    expect(self.findAll('[data-testid^="bp-related-"]').map((a) => a.attributes('data-testid'))).toEqual(['bp-related-foundry'])
  })

  it('the label is in the English bundle, with the words the section falls back to', () => {
    expect((en as any).blueprintsView.section.related).toBe('See also')
    expect(draw(bp('foundry')).find('[data-testid="bp-related"]').text()).toContain((en as any).blueprintsView.section.related)
  })
})
