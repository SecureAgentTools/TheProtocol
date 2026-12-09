import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0681 80-F5 ourchat 14 (gwo_3abe8d3868ab42cb8dac77a9): at 1440 the room's members panel overlapped itself: each row's buttons ran over the
 * names and over the next row, and a hand's permit line printed across three rows. The panel is one of the thread's sheets, a column flexbox
 * capped at 82vh that scrolls; its children shrank to fit before it scrolled, so each row collapsed to its 48 px floor while its wrapped content
 * spilled into the next. The sheet's children now keep their height (the sheet scrolls), and a member's row stacks: the name and its chips, then
 * the actions. Read from the view's style block (jsdom has no layout); the measurement on the real CSS is in the hand-in. RED before.
 */
const SRC = fs.readFileSync(path.resolve(__dirname, 'PocketOurStateThread.vue'), 'utf8')
const rule = (sel: string) => SRC.match(new RegExp(`\\n${sel.replace(/[.*+?^${}()|[\]\\>]/g, '\\$&')} \\{([^}]*)\\}`))?.[1] || ''

describe('the thread\'s sheets', () => {
  it('keep each child\'s height and scroll instead', () => {
    expect(rule('.ost-sheet > *')).toMatch(/flex-shrink:\s*0/)
  })
})

describe('a member\'s row in the members panel', () => {
  it('stacks: the name and its chips on a line of their own, then the actions', () => {
    expect(rule('.ost-member-row')).toMatch(/flex-wrap:\s*wrap/)
    expect(rule('.ost-member-name')).toMatch(/flex:\s*1 1 100%/)
    expect(rule('.ost-member-name')).toMatch(/flex-wrap:\s*wrap/)
    expect(rule('.ost-member-ops')).toMatch(/justify-content:\s*flex-start/)
  })
})
