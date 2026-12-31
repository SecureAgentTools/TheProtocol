/**
 * V0691, the tester page on a narrow screen. The card header of "Tools by category" becomes a column below 900 px, and it wraps
 * on a wide one. A column that still wraps is as wide as its widest child: the category select, as wide as its longest option,
 * pushed the whole header past a phone's screen. jsdom lays nothing out, so the header's cascade is worked out from the view's
 * own style, per width: a rule further down turns wrapping back on for every card header on a phone.
 * RED on b9ae477f1: a column that wraps at every width up to 900 px.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const SRC = fs.readFileSync(path.join(__dirname, 'AdminMcpTester.vue'), 'utf8')
const STYLE = SRC.slice(SRC.indexOf('<style'), SRC.lastIndexOf('</style>')).replace(/<style[^>]*>/, '').replace(/\/\*[\s\S]*?\*\//g, '')
const HEADER = ['mcp-card-header', 'mcp-card-header--sticky'] // the classes of that one element

/** [head, body] of every block of one level, braces counted */
function blocks(css: string): [string, string][] {
  const out: [string, string][] = []
  let i = 0
  for (let open = css.indexOf('{'); open >= 0; open = css.indexOf('{', i)) {
    let depth = 1
    let j = open + 1
    for (; depth && j < css.length; j++) depth += css[j] === '{' ? 1 : css[j] === '}' ? -1 : 0
    out.push([css.slice(i, open).trim(), css.slice(open + 1, j - 1)])
    i = j
  }
  return out
}

/** what the header gets at this width: by number of classes, then by order */
function header(width: number): Record<string, string> {
  const found: { weight: number; body: string }[] = []
  const read = (list: [string, string][]) => {
    for (const [head, body] of list) {
      if (head.startsWith('@media')) {
        const max = /^@media \(max-width: (\d+)px\)$/.exec(head)
        if (max && width <= Number(max[1])) read(blocks(body))
        continue
      }
      for (const selector of head.split(',').map((s) => s.trim())) {
        const classes = selector.split('.').slice(1)
        if (/^(\.[\w-]+)+$/.test(selector) && classes.every((c) => HEADER.includes(c))) found.push({ weight: classes.length, body })
      }
    }
  }
  read(blocks(STYLE))
  const got: Record<string, string> = {}
  for (const { body } of found.sort((a, b) => a.weight - b.weight)) {
    for (const m of body.matchAll(/(flex-direction|flex-wrap)\s*:\s*([\w-]+)/g)) got[m[1]!] = m[2]!
  }
  return got
}

describe('AdminMcpTester, the sticky header on a narrow screen', () => {
  it('wraps as a row on a wide screen', () => {
    expect(header(1280)).toEqual({ 'flex-wrap': 'wrap' })
  })

  it.each([360, 393, 600, 601, 768, 900])('is a column that does not wrap at %i px', (width) => {
    expect(header(width)).toEqual({ 'flex-direction': 'column', 'flex-wrap': 'nowrap' })
  })
})
