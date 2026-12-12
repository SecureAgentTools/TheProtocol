import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * 84-PS, B8 (the Pocket discovery, 83-PD): in a room on a phone the header's name was cut to "Probe 84A": the header row left the name
 * 92 px and "Probe 84AB" needs 101, and the narrow rule held it to one clipped line. The name now wraps to two lines (a longer one ends
 * in an ellipsis on the second); a short window (a keyboard open) keeps its one line (V0663, PocketOurStateThread.shortViewport.test.ts).
 * jsdom lays nothing out: this reads the source, and what the browser draws is the 390 px before/after shots in the hand-in.
 */
const src = readFileSync(resolve(__dirname, 'PocketOurStateThread.vue'), 'utf8')
const rule = (selector: string): string => {
  const i = src.indexOf(`${selector} {`)
  expect(i, `a rule for ${selector}`).toBeGreaterThan(-1)
  return src.slice(i, src.indexOf('}', i) + 1)
}

describe('a room name in a narrow pane (a phone)', () => {
  it('the title text sits in its own element, inside the room head', () => {
    expect(src).toMatch(/<span class="ost-room-title">[\s\S]*?<span class="ost-room-name" data-testid="ost-room-name">\{\{ room\.title \|\| t\('ourstate\.rooms\.room', 'Org room'\) \}\}<\/span>/)
  })

  it('does not hold the name to one clipped line', () => {
    expect(rule('.ost--narrow .ost-room-title')).not.toMatch(/white-space:\s*nowrap/)
    expect(rule('.ost--narrow .ost-room-name')).not.toMatch(/white-space:\s*nowrap/)
  })

  it('wraps it to at most two lines, breaking inside a long word, shrinking with the row', () => {
    const r = rule('.ost--narrow .ost-room-name')
    expect(r).toMatch(/-webkit-line-clamp:\s*2/)
    expect(r).toMatch(/overflow:\s*hidden/)
    expect(r).toMatch(/overflow-wrap:\s*anywhere/)
    expect(r).toMatch(/min-width:\s*0/)
  })

  it('a short window keeps the name on one line (V0663)', () => {
    const media = src.slice(src.indexOf('@media (max-height: 560px)'))
    const r = media.slice(media.indexOf('.ost--narrow .ost-room-name'), media.indexOf('}', media.indexOf('.ost--narrow .ost-room-name')) + 1)
    expect(r).toMatch(/white-space:\s*nowrap/)
    expect(r).toMatch(/text-overflow:\s*ellipsis/)
  })
})
