import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0669 T11 (finding 5 of V2's walk): "his own line floats with an oversized avatar" did NOT reproduce on the sandbox (own lines sit right, the avatar small beside the
 * name); EU's room waits on a developer login (card apr_20ea2b15). This is the standing check so a regression shows: an own line aligns right, an author line shows
 * the extra-small identity, and the sender's name ends in an ellipsis inside the bubble (finding 2). It reads the thread's source: what the browser lays out is the
 * before/after shots in the hand-in.
 */
const src = readFileSync(resolve(__dirname, 'PocketOurStateThread.vue'), 'utf8')
const osi = readFileSync(resolve(__dirname, '../../components/ourstate/OurStateIdentity.vue'), 'utf8')

describe('own-line alignment and avatar size', () => {
  it('my line aligns to the right, theirs to the left', () => {
    expect(src).toMatch(/\.ost-msg\.mine \{ align-self: flex-end; \}/)
    expect(src).toMatch(/\.ost-msg \{[^}]*align-self: flex-start;/)
  })
  it('every author line draws the extra-small identity, never a larger size', () => {
    const authors = [...src.matchAll(/<OurStateIdentity v-else :ptype="identityKind\(m\.sender_ptype\)"[\s\S]*?\/>/g)].map((m) => m[0])
    expect(authors.length).toBeGreaterThan(0)
    for (const a of authors) expect(a).toContain('size="xs"')
  })
  it('an author name ends in an ellipsis inside its bubble, at any width (finding 2)', () => {
    expect(osi).toMatch(/\.osi-name \{[^}]*text-overflow: ellipsis;[^}]*min-width: 0;/)
    expect(osi).toMatch(/\.osi \{[^}]*max-width: 100%;[^}]*min-width: 0;/)
    expect(src).toMatch(/\.ost-author \{ max-width: 100%; min-width: 0; \}/)
  })
})
