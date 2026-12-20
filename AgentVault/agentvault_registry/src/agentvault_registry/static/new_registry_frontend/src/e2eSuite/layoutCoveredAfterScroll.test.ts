import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { layoutReading, type Look } from '../../e2e/suite/support/layout'

// A control is called covered only when it is still covered after it was scrolled into view once and read again. The walk read the page at its
// top position only: on a phone, the Emergency button of /pocket/approvals sat at the tab bar's height when the Needs-you sentence wrapped to two
// lines (360 and 390 px), under the bar until a finger scrolls, and the view was judged. Free after the scroll: a look that is said
// (covered-until-scrolled). Still covered, because the control is itself fixed or lies under something that scrolls with it: covered-control, as before.
//
// The page is a stand-in: boxes with rectangles that move with the scroll unless they are fixed, and elementFromPoint answering the topmost box.
// What is under test is the rule (one scroll, a second reading, the scroll position given back), not the browser's layout; the same rule was read
// against a real Chromium page with a fixed bar (2026-12-20, the result is in the commit message).

interface B { top: number; left: number; w: number; h: number; fixed?: boolean; z?: number }
const VW = 412
const VH = 839

let boxes: Map<Element, B>
let scrollY: number
let scrollCalls: number
let intoView: Element[]

const rect = (el: Element) => {
  const b = boxes.get(el)
  if (!b) return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} }
  const top = b.fixed ? b.top : b.top - scrollY
  return { top, left: b.left, right: b.left + b.w, bottom: top + b.h, width: b.w, height: b.h, x: b.left, y: top, toJSON() {} }
}

function page(html: string, layout: Record<string, B>): Record<string, Element> {
  document.body.innerHTML = html
  boxes = new Map()
  const found: Record<string, Element> = {}
  for (const [id, b] of Object.entries(layout)) {
    const el = document.getElementById(id)!
    boxes.set(el, b)
    found[id] = el
  }
  for (const el of [document.documentElement, document.body]) boxes.set(el, { top: 0, left: 0, w: VW, h: 5000, fixed: false })
  return found
}

beforeEach(() => {
  scrollY = 0
  scrollCalls = 0
  intoView = []
  Object.defineProperty(document.documentElement, 'clientWidth', { value: VW, configurable: true })
  vi.stubGlobal('innerHeight', VH)
  Object.defineProperty(window, 'scrollX', { get: () => 0, configurable: true })
  Object.defineProperty(document, 'images', { get: () => [], configurable: true })       // the stand-in page has none
  Object.defineProperty(window, 'scrollY', { get: () => scrollY, configurable: true })
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) { return rect(this) as any })
  ;(Element.prototype as any).checkVisibility = () => true
  ;(Element.prototype as any).scrollTo = () => {}
  ;(Element.prototype as any).scrollIntoView = function (this: Element) {
    intoView.push(this)
    const b = boxes.get(this)
    if (!b) return
    scrollY = Math.min(Math.max(0, b.top + b.h / 2 - VH / 2), 4000)
  }
  vi.stubGlobal('scrollTo', (o: any) => { scrollCalls += 1; scrollY = o?.top ?? 0 })
  ;(window as any).scrollTo = (o: any) => { scrollCalls += 1; scrollY = o?.top ?? 0 }
  ;(document as any).elementFromPoint = (x: number, y: number) => {
    const hits = [...boxes.entries()].filter(([el]) => el !== document.documentElement && el !== document.body)
      .filter(([el]) => { const r = rect(el); return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom })
      .sort((p, q) => (q[1].z ?? (q[1].fixed ? 10 : 0)) - (p[1].z ?? (p[1].fixed ? 10 : 0)))
    return hits.length ? hits[0][0] : document.body
  }
  vi.stubGlobal('getComputedStyle', (el: Element) => ({
    position: boxes.get(el)?.fixed ? 'fixed' : 'static', overflowX: 'visible', overflowY: 'visible', visibility: 'visible', display: 'block', opacity: '1',
    textOverflow: 'clip', webkitLineClamp: 'none', lineClamp: 'none',
  }))
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

const read = (): Promise<Look[]> => layoutReading({ evaluate: async (fn: any, arg: any) => fn(arg) } as any, false)
const kinds = (looks: Look[]) => looks.map((l) => l.kind)

const BAR: B = { top: VH - 61, left: 0, w: VW, h: 56, fixed: true }          // the tab bar: fixed, over the foot of the screen

describe('a covered control is scrolled into view once and read again', () => {
  it('free after the scroll: said as covered-until-scrolled, never as covered-control', async () => {
    const p = page('<a id="tab" class="pk-tab-btn" href="#x"></a><button id="btn" class="pa-btn pa-btn-panic"></button>',
      { tab: BAR, btn: { top: VH - 50, left: 35, w: 340, h: 48 } })      // the button's centre lies in the bar at the top of the page
    const looks = await read()
    expect(kinds(looks)).toEqual(['covered-until-scrolled'])
    expect(looks[0].where).toContain('pa-btn-panic')
    expect(looks[0].detail).toContain('pk-tab-btn')
    expect(intoView).toEqual([p.btn])
  })

  it('gives the page\'s scroll position back (the document, whatever it was)', async () => {
    page('<a id="tab" class="pk-tab-btn" href="#x"></a><button id="btn"></button>', { tab: BAR, btn: { top: VH + 100, left: 35, w: 340, h: 48 } })
    scrollY = 120                                                       // read at 120: the button's centre then lies at y = 819 + ... inside the bar
    ;(boxes.get(document.getElementById('btn')!)!).top = VH - 50 + 120
    const before = scrollY
    const looks = await read()
    expect(kinds(looks)).toEqual(['covered-until-scrolled'])
    expect(scrollY).toBe(before)
    expect(scrollCalls).toBeGreaterThan(0)
  })

  it('a control that is not covered is not scrolled and the page is left alone', async () => {
    page('<a id="tab" class="pk-tab-btn" href="#x"></a><button id="btn"></button>', { tab: BAR, btn: { top: 300, left: 35, w: 340, h: 48 } })
    expect(kinds(await read())).toEqual([])
    expect(intoView).toEqual([])
    expect(scrollCalls).toBe(0)
  })

  it('still covered after the scroll because the control is itself fixed: covered-control, as before, and the position is given back', async () => {
    page('<a id="tab" class="pk-tab-btn" href="#x"></a><button id="btn"></button>', { tab: { ...BAR, z: 20 }, btn: { top: VH - 50, left: 35, w: 340, h: 48, fixed: true, z: 10 } })
    scrollY = 40
    const looks = await read()
    expect(kinds(looks)).toEqual(['covered-control'])
    expect(looks[0].detail).toBe('under a.pk-tab-btn')
    expect(scrollY).toBe(40)
  })

  it('still covered after the scroll because what covers it scrolls with it: covered-control', async () => {
    page('<div id="veil" class="veil"></div><button id="btn"></button>',
      { veil: { top: 300, left: 0, w: VW, h: 200, z: 5 }, btn: { top: 350, left: 35, w: 340, h: 48, z: 1 } })      // a layer in the flow over the control
    const looks = await read()
    expect(kinds(looks)).toEqual(['covered-control'])
    expect(scrollY).toBe(0)
  })

  it('every covered control is read at the page\'s own position, not where the last scroll left it', async () => {
    const p = page('<a id="tab" class="pk-tab-btn" href="#x"></a><button id="b1" class="one"></button><button id="b2" class="two"></button>',
      { tab: BAR, b1: { top: VH - 50, left: 35, w: 160, h: 48 }, b2: { top: VH - 50, left: 215, w: 160, h: 48 } })
    const looks = await read()
    expect(kinds(looks)).toEqual(['covered-until-scrolled', 'covered-until-scrolled'])
    expect(intoView).toEqual([p.b1, p.b2])
    expect(scrollY).toBe(0)
  })

  it('the two sides in one page: one control free after a scroll, one not', async () => {
    page('<a id="tab" class="pk-tab-btn" href="#x"></a><button id="free" class="free"></button><button id="fixed" class="fixed-one"></button>',
      { tab: { ...BAR, z: 20 }, free: { top: VH - 50, left: 35, w: 160, h: 48 }, fixed: { top: VH - 50, left: 215, w: 160, h: 48, fixed: true, z: 10 } })
    const looks = await read()
    expect(looks.map((l) => `${l.kind} ${l.where}`)).toEqual(['covered-until-scrolled button.free', 'covered-control button.fixed-one'])
  })
})
