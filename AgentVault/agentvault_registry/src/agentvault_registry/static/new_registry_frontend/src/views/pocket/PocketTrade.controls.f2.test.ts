import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0681 80-F2 pocket 11 (gwo_04aab06be9d3a1446055510f): at 393 px the trade tools row cut its sort picker's label ("24h volum"). Measured in
 * Chromium on the row's own markup and styles: its content was 383 px in a 361 px box, because the search box could not shrink below its field's
 * natural 254 px, so the picker ran 22 px past the screen's edge; with min-width 0 the row fits (361 px) and the picker keeps its 122 px. The
 * picker's cap is the row, not 34vw, so a longer label in another language is not cut by the cap either. Read from the view's style block (jsdom
 * has no layout). RED before: the missing min-width and the 34vw cap.
 */
const SRC = fs.readFileSync(path.resolve(__dirname, 'PocketTrade.vue'), 'utf8')
const rule = (sel: string) => SRC.match(new RegExp(`\\n${sel.replace('.', '\\.')} \\{([^}]*)\\}`))?.[1] || ''

describe('Pocket\'s trade tools row at a phone\'s width', () => {
  it('lets the search box give way', () => {
    expect(rule('.pt-search-box')).toMatch(/min-width:\s*0[;\s]/)
  })
  it('never caps the sort picker below its own label', () => {
    const sort = rule('.pt-sort')
    expect(sort).not.toBe('')
    expect(sort).not.toMatch(/max-width:\s*\d+vw/)
  })
})
