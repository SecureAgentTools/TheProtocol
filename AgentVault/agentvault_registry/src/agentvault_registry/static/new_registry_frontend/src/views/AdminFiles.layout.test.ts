/**
 * V0686 86-FX, Administration > Files on a desktop, a phone and paper. jsdom lays nothing out, so the rules are read from the view's
 * own style (AdminSwitches.layout.test.ts's pattern, with each @media block read by its own query): on a wide screen the tree, the
 * list and a file's detail sit side by side; below 1100 px the detail moves under the list, below 900 px everything is one column;
 * on a phone each file is a block of its own with every field named, and no table is wider than the screen; on paper the controls
 * go and the filters that made the list stay. The pictures at 1440 and 390 px are the hand-in's.
 * RED on 60a86699b: views/AdminFiles.vue does not exist.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const SRC = fs.readFileSync(path.join(__dirname, 'AdminFiles.vue'), 'utf8')
const STYLE = SRC.slice(SRC.indexOf('<style scoped>'), SRC.indexOf('</style>'))
const TEMPLATE = SRC.slice(SRC.indexOf('<template>'), SRC.lastIndexOf('</template>'))

/** the body of the @media block with exactly this query; '' for the rules outside every @media */
function block(query: string | null): string {
  if (query === null) {
    let out = ''
    let depth = 0
    let i = 0
    while (i < STYLE.length) {
      if (STYLE.startsWith('@media', i) || STYLE.startsWith('@container', i)) {
        const open = STYLE.indexOf('{', i)
        depth = 1
        let j = open + 1
        while (depth && j < STYLE.length) { if (STYLE[j] === '{') depth++; else if (STYLE[j] === '}') depth--; j++ }
        i = j
        continue
      }
      out += STYLE[i]
      i++
    }
    return out
  }
  return bodyOf(`@media ${query} {`)
}
/** the body of the @container block on the list's box with exactly this query */
function listAt(query: string): string {
  return bodyOf(`@container fxlist ${query} {`)
}
function bodyOf(prelude: string): string {
  const at = STYLE.indexOf(prelude)
  if (at < 0) return ''
  let depth = 0
  let j = STYLE.indexOf('{', at)
  const start = j + 1
  for (; j < STYLE.length; j++) {
    if (STYLE[j] === '{') depth++
    else if (STYLE[j] === '}' && --depth === 0) break
  }
  return STYLE.slice(start, j)
}
/** the declarations of every rule in `css` whose selector list holds `selector` */
function rule(selector: string, css: string): string {
  const out: string[] = []
  const re = /([^{}]+)\{([^{}]*)\}/g
  let m: RegExpExecArray | null
  while ((m = re.exec(css))) {
    const sels = m[1].replace(/\/\*[\s\S]*?\*\//g, '').split(',').map((x) => x.trim())
    if (sels.includes(selector)) out.push(m[2])
  }
  return out.join(' ')
}
const screen = block(null)
const wide = block('(max-width: 1100px)')
const narrow = block('(max-width: 900px)')
const phone = block('(max-width: 640px)')
const print = block('print')

describe('on a wide screen', () => {
  it('the tree, the list and the open file side by side; the list column may shrink below its table', () => {
    expect(rule('.fx-explorer', screen)).toMatch(/grid-template-columns:\s*minmax\(220px,\s*280px\)\s+minmax\(0,\s*1fr\)/)
    expect(rule('.fx-explorer[data-detail="open"]', screen)).toMatch(/minmax\(0,\s*1fr\)\s+minmax\(300px,\s*380px\)/)
    expect(rule('.fx-main', screen)).toMatch(/min-width:\s*0/)
    expect(rule('.fx-tree', screen)).toMatch(/position:\s*sticky/)
    expect(rule('.fx-detail', screen)).toMatch(/position:\s*sticky/)
    expect(TEMPLATE).toMatch(/class="fx-explorer" :data-detail="sel \? 'open' : 'closed'"/)
  })
  it('a long name in the tree is cut short in its column: the tree never scrolls sideways', () => {
    expect(rule('.fx-tree', screen)).toMatch(/overflow-x:\s*hidden/)
    expect(rule('.fx-node--leaf', screen)).toMatch(/width:\s*calc\(100%\s*-\s*30px\)/)
    expect(rule('.fx-node-name', screen)).toMatch(/text-overflow:\s*ellipsis/)
    expect(rule('.fx-node-name', screen)).toMatch(/min-width:\s*0/)
  })
  it('the summary cards never ask for more than the page has, and a short card is not stretched beside a long one', () => {
    expect(rule('.fx-cards', screen)).toMatch(/minmax\(min\(340px,\s*100%\),\s*1fr\)/)
    expect(rule('.fx-cards', screen)).toMatch(/align-items:\s*start/)
    expect(rule('.fx-card', screen)).toMatch(/min-width:\s*0/)
  })
  it('the table scrolls inside its box, never the page, and has a floor in rem', () => {
    expect(rule('.fx-table-wrap', screen)).toMatch(/overflow-x:\s*auto/)
    const floor = Number((rule('.fx-table', screen).match(/min-width:\s*([\d.]+)rem/) || [])[1] || 0)
    expect(floor).toBeGreaterThanOrEqual(36)
  })
  it('the storage bar leaves a 2px gap of the surface between its segments, each named in the legend', () => {
    expect(rule('.fx-stack', screen)).toMatch(/gap:\s*2px/)
    expect(TEMPLATE).toMatch(/class="fx-legend"/)
  })
})

describe('the quota cards', () => {
  it('share a row of their own, each wide enough for one line per uploader', () => {
    expect(rule('.fx-card-pair', block(null))).toMatch(/grid-column:\s*1\s*\/\s*-1/)
    expect(rule('.fx-card-pair', block(null))).toMatch(/minmax\(min\(420px,\s*100%\),\s*1fr\)/)
    const pair = TEMPLATE.slice(TEMPLATE.indexOf('class="fx-card-pair"'))
    expect(pair.indexOf('data-testid="fx-chat-quota"')).toBeGreaterThan(0)
    expect(pair.indexOf('data-testid="fx-bundle-quota"')).toBeGreaterThan(pair.indexOf('data-testid="fx-chat-quota"'))
  })
  it('a card too narrow for that puts the uploader on a line of its own, at any screen width', () => {
    expect(rule('.fx-quota', block(null))).toMatch(/container:\s*fxquota\s*\/\s*inline-size/)
    const narrow = bodyOf('@container fxquota (max-width: 30rem) {')
    expect(rule('.fx-quota li > .fx-link', narrow)).toMatch(/grid-column:\s*1\s*\/\s*-1/)
    expect(rule('.fx-quota li', narrow)).toMatch(/minmax\(0,\s*1fr\)\s+auto/)
  })
})

describe('the storage legend', () => {
  it('names each kind on a line of its own, its count and states after it', () => {
    expect(rule('.fx-legend-name', block(null))).toMatch(/flex-basis:\s*100%/)
    expect(TEMPLATE).toMatch(/<span class="fx-legend-name"><span class="fx-dot"/)
  })
})

describe('the list\'s columns give way by the room the list has', () => {
  it('the list is a container of its own; its columns answer its width, not the screen\'s', () => {
    expect(rule('.fx-table-wrap', block(null))).toMatch(/container:\s*fxlist\s*\/\s*inline-size/)
  })

  it('the state first (a file not stored then says so beside its name), then the place, then the time', () => {
    const a = listAt('(max-width: 60rem)')
    expect(rule('.fx-col-state', a)).toMatch(/display:\s*none/)
    expect(rule('.fx-state-tag', a)).toMatch(/display:\s*inline-block/)
    expect(rule('.fx-col-place', a)).toBe('')
    const b = listAt('(max-width: 48rem)')
    expect(rule('.fx-col-place', b)).toMatch(/display:\s*none/)
    expect(rule('.fx-col-when', b)).toBe('')
    expect(rule('.fx-col-when', listAt('(max-width: 36rem)'))).toMatch(/display:\s*none/)
    // the name, the size and the uploader never give way
    expect(STYLE).not.toMatch(/\.fx-col-(name|size|uploader)/)
    // and the tag stays hidden while the state has its column
    expect(rule('.fx-state-tag', block(null))).toMatch(/display:\s*none/)
  })

  it('a narrower list asks less width of its table, so what stays is never cut', () => {
    const base = Number(/min-width:\s*([\d.]+)rem/.exec(rule('.fx-table', block(null)))?.[1])
    const b = Number(/min-width:\s*([\d.]+)rem/.exec(rule('.fx-table', listAt('(max-width: 48rem)')))?.[1])
    const c = Number(/min-width:\s*([\d.]+)rem/.exec(rule('.fx-table', listAt('(max-width: 36rem)')))?.[1])
    expect(b).toBeLessThan(base)
    expect(c).toBeLessThan(b)
    expect(b).toBeLessThanOrEqual(36)                  // under its own band's floor: the table fits the narrowest list of the band
    expect(c).toBeLessThan(30)
  })

  it('each column that gives way is marked in its head and in every row', () => {
    for (const c of ['fx-col-state', 'fx-col-place', 'fx-col-when']) {
      expect(TEMPLATE.match(new RegExp(`class="[^"]*\\b${c}\\b[^"]*"`, 'g'))).toHaveLength(2)
    }
  })

  it('a long place ends in an ellipsis inside its cell', () => {
    expect(rule('.fx-table td > .fx-ellipsis', block(null))).toMatch(/display:\s*block/)
  })

  it('on a phone and on paper every field is in each file\'s block: no container, no tag', () => {
    const phone = block('(max-width: 640px)')
    expect(rule('.fx-table-wrap', phone)).toMatch(/container-type:\s*normal/)
    expect(rule('.fx-state-tag', phone)).toMatch(/display:\s*none/)
    const paper = block('print')
    expect(rule('.fx-table-wrap', paper)).toMatch(/container-type:\s*normal/)
    expect(rule('.fx-state-tag', paper)).toMatch(/display:\s*none/)
  })

  it('a file open beside the list on a laptop: the tree and the detail give the list room', () => {
    const laptop = block('(min-width: 1101px) and (max-width: 1400px)')
    expect(rule('.fx-explorer[data-detail="open"]', laptop)).toMatch(/minmax\(0,\s*1fr\)/)
  })
})

describe('narrower', () => {
  it('below 1100 px the file\'s detail moves under the list, full width', () => {
    expect(rule('.fx-detail', wide)).toMatch(/grid-column:\s*1\s*\/\s*-1/)
    expect(rule('.fx-detail', wide)).toMatch(/position:\s*static/)
  })
  it('below 900 px one column, and the tree is no longer sticky', () => {
    expect(rule('.fx-explorer', narrow)).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/)
    expect(rule('.fx-explorer[data-detail="open"]', narrow)).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/)
    expect(rule('.fx-tree', narrow)).toMatch(/position:\s*static/)
  })
})

describe('on a phone', () => {
  it('each file is a block of its own, the header row hidden from sight but not from a screen reader', () => {
    expect(rule('.fx-table', phone)).toMatch(/min-width:\s*0/)
    expect(rule('.fx-table thead', phone)).toMatch(/clip:\s*rect\(0 0 0 0\)/)
    expect(rule('.fx-table tr', phone)).toMatch(/display:\s*block/)
    expect(rule('.fx-table-wrap', phone)).toMatch(/overflow-x:\s*visible/)
  })
  it('every field is named: each cell carries the label its column has', () => {
    expect(rule('.fx-table td::before', phone)).toMatch(/content:\s*attr\(data-label\)/)
    const table = TEMPLATE.slice(TEMPLATE.indexOf('data-testid="fx-table"'))
    const body = table.slice(table.indexOf('<tbody>'), table.indexOf('</tbody>'))
    const cells = [...body.matchAll(/<td\b[^>]*>/g)].map((m) => m[0])
    expect(cells).toHaveLength(5)
    for (const c of cells) expect(c).toMatch(/:data-label="t\('adminFiles\.col\./)
  })
  it('the summary is one column, the search and the filters stack, and a field is never wider than the screen', () => {
    expect(rule('.fx-cards', phone)).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/)
    expect(rule('.fx-search', phone)).toMatch(/flex-direction:\s*column/)
    expect(rule('.fx-filter-row', phone)).toMatch(/flex-direction:\s*column/)
    expect(rule('.fx-field select', phone)).toMatch(/min-width:\s*0/)
  })
})

describe('on paper', () => {
  it('the controls go, the filters that made the list stay, and nothing is cut at the edge of a box', () => {
    const gone = rule('.fx-search', print)
    expect(gone).toMatch(/display:\s*none/)
    for (const sel of ['.fx-head-actions', '.fx-chips', '.fx-filter-row', '.fx-pager', '.fx-icon-btn']) expect(rule(sel, print), sel).toMatch(/display:\s*none/)
    expect(rule('.fx-active', print)).toBe('')
    expect(rule('.fx-table-wrap', print)).toMatch(/overflow:\s*visible/)
    expect(rule('.fx-tree', print)).toMatch(/position:\s*static/)
    expect(rule('.fx-explorer', print)).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/)
  })
})

describe('the reader of a screen reader', () => {
  it('the tree is nested lists of buttons that say whether they are open, the days are a table, the bars name what they draw', () => {
    // a list of buttons, not role="tree": a tree role promises arrow keys, which this list does not have
    expect(TEMPLATE).not.toMatch(/role="tree(item)?"/)
    expect(TEMPLATE).not.toMatch(/<tr[^>]*aria-selected/)
    expect(TEMPLATE).toMatch(/<ul v-if="treeOpen" class="fx-tree-list">/)
    expect(TEMPLATE).toMatch(/class="fx-icon-btn" :disabled="!kn\.uploaders\.length" :aria-expanded="openKinds\.has\(kn\.kind\)"/)
    expect(TEMPLATE).toMatch(/class="fx-icon-btn" :aria-expanded="openUploaders\.has\(`\$\{kn\.kind\}\|\$\{un\.key\}`\)"/)
    // each open/close button is named by what it opens, the same name open or closed (aria-expanded says which)
    expect(TEMPLATE).toMatch(/:aria-expanded="openKinds\.has\(kn\.kind\)" :aria-label="tp\('adminFiles\.tree\.uploadersOf'/)
    expect(TEMPLATE).toMatch(/`\)" :aria-label="tp\('adminFiles\.tree\.placesOf'/)
    expect(TEMPLATE).toMatch(/<table class="fx-sr" data-testid="fx-day-table">/)
    expect(TEMPLATE).toMatch(/class="fx-stack" role="img" :aria-label="storageLabel"/)
    expect(TEMPLATE).toMatch(/<form class="fx-card fx-filters" role="search"/)
  })
})
