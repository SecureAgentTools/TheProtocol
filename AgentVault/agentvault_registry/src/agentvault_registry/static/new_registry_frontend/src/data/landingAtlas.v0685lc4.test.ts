// V0685 85-LC4: the story page's three blueprints, chosen for range and not by number, read from the generated atlas and
// checked against the blueprint data itself (a second road to the same facts): finance, trade and machines at work, each
// with the promise its card carries. The flagship trio the classic page shows stays the tier-1 blueprints.
// RED on 2b5f44619: the atlas had no range pick, and the story showed 01, 02 and 03.
import { describe, expect, it } from 'vitest'
import { BLUEPRINTS } from '@/data/blueprints'
import atlas from './landingAtlas.generated.json'

describe("the story's three blueprints show the atlas's range", () => {
  it('MERIDIAN, HANSA and FOUNDRY LINE, word for word from the data, each with its promise', () => {
    const picked = ['meridian', 'hansa', 'foundry'].map((id) => BLUEPRINTS.find((b) => b.id === id))
    expect(picked.every(Boolean), 'the control: the data holds all three').toBe(true)
    expect(atlas.range).toEqual(picked.map((b) => ({ rank: b!.rank, id: b!.id, system: b!.systemName, industry: b!.industry, promise: b!.promise })))
    // the classic page keeps its flagship trio, the tier-1 blueprints
    expect(atlas.featured.map((f) => f.id)).toEqual([...BLUEPRINTS].filter((b) => b.tier === 1).sort((a, b) => a.rank - b.rank).map((b) => b.id))
  })

  it('three different industries, and not simply the first three by number', () => {
    expect(new Set(atlas.range.map((r) => r.industry)).size).toBe(3)
    expect(atlas.range.map((r) => r.rank)).not.toEqual([1, 2, 3])
  })
})
