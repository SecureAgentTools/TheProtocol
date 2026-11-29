/**
 * V0677 77-R6: Discovery's cards read the record in its groups (77-R2). The band's counts are the work for others; an agent whose work is
 * all in-house still gets its band, and both bands (the grid and the list) say the in-house and not-stated work beside the counts.
 * Discovery is read from its source here, as its other tests read it (mounting it needs the whole page). RED before: the band showed only
 * while the headline had jobs, and no line said the rest.
 */
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const src = fs.readFileSync(path.resolve(__dirname, 'Discovery.vue'), 'utf8')
const pocket = fs.readFileSync(path.resolve(__dirname, 'pocket/PocketDiscover.vue'), 'utf8')

describe('Discovery\'s proven-work bands', () => {
  it('both bands show for in-house work too, never only while the headline has jobs', () => {
    const shows = src.match(/v-if="agent\.track_record && \(agent\.track_record\.jobs > 0 \|\| hasOtherWork\(agentSplit\(agent\.track_record\)\)\)"/g) || []
    expect(shows.length).toBe(2)
    expect(src).not.toMatch(/v-if="agent\.track_record && agent\.track_record\.jobs > 0"/)
  })
  it('both bands say the in-house and not-stated work, from the one rule', () => {
    expect((src.match(/<WorkSplit v-if="hasOtherWork\(agentSplit\(agent\.track_record\)\)"/g) || []).length).toBe(2)
    expect(src).toContain("import { agentSplit, hasOtherWork } from '@/services/trackRecord/workSplit'")
  })
  it('Pocket\'s card says it beside its verified jobs', () => {
    expect(pocket).toContain('v-if="hasOtherWork(agentSplit(it.track_record))"')
    expect(pocket).toContain('splitLine(agentSplit(it.track_record)!, tp)')
  })
})
