/**
 * 83-ST item 2 (the Switches page, #/admin/switches, on the Commander's printout and on a phone). Reproduced first on sandbox-a (V0682) at 1440, 820, 600,
 * 480, 393 and 360 px and in print at A4 width, with the enforcement policy's row expanded:
 *   (a) at 393 px the enforcement policy card and the automatic-slash card were 1,363 px wide inside a 393 px page, so a reader saw the left third of
 *       each table: the grid's single column was `1fr`, whose minimum is the widest table's narrowest width, not 0;
 *   (b) an expanded switch's detail ran the whole width of a table wider than the screen, so its sentences were cut at the screen's edge, and in print the
 *       boxes clipped their tables ("Waits for an admin's rev", "read by the TEG fr") because a box that scrolls on screen has nowhere to scroll on paper;
 *   (c) at 1440 px, with the two cards side by side (562 px each), the Actions chips were cut mid-word (`slash_l|iquid`, `pause_r|ewards`, `slash_s|take`):
 *       a chip with `overflow-wrap: anywhere` lets the table's auto layout shrink its column to ONE character; and the policy card was stretched to 7,005 px by the
 *       long peers card beside it.
 * jsdom lays nothing out, so the rules are read from the view's own style (PublicFirms.layout.test.ts's pattern) and the measurement was made in a browser
 * (handins_v0683/83-ST_switches_{before,after}_*.png and the measurement lines of 83-ST.md). The detail's structure is read from a mount.
 * RED on 47ff62977 (v0683/83-sn): none of these rules exist.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const SRC = fs.readFileSync(path.join(__dirname, 'AdminSwitches.vue'), 'utf8')
const STYLE = SRC.slice(SRC.indexOf('<style scoped>'))

/** the declarations of the rule(s) whose selector list contains `selector`, outside any @media, joined */
function rule(selector: string, block: 'screen' | 'phone' | 'print' = 'screen'): string {
  let css = STYLE
  const phone = css.indexOf('@media (max-width: 640px)')
  const print = css.indexOf('@media print')
  if (block === 'phone') css = css.slice(phone, print > phone ? print : undefined)
  else if (block === 'print') css = css.slice(print)
  else css = css.slice(0, phone > 0 ? phone : undefined)
  const out: string[] = []
  const re = /([^{}]+)\{([^{}]*)\}/g
  let m: RegExpExecArray | null
  while ((m = re.exec(css))) {
    const sels = m[1].replace(/\/\*[\s\S]*?\*\//g, '').split(',').map((x) => x.trim())
    if (sels.includes(selector)) out.push(m[2])
  }
  return out.join(' ')
}

describe('the Switches page keeps its tables inside the page and its names whole', () => {
  it('(a) the grid of cards can be narrower than a table: the track minimum is 0, never the content, on a phone and above', () => {
    expect(rule('.sw-rows'), 'wide: a track never asks for more than the page has').toMatch(/minmax\(min\(420px,\s*100%\),\s*1fr\)/)
    expect(rule('.sw-rows', 'phone'), 'phone: one column whose minimum is 0 (a bare 1fr minimum is its content)').toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/)
    expect(rule('.sw-card'), 'a card inside a grid track may shrink below its table').toMatch(/min-width:\s*0/)
    expect(rule('.sw-rows'), 'a short card is not stretched to the height of a long one (the policy card was 7,005 px tall beside the peers)').toMatch(/align-items:\s*start/)
  })

  it('(c) a name that is a cell\'s own content is never cut, and a table never goes below the width of its words', () => {
    const chip = rule('.sw-table td > .sw-code')
    expect(chip, 'the Actions chips keep their name whole').toMatch(/white-space:\s*nowrap/)
    expect(chip).toMatch(/overflow-wrap:\s*normal/)
    const floor = (sel: string) => Number((rule(sel).match(/min-width:\s*([\d.]+)rem/) || [])[1] || 0)
    expect(floor('.sw-table'), 'a table has a floor in rem').toBeGreaterThanOrEqual(26)
    expect(floor('.sw-table--all'), 'the table of every switch has a higher one').toBeGreaterThan(floor('.sw-table'))
    expect(rule('.sw-table-wrap')).toMatch(/overflow-x:\s*auto/)
    expect(SRC, 'the main table carries its class').toMatch(/<table class="sw-table sw-table--all" data-testid="sw-table">/)
  })

  it('(b) an expanded detail keeps to the part of the table a reader can see, and its text column may shrink', () => {
    expect(rule('.sw-table-wrap'), 'the box is the container the detail measures itself against').toMatch(/container-type:\s*inline-size/)
    const body = rule('.sw-detail-body')
    expect(body).toMatch(/position:\s*sticky/)
    expect(body).toMatch(/left:\s*0/)
    expect(body).toMatch(/width:\s*100cqw/)
    expect(rule('.sw-facts'), 'the text column of the facts may be narrower than its longest name').toMatch(/minmax\(0,\s*1fr\)/)
    expect(rule('.sw-detail td'), 'the body carries the padding, so 100cqw is the visible width').toMatch(/padding:\s*0/)
  })

  it('(b) on paper nothing scrolls, nothing is cut and nothing floats over a row', () => {
    expect(rule('.sw-table-wrap', 'print')).toMatch(/overflow:\s*visible/)
    expect(rule('.sw-table-wrap', 'print')).toMatch(/container-type:\s*normal/)
    expect(rule('.sw-table', 'print')).toMatch(/min-width:\s*0/)
    expect(rule('.sw-table--all', 'print')).toMatch(/min-width:\s*0/)
    expect(rule('.sw-table--all', 'print'), 'the table of every switch takes the page\'s width by columns').toMatch(/table-layout:\s*fixed/)
    expect(rule('.sw-table--all td', 'print'), 'its words wrap inside a column').toMatch(/overflow-wrap:\s*anywhere/)
    expect(rule('.sw-name', 'print')).toMatch(/min-width:\s*0/)
    expect(rule('.sw-why', 'print')).toMatch(/max-width:\s*none/)
    expect(rule('.sw-detail-body', 'print')).toMatch(/position:\s*static/)
    expect(rule('.sw-detail-body', 'print')).toMatch(/width:\s*auto/)
    expect(rule('.sw-card', 'print')).toMatch(/break-inside:\s*avoid/)
    expect(rule('.sw-field', 'print'), 'the controls that do nothing on paper').toMatch(/display:\s*none/)
    expect(rule('.sw-head-actions', 'print'), 'the time the page was read stays on paper').not.toMatch(/display:\s*none/)
  })

  it('a header may wrap (a half-width card shows the whole policy table) and none sticks to a box that never scrolls up and down', () => {
    expect(rule('.sw-table thead th')).not.toMatch(/position:\s*sticky/)
    expect(rule('.sw-table thead th')).not.toMatch(/white-space:\s*nowrap/)
  })
})
