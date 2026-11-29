/**
 * Batch B P7: the docs search finds what a figure shows (its legend, its capabilities, its walkthrough), which the
 * index used to drop with every other fence; code in a fence still drops out.
 */
import { describe, it, expect } from 'vitest'
import { buildSearchIndex, searchDocs } from './useDocsSearchIndex'

const CHAPTER = [
  '# The map',
  '',
  '## What the pieces make together',
  '',
  'Some prose about the map.',
  '',
  '```mermaid',
  'flowchart LR',
  '  CHAT["OurChat"] --> GUILD["Guild"]',
  '```',
  '',
  '```archmap',
  'id: capmap',
  'kind: map',
  'node CHAT | OurChat | Rooms and typed cards. | /docs/34',
  'node GUILD | The Guild | Orders, bids and escrow. | /docs/41',
  'cap commission | Commissioning work across registries | One organization posts, a stranger elsewhere delivers. | CHAT GUILD',
  'breaks GUILD | commission | Without escrow nobody delivers to a stranger.',
  '```',
  '',
  '```python',
  'zanzibar_quuxify = 1',
  '```',
].join('\n')

describe('the docs search and the figures', () => {
  buildSearchIndex([{ id: '35', number: '35', title: 'The Architecture', content: CHAPTER }], 'searchtest')

  it("finds a capability by its words, in the figure's own section", () => {
    const hits = searchDocs('commissioning stranger', 5, 'searchtest')
    expect(hits.length).toBeGreaterThan(0)
    expect(hits[0].headingText).toBe('What the pieces make together')
  })

  it("finds a block's purpose and a break's reason", () => {
    expect(searchDocs('typed cards', 5, 'searchtest').length).toBeGreaterThan(0)
    expect(searchDocs('escrow nobody delivers', 5, 'searchtest').length).toBeGreaterThan(0)
  })

  it('still leaves code out', () => {
    expect(searchDocs('zanzibar_quuxify', 5, 'searchtest')).toEqual([])
    expect(searchDocs('flowchart', 5, 'searchtest')).toEqual([])
  })
})
