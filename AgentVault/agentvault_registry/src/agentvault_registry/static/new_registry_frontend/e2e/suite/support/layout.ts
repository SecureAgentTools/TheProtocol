/**
 * What a machine can see wrong in a page's layout (§FESUITE shots, 2026-10-13): the readings a person makes looking at a
 * screenshot, made in the page itself so each comes with the element that causes it. Every reading is a LOOK, a place to
 * look at in the picture, never a verdict: a badge laid over an avatar overlaps by design, a decorative glow is cut on
 * purpose. The judge for the hard defects (a page that scrolls sideways, a raw key, a refused call) stays the route sweep.
 *
 * Kinds:
 *   text-over-text   two runs of text drawn over each other (neither inside the other, both visible, not a fixed layer
 *                    over the flow, which content scrolls under by design)
 *   text-cut         text cut off by its own box with no ellipsis and no line clamp (the overflow is hidden or clipped)
 *   text-spills      text drawn past its own box by more than 4 px (overflow visible: it lands on whatever is beside it)
 *   off-screen       text or a control past the screen's edge that no box lets a person scroll to (a closed drawer
 *                    parked wholly off the screen and a decorative glow are not findings)
 *   covered-control  a control whose centre a finger or a pointer cannot reach (something else is the element there), also after the
 *                    control was scrolled into view once and read again (it is itself fixed, or under something that moves with it)
 *   covered-until-scrolled  the same reading at the top of the page, but the control is free once scrolled into view: a bar that covers
 *                    what sits at its height until a person scrolls. Said, never judged (a finger scrolls); the page's scroll position is given back
 *   small-target     a control under 24 x 24 CSS px on a phone (WCAG 2.5.8), inline links in running text excepted
 *   broken-image     an image that finished loading with nothing to show
 *   blank            the page's main region holds almost no text and no picture
 *   still-loading    the page still said it was reading when the picture was taken (the wait for it is bounded)
 */
import type { Page } from '@playwright/test'

export interface Look { kind: string; where: string; detail: string }

/**
 * The page's own reading of its layout, at the scroll position it is in (the top: the camera never scrolls the
 * document). Text runs are measured by their own client rects (a Range over the text node), not their element's box,
 * so padding never reads as an overlap.
 */
export async function layoutReading(page: Page, phone: boolean): Promise<Look[]> {
  const looks: Look[] = await page.evaluate(({ phone }) => {
    // one element, named for a person reading the finding: tag, first two classes, the nearest test id; never its text
    // (built here, not from a string: the console's content security policy refuses eval)
    const name = (el: Element) => {
      const cls = (el.getAttribute('class') || '').split(/\s+/).filter(Boolean).slice(0, 2)
      const tid = el.closest('[data-testid]')?.getAttribute('data-testid')
      return el.tagName.toLowerCase() + cls.map((c) => '.' + c).join('') + (tid ? ` in [data-testid=${tid}]` : '')
    }
    const out: Array<{ kind: string; where: string; detail: string }> = []
    const vw = document.documentElement.clientWidth
    const vh = window.innerHeight
    const shown = (el: Element, r: DOMRect) => {
      if (r.width < 1 || r.height < 1) return false
      // the browser's own answer first: a closed <details> keeps laying its content out (rects and all) and never draws
      // it, which read as text over text on /status (2026-10-13, the measured dips under the page's last paragraph)
      const cv = (el as any).checkVisibility
      if (typeof cv === 'function' && !cv.call(el, { opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true })) return false
      const cs = getComputedStyle(el)
      return cs.visibility !== 'hidden' && cs.display !== 'none' && Number(cs.opacity) > 0.05
    }
    const decor = (el: Element) => !!el.closest('[aria-hidden="true"], svg, canvas, video')
    // What an element's ancestors let show of it: every ancestor that clips (overflow other than visible: a scrolling
    // list, a hidden box, a 1 px screen-reader box) cuts the rectangle, and a fixed element starts again from the screen.
    // A nav item scrolled out of its list read as "covered" and its text as text over the list's footer (the sidebar,
    // 2026-10-13); a screen-reader-only label read as text cut to 1 px.
    type Box = { l: number; t: number; r: number; b: number }
    const FULL: Box = { l: -1e9, t: -1e9, r: 1e9, b: 1e9 }
    const cut = (a: Box, x: Box): Box => ({ l: Math.max(a.l, x.l), t: Math.max(a.t, x.t), r: Math.min(a.r, x.r), b: Math.min(a.b, x.b) })
    const clips = new Map<Element, Box>()
    const clipOf = (el: Element | null): Box => {
      if (!el) return FULL
      const known = clips.get(el)
      if (known) return known
      const cs = getComputedStyle(el)
      let box = cs.position === 'fixed' ? FULL : clipOf(el.parentElement)
      if (cs.overflowX !== 'visible' || cs.overflowY !== 'visible') {
        const r = el.getBoundingClientRect()
        box = cut(box, { l: r.left, t: r.top, r: r.right, b: r.bottom })
      }
      clips.set(el, box)
      return box
    }
    /** The part of a rectangle inside `el` that can show (null when none, or no more than a pixel each way). */
    const visible = (el: Element, r: DOMRect | Box): Box | null => {
      const b = cut('left' in r ? { l: r.left, t: r.top, r: r.right, b: r.bottom } : r, clipOf(el))
      return b.r - b.l > 1 && b.b - b.t > 1 ? b : null
    }
    const fixedLayer = (el: Element): Element | null => {
      for (let e: Element | null = el; e; e = e.parentElement) {
        const p = getComputedStyle(e).position
        if (p === 'fixed' || p === 'sticky') return e
      }
      return null
    }
    const snippet = (t: string) => {
      const s = t.replace(/\s+/g, ' ').trim()
      return s.length > 32 ? s.slice(0, 31) + '…' : s
    }

    // ---- text runs: their own rects; cut, spilled and overlapping text
    type Run = { el: Element; r: DOMRect; layer: Element | null; text: string }
    const runs: Run[] = []
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = (n.textContent || '').trim()
      if (t.length < 2) continue
      const el = n.parentElement
      if (!el || decor(el) || el.closest('option, select, script, style, noscript, textarea')) continue
      const range = document.createRange()
      range.selectNodeContents(n)
      const rects = Array.from(range.getClientRects()).filter((x) => x.width >= 1 && x.height >= 1)
      if (!rects.length) continue
      const er = el.getBoundingClientRect()
      if (!shown(el, er) || !visible(el, er)) continue
      const layer = fixedLayer(el)
      for (const r of rects) {
        const v = visible(el, r)
        if (v) runs.push({ el, r: new DOMRect(v.l, v.t, v.r - v.l, v.b - v.t), layer, text: t })
      }
    }
    // text inside a box that scrolls sideways (a code block's <pre>, a wide table's wrapper) is reachable by design: the
    // docs' code read as 13 spills on the rerun of 2026-10-13
    const inScroller = (el: Element): boolean => {
      if (el.closest('pre')) return true
      for (let e = el.parentElement; e && e !== document.body; e = e.parentElement) {
        const ox = getComputedStyle(e).overflowX
        if (ox === 'auto' || ox === 'scroll') return true
      }
      return false
    }
    const seenCut = new Set<Element>()
    for (const { el, text } of runs) {
      if (seenCut.has(el)) continue
      seenCut.add(el)
      const cs = getComputedStyle(el)
      const clipX = ['hidden', 'clip'].includes(cs.overflowX)
      const clipY = ['hidden', 'clip'].includes(cs.overflowY)
      const clamp = (cs as any).webkitLineClamp && (cs as any).webkitLineClamp !== 'none'
      if (clipX && el.scrollWidth > el.clientWidth + 2 && cs.textOverflow !== 'ellipsis') {
        out.push({ kind: 'text-cut', where: name(el), detail: `${el.scrollWidth} px of text in ${el.clientWidth} px, no ellipsis: "${snippet(text)}"` })
      } else if (clipY && !clamp && el.clientHeight > 0 && el.scrollHeight > el.clientHeight + 3) {
        out.push({ kind: 'text-cut', where: name(el), detail: `${el.scrollHeight} px of text in ${el.clientHeight} px tall, no line clamp: "${snippet(text)}"` })
      } else if (!clipX && el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 8 && cs.display !== 'inline'
                 && !inScroller(el)) {
        out.push({ kind: 'text-spills', where: name(el), detail: `${el.scrollWidth - el.clientWidth} px past its box: "${snippet(text)}"` })
      }
    }
    // pairs, through a coarse grid so a long page stays cheap
    const CELL = 120
    const grid = new Map<string, number[]>()
    runs.forEach((x, i) => {
      for (let gx = Math.floor(x.r.left / CELL); gx <= Math.floor(x.r.right / CELL); gx++) {
        for (let gy = Math.floor(x.r.top / CELL); gy <= Math.floor(x.r.bottom / CELL); gy++) {
          const k = gx + ':' + gy
          const list = grid.get(k)
          if (list) list.push(i); else grid.set(k, [i])
        }
      }
    })
    const reported = new Set<string>()
    for (const list of grid.values()) {
      for (let a = 0; a < list.length; a++) {
        for (let b = a + 1; b < list.length; b++) {
          const p = runs[list[a]], q = runs[list[b]]
          if (p.el === q.el || p.el.contains(q.el) || q.el.contains(p.el)) continue
          // a fixed or sticky layer over the flow is how a header, a bottom bar or a toast is meant to sit
          if (p.layer !== q.layer) continue
          const w = Math.min(p.r.right, q.r.right) - Math.max(p.r.left, q.r.left)
          const h = Math.min(p.r.bottom, q.r.bottom) - Math.max(p.r.top, q.r.top)
          if (w <= 1 || h <= 1) continue
          const small = Math.min(p.r.width * p.r.height, q.r.width * q.r.height)
          if (w * h < 0.25 * small) continue
          const key = [name(p.el), name(q.el)].sort().join(' | ')
          if (reported.has(key)) continue
          reported.add(key)
          out.push({ kind: 'text-over-text', where: `${name(p.el)} / ${name(q.el)}`,
            detail: `"${snippet(p.text)}" and "${snippet(q.text)}" share ${Math.round(w)} x ${Math.round(h)} px at ${Math.round(p.r.left)},${Math.round(p.r.top)}` })
        }
      }
    }

    // ---- controls: covered, small
    // A covered control is scrolled into view ONCE and read again, then the page's scroll position (the document's and every
    // scrolling box above the control) is given back, so the reading of the next control and the camera see the page where it was.
    // The scroll is instant (a smooth one would not have moved yet when the second reading is made) and the clip boxes read at the
    // old position are forgotten before each reading.
    const coveredAt = (el: Element, own: (h: Element | null) => unknown, cx: number, cy: number): boolean => {
      const h = document.elementFromPoint(cx, cy)
      return !!h && !own(h) && !h.contains(el)
    }
    const freeAfterAScroll = (el: Element, own: (h: Element | null) => unknown): boolean => {
      const held: Array<[Element, number, number]> = []
      for (let n: Element | null = el.parentElement; n; n = n.parentElement) held.push([n, n.scrollTop, n.scrollLeft])
      const x0 = window.scrollX
      const y0 = window.scrollY
      try {
        el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' as ScrollBehavior })
        clips.clear()
        const v2 = visible(el.parentElement || el, el.getBoundingClientRect())
        if (!v2) return false
        const cx2 = (v2.l + v2.r) / 2
        const cy2 = (v2.t + v2.b) / 2
        if (cx2 < 0 || cy2 < 0 || cx2 > vw || cy2 > vh) return false
        return !coveredAt(el, own, cx2, cy2)
      } catch { return false } finally {
        for (const [n, top, left] of held) {
          if (n.scrollTop !== top || n.scrollLeft !== left) n.scrollTo({ top, left, behavior: 'instant' as ScrollBehavior })
        }
        if (window.scrollX !== x0 || window.scrollY !== y0) window.scrollTo({ left: x0, top: y0, behavior: 'instant' as ScrollBehavior })
        clips.clear()
      }
    }
    const CONTROL = 'a[href], button, input:not([type="hidden"]), select, textarea, [role="button"], [role="tab"], [role="link"], [role="checkbox"], [role="switch"]'
    let small = 0
    const smallSeen: string[] = []
    for (const el of Array.from(document.querySelectorAll(CONTROL))) {
      if (decor(el) && !el.matches('button, a[href]')) continue
      const r = el.getBoundingClientRect()
      if (!shown(el, r) || (el as HTMLInputElement).disabled) continue
      const v = visible(el.parentElement || el, r)
      if (!v) continue
      const cx = (v.l + v.r) / 2
      const cy = (v.t + v.b) / 2
      if (cx < 0 || cy < 0 || cx > vw || cy > vh) continue
      const hit = document.elementFromPoint(cx, cy)
      const own = (h: Element | null) => !!h && (h === el || el.contains(h)
        || (el as HTMLInputElement).labels?.length && Array.from((el as HTMLInputElement).labels!).some((l) => l.contains(h)))
      if (hit && !own(hit) && !hit.contains(el)) {
        if (freeAfterAScroll(el, own)) {
          out.push({ kind: 'covered-until-scrolled', where: name(el), detail: `under ${name(hit)} at the top of the page, free once scrolled into view` })
        } else {
          out.push({ kind: 'covered-control', where: name(el), detail: `under ${name(hit)}` })
        }
      }
      if (phone && (r.width < 24 || r.height < 24)) {
        // an inline link inside running text is the standard's own exception
        const inline = el.tagName === 'A' && getComputedStyle(el).display === 'inline' && !!el.parentElement
          && Array.from(el.parentElement.childNodes).some((c) => c !== el && c.nodeType === 3 && (c.textContent || '').trim().length > 2)
        if (!inline) {
          small++
          if (smallSeen.length < 6) smallSeen.push(`${name(el)} ${Math.round(r.width)}x${Math.round(r.height)}`)
        }
      }
    }
    if (small) out.push({ kind: 'small-target', where: `${small} control(s)`, detail: smallSeen.join('; ') })

    // ---- images, emptiness, a page still reading
    for (const img of Array.from(document.images)) {
      const r = img.getBoundingClientRect()
      if (!img.getAttribute('src') || !shown(img, r)) continue
      if (img.complete && img.naturalWidth === 0) out.push({ kind: 'broken-image', where: name(img), detail: (img.getAttribute('src') || '').slice(0, 120) })
    }
    const main = document.querySelector('#main-content, main, [role="main"]') as HTMLElement | null
    if (main) {
      const text = (main.innerText || '').replace(/\s+/g, ' ').trim()
      const pictures = Array.from(main.querySelectorAll('img, canvas, svg, video')).filter((e) => {
        const r = e.getBoundingClientRect(); return r.width > 80 && r.height > 80
      })
      if (text.length < 15 && !pictures.length) out.push({ kind: 'blank', where: name(main), detail: `${text.length} characters, no picture` })
    }
    const reading = Array.from(document.querySelectorAll('body *')).filter((e) => {
      const own = Array.from(e.childNodes).filter((c) => c.nodeType === 3).map((c) => (c.textContent || '').trim()).join(' ')
      if (!/^(loading|reading)(\.\.\.|…)?$/i.test(own)) return false
      const r = e.getBoundingClientRect()
      return shown(e, r) && r.top < vh
    })
    if (reading.length) out.push({ kind: 'still-loading', where: name(reading[0]), detail: `${reading.length} element(s) still say they are reading` })

    // ---- content past the screen's edge that nothing lets a person scroll to. Content only (its own text, or a control):
    // a decorative glow is cut by design. An element wholly off the screen is a closed drawer parked there by design.
    let off = 0
    for (const el of Array.from(document.querySelectorAll('body *'))) {
      if (off >= 8 || decor(el)) continue
      const r = el.getBoundingClientRect()
      if (r.right <= 1 || r.left >= vw - 1) continue
      if (r.left >= -1 && r.right <= vw + 1) continue
      if (!shown(el, r)) continue
      const text = Array.from(el.childNodes).filter((c) => c.nodeType === 3).map((c) => (c.textContent || '').trim()).join(' ').trim()
      if (text.length < 2 && !el.matches(CONTROL)) continue
      let box: Element | null = el.parentElement
      let reachable = false
      let clipper: Element | null = null
      for (; box; box = box.parentElement) {
        const bs = getComputedStyle(box)
        const br = box.getBoundingClientRect()
        if (br.left < -1 || br.right > vw + 1) continue
        if (['auto', 'scroll'].includes(bs.overflowX)) { reachable = true; break }
        if (['hidden', 'clip'].includes(bs.overflowX)) { clipper = box; break }
      }
      if (reachable) continue
      let ellipsis = false
      for (let e: Element | null = el; e && e !== clipper; e = e.parentElement) {
        if (getComputedStyle(e).textOverflow === 'ellipsis') { ellipsis = true; break }
      }
      if (ellipsis || (clipper && getComputedStyle(clipper).textOverflow === 'ellipsis')) continue
      off++
      out.push({ kind: 'off-screen', where: name(el), detail: `[${Math.round(r.left)}..${Math.round(r.right)}] on a ${vw} px screen`
        + `${clipper ? `, cut off by ${name(clipper)}` : ''}${text ? `: "${snippet(text)}"` : ''}` })
    }
    return out
  }, { phone })
  return looks
}

/** A short count per kind ("text-cut 2, covered-control 1"), for a step's line. */
export function lookCounts(looks: Look[]): string {
  const by = new Map<string, number>()
  for (const l of looks) by.set(l.kind, (by.get(l.kind) || 0) + 1)
  return Array.from(by, ([k, n]) => `${k} ${n}`).join(', ')
}

/**
 * Wait, bounded, until the page holds still for a picture: its fonts loaded, its visible images decoded, no toast on
 * screen, nothing still saying it is reading, the docs' diagrams drawn. Returns what did not settle in time (named in
 * the shot's record, never a failure: the picture is still worth taking).
 */
export async function stillForAPicture(page: Page, capMs = 15_000): Promise<string[]> {
  const t0 = Date.now()
  const late: string[] = []
  await page.evaluate(() => (document as any).fonts?.ready).catch(() => {})
  const waits: Array<[string, () => boolean]> = [
    // the images on the screen only: a lazy image below the fold loads when scrolled to, which the camera never does
    ['images', () => Array.from(document.images).every((i) => {
      const r = i.getBoundingClientRect()
      return i.complete || r.width === 0 || r.top > window.innerHeight
    })],
    ['toasts', () => !Array.from(document.querySelectorAll('[data-testid="toast"]')).some((t) => t.getBoundingClientRect().width > 0)],
    ['reading', () => !Array.from(document.querySelectorAll('[aria-busy="true"]')).some((e) => e.getBoundingClientRect().width > 0)],
    ['diagrams', () => Array.from(document.querySelectorAll('.orc-mermaid, .opd-mermaid')).every((n) => n.getAttribute('data-processed') === 'true')],
    // a loading skeleton on screen (the AGORA listings' cards stood as skeletons in fes-20261013T112048Z-c20a: their first
    // read fans out to the peer venues and outlasted the suite's 10 s settle)
    ['skeletons', () => !Array.from(document.querySelectorAll('[class*="skel"], [class*="shimmer"], .animate-pulse')).some((e) => {
      const r = e.getBoundingClientRect()
      return r.width > 0 && r.height > 0 && r.top < window.innerHeight
    })],
  ]
  for (const [what, fn] of waits) {
    const left = Math.max(1_000, capMs - (Date.now() - t0))
    const ok = await page.waitForFunction(fn, undefined, { timeout: left }).then(() => true).catch(() => false)
    if (!ok) late.push(what)
  }
  await page.waitForTimeout(300)
  return late
}
