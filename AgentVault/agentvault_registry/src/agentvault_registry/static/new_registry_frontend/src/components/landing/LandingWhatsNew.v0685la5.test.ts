// V0685 (gwo_d3b0ba2b8ff1aa4af4d6c47d, 85-LA5; design C36): the strip draws a line whose bold words start the sentence as ONE sentence, and a
// line with a heading as a heading over its sentence. The release notes are replaced by a sample so the shapes are exact. Red on d05c824a8 (main):
// every line was a bold title over "the first sentence of the rest", so "The organization's audit trail" sat over "now records the acts of every door".
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({
  t: (_k: string, f?: string) => f ?? _k,
  tp: (_k: string, f: string, p: Record<string, unknown> = {}) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? '')),
}) }))
vi.mock('@/assets/docs/oracle/38_release_notes.md?raw', () => ({ default: `# Release Notes

## V0800

**For members**

- **A heading.** Its own whole sentence, under the heading. A second one.
- **The audit trail** now records the acts of every door, the agent door included. Another sentence.
- **The Guild checks the spend**, and a poster can take an order back. More.
- **Regulators can certify two more acts:** currency exchange and transfers between registries. More.

**For operators**

- **Operators only.** Not shown.
` }))

import LandingWhatsNew from './LandingWhatsNew.vue'

const stubs = { RouterLink: { props: ['to'], template: '<a><slot /></a>' } }
async function open() {
  const w = mount(LandingWhatsNew, { global: { stubs } })
  await vi.waitFor(() => expect(w.find('[data-testid=lp-news]').exists()).toBe(true), { timeout: 10000 })
  return w
}

describe('the What\'s new strip keeps whole sentences', () => {
  it('a line that starts its sentence in bold reads as that one sentence, the joint as the notes write it', async () => {
    const w = await open()
    const items = w.findAll('[data-testid=lp-news-item]')
    expect(items).toHaveLength(4)
    expect(items[1]!.text()).toBe('The audit trail now records the acts of every door, the agent door included.')
    expect(items[2]!.text()).toBe('The Guild checks the spend, and a poster can take an order back.')
    expect(items[3]!.text()).toBe('Regulators can certify two more acts: currency exchange and transfers between registries.')
    for (const i of [1, 2, 3]) expect(items[i]!.classes(), `item ${i}`).toContain('lwn-item--run')
  })

  it('a line with a heading is the heading over its own sentence, not a run', async () => {
    const w = await open()
    const first = w.findAll('[data-testid=lp-news-item]')[0]!
    expect(first.classes()).not.toContain('lwn-item--run')
    expect(first.find('strong').text()).toBe('A heading')
    expect(first.find('span').text()).toBe('Its own whole sentence, under the heading.')
  })

  it('no line opens with the tail of a sentence', async () => {
    const w = await open()
    for (const i of w.findAll('[data-testid=lp-news-item]')) expect(i.text()).toMatch(/^[A-Z]/)
    expect(w.find('[data-testid=lp-news-version]').text()).toBe('V0800')
  })
})
