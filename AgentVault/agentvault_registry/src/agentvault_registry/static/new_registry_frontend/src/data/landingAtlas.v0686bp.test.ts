// V0686 (86-BP): FOUNDRY LINE is a Tier I chamber, so the classic page's flagship list (the atlas's `featured`, the tier-1 blueprints)
// holds four, while the story page keeps the three it picks for range. The atlas file is generated: a stale file is the failure.
// Red on 60a86699b: three flagships, and CRUCIBLE FIELD's industry in the index reads its old words.
import { describe, expect, it } from 'vitest'
import { BLUEPRINTS } from '@/data/blueprints'
import atlas from './landingAtlas.generated.json'

describe('the atlas follows the 86-BP data', () => {
  it('the flagship list is the Tier I chambers in rank order: MERIDIAN, HANSA, SCRIVENER and FOUNDRY LINE', () => {
    expect(atlas.featured.map((f) => f.id)).toEqual(['meridian', 'hansa', 'scrivener', 'foundry'])
    expect(atlas.featured.map((f) => f.id)).toEqual([...BLUEPRINTS].filter((b) => b.tier === 1).sort((a, b) => a.rank - b.rank).map((b) => b.id))
  })

  it('the story page keeps its three, and each card reads the promise the chamber carries', () => {
    expect(atlas.range.map((f) => f.id)).toEqual(['meridian', 'hansa', 'foundry'])
    for (const r of atlas.range) expect(r.promise, r.id).toBe(BLUEPRINTS.find((b) => b.id === r.id)!.promise)
  })

  it('the index names CRUCIBLE FIELD\'s widened industry, and every row still reads the data', () => {
    const row = atlas.index.find((r) => r.id === 'crucible')!
    expect(row.industry).toBe('Research, Model Evaluation and Specialized Compute')
    for (const r of atlas.index) expect(r.industry, r.id).toBe(BLUEPRINTS.find((b) => b.id === r.id)!.industry)
  })
})
