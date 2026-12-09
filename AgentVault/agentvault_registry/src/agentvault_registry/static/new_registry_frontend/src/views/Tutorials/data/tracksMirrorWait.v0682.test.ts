/**
 * V0682 82-TW: Registry A learns an agent made on Registry B from B's card, which A's federation sync pulls on a cycle; the
 * V0681 walk saw it arrive 25 to 40 seconds after the agent was made. A step that asks Registry A for such an agent waits
 * for it: it asks again while the answer is 404, every few seconds, for a bounded time the person sees, instead of
 * failing on the first read. RED on 3ccdaaf61: the two lookups (cross-registry commerce, federated settlements).
 */
import { describe, expect, it } from 'vitest'
import { allTracks } from './trackDefinitions'
import type { TutorialTrack } from '../types/tutorial.types'

/** The values a track captures from a step it runs on Registry B (an agent made there). */
const madeOnB = (t: TutorialTrack) =>
  new Set(t.steps.filter((s) => s.apiCall.targetBase).flatMap((s) => (s.captures || []).map((c) => c.key)))
const LOOKUP = /^\/agents\/by-did\/\$(\w+)$/
const lookups = allTracks.flatMap((t) => {
  const b = madeOnB(t)
  return t.steps
    .filter((s) => !s.apiCall.targetBase && s.apiCall.method === 'GET' && LOOKUP.test(s.apiCall.path) && b.has(LOOKUP.exec(s.apiCall.path)![1]))
    .map((s) => ({ id: `${t.id}/${s.id}`, s }))
})

describe('a step that asks Registry A for an agent made on Registry B waits for its card (V0682 82-TW)', () => {
  it('finds the lookups (a check over nothing passes)', () => {
    expect(lookups.map((l) => l.id).sort()).toEqual(['cross-registry-commerce/xrc-receiver-on-a', 'federated-settlements/defendant-on-a'])
  })

  it('each asks again on 404, every 3 to 10 s, for 60 to 120 s (the card arrived after 25 to 40 s)', () => {
    for (const { id, s } of lookups) {
      const w = s.apiCall.retryWhile
      expect(w, id).toBeTruthy()
      expect(w!.statusCodes, id).toEqual([404])
      expect(w!.everySeconds, id).toBeGreaterThanOrEqual(3)
      expect(w!.everySeconds, id).toBeLessThanOrEqual(10)
      expect(w!.upToSeconds, id).toBeGreaterThanOrEqual(60)
      expect(w!.upToSeconds, id).toBeLessThanOrEqual(120)
    }
  })

  it('its text says it waits, and no longer asks the person to press Execute again', () => {
    for (const { id, s } of lookups) {
      expect(s.explanation, id).toMatch(/asks again/)
      expect(s.explanation, id).not.toMatch(/press Execute again/)
    }
  })

  it('only a read is asked again: no step that writes carries the wait', () => {
    const waiting = allTracks.flatMap((t) => t.steps.filter((s) => s.apiCall.retryWhile).map((s) => `${t.id}/${s.id} ${s.apiCall.method}`))
    expect(waiting.length).toBeGreaterThanOrEqual(2)
    expect(waiting.filter((x) => !x.endsWith(' GET'))).toEqual([])
  })
})
