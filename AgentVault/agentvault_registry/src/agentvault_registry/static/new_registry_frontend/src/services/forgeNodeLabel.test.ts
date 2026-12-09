import { describe, expect, it } from 'vitest'
import { forgeNodeLines } from './forgeNodeLabel'

/**
 * V0681 80-F2 forge 4 (gwo_04aab06be9d3a1446055510f): the lineage tree cut names at 20 characters ("Lantern Templates (d", "Lantern Lookup
 * (demo"). A name now breaks between words over at most two lines; a word longer than a line, or a third line, ends in an ellipsis (the node's
 * tooltip carries the whole name). RED before: the module did not exist.
 */
describe('a lineage node\'s name', () => {
  it('breaks between words, never inside one', () => {
    expect(forgeNodeLines('Lantern Templates (demo)')).toEqual(['Lantern Templates', '(demo)'])
    expect(forgeNodeLines('Lantern Lookup (demo)')).toEqual(['Lantern Lookup', '(demo)'])
  })
  it('keeps a short name on one line', () => {
    expect(forgeNodeLines('Root agent')).toEqual(['Root agent'])
  })
  it('ends a word longer than a line with an ellipsis', () => {
    expect(forgeNodeLines('forge-a-gen-1-supercalifragilistic')).toEqual(['forge-a-gen-1-super…'])
  })
  it('ends a name that needs a third line with an ellipsis on the second', () => {
    const lines = forgeNodeLines('Lantern Errand Runner of the Night Market (demo)')
    expect(lines.length).toBe(2)
    expect(lines[1].endsWith('…')).toBe(true)
    for (const l of lines) expect(l.length).toBeLessThanOrEqual(20)
  })
  it('reads an empty name as empty', () => {
    expect(forgeNodeLines('')).toEqual([''])
  })
})
