// V0686 (86-BP): the classic page's flagship list is the atlas's, whatever its length. The grid no longer pins three columns, so a
// fourth flagship does not wrap alone; the single column under 1024 px stays. Red on 60a86699b: `repeat(3, 1fr)`.
import { describe, expect, it } from 'vitest'
import source from './LandingPage.vue?raw'

const rule = (sel: string) => {
  const m = new RegExp(`^${sel.replace('.', '\\.')} \\{([^}]*)\\}`, 'm').exec(source)
  expect(m, `${sel} is styled`).not.toBeNull()
  return m![1]!
}

describe('the flagship grid follows the list', () => {
  it('it lays out as many columns as fit, not three', () => {
    const css = rule('.lbp-featured')
    expect(css).toMatch(/grid-template-columns: repeat\(auto-fit, minmax\(/)
    expect(css).not.toMatch(/repeat\(3/)
  })

  it('under 1024 px it is one column, as before', () => {
    expect(source).toMatch(/@media \(max-width: 1024px\) \{\s*\.lbp-featured \{ grid-template-columns: 1fr; \}/)
  })
})
