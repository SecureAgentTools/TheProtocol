import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0683 83-TU: every track the hub lists has its row in the achievement catalog (migration 0314), under the type the runner
 * records. RED on fe0bba062: no migration seeds the catalog, and each finished track's record answered 404.
 */
import { achievementTypeFor } from './tutorialRunnerStore'
import { allTracks } from '../data/trackDefinitions'

const migration = readFileSync(resolve(__dirname, '../../../../../../../../alembic/versions/0314_tutorial_achievements.py'), 'utf8')
const seeded = new Map([...migration.matchAll(/\("(tutorial_\w+|all_tutorials_complete)",\s*"([^"]+)"\)/g)].map((m) => [m[1], m[2]]))

describe('the achievement catalog the tutorials record into', () => {
  it('has one row per listed track, named as the track is (a dash in a title reads as a colon)', () => {
    for (const t of allTracks) {
      expect(seeded.get(achievementTypeFor(t.id)), t.id).toBe(t.title.replace(' — ', ': '))
    }
  })

  it('has the row of finishing them all, and no row for a track that is gone', () => {
    expect(seeded.has('all_tutorials_complete')).toBe(true)
    expect([...seeded.keys()].filter((k) => k !== 'all_tutorials_complete').sort())
      .toEqual(allTracks.map((t) => achievementTypeFor(t.id)).sort())
  })
})
