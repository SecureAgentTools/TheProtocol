import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ChatChromeFold from './ChatChromeFold.vue'

// V0669 T11: the fold is a native <details>: closed it shows one line, open it shows the slot; unfolded it is the slot as before.
describe('ChatChromeFold', () => {
  const slot = { default: '<p data-testid="inner">Hosted by EU, the operator can read this thread.</p>' }
  it('folded: one summary line, the text behind it, closed by default', () => {
    const w = mount(ChatChromeFold, { props: { folded: true, label: 'Hosting and privacy' }, slots: slot })
    const d = w.get('[data-testid="chrome-fold"]')
    expect(d.element.tagName).toBe('DETAILS')
    expect((d.element as HTMLDetailsElement).open).toBe(false)
    expect(w.get('[data-testid="chrome-fold-toggle"]').text()).toBe('Hosting and privacy')
    expect(w.find('[data-testid="inner"]').exists()).toBe(true)          // in the DOM (a <details> hides it), so nothing is removed
  })
  it('opened, the text is the one that was there', () => {
    const w = mount(ChatChromeFold, { props: { folded: true, label: 'Hosting and privacy' }, slots: slot })
    ;(w.get('[data-testid="chrome-fold"]').element as HTMLDetailsElement).open = true
    expect(w.get('[data-testid="inner"]').text()).toContain('the operator can read this thread')
  })
  it('not folded (a wide pane): the slot as it always was, no summary', () => {
    const w = mount(ChatChromeFold, { props: { folded: false, label: 'Hosting and privacy' }, slots: slot })
    expect(w.find('[data-testid="chrome-fold"]').exists()).toBe(false)
    expect(w.find('[data-testid="chrome-open"]').exists()).toBe(true)
    expect(w.get('[data-testid="inner"]').text()).toContain('Hosted by EU')
  })
})
