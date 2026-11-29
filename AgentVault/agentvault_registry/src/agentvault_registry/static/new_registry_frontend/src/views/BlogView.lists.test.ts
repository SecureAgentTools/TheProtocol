/**
 * V0676 76-BV (order gwo_b6ce094328c8e5bb0215dc12): a post's lists show their markers in the app.
 *
 * Every list in the journal is a plain <ul> or <ol> (200 and 6 today). The app's base styles reset lists to `list-style: none`, and the
 * post's own rule set only their margin and indent, so in the app a list read as indented paragraphs with no bullet (measured on
 * theprotocol.cloud/#/blog/someone-to-answer-to: list-style-type "none"), while the journal's static page of the same post showed
 * them ("disc"). The post's rule names the markers now, and the stylesheet keeps them.
 */
import { describe, it, expect } from 'vitest'
import source from './BlogView.vue?raw'

const style = source.slice(source.indexOf('<style'))
const posts = source.slice(0, source.indexOf('<style'))
/** The rule whose selector is exactly `sel` (at a line's start), not a longer selector list that ends with it. */
const rule = (sel: string) => {
  const i = style.indexOf(`\n${sel} {`)
  return i < 0 ? '' : style.slice(i + 1, style.indexOf('}', i) + 1)
}

describe('the journal: a post\'s lists keep their markers in the app (76-BV)', () => {
  it('the journal\'s lists are plain lists (no class of their own a marker rule would miss)', () => {
    expect((posts.match(/<ul>/g) || []).length).toBeGreaterThan(50)
    expect(posts).not.toMatch(/<ul [^>]*class=/)
    expect(posts).not.toMatch(/<ol [^>]*class=/)
  })

  it('a bulleted list shows a disc, a numbered list its numbers, a nested bulleted list a circle', () => {
    expect(rule('.bl-content :deep(ul)')).toMatch(/list-style:\s*disc outside/)
    expect(rule('.bl-content :deep(ol)')).toMatch(/list-style:\s*decimal outside/)
    expect(rule('.bl-content :deep(ul ul)')).toMatch(/list-style:\s*circle outside/)
  })
})
