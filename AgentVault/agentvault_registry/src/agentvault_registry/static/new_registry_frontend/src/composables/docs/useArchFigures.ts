/**
 * The DOM half of an explorable architecture figure (the static half, and the
 * archmap format, are in archmap.ts).
 *
 * After Mermaid has drawn a figure's SVG, `enhanceArchFigures` finds each
 * component in it by Mermaid's own id conventions and makes it a control:
 * focusable, clickable, named for screen readers, with a native tooltip. One
 * small state per figure (a layer, a selected component, a walkthrough step)
 * decides what is lit and what is dimmed; every change goes through
 * `applyArchState`, so the diagram, the legend, the chips, the detail panel and
 * the narration can never disagree with each other.
 *
 * A capability map (Batch B P7) adds three lenses to the same state: a capability
 * (its blocks and the edges between them lit), blocks switched off (what breaks greys
 * out and says why; the switches stay through every other change until switched back
 * on), and the accelerators and brakes coloured. Its trace walks like a step and names
 * its plane. A deep link (ArchLink) opens a figure already lit, and Copy link writes one.
 *
 * Nothing here builds HTML from strings: text goes in through textContent, and
 * the only links are the `/docs/NN` hrefs the parser already validated.
 */

import {
  blockTitle,
  breakText,
  brokenCaps,
  capsOf,
  chapterOf,
  DEFAULT_ARCH_LABELS,
  edgeEnds,
  nodeIdFromDomId,
  roleOf,
  type ArchCap,
  type ArchLabels,
  type Archmap,
  type ArchNode,
} from './archmap'

const SVG_NS = 'http://www.w3.org/2000/svg'

export interface ArchState {
  layer: string
  node: string | null
  /** 0 = the walkthrough is not running; 1..N = the step on screen. */
  step: number
  /** A map's capability on screen, or null. */
  cap: string | null
  /** A map's blocks switched off: a what-if that stays through every other change until switched back on. */
  off: string[]
  /** A map's accelerators and brakes coloured, over whatever else is lit. */
  roles: boolean
  /** A map's whole traced act lit at once. */
  act: boolean
}

/** Nothing lit, nothing switched off. Never mutated: every change builds a new state. */
export const ARCH_REST: ArchState = { layer: '', node: null, step: 0, cap: null, off: [], roles: false, act: false }

/**
 * A link to a lit view, read from the page's query (#/docs/35?arch=capmap&cap=commission&off=BOND)
 * and written by Copy link. `arch` names the figure when a chapter has more than one.
 */
export interface ArchLink {
  arch?: string
  cap?: string
  node?: string
  layer?: string
  step?: number
  act?: boolean
  off: string[]
  roles: boolean
}

/** What a figure says beside its state: what a link named that it does not have, and how Copy link went. */
export interface ArchView {
  /** The view gave a way to build the address, so Copy link is offered while something is lit. */
  linkable?: boolean
  copied?: boolean
  /** The address the clipboard would not take, shown to copy by hand. */
  linkText?: string | null
  unknown?: string[]
}

export interface EnhanceOptions {
  prefix: string
  labels?: ArchLabels
  /** The Expand button: hands over the figure's SVG markup, its map and what it shows (the full-screen view paints a map's lenses on its copy). */
  onExpand?: (svgMarkup: string, map: Archmap, state: ArchState) => void
  /** A link to a lit view: the figure it means (linkFigureIndex) opens with it, saying what it could not light. */
  link?: ArchLink | null
  /** Called with the figure a link lit, so the view can bring it into sight. */
  onLinked?: (fig: Element) => void
  /** The address of this page carrying a figure's query; without it no figure offers Copy link. */
  linkFor?: (query: Record<string, string>) => string
}

export function readArchmap(fig: Element): Archmap | null {
  const raw = fig.getAttribute('data-arch-json')
  if (!raw) return null
  try {
    const m = JSON.parse(raw) as Archmap
    if (!m || !Array.isArray(m.nodes)) return null
    // every part present, whatever wrote the figure
    return { ...m, layers: m.layers ?? [], steps: m.steps ?? [], caps: m.caps ?? [], roles: m.roles ?? [], breaks: m.breaks ?? [] }
  } catch {
    return null
  }
}

/**
 * Mark every component, edge and message of a rendered diagram. Returns how many
 * components it found, so a caller (and a test) can tell a diagram whose ids
 * matched from one whose ids did not.
 */
export function decorateArchSvg(svg: Element, map: Archmap, dir = 'TB'): number {
  const byId = new Map(map.nodes.map((n) => [n.id, n]))
  let found = 0
  // The drawing itself is not a stop: Chrome makes an overflow-hidden <svg> a keyboard-focusable
  // scroller once most of its children leave the tab order, so Tab met a blank stop before the
  // diagram's one real one. The components are the controls.
  svg.setAttribute('tabindex', '-1')
  const mark = (el: Element, n: ArchNode, focusable: boolean) => {
    el.setAttribute('data-arch-node', n.id)
    el.classList.add('arch-node')
    if (focusable) {
      el.setAttribute('tabindex', '-1')
      el.setAttribute('role', 'button')
      el.setAttribute('aria-label', `${n.title}: ${n.purpose}`)
    }
    if (!Array.from(el.children).some((c) => c.localName === 'title')) {
      const t = el.ownerDocument.createElementNS(SVG_NS, 'title')
      t.textContent = `${n.title}: ${n.purpose}`
      el.insertBefore(t, el.firstChild)
    }
  }

  if (map.kind === 'sequence') {
    const seen = new Set<string>()
    svg.querySelectorAll('[data-et="participant"]').forEach((el) => {
      const n = byId.get(el.getAttribute('data-id') || '')
      if (!n) return
      mark(el, n, !seen.has(n.id))
      if (!seen.has(n.id)) found++
      seen.add(n.id)
    })
    const lines = svg.querySelectorAll('[data-et="message"]')
    lines.forEach((el, i) => {
      el.setAttribute('data-arch-msg', String(i + 1))
      el.setAttribute('data-arch-from', el.getAttribute('data-from') || '')
      el.setAttribute('data-arch-to', el.getAttribute('data-to') || '')
    })
    const texts = svg.querySelectorAll('text.messageText')
    if (texts.length === lines.length) texts.forEach((el, i) => el.setAttribute('data-arch-msg', String(i + 1)))
    svg.querySelectorAll('text.sequenceNumber').forEach((el) => {
      const k = (el.textContent || '').trim()
      if (/^\d+$/.test(k)) el.setAttribute('data-arch-msg', k)
    })
    rovingStart(svg, 'LR')
    return found
  }

  svg.querySelectorAll('g.node').forEach((el) => {
    const n = byId.get(nodeIdFromDomId(el.getAttribute('id')) || '')
    if (!n) return
    mark(el, n, true)
    found++
  })
  svg.querySelectorAll('[data-edge="true"]').forEach((el) => {
    if (el.classList.contains('edge-thickness-invisible')) return // a layout hint, not a connection
    const ends = edgeEnds(el.getAttribute('data-id'))
    if (!ends) return
    el.setAttribute('data-arch-from', ends[0])
    el.setAttribute('data-arch-to', ends[1])
  })
  svg.querySelectorAll('g.edgeLabel').forEach((el) => {
    const ends = edgeEnds(el.querySelector('[data-id]')?.getAttribute('data-id'))
    if (!ends) return
    el.setAttribute('data-arch-from', ends[0])
    el.setAttribute('data-arch-to', ends[1])
  })
  rovingStart(svg, dir)
  return found
}

/** Where a component sits: its box on screen when there is one, else Mermaid's own translate. */
function nodePos(el: Element): [number, number] {
  const r = (el as SVGGraphicsElement).getBoundingClientRect?.()
  if (r && (r.width || r.height)) return [r.left + r.width / 2, r.top + r.height / 2]
  const m = (el.getAttribute('transform') || '').match(/translate\(\s*(-?[\d.]+)[\s,]+(-?[\d.]+)/)
  if (m) return [Number(m[1]), Number(m[2])]
  const x = Number(el.getAttribute('x'))
  return [Number.isNaN(x) ? 0 : x, 0]
}

/**
 * The focusable components of a diagram in the order it reads: column by column for a
 * left-to-right flow, row by row for a top-to-bottom one. Components within a few pixels of
 * the same rank share it, so a rank reads as one line.
 */
export function readingOrder(svg: Element, dir = 'TB'): Element[] {
  const els = Array.from(svg.querySelectorAll('[data-arch-node][role="button"]'))
  const across = dir === 'LR' || dir === 'RL'
  const flip = dir === 'RL' || dir === 'BT' ? -1 : 1
  const rank = (v: number) => Math.round(v / 12)
  return els
    .map((el, i) => ({ el, i, p: nodePos(el) }))
    .sort((a, b) => {
      const [pa, sa] = across ? [a.p[0], a.p[1]] : [a.p[1], a.p[0]]
      const [pb, sb] = across ? [b.p[0], b.p[1]] : [b.p[1], b.p[0]]
      return flip * (rank(pa) - rank(pb)) || sa - sb || a.i - b.i
    })
    .map((x) => x.el)
}

/** One tab stop per diagram: the first component in reading order. */
function rovingStart(svg: Element, dir: string) {
  const order = readingOrder(svg, dir)
  order.forEach((el, i) => el.setAttribute('tabindex', i === 0 ? '0' : '-1'))
}

/** Make `el` the diagram's one tab stop. */
function rovingSet(svg: Element, el: Element) {
  svg.querySelectorAll('[data-arch-node][role="button"]').forEach((x) => x.setAttribute('tabindex', x === el ? '0' : '-1'))
}

/** Move the diagram's tab stop to `el` and focus it. */
export function rovingFocus(svg: Element, el: Element) {
  rovingSet(svg, el)
  ;(el as HTMLElement).focus?.()
}

/** Below this drawn-to-natural size a diagram's words are too small to read or to tap. */
export const TINY_SCALE = 0.45

/** How large the diagram is drawn relative to its natural size (1 when it cannot tell). */
export function drawnScale(svg: Element): number {
  const vb = (svg.getAttribute('viewBox') || '').trim().split(/[\s,]+/).map(Number)
  const w = (svg as SVGGraphicsElement).getBoundingClientRect?.().width || 0
  return vb.length === 4 && vb[2] > 0 && w > 0 ? w / vb[2] : 1
}

function toggle(el: Element, cls: string, on: boolean) {
  if (on) el.classList.add(cls)
  else el.classList.remove(cls)
}

function setPressed(el: Element | null, on: boolean) {
  if (!el) return
  toggle(el, 'is-on', on)
  el.setAttribute('aria-pressed', on ? 'true' : 'false')
}

/** Anything lit or switched: what a Copy link would have to say. */
function archShowing(st: ArchState): boolean {
  return !!(st.layer || st.node || st.step || st.cap || st.off.length || st.roles || st.act)
}

/** The plane (a layer id) of the trace step on screen, or ''. */
function planeOf(map: Archmap, st: ArchState): string {
  return st.step > 0 ? (map.steps[st.step - 1]?.plane ?? '') : ''
}

/** Which components and messages the state lights up (null = nothing is focused). */
export function litSet(map: Archmap, st: ArchState): { nodes: Set<string>; messages: Set<number> } | null {
  if (st.step > 0) {
    const s = map.steps[st.step - 1]
    if (!s) return null
    return { nodes: new Set(s.nodes), messages: new Set(s.messages) }
  }
  if (st.act) {
    if (!map.steps.length) return null
    return { nodes: new Set(map.steps.flatMap((s) => s.nodes)), messages: new Set(map.steps.flatMap((s) => s.messages)) }
  }
  if (st.node) return { nodes: new Set([st.node]), messages: new Set() }
  if (st.cap) {
    const c = map.caps.find((x) => x.id === st.cap)
    if (c) return { nodes: new Set(c.blocks), messages: new Set() }
  }
  if (st.layer) {
    const l = map.layers.find((x) => x.id === st.layer)
    if (l) return { nodes: new Set(l.nodes), messages: new Set() }
  }
  return null
}

/**
 * Paint the state on a diagram: what is lit, what steps back, what is switched off, a trace
 * step's plane and the role colours. The figure and the full-screen view's copy both use it.
 */
export function paintArchSvg(svg: Element, map: Archmap, st: ArchState): void {
  const lit = litSet(map, st)
  const off = new Set(st.off)
  const plane = planeOf(map, st)
  const planeNodes = new Set(plane ? (map.layers.find((l) => l.id === plane)?.nodes ?? []) : [])

  // Edges (flow) and messages (sequence) light up by what they connect; a capability, a
  // layer, a step and the whole act light the edges between two lit components.
  const edgeLit = (from: string, to: string): boolean => {
    if (!lit) return false
    if (st.step > 0 || st.act || st.cap || (st.layer && !st.node)) return lit.nodes.has(from) && lit.nodes.has(to)
    return from === st.node || to === st.node
  }
  const neighbours = new Set<string>()
  svg.querySelectorAll('[data-arch-from]').forEach((el) => {
    const from = el.getAttribute('data-arch-from') || ''
    const to = el.getAttribute('data-arch-to') || ''
    const msg = Number(el.getAttribute('data-arch-msg') || 0)
    let on: boolean
    if (msg && lit && (st.step > 0 || st.act)) on = lit.messages.has(msg)
    else if (msg && lit && st.node) on = from === st.node || to === st.node
    else on = edgeLit(from, to)
    if (on && st.node) {
      neighbours.add(from)
      neighbours.add(to)
    }
    toggle(el, 'arch-hot', !!lit && on)
    toggle(el, 'arch-dim', !!lit && !on)
    // a connection to a switched-off block carries nothing
    toggle(el, 'arch-off', off.has(from) || off.has(to))
  })
  svg.querySelectorAll('text[data-arch-msg]:not([data-arch-from])').forEach((el) => {
    const on = !!lit && lit.messages.has(Number(el.getAttribute('data-arch-msg')))
    toggle(el, 'arch-hot', on)
    toggle(el, 'arch-dim', !!lit && st.step > 0 && !on)
  })
  // In a step, the participants a lit message joins are part of the step too.
  const stepPeers = new Set<string>()
  if (lit && st.step > 0) {
    svg.querySelectorAll('[data-arch-msg][data-arch-from]').forEach((el) => {
      if (lit.messages.has(Number(el.getAttribute('data-arch-msg')))) {
        stepPeers.add(el.getAttribute('data-arch-from') || '')
        stepPeers.add(el.getAttribute('data-arch-to') || '')
      }
    })
  }
  svg.querySelectorAll('[data-arch-node]').forEach((el) => {
    const id = el.getAttribute('data-arch-node') || ''
    const on = !!lit && (lit.nodes.has(id) || stepPeers.has(id) || neighbours.has(id))
    // the rest of a trace step's plane stays half lit, so the act reads as moving through lanes
    const inPlane = !on && planeNodes.has(id)
    toggle(el, 'arch-selected', st.node === id)
    toggle(el, 'arch-hot', on)
    toggle(el, 'arch-plane', inPlane)
    toggle(el, 'arch-dim', !!lit && !on && !inPlane)
    toggle(el, 'arch-off', off.has(id))
    const role = st.roles ? roleOf(map, id) : null
    toggle(el, 'arch-role-accelerator', role === 'accelerator')
    toggle(el, 'arch-role-brake', role === 'brake')
  })
}

function el(doc: Document, tag: string, cls = '', text?: string): HTMLElement {
  const e = doc.createElement(tag)
  if (cls) e.className = cls
  if (text !== undefined) e.textContent = text
  return e
}

/** A button inside an explanation that names another capability or block. */
function refButton(doc: Document, p: string, attr: 'data-arch-cap' | 'data-arch-goto', id: string, text: string): HTMLElement {
  const b = el(doc, 'button', `${p}-arch-ref`, text)
  b.setAttribute('type', 'button')
  b.setAttribute(attr, id)
  return b
}

/** A heading the page can move focus to when a control inside its explanation draws it anew. */
function heading(doc: Document, cls: string, text: string): HTMLElement {
  const h = el(doc, 'p', cls, text)
  h.setAttribute('tabindex', '-1')
  return h
}

/** A component explained: the same words in the panel and in the card beside it. */
function nodeParts(doc: Document, map: Archmap, n: ArchNode, st: ArchState, p: string, labels: ArchLabels, stem: 'detail' | 'pop'): HTMLElement[] {
  const out: HTMLElement[] = [heading(doc, `${p}-arch-${stem}-title`, n.title), el(doc, 'p', `${p}-arch-${stem}-purpose`, n.purpose)]
  if (map.kind === 'map') {
    const role = roleOf(map, n.id)
    if (role) {
      const r = el(doc, 'p', `${p}-arch-roleline`, role === 'accelerator' ? labels.accelerator : labels.brake)
      r.setAttribute('data-role', role)
      out.push(r)
    }
    const isOff = st.off.includes(n.id)
    const caps = capsOf(map, n.id)
    const broken = new Set(brokenCaps(map, st.off).map((c) => c.id))
    out.push(el(doc, 'p', `${p}-arch-sub`, caps.length ? (isOff ? labels.breaks : labels.unlocks) : labels.unlocksNothing))
    if (caps.length) {
      const ul = el(doc, 'ul', `${p}-arch-refs`)
      for (const c of caps) {
        const li = el(doc, 'li')
        const b = refButton(doc, p, 'data-arch-cap', c.id, c.title)
        toggle(b, 'is-broken', broken.has(c.id))
        li.append(b)
        // switched off, each capability says what it loses (when the map says so)
        const why = isOff ? breakText(map, n.id, c.id) : null
        if (why) li.append(el(doc, 'span', `${p}-arch-why`, why))
        ul.append(li)
      }
      out.push(ul)
    }
    const sw = el(doc, 'button', `${p}-arch-chip ${p}-arch-switch`, labels.switchOff)
    sw.setAttribute('type', 'button')
    sw.setAttribute('data-arch-off', n.id)
    setPressed(sw, isOff)
    out.push(sw)
  }
  if (n.href) {
    const a = el(doc, 'a', `${p}-arch-read`, `${labels.read} ${chapterOf(n.href)} →`)
    a.setAttribute('href', n.href)
    out.push(a)
  }
  return out
}

/** A capability explained: what it makes possible, what it is built from, and what it is missing. */
function capParts(doc: Document, map: Archmap, c: ArchCap, st: ArchState, p: string, labels: ArchLabels): HTMLElement[] {
  const out: HTMLElement[] = [heading(doc, `${p}-arch-detail-title`, c.title), el(doc, 'p', `${p}-arch-detail-purpose`, c.purpose)]
  out.push(el(doc, 'p', `${p}-arch-sub`, labels.builtFrom))
  const ul = el(doc, 'ul', `${p}-arch-refs`)
  for (const b of c.blocks) {
    const li = el(doc, 'li')
    const r = refButton(doc, p, 'data-arch-goto', b, blockTitle(map, b))
    toggle(r, 'is-off', st.off.includes(b))
    li.append(r)
    ul.append(li)
  }
  out.push(ul)
  const missing = c.blocks.filter((b) => st.off.includes(b))
  if (missing.length) {
    out.push(el(doc, 'p', `${p}-arch-broken`, `${labels.brokenWithout} ${missing.map((b) => blockTitle(map, b)).join(' · ')}`))
    for (const b of missing) {
      const why = breakText(map, b, c.id)
      if (why) out.push(el(doc, 'p', `${p}-arch-why`, `${labels.without} ${blockTitle(map, b)}: ${why}`))
    }
  }
  return out
}

/** The roles lens explained: which blocks lower the cost of acting, which bound it. */
function roleParts(doc: Document, map: Archmap, p: string, labels: ArchLabels): HTMLElement[] {
  const out: HTMLElement[] = [heading(doc, `${p}-arch-detail-title`, labels.roles)]
  for (const [role, line] of [['accelerator', labels.accelerators], ['brake', labels.brakes]] as const) {
    const blocks = map.roles.filter((r) => r.role === role).map((r) => r.block)
    if (!blocks.length) continue
    out.push(el(doc, 'p', `${p}-arch-sub`, line))
    const ul = el(doc, 'ul', `${p}-arch-refs`)
    for (const b of blocks) {
      const li = el(doc, 'li')
      const r = refButton(doc, p, 'data-arch-goto', b, blockTitle(map, b))
      r.setAttribute('data-role', role)
      li.append(r)
      ul.append(li)
    }
    out.push(ul)
  }
  return out
}

/** What is switched off, and every capability that breaks with it, each with its reason. */
function offParts(doc: Document, map: Archmap, st: ArchState, p: string, labels: ArchLabels): HTMLElement[] {
  const out: HTMLElement[] = [heading(doc, `${p}-arch-detail-title`, `${labels.switchedOff}: ${st.off.map((b) => blockTitle(map, b)).join(' · ')}`)]
  const broken = brokenCaps(map, st.off)
  if (!broken.length) {
    out.push(el(doc, 'p', `${p}-arch-sub`, labels.unlocksNothing))
    return out
  }
  const ul = el(doc, 'ul', `${p}-arch-refs`)
  for (const c of broken) {
    const li = el(doc, 'li')
    const b = refButton(doc, p, 'data-arch-cap', c.id, c.title)
    b.classList.add('is-broken')
    li.append(b)
    for (const blk of c.blocks.filter((x) => st.off.includes(x))) {
      const why = breakText(map, blk, c.id)
      if (why) li.append(el(doc, 'span', `${p}-arch-why`, `${labels.without} ${blockTitle(map, blk)}: ${why}`))
    }
    ul.append(li)
  }
  out.push(ul)
  return out
}

/** What the panel says for a state, and whether it says more than its idle line. */
function detailParts(doc: Document, map: Archmap, st: ArchState, p: string, labels: ArchLabels, view: ArchView): { parts: HTMLElement[]; active: boolean } {
  const n = st.node ? map.nodes.find((x) => x.id === st.node) : null
  const c = !n && st.cap ? map.caps.find((x) => x.id === st.cap) : null
  const walking = st.step > 0 || st.act
  let parts: HTMLElement[]
  let active = true
  if (n) parts = nodeParts(doc, map, n, st, p, labels, 'detail')
  else if (c) parts = capParts(doc, map, c, st, p, labels)
  else if (map.kind === 'map' && st.roles && !walking) parts = roleParts(doc, map, p, labels)
  else if (st.off.length && !walking) parts = offParts(doc, map, st, p, labels)
  else {
    parts = [el(doc, 'p', `${p}-arch-detail-idle`, map.kind === 'map' ? labels.selectMap : labels.select)]
    active = false
  }
  if (view.unknown?.length) {
    parts.push(el(doc, 'p', `${p}-arch-note`, `${labels.linkUnknown} ${view.unknown.join(', ')}`))
    active = true
  }
  if (view.linkText) {
    parts.push(el(doc, 'p', `${p}-arch-linkout`, view.linkText))
    active = true
  }
  return { parts, active }
}

export function applyArchState(fig: Element, map: Archmap, st: ArchState, p: string, labels: ArchLabels, view: ArchView = {}): void {
  const lit = litSet(map, st)
  const svg = fig.querySelector(`.${p}-mermaid svg`)
  const doc = fig.ownerDocument
  if (svg) paintArchSvg(svg, map, st)

  const off = new Set(st.off)
  const broken = new Set(brokenCaps(map, st.off).map((c) => c.id))
  const unlocked = st.node ? new Set(capsOf(map, st.node).map((c) => c.id)) : null
  const plane = planeOf(map, st)

  // Legend: the components, and a map's capabilities
  fig.querySelectorAll(`.${p}-arch-item[data-arch-node]`).forEach((el) => {
    const id = el.getAttribute('data-arch-node') || ''
    toggle(el, 'is-selected', st.node === id)
    toggle(el, 'is-dim', !!lit && !lit.nodes.has(id))
    toggle(el, 'is-off', off.has(id))
    el.setAttribute('aria-pressed', st.node === id ? 'true' : 'false')
  })
  fig.querySelectorAll(`.${p}-arch-item[data-arch-cap]`).forEach((el) => {
    const id = el.getAttribute('data-arch-cap') || ''
    toggle(el, 'is-selected', st.cap === id)
    toggle(el, 'is-broken', broken.has(id))
    el.setAttribute('aria-pressed', st.cap === id ? 'true' : 'false')
  })

  // Layer chips (a map's planes); while a trace step is on screen its plane is marked current
  fig.querySelectorAll(`.${p}-arch-chip[data-arch-layer]`).forEach((el) => {
    const id = el.getAttribute('data-arch-layer') || ''
    setPressed(el, id === st.layer)
    toggle(el, 'is-current', !!plane && id === plane)
  })

  // A map's capabilities: pressed, broken, and while a block is selected, what it unlocks
  fig.querySelectorAll(`.${p}-arch-cap[data-arch-cap]`).forEach((el) => {
    const id = el.getAttribute('data-arch-cap') || ''
    const c = map.caps.find((x) => x.id === id)
    setPressed(el, st.cap === id)
    toggle(el, 'is-broken', broken.has(id))
    toggle(el, 'is-lit', !!unlocked && unlocked.has(id))
    toggle(el, 'is-dim', !!unlocked && !unlocked.has(id))
    // broken is said as well as greyed: the control's description names what it is missing
    if (c) {
      const missing = c.blocks.filter((b) => off.has(b))
      el.setAttribute('title', missing.length ? `${labels.brokenWithout} ${missing.map((b) => blockTitle(map, b)).join(' · ')}` : c.purpose)
    }
  })

  setPressed(fig.querySelector('[data-arch-action="roles"]'), st.roles)
  setPressed(fig.querySelector('[data-arch-action="act"]'), st.act)
  const allOn = fig.querySelector('[data-arch-action="alloff"]') as HTMLElement | null
  if (allOn) allOn.hidden = !st.off.length
  const link = fig.querySelector('[data-arch-action="link"]') as HTMLElement | null
  if (link) {
    link.hidden = !(view.linkable && archShowing(st))
    link.textContent = view.copied ? labels.copied : labels.copyLink
  }

  // The card beside the component itself; the panel then only speaks to screen readers.
  const box = fig.querySelector(`.${p}-mermaid`) as HTMLElement | null
  const tiny = fig.classList.contains('is-tiny')
  const popped = box ? placePop(box, svg, map, tiny ? { ...st, node: null } : st, p, labels) : false
  const detail = fig.querySelector(`.${p}-arch-detail`)
  if (detail) {
    const { parts, active } = detailParts(doc, map, st, p, labels, view)
    detail.replaceChildren(...parts)
    toggle(detail, 'is-active', active)
    toggle(detail, 'has-pop', popped)
    // hidden beside a card, the panel's controls leave the tab order (the card's copies take it)
    if (popped) detail.querySelectorAll('button, a').forEach((x) => x.setAttribute('tabindex', '-1'))
  }

  // Walkthrough: a flow's or a sequence's steps, a map's trace (each step in its plane) and its whole act
  const stepper = fig.querySelector(`.${p}-arch-stepper`)
  if (stepper && map.steps.length) {
    const count = stepper.querySelector(`.${p}-arch-step-count`)
    if (count) count.textContent = `${labels.step} ${st.step} ${labels.of} ${map.steps.length}`
    const prev = stepper.querySelector('[data-arch-action="prev"]') as HTMLButtonElement | null
    const next = stepper.querySelector('[data-arch-action="next"]') as HTMLButtonElement | null
    if (prev) prev.disabled = st.step <= 1
    if (next) next.disabled = st.step >= map.steps.length
    const narr = stepper.querySelector(`.${p}-arch-narration`)
    if (narr) {
      narr.replaceChildren()
      const s = st.step > 0 ? map.steps[st.step - 1] : null
      const label = (lid: string) => map.layers.find((l) => l.id === lid)?.label ?? lid
      if (s) {
        if (s.plane) narr.append(el(doc, 'span', `${p}-arch-narration-plane`, label(s.plane)))
        narr.append(el(doc, 'strong', `${p}-arch-narration-title`, `${s.n}. ${s.title}`), el(doc, 'span', `${p}-arch-narration-text`, s.text))
      } else if (st.act) {
        const planes = [...new Set(map.steps.map((x) => x.plane).filter((x): x is string => !!x))].map(label)
        narr.append(el(doc, 'strong', `${p}-arch-narration-title`, labels.wholeAct))
        if (planes.length) narr.append(el(doc, 'span', `${p}-arch-narration-text`, planes.join(' · ')))
      } else {
        narr.append(el(doc, 'span', `${p}-arch-narration-idle`, labels.start))
      }
    }
    toggle(stepper, 'is-running', st.step > 0 || st.act)
  }
  toggle(fig, 'arch-focused', !!lit)
}

/**
 * Show (or hide) the card next to the selected component, inside the diagram's own box.
 * Below the component when it fits, above it when it does not, never outside the box.
 * Returns whether a card is showing.
 */
export function placePop(box: HTMLElement, svg: Element | null, map: Archmap, st: ArchState, p: string, labels: ArchLabels): boolean {
  const doc = box.ownerDocument
  let pop = Array.from(box.children).find((c) => c.classList.contains(`${p}-arch-pop`)) as HTMLElement | undefined
  const n = st.node ? map.nodes.find((x) => x.id === st.node) : null
  const target = n && svg ? svg.querySelector(`[data-arch-node="${n.id}"]`) : null
  if (!n || !target) {
    if (pop) pop.hidden = true
    return false
  }
  if (!pop) {
    pop = doc.createElement('div')
    pop.className = `${p}-arch-pop`
    pop.setAttribute('role', 'note')
    box.appendChild(pop)
  }
  pop.replaceChildren()
  const close = el(doc, 'button', `${p}-arch-pop-close`, '×')
  close.setAttribute('type', 'button')
  close.setAttribute('data-arch-action', 'clear')
  close.setAttribute('aria-label', labels.close)
  pop.append(close, ...nodeParts(doc, map, n, st, p, labels, 'pop'))
  pop.hidden = false
  const b = box.getBoundingClientRect()
  const r = target.getBoundingClientRect()
  const w = pop.offsetWidth || 340
  const h = pop.offsetHeight || 120
  let left = r.left - b.left + box.scrollLeft + r.width / 2 - w / 2
  left = Math.max(8, Math.min(left, box.scrollWidth - w - 8))
  let top = r.bottom - b.top + box.scrollTop + 10
  const above = r.top - b.top + box.scrollTop - h - 10
  if (top + h > box.scrollHeight - 8 && above > 8) top = above
  pop.style.left = `${Math.round(left)}px`
  pop.style.top = `${Math.round(top)}px`
  return true
}

export type ArchAction =
  | { type: 'layer'; id: string }
  | { type: 'node'; id: string }
  /** select a component from a list (never a toggle) */
  | { type: 'goto'; id: string }
  | { type: 'cap'; id: string }
  /** switch a map's block off, or back on */
  | { type: 'off'; id: string }
  | { type: 'alloff' }
  | { type: 'roles' }
  | { type: 'act' }
  | { type: 'clear' }
  | { type: 'next' }
  | { type: 'prev' }
  | { type: 'reset' }

/**
 * The next state for one user action; pure, so every transition is testable. A layer, a
 * component, a capability, a step and the whole act exclude each other; the switched-off
 * blocks carry through all of them (only All back on or the block's own switch changes
 * them), and so does the roles lens (a colouring over whatever is lit) until it is pressed
 * again or Escape clears what is lit.
 */
export function archReduce(map: Archmap, st: ArchState, action: ArchAction): ArchState {
  const keep = { off: st.off, roles: st.roles }
  switch (action.type) {
    case 'layer':
      return { ...ARCH_REST, ...keep, layer: st.layer === action.id ? '' : action.id }
    case 'node':
      if (!map.nodes.some((n) => n.id === action.id)) return st
      return { ...ARCH_REST, ...keep, node: st.node === action.id ? null : action.id }
    case 'goto':
      if (!map.nodes.some((n) => n.id === action.id)) return st
      return { ...ARCH_REST, ...keep, node: action.id }
    case 'cap':
      if (!map.caps.some((c) => c.id === action.id)) return st
      return { ...ARCH_REST, ...keep, cap: st.cap === action.id ? null : action.id }
    case 'off':
      if (map.kind !== 'map' || !map.nodes.some((n) => n.id === action.id)) return st
      return { ...st, off: st.off.includes(action.id) ? st.off.filter((b) => b !== action.id) : [...st.off, action.id] }
    case 'alloff':
      return st.off.length ? { ...st, off: [] } : st
    case 'roles':
      if (map.kind !== 'map' || !map.roles.length) return st
      return { ...st, roles: !st.roles }
    case 'act':
      if (!map.steps.length) return st
      return { ...ARCH_REST, ...keep, act: !st.act }
    case 'clear':
      return { ...ARCH_REST, off: st.off }
    case 'next':
      return { ...ARCH_REST, ...keep, step: Math.min(map.steps.length, st.step + 1) }
    case 'prev':
      return { ...ARCH_REST, ...keep, step: Math.max(map.steps.length ? 1 : 0, st.step - 1) }
    case 'reset':
      return { ...ARCH_REST, ...keep }
  }
}

// ─── Links to a lit view ─────────────────────────────────────────────────────

const LINK_NAME = /^[A-Za-z0-9][A-Za-z0-9-]{0,40}$/

function firstString(v: unknown): string | null {
  const x = Array.isArray(v) ? v[0] : v
  return typeof x === 'string' ? x : null
}

/**
 * The lit view a page's query asks for, or null when it asks for none. A name that is not
 * shaped like an id is dropped; whether the figure has it is linkState's question.
 */
export function parseArchLink(query: Record<string, unknown> | null | undefined): ArchLink | null {
  if (!query) return null
  const name = (k: string): string | undefined => {
    const v = firstString(query[k])
    return v && LINK_NAME.test(v) ? v : undefined
  }
  const off = [...new Set((firstString(query.off) ?? '').split(',').map((x) => x.trim()).filter((x) => LINK_NAME.test(x)))]
  const stepRaw = firstString(query.step) ?? ''
  const step = /^[1-9]\d{0,3}$/.test(stepRaw) ? Number(stepRaw) : undefined
  const yes = (k: string) => ['1', 'true'].includes(firstString(query[k]) ?? '')
  const link: ArchLink = { off, roles: yes('roles') }
  const arch = name('arch')
  const cap = name('cap')
  const node = name('node')
  const layer = name('layer')
  if (arch) link.arch = arch
  if (cap) link.cap = cap
  if (node) link.node = node
  if (layer) link.layer = layer
  if (step) link.step = step
  if (yes('act')) link.act = true
  return arch || cap || node || layer || step || link.act || off.length || link.roles ? link : null
}

/**
 * The state a link asks of one figure, and the names it carries that the figure does not have
 * (the figure says so, instead of opening as if the link were right). A step beats a component,
 * a component a capability, a capability a layer.
 */
export function linkState(map: Archmap, link: ArchLink): { st: ArchState; unknown: string[] } {
  const unknown: string[] = []
  let st: ArchState = { ...ARCH_REST }
  if (link.cap) {
    if (map.caps.some((c) => c.id === link.cap)) st = { ...st, cap: link.cap }
    else unknown.push(link.cap)
  }
  if (link.node) {
    if (map.nodes.some((n) => n.id === link.node)) st = { ...st, node: link.node, cap: null }
    else unknown.push(link.node)
  }
  if (link.layer) {
    if (!map.layers.some((l) => l.id === link.layer)) unknown.push(link.layer)
    else if (!st.node && !st.cap) st = { ...st, layer: link.layer }
  }
  const off = link.off.filter((b) => {
    const known = map.kind === 'map' && map.nodes.some((n) => n.id === b)
    if (!known) unknown.push(b)
    return known
  })
  if (link.step) {
    if (link.step <= map.steps.length) st = { ...ARCH_REST, step: link.step }
    else unknown.push(`step ${link.step}`)
  } else if (link.act && map.steps.length) {
    st = { ...ARCH_REST, act: true }
  }
  return { st: { ...st, off, roles: link.roles && map.kind === 'map' && map.roles.length > 0 }, unknown }
}

/** The query that opens a figure showing what it shows now (Copy link writes it). */
export function archLinkQuery(map: Archmap, st: ArchState): Record<string, string> {
  const q: Record<string, string> = { arch: map.id }
  if (st.step > 0) q.step = String(st.step)
  else if (st.act) q.act = '1'
  else if (st.node) q.node = st.node
  else if (st.cap) q.cap = st.cap
  else if (st.layer) q.layer = st.layer
  if (st.off.length) q.off = st.off.join(',')
  if (st.roles) q.roles = '1'
  return q
}

/**
 * Which figure a link means: the one its `arch` names; else the first that knows what it
 * names; else the first map, which then says what it does not have (a renamed capability
 * still lands on the map); -1 for none.
 */
export function linkFigureIndex(maps: ReadonlyArray<Archmap | null>, link: ArchLink): number {
  if (link.arch) return maps.findIndex((m) => m?.id === link.arch)
  const first = (pred: (m: Archmap) => boolean) => maps.findIndex((m) => !!m && pred(m))
  let i = -1
  if (link.cap) i = first((m) => m.caps.some((c) => c.id === link.cap))
  if (i < 0 && link.node) i = first((m) => m.nodes.some((n) => n.id === link.node))
  if (i < 0 && link.layer) i = first((m) => m.layers.some((l) => l.id === link.layer))
  if (i < 0 && link.off.length) i = first((m) => m.kind === 'map' && link.off.every((b) => m.nodes.some((n) => n.id === b)))
  if (i < 0) i = first((m) => m.kind === 'map')
  if (i < 0 && (link.node || link.layer || link.step)) i = first(() => true)
  return i
}

/**
 * Wire every not-yet-wired figure under `root`. A figure whose SVG is not drawn
 * yet is left alone (and left un-marked), so calling this again after a late
 * Mermaid run finishes the job. Returns a cleanup that removes every listener.
 */
export function enhanceArchFigures(root: ParentNode, opts: EnhanceOptions): () => void {
  const p = opts.prefix
  const labels = opts.labels ?? DEFAULT_ARCH_LABELS
  const controllers: AbortController[] = []
  const wired: Element[] = []

  const figs = Array.from(root.querySelectorAll(`figure.${p}-archfig[data-arch-json]`))
  const maps = figs.map((f) => readArchmap(f))
  const linked = opts.link ? linkFigureIndex(maps, opts.link) : -1

  figs.forEach((fig, idx) => {
    if (fig.getAttribute('data-arch-ready') === '1') return
    const map = maps[idx]
    const svg = fig.querySelector(`.${p}-mermaid svg`)
    if (!map || !svg) return
    const dir = fig.getAttribute('data-arch-dir') || 'TB'
    decorateArchSvg(svg, map, dir)
    let st: ArchState = { ...ARCH_REST }
    const view: ArchView = { linkable: !!opts.linkFor }
    if (idx === linked && opts.link) {
      const r = linkState(map, opts.link)
      st = r.st
      view.unknown = r.unknown
    }
    const set = (next: ArchState) => {
      st = next
      // what the page said about a link or a copy answered that moment, not the next one
      view.unknown = []
      view.linkText = null
      view.copied = false
      applyArchState(fig, map, st, p, labels, view)
    }
    // After a control inside an explanation draws it anew, focus stays with the explanation: on
    // the same control when it is still there (a switch), else on the heading of what it shows now.
    const focusCard = (again?: string) => {
      const pop = fig.querySelector(`.${p}-mermaid > .${p}-arch-pop`) as HTMLElement | null
      const card = pop && !pop.hidden ? pop : fig.querySelector(`.${p}-arch-detail`)
      if (!card) return
      const target = (again ? card.querySelector(again) : null) || card.querySelector(`.${p}-arch-pop-title, .${p}-arch-detail-title`)
      ;(target as HTMLElement | null)?.focus?.()
    }
    let copyToken = 0
    const copyLink = () => {
      if (!opts.linkFor) return
      const url = opts.linkFor(archLinkQuery(map, st))
      const token = ++copyToken
      const done = (ok: boolean) => {
        if (token !== copyToken || !fig.isConnected) return
        view.copied = ok
        view.linkText = ok ? null : url
        applyArchState(fig, map, st, p, labels, view)
        if (ok) {
          setTimeout(() => {
            if (token !== copyToken || !view.copied || !fig.isConnected) return
            view.copied = false
            applyArchState(fig, map, st, p, labels, view)
          }, 2000)
        }
      }
      const clip = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
      if (!clip?.writeText) return done(false)
      clip.writeText(url).then(
        () => done(true),
        () => done(false)
      )
    }
    const ctl = new AbortController()
    controllers.push(ctl)

    fig.addEventListener(
      'click',
      (e) => {
        const t = e.target as Element | null
        if (!t || t.closest('a')) return // links route through the view
        const inCard = !!t.closest(`.${p}-arch-detail, .${p}-arch-pop`)
        const box = fig.querySelector(`.${p}-mermaid`) as HTMLElement | null
        const chip = t.closest(`.${p}-arch-chip[data-arch-layer]`)
        if (chip) return set(archReduce(map, st, { type: 'layer', id: chip.getAttribute('data-arch-layer') || '' }))
        const cap = t.closest('[data-arch-cap]')
        if (cap) {
          set(archReduce(map, st, { type: 'cap', id: cap.getAttribute('data-arch-cap') || '' }))
          if (inCard) focusCard()
          else if (cap.closest(`.${p}-arch-legend`)) box?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
          return
        }
        const goto = t.closest('[data-arch-goto]')
        if (goto) {
          set(archReduce(map, st, { type: 'goto', id: goto.getAttribute('data-arch-goto') || '' }))
          if (inCard) focusCard()
          return
        }
        const sw = t.closest('[data-arch-off]')
        if (sw) {
          const id = sw.getAttribute('data-arch-off') || ''
          set(archReduce(map, st, { type: 'off', id }))
          if (inCard) focusCard(`[data-arch-off="${id}"]`)
          return
        }
        const action = t.closest('[data-arch-action]')?.getAttribute('data-arch-action')
        if (action === 'expand') {
          opts.onExpand?.(svg.outerHTML, map, st)
          return
        }
        if (action === 'link') return copyLink()
        if (action === 'next' || action === 'prev' || action === 'reset' || action === 'roles' || action === 'act' || action === 'alloff') {
          return set(archReduce(map, st, { type: action }))
        }
        if (action === 'clear') return set(archReduce(map, st, { type: 'clear' }))
        if (t.closest(`.${p}-arch-pop`)) return // reading the card is not a click on the diagram
        // A diagram drawn too small to read opens full screen, where it can be read and tapped.
        if (fig.classList.contains('is-tiny') && t.closest(`.${p}-mermaid`)) {
          opts.onExpand?.(svg.outerHTML, map, st)
          return
        }
        const item = t.closest(`.${p}-arch-item[data-arch-node]`)
        if (item) {
          set(archReduce(map, st, { type: 'node', id: item.getAttribute('data-arch-node') || '' }))
          box?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
          return
        }
        const node = t.closest('[data-arch-node]')
        if (node && svg.contains(node)) return set(archReduce(map, st, { type: 'node', id: node.getAttribute('data-arch-node') || '' }))
        if (t.closest(`.${p}-mermaid`)) set(archReduce(map, st, { type: 'clear' }))
      },
      { signal: ctl.signal }
    )

    fig.addEventListener(
      'keydown',
      (e) => {
        const ev = e as KeyboardEvent
        const t = ev.target as Element | null
        if (!t) return
        // Escape clears what is lit; what was switched off stays until switched back on
        if (ev.key === 'Escape' && (st.node || st.layer || st.step || st.cap || st.roles || st.act)) {
          ev.preventDefault()
          return set(archReduce(map, st, { type: 'clear' }))
        }
        const node = t.closest('[data-arch-node]')
        if (node && svg.contains(node) && (ev.key === 'Enter' || ev.key === ' ')) {
          ev.preventDefault()
          return set(archReduce(map, st, { type: 'node', id: node.getAttribute('data-arch-node') || '' }))
        }
        // Inside a diagram the arrows walk its components in reading order; Tab leaves it.
        const walk: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }
        if (node && svg.contains(node) && (ev.key in walk || ev.key === 'Home' || ev.key === 'End')) {
          const order = readingOrder(svg, dir)
          const i = order.indexOf(node)
          if (i < 0 || !order.length) return
          ev.preventDefault()
          const j = ev.key === 'Home' ? 0 : ev.key === 'End' ? order.length - 1 : Math.min(order.length - 1, Math.max(0, i + walk[ev.key]))
          return rovingFocus(svg, order[j])
        }
        if (t.closest(`.${p}-arch-stepper`) && (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft')) {
          ev.preventDefault()
          set(archReduce(map, st, { type: ev.key === 'ArrowRight' ? 'next' : 'prev' }))
        }
      },
      { signal: ctl.signal }
    )

    // Whichever component takes focus (a click, a screen reader) becomes the diagram's tab stop.
    svg.addEventListener(
      'focusin',
      (e) => {
        const node = (e.target as Element | null)?.closest?.('[data-arch-node][role="button"]')
        if (node && svg.contains(node)) rovingSet(svg, node)
      },
      { signal: ctl.signal }
    )

    // Too small to read (a phone): the diagram becomes one door to the full-screen view.
    const measure = () => {
      const tiny = drawnScale(svg) < TINY_SCALE
      if (tiny !== fig.classList.contains('is-tiny')) {
        toggle(fig, 'is-tiny', tiny)
        applyArchState(fig, map, st, p, labels, view)
      }
    }
    measure()
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(() => measure())
      ro.observe(fig)
      ctl.signal.addEventListener('abort', () => ro.disconnect())
    }

    applyArchState(fig, map, st, p, labels, view)
    fig.setAttribute('data-arch-ready', '1')
    wired.push(fig)
    if (idx === linked) opts.onLinked?.(fig)
  })

  // Unwire what this call wired, and say so on the figure, so a later call wires it again
  // instead of skipping a figure whose listeners are gone.
  return () => {
    controllers.forEach((c) => c.abort())
    wired.forEach((f) => f.removeAttribute('data-arch-ready'))
  }
}
