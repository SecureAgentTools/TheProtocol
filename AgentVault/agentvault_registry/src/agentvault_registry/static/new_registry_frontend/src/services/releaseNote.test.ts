import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { releaseNoteParts } from './releaseNote'

/**
 * V0681 80-F5 op-policy 4 (gwo_3abe8d3868ab42cb8dac77a9): the release channel printed the kit's whole release note (1.0.0-beta.40, 1,549
 * characters, one line) as a single dense paragraph full of build names. The page now shows its lead sentence and its "New since ..." list as a
 * list, and keeps the whole note, build names included, behind "Read the full note". The fixture is beta.40's note as the public channel serves
 * it. RED before: the module did not exist.
 */
const NOTE = fs.readFileSync(path.resolve(__dirname, '__fixtures__/kit_note_beta40.txt'), 'utf8')

describe('a kit release note in parts', () => {
  it('leads with its first sentence', () => {
    expect(releaseNoteParts(NOTE).lead).toBe('1.0.0-beta.40: what production runs on V0679 (2026-11-29), its stable release.')
  })
  it('lists what is new, one item per line', () => {
    const p = releaseNoteParts(NOTE)
    expect(p.heading).toBe('New since beta.39 (V0676 to V0679)')
    expect(p.items.length).toBeGreaterThanOrEqual(10)
    expect(p.items[0]).toBe("regulator frames certify a frame's cloud operators too, through the parent frame's relay, and a frame refuses a certificate naming one of its operators")
    expect(p.items[p.items.length - 1]).toBe('under enforce, a policy OPA does not hold refuses instead of allowing')
  })
  it('keeps the build names out of the lead and the list', () => {
    const p = releaseNoteParts(NOTE)
    for (const w of ['teg0677b', 'es0677', 'board5', 'frames1', '0303']) {
      expect([p.lead, ...p.items].join(' ')).not.toContain(w)
      expect(NOTE).toContain(w)                       // still in the full note
    }
  })
  it('reads a note without a list as its lead alone, and an empty note as empty', () => {
    expect(releaseNoteParts('A small fix. Nothing else.')).toEqual({ lead: 'A small fix.', heading: null, items: [] })
    expect(releaseNoteParts('')).toEqual({ lead: '', heading: null, items: [] })
  })
  it('is what the release channel shows', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../views/AdminReleaseChannel.vue'), 'utf8')
    expect(src).toMatch(/import \{[^}]*releaseNoteParts[^}]*\} from '@\/services\/releaseNote'/)
    expect(src).toContain('data-testid="rc-note-full"')
  })
})
