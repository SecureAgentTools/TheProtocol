import { describe, it, expect } from 'vitest'
import { allTracks } from './trackDefinitions'
import chapter from '@/assets/docs/oracle/13_tutorials.md?raw'
import welcome from '@/assets/docs/oracle/00_welcome.md?raw'

/**
 * V0682 82-SM: the tutorials chapter (docs 13) states how many tracks the hub lists, draws each in its map after the
 * tracks it builds on, and gives each an entry with its steps, minutes and badge, all as the track definitions say; the
 * welcome chapter names the same count. The chapters said sixteen while the hub listed seventeen, the Guild agreed-test
 * track had no entry and no node, and six entries counted steps their tracks no longer have.
 *
 * A title is compared by its letters and digits (the chapter writes "CI/CD: Ship an Agent" for the hub's card title).
 * The map leaves out an edge another path already implies (Agent Lifecycle before Units & Fees before AGORA Trading), so
 * each drawn edge must be a prerequisite and each prerequisite must be reachable.
 */
const key = (title: string) => title.toLowerCase().replace(/[^a-z0-9]+/g, '')
const NUMBERS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve',
  'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen', 'twenty']

function chapterMap() {
  const block = chapter.split('```mermaid')[1]?.split('```')[0] ?? ''
  const nodes = new Map<string, string>()
  for (const m of block.matchAll(/^\s*(T\d+)\["([^"]+)"\]/gm)) {
    nodes.set(m[1], key(m[2].replace(/<br\/>/g, ' ').replace(/\(no prerequisite\)/, '')))
  }
  const parents = new Map<string, Set<string>>()
  for (const m of block.matchAll(/^\s*(T\d+)\s*-->\s*(T\d+)\s*$/gm)) {
    const to = nodes.get(m[2]) ?? m[2]
    if (!parents.has(to)) parents.set(to, new Set())
    parents.get(to)!.add(nodes.get(m[1]) ?? m[1])
  }
  const ancestors = (k: string, seen = new Set<string>()): Set<string> => {
    for (const p of parents.get(k) ?? []) if (!seen.has(p)) { seen.add(p); ancestors(p, seen) }
    return seen
  }
  return { nodes, parents, ancestors }
}

describe('the tutorials chapter lists the tracks the hub lists', () => {
  it("states the hub's count, and so does the welcome chapter", () => {
    const m = chapter.match(/The hub lists (\d+) tracks\./)
    expect(m, 'the sentence that states the count').not.toBeNull()
    expect(Number(m![1])).toBe(allTracks.length)
    expect(welcome).toContain(`against the sandbox, in ${NUMBERS[allTracks.length]} tracks:`)
  })

  it('gives each track an entry with its steps, minutes and badge', () => {
    const entries = [...chapter.matchAll(/^### (.+) \((\d+) steps, about (\d+) minutes, badge "([^"]+)"\)$/gm)]
      .map((m) => ({ key: key(m[1]), steps: Number(m[2]), minutes: Number(m[3]), badge: m[4] }))
    expect(entries.map((e) => e.key).sort()).toEqual(allTracks.map((t) => key(t.title)).sort())
    for (const t of allTracks) {
      const e = entries.find((x) => x.key === key(t.title))!
      expect({ steps: e.steps, minutes: e.minutes, badge: e.badge }, t.id)
        .toEqual({ steps: t.steps.length, minutes: t.estimatedMinutes, badge: t.completionTitle })
    }
  })

  it('draws each track once in the map, after the tracks it builds on', () => {
    const { nodes, parents, ancestors } = chapterMap()
    const byId = new Map(allTracks.map((t) => [t.id, key(t.title)]))
    expect([...nodes.values()].sort()).toEqual(allTracks.map((t) => key(t.title)).sort())
    expect(new Set(nodes.values()).size).toBe(nodes.size)
    for (const t of allTracks) {
      const want = new Set((t.prerequisites ?? []).map((p) => byId.get(p) ?? p))
      const drawn = parents.get(key(t.title)) ?? new Set<string>()
      expect([...drawn].filter((p) => !want.has(p)), `${t.id}: an edge from a track it does not build on`).toEqual([])
      const reach = ancestors(key(t.title))
      expect([...want].filter((p) => !reach.has(p)), `${t.id}: a prerequisite the map does not reach`).toEqual([])
    }
  })
})
