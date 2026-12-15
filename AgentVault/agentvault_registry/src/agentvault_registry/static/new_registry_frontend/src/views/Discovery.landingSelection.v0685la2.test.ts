import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0685 85-LA2: the landing mounts this view with selection="landing" and gets the registry's landing selection (the
 * frame's pins, then its rule) as the whole grid; /explore mounts it without one and keeps its own request and order.
 * The view is too large to mount here (see Discovery.quantum.test.ts), so this reads the SFC. RED on 43a92ea8f: the
 * view had no selection.
 */
const src = fs.readFileSync(path.resolve(__dirname, 'Discovery.vue'), 'utf8')
const block = (from: string, to: string) => {
  const a = src.indexOf(from)
  expect(a, from).toBeGreaterThan(-1)
  return src.slice(a, src.indexOf(to, a))
}

describe('Discovery and the landing selection (V0685 85-LA2)', () => {
  it('takes a selection prop, the landing\'s only', () => {
    expect(block('const props = withDefaults(defineProps<', '>()')).toContain("selection?: 'landing'")
  })

  it('asks for the selection only when it is mounted with one', () => {
    const req = block('function buildDiscoverParams(', '\n}')
    expect(req).toContain("...(props.selection === 'landing' ? { selection: 'landing' as const } : {}),")
    // nothing else in the view names a selection for the request
    expect(src.match(/selection: 'landing'/g)?.length).toBe(1)
  })

  it('shows the selection as the whole grid: nothing folded in after it', () => {
    const list = block('const filteredResults = computed', '\n})')
    const sel = list.indexOf('if (props.selection) return searchResults.value.slice(0, props.previewLimit)')
    expect(sel).toBeGreaterThan(-1)
    expect(sel).toBeLessThan(list.indexOf('const all = [...searchResults.value, ...foreignExtras.value, ...indexOnlyAgents.value]'))
  })

  it("hides the proven order's explanation under a selection (its order is the selection's)", () => {
    expect(src).toContain(`v-if="filters.sort_by === 'proven' && !selection"`)
    expect(src).not.toContain(`v-if="filters.sort_by === 'proven'"\n`)
  })

  it("leaves /explore's default order as it was", () => {
    expect(src).toContain("sort_by: 'proven' as string,")
    expect(block('function buildDiscoverParams(', '\n}')).toContain('sort: sortMap[filters.sort_by] || filters.sort_by,')
  })
})
