// V0679 79-JP: a demonstration authority is framed as one: a caution frame with DEMONSTRATION AUTHORITY on it, and a sentence that says what it is not.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DemonstrationAuthorityFrame from './DemonstrationAuthorityFrame.vue'

describe('the demonstration authority frame', () => {
  it('says DEMONSTRATION AUTHORITY on the frame, holds what it frames, and says it authorizes nothing', () => {
    const w = mount(DemonstrationAuthorityFrame, { slots: { default: '<p data-testid="inside">Rosa Regulator</p>' } })
    const f = w.find('[data-testid="demo-authority-frame"]')
    expect(f.exists()).toBe(true)
    expect(f.find('[data-testid="demo-authority-legend"]').text()).toBe('DEMONSTRATION AUTHORITY')
    expect(f.find('[data-testid="inside"]').text()).toBe('Rosa Regulator')
    const note = f.find('[data-testid="demo-authority-note"]').text()
    expect(note).toMatch(/not a (real )?regulator/i)
    expect(note).toMatch(/authorizes nothing/i)
    // the frame is named for a screen reader, not only drawn
    expect(f.attributes('role')).toBe('group')
    expect(f.attributes('aria-label')).toBe('DEMONSTRATION AUTHORITY')
  })
  it('a caller may say more in its own words, and the frame still says what it is', () => {
    const w = mount(DemonstrationAuthorityFrame, { props: { note: 'Held from a demonstration authority: this registry holds no authorization.' } })
    expect(w.find('[data-testid="demo-authority-note"]').text()).toBe('Held from a demonstration authority: this registry holds no authorization.')
    expect(w.find('[data-testid="demo-authority-legend"]').text()).toBe('DEMONSTRATION AUTHORITY')
  })
})
