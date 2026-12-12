import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0684 83-PF: with a Discover filter on and nothing typed, the list appended other registries' agents (the
 * cross-currency rescue) and the federated index's rows after the filtered page, unfiltered; only a typed search
 * left them out. Now the folded rows come from one place, judged by the request the page is
 * asked with (services/discovery/foldedRows.ts, whose tests carry the behaviour). The view is too large to mount here
 * (see Discovery.quantum.test.ts), so this reads the SFC. BASE (fe0bba062): the view folds the rescue and the index
 * without any filter.
 */
const src = fs.readFileSync(path.resolve(__dirname, 'Discovery.vue'), 'utf8')
const block = (from: string, to: string) => {
  const a = src.indexOf(from)
  expect(a, from).toBeGreaterThan(-1)
  return src.slice(a, src.indexOf(to, a))
}

describe('Discover folds in only the rows a filter selects', () => {
  it('the folded rows are judged by the request the page is asked with, the registry choice included', () => {
    const folded = block('const folded = computed', '\n}))')
    expect(folded).toContain('foldRows({')
    for (const part of ['page: searchResults.value', 'foreign: foreignAgents.value', 'index: indexAgents.value',
      'includeUnbonded: !!filters.include_unbonded', 'params: buildDiscoverParams(0)',
      "everyOtherRegistry: registryFilter.value === 'federated' && selectedFrames.value.size === 0", 'toRow: indexRowToAgent']) {
      expect(folded, part).toContain(part)
    }
  })

  it('the rescue, the index rows and the withheld count are the folded ones, and nothing else is appended', () => {
    expect(src).toContain('const foreignExtras = computed(() => folded.value.foreign)')
    expect(src).toContain('const indexOnlyAgents = computed(() => folded.value.index)')
    expect(src).toContain('const indexWithheld = computed(() => folded.value.withheld)')
    const list = block('const filteredResults = computed', '\n})')
    expect(list).toContain('const all = [...searchResults.value, ...foreignExtras.value, ...indexOnlyAgents.value]')
    // no second path builds either source from the raw lists
    expect(src.match(/foreignAgents\.value\.filter\(/g), 'the rescue is filtered only in the module').toBeNull()
    expect(src.match(/indexAgents\.value\.filter\(/g), 'the index is filtered only in the module').toBeNull()
  })

  it('every Discover filter is in the request the folded rows are judged by', () => {
    const req = block('function buildDiscoverParams(', '\n}')
    for (const part of ['q: searchQuery.value', 'origins,', 'pricing:', 'tag: filters.tag', 'verified_only: filters.is_certified',
      'active_24h: filters.is_online', 'bonded_only: filters.bonded_only', 'answerable_only:', 'quantum:', 'physical:', 'compute:']) {
      expect(req, part).toContain(part)
    }
  })

  it('folded is declared after the refs the request reads (a computed above its refs is a TDZ error on first render)', () => {
    const at = src.indexOf('const folded = computed')
    for (const decl of ['const searchQuery = ref', 'const registryFilter = ref', 'const filters = reactive', 'const selectedFrames = ref',
      'const availableFrameOptions = computed', 'const quantumFilters = ref', 'const physicalFilters = ref', 'const computeFilters = ref',
      'const searchResults = ref', 'const foreignAgents = ref', 'const indexAgents = ref']) {
      const d = src.indexOf(decl)
      expect(d, decl).toBeGreaterThan(-1)
      expect(d, `${decl} comes before folded`).toBeLessThan(at)
    }
  })
})
