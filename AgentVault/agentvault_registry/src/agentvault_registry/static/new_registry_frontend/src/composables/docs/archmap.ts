/**
 * ARCHMAP — the metadata that turns a Mermaid diagram into an explorable one.
 *
 * A chapter writes the diagram as an ordinary ```mermaid fence (so every other
 * renderer, the public docs site included, draws it unchanged) and puts an
 * ```archmap fence directly after it. The archmap names each component of the
 * diagram with a one-line purpose and a chapter to read next, groups components
 * into layers, and, for a sequence diagram, narrates it as numbered steps:
 *
 *   id: frame
 *   title: Inside one sovereign frame
 *   kind: flow                                   (flow | sequence | map, default flow)
 *   checked: V0446 · 2026-09-25                  (the release the view was checked against)
 *   layer money | Money | TEG GWTEG TEGDB
 *   node TEG | TEG | Holds every balance and moves value. | /docs/02
 *   step 1 | The agent asks | Its token says who it is. | m1 AG
 *
 * A capability map (`kind: map`, Batch B P7) is a flowchart of building blocks, each a
 * node that links to its chapter, and says what the blocks make together:
 *
 *   cap commission | Commissioning work | What it makes possible. | CHAT GUILD TEG BOND
 *   role BOND | brake                            (accelerator | brake)
 *   breaks BOND | commission | What fails in that capability without the block.
 *   trace 1 | The order | The organization posts in its room. | CHAT GUILD | coord
 *
 * A capability names two or more blocks (one block is a feature, not a combination). A
 * role says whether a block lowers the cost of acting or bounds it. A breaks line says
 * what one capability loses without one of its blocks. A trace walks one act across the
 * blocks, each step in a plane (a layer id) when it names one: a map's layers are its
 * planes. cap, role, breaks and trace belong to a map, and step never does, so each kind
 * has one word for its walkthrough.
 *
 * One directive per line; `#` starts a comment. Node ids are letters and digits
 * only: Mermaid builds an edge's id as `L_<from>_<to>_<n>`, so an underscore in a
 * node id would make that id impossible to split back into its two ends.
 *
 * Everything in this file is pure (no DOM), so the parser, the renderer and the
 * id conventions are unit-tested without a browser. The DOM half lives in
 * useArchFigures.ts.
 */

export type ArchKind = 'flow' | 'sequence' | 'map'

/** What a building block does to the cost of acting: lowers it, or bounds it. */
export type ArchRole = 'accelerator' | 'brake'

export interface ArchNode {
  id: string
  title: string
  purpose: string
  /** `/docs/NN` or `/docs/NN#slug`, or null. Nothing else is ever rendered as a link. */
  href: string | null
}

export interface ArchLayer {
  id: string
  label: string
  nodes: string[]
}

export interface ArchStep {
  n: number
  title: string
  text: string
  /** 1-based message numbers in a sequence diagram (the numbers `autonumber` prints). */
  messages: number[]
  /** Components the step is about. */
  nodes: string[]
  /** A map's trace step: the plane (a layer id) the act is in at this step, when it names one. */
  plane?: string
}

/** On a map: something the blocks make possible together. */
export interface ArchCap {
  id: string
  title: string
  /** One line: what it makes possible. */
  purpose: string
  /** The building blocks it is made of: two or more, each once. */
  blocks: string[]
}

export interface ArchRoleLine {
  block: string
  role: ArchRole
}

/** On a map: what one capability loses without one of its blocks. */
export interface ArchBreak {
  block: string
  cap: string
  text: string
}

export interface ArchWarning {
  line: number
  text: string
}

export interface Archmap {
  id: string
  title: string
  kind: ArchKind
  /** The release (and date) this view was last checked against; shown on the figure. */
  checked: string
  nodes: ArchNode[]
  layers: ArchLayer[]
  /** The walkthrough: a flow's or a sequence's steps, a map's trace. */
  steps: ArchStep[]
  /** A map's capabilities, roles and breaks (empty on every other kind). */
  caps: ArchCap[]
  roles: ArchRoleLine[]
  breaks: ArchBreak[]
}

export type ArchmapParse =
  | { ok: true; map: Archmap; warnings: ArchWarning[] }
  | { ok: false; error: string; line: number }

const MAP_ID = /^[a-z0-9][a-z0-9-]{0,40}$/
const NODE_ID = /^[A-Za-z][A-Za-z0-9]{0,40}$/
const LAYER_ID = /^[a-z][a-z0-9-]{0,30}$/
const CAP_ID = /^[a-z][a-z0-9-]{0,40}$/
const DOC_HREF = /^\/docs\/\d{2}(#[a-z0-9][a-z0-9-]*)?$/
const MAX_TITLE = 70
const MAX_PURPOSE = 320
const MAX_STEP_TEXT = 600

function fields(rest: string): string[] {
  return rest.split('|').map((s) => s.trim())
}

export function parseArchmap(source: string): ArchmapParse {
  let id = ''
  let title = ''
  let kind: ArchKind = 'flow'
  let kindLine = 0
  let checked = ''
  const nodes: ArchNode[] = []
  const layers: ArchLayer[] = []
  const steps: ArchStep[] = []
  const caps: ArchCap[] = []
  const roles: ArchRoleLine[] = []
  const breaks: ArchBreak[] = []
  const nodeLines = new Map<string, number>()
  const layerLines: number[] = []
  const stepLines: number[] = []
  const capLines: number[] = []
  const roleLines: number[] = []
  const breakLines: number[] = []
  const seenNodes = new Set<string>()
  const seenLayers = new Set<string>()
  const seenCaps = new Set<string>()
  const seenBreaks = new Set<string>()
  // which word the walkthrough is written with (step on a flow or a sequence, trace on a map), and where it starts
  let walk: '' | 'step' | 'trace' = ''
  let walkLine = 0
  // the first line that belongs to a map only, so a flow or a sequence that carries one is refused there
  let mapOnly: { what: string; line: number } | null = null

  const lines = source.replace(/\r\n/g, '\n').split('\n')
  for (let i = 0; i < lines.length; i++) {
    const lineNo = i + 1
    const line = lines[i].trim()
    if (!line || line.startsWith('#')) continue
    const fail = (error: string): ArchmapParse => ({ ok: false, error, line: lineNo })

    let m: RegExpMatchArray | null
    if ((m = line.match(/^id:\s*(.+)$/))) {
      if (id) return fail('a second id')
      if (!MAP_ID.test(m[1])) return fail(`bad id "${m[1]}"`)
      id = m[1]
      continue
    }
    if ((m = line.match(/^title:\s*(.+)$/))) {
      if (m[1].length > MAX_TITLE) return fail('title too long')
      title = m[1]
      continue
    }
    if ((m = line.match(/^checked:\s*(.+)$/))) {
      if (m[1].length > 60) return fail('checked too long')
      checked = m[1]
      continue
    }
    if ((m = line.match(/^kind:\s*(.+)$/))) {
      if (m[1] !== 'flow' && m[1] !== 'sequence' && m[1] !== 'map') return fail(`unknown kind "${m[1]}"`)
      kind = m[1]
      kindLine = lineNo
      continue
    }
    if ((m = line.match(/^node\s+(.+)$/))) {
      const f = fields(m[1])
      if (f.length < 3 || f.length > 4) return fail('node wants: ID | Title | Purpose | /docs/NN (optional)')
      const [nid, ntitle, purpose, href = ''] = f
      if (!NODE_ID.test(nid)) return fail(`bad node id "${nid}" (letters and digits only)`)
      if (seenNodes.has(nid)) return fail(`node ${nid} declared twice`)
      if (!ntitle || ntitle.length > MAX_TITLE) return fail(`node ${nid}: title missing or too long`)
      if (!purpose || purpose.length > MAX_PURPOSE) return fail(`node ${nid}: purpose missing or too long`)
      if (href && !DOC_HREF.test(href)) return fail(`node ${nid}: link must be /docs/NN or /docs/NN#slug`)
      seenNodes.add(nid)
      nodeLines.set(nid, lineNo)
      nodes.push({ id: nid, title: ntitle, purpose, href: href || null })
      continue
    }
    if ((m = line.match(/^layer\s+(.+)$/))) {
      const f = fields(m[1])
      if (f.length !== 3) return fail('layer wants: id | Label | NODE NODE ...')
      const [lid, label, members] = f
      if (!LAYER_ID.test(lid)) return fail(`bad layer id "${lid}"`)
      if (seenLayers.has(lid)) return fail(`layer ${lid} declared twice`)
      if (!label || label.length > 40) return fail(`layer ${lid}: label missing or too long`)
      const ids = members.split(/\s+/).filter(Boolean)
      if (!ids.length) return fail(`layer ${lid} names no component`)
      seenLayers.add(lid)
      layers.push({ id: lid, label, nodes: ids })
      layerLines.push(lineNo)
      continue
    }
    if ((m = line.match(/^step\s+(.+)$/))) {
      const f = fields(m[1])
      if (f.length !== 4) return fail('step wants: N | Title | Narration | targets')
      if (walk === 'trace') return fail('a figure walks with step lines or with trace lines, not both')
      if (!walk) {
        walk = 'step'
        walkLine = lineNo
      }
      const [num, stitle, text, targets] = f
      const n = Number(num)
      if (!Number.isInteger(n) || n !== steps.length + 1) return fail(`steps must count 1, 2, 3 ... (got "${num}")`)
      if (!stitle || stitle.length > MAX_TITLE) return fail(`step ${n}: title missing or too long`)
      if (!text || text.length > MAX_STEP_TEXT) return fail(`step ${n}: narration missing or too long`)
      const messages: number[] = []
      const stepNodes: string[] = []
      for (const tok of targets.split(/\s+/).filter(Boolean)) {
        const mm = tok.match(/^m(\d+)$/)
        if (mm) messages.push(Number(mm[1]))
        else stepNodes.push(tok)
      }
      if (!messages.length && !stepNodes.length) return fail(`step ${n} names no target`)
      steps.push({ n, title: stitle, text, messages, nodes: stepNodes })
      stepLines.push(lineNo)
      continue
    }
    if ((m = line.match(/^trace\s+(.+)$/))) {
      const f = fields(m[1])
      if (f.length < 4 || f.length > 5) return fail('trace wants: N | Title | Narration | BLOCK BLOCK ... | plane (optional)')
      if (walk === 'step') return fail('a figure walks with step lines or with trace lines, not both')
      if (!walk) {
        walk = 'trace'
        walkLine = lineNo
      }
      mapOnly ??= { what: 'trace', line: lineNo }
      const [num, ttitle, text, targets, plane = ''] = f
      const n = Number(num)
      if (!Number.isInteger(n) || n !== steps.length + 1) return fail(`trace steps must count 1, 2, 3 ... (got "${num}")`)
      if (!ttitle || ttitle.length > MAX_TITLE) return fail(`trace ${n}: title missing or too long`)
      if (!text || text.length > MAX_STEP_TEXT) return fail(`trace ${n}: narration missing or too long`)
      const blocks = targets.split(/\s+/).filter(Boolean)
      if (blocks.some((tok) => /^m\d+$/.test(tok))) {
        return fail(`trace ${n}: its targets are blocks (messages, m1 m2 ..., belong to a sequence's steps)`)
      }
      if (!blocks.length) return fail(`trace ${n} names no block`)
      if (plane && !LAYER_ID.test(plane)) return fail(`trace ${n}: bad plane "${plane}"`)
      steps.push(plane ? { n, title: ttitle, text, messages: [], nodes: blocks, plane } : { n, title: ttitle, text, messages: [], nodes: blocks })
      stepLines.push(lineNo)
      continue
    }
    if ((m = line.match(/^cap\s+(.+)$/))) {
      const f = fields(m[1])
      if (f.length !== 4) return fail('cap wants: id | Title | What it makes possible | BLOCK BLOCK ...')
      mapOnly ??= { what: 'cap', line: lineNo }
      const [cid, ctitle, purpose, members] = f
      if (!CAP_ID.test(cid)) return fail(`bad capability id "${cid}" (lower case letters, digits and -)`)
      if (seenCaps.has(cid)) return fail(`capability ${cid} declared twice`)
      if (!ctitle || ctitle.length > MAX_TITLE) return fail(`capability ${cid}: title missing or too long`)
      if (!purpose || purpose.length > MAX_PURPOSE) return fail(`capability ${cid}: what it makes possible is missing or too long`)
      const blocks = members.split(/\s+/).filter(Boolean)
      const twice = blocks.find((b, k) => blocks.indexOf(b) !== k)
      if (twice) return fail(`capability ${cid} names block ${twice} twice`)
      if (!blocks.length) return fail(`capability ${cid} names no block`)
      if (blocks.length < 2) return fail(`capability ${cid} is one feature, not a combination`)
      seenCaps.add(cid)
      caps.push({ id: cid, title: ctitle, purpose, blocks })
      capLines.push(lineNo)
      continue
    }
    if ((m = line.match(/^role\s+(.+)$/))) {
      const f = fields(m[1])
      if (f.length !== 2) return fail('role wants: BLOCK | accelerator or brake')
      mapOnly ??= { what: 'role', line: lineNo }
      const [bid, role] = f
      if (!NODE_ID.test(bid)) return fail(`bad block id "${bid}" (letters and digits only)`)
      if (role !== 'accelerator' && role !== 'brake') return fail(`role of ${bid} must be accelerator or brake (got "${role}")`)
      if (roles.some((r) => r.block === bid)) return fail(`block ${bid} has two roles`)
      roles.push({ block: bid, role })
      roleLines.push(lineNo)
      continue
    }
    if ((m = line.match(/^breaks\s+(.+)$/))) {
      const f = fields(m[1])
      if (f.length !== 3) return fail('breaks wants: BLOCK | capability id | What fails without it')
      mapOnly ??= { what: 'breaks', line: lineNo }
      const [bid, cid, text] = f
      if (!NODE_ID.test(bid)) return fail(`bad block id "${bid}" (letters and digits only)`)
      if (!text || text.length > MAX_PURPOSE) return fail(`breaks ${bid} for ${cid}: what fails is missing or too long`)
      const pair = `${bid} ${cid}`
      if (seenBreaks.has(pair)) return fail(`breaks ${bid} for ${cid} declared twice`)
      seenBreaks.add(pair)
      breaks.push({ block: bid, cap: cid, text })
      breakLines.push(lineNo)
      continue
    }
    return fail(`unknown line "${line.slice(0, 40)}"`)
  }

  if (!id) return { ok: false, error: 'missing id', line: 1 }
  if (!nodes.length) return { ok: false, error: 'no nodes', line: 1 }
  for (let i = 0; i < layers.length; i++) {
    const unknown = layers[i].nodes.find((n) => !seenNodes.has(n))
    if (unknown) return { ok: false, error: `layer ${layers[i].id} names unknown node ${unknown}`, line: layerLines[i] }
  }
  for (let i = 0; i < steps.length; i++) {
    const unknown = steps[i].nodes.find((n) => !seenNodes.has(n))
    if (unknown) {
      const error = walk === 'trace' ? `trace ${steps[i].n} names unknown block ${unknown}` : `step ${steps[i].n} names unknown node ${unknown}`
      return { ok: false, error, line: stepLines[i] }
    }
    const plane = steps[i].plane
    if (plane && !seenLayers.has(plane)) return { ok: false, error: `trace ${steps[i].n} names unknown plane ${plane}`, line: stepLines[i] }
  }
  if (steps.length && kind !== 'sequence' && steps.some((s) => s.messages.length)) {
    return { ok: false, error: 'message targets (m1, m2 ...) need kind: sequence', line: stepLines[0] }
  }
  if (kind !== 'map' && mapOnly) return { ok: false, error: `${mapOnly.what} lines need kind: map`, line: mapOnly.line }
  if (kind === 'map') {
    if (walk === 'step') return { ok: false, error: 'a map walks with trace lines, not step lines', line: walkLine }
    if (!caps.length) return { ok: false, error: 'a map names no capability (cap lines)', line: kindLine || 1 }
    const unlinked = nodes.find((n) => !n.href)
    if (unlinked) {
      return { ok: false, error: `block ${unlinked.id} names no chapter (every block on a map links to its chapter)`, line: nodeLines.get(unlinked.id) ?? 1 }
    }
  }
  for (let i = 0; i < caps.length; i++) {
    const unknown = caps[i].blocks.find((b) => !seenNodes.has(b))
    if (unknown) return { ok: false, error: `capability ${caps[i].id} names unknown block ${unknown}`, line: capLines[i] }
  }
  for (let i = 0; i < roles.length; i++) {
    if (!seenNodes.has(roles[i].block)) return { ok: false, error: `role names unknown block ${roles[i].block}`, line: roleLines[i] }
  }
  for (let i = 0; i < breaks.length; i++) {
    const b = breaks[i]
    if (!seenNodes.has(b.block)) return { ok: false, error: `breaks names unknown block ${b.block}`, line: breakLines[i] }
    const cap = caps.find((c) => c.id === b.cap)
    if (!cap) return { ok: false, error: `breaks names unknown capability ${b.cap}`, line: breakLines[i] }
    if (!cap.blocks.includes(b.block)) {
      return { ok: false, error: `${b.block} is not in capability ${b.cap}, so it cannot break it`, line: breakLines[i] }
    }
  }

  // What a reader would miss, said in the build, never failing it (the chapter gate prints these).
  const warnings: ArchWarning[] = []
  if (kind === 'map') {
    for (const n of nodes) {
      if (!caps.some((c) => c.blocks.includes(n.id))) warnings.push({ line: nodeLines.get(n.id) ?? 1, text: `block ${n.id} unlocks nothing on the map` })
    }
  }
  return { ok: true, map: { id, title, kind, checked, nodes, layers, steps, caps, roles, breaks }, warnings }
}

// ─── What a map answers (pure, shared by the page and the gates) ────────────

/** The capabilities a block is part of: what it unlocks. */
export function capsOf(map: Archmap, block: string): ArchCap[] {
  return map.caps.filter((c) => c.blocks.includes(block))
}

/** The capabilities that break while these blocks are switched off. */
export function brokenCaps(map: Archmap, off: readonly string[]): ArchCap[] {
  if (!off.length) return []
  return map.caps.filter((c) => c.blocks.some((b) => off.includes(b)))
}

/** A block's role, or null. (The roles are a list, so a block named like a property never reads one.) */
export function roleOf(map: Archmap, block: string): ArchRole | null {
  return map.roles.find((r) => r.block === block)?.role ?? null
}

/** The title a block is shown by, its id when the map has no such block. */
export function blockTitle(map: Archmap, block: string): string {
  return map.nodes.find((n) => n.id === block)?.title ?? block
}

/** What one capability loses without one of its blocks, when the map says so. */
export function breakText(map: Archmap, block: string, cap: string): string | null {
  return map.breaks.find((b) => b.block === block && b.cap === cap)?.text ?? null
}

/**
 * How many releases a view's `checked:` stamp is behind the image's release (the same trailing
 * `V(\d{3,6})` every release parser reads), or null when either says no release.
 */
export function stampLag(checked: string, imageTag: string): number | null {
  const was = checked.match(/\bV(\d{3,6})\b/)
  const now = imageTag.match(/V(\d{3,6})$/)
  if (!was || !now) return null
  return Number(now[1]) - Number(was[1])
}

/** The build's warning for a view checked ten or more releases ago, else null. */
export function staleStampWarning(map: Archmap, imageTag: string, within = 10): string | null {
  const lag = stampLag(map.checked, imageTag)
  if (lag === null || lag < within) return null
  return `view ${map.id} last checked against ${map.checked.match(/\bV\d{3,6}\b/)![0]}`
}

/**
 * The words a figure shows, for the docs search (the index otherwise drops every fence): its
 * title, layers, components, capabilities, breaks and walkthrough. A map that does not parse adds
 * nothing (the chapter gate fails on it long before).
 */
export function archmapWords(source: string): string {
  const r = parseArchmap(source)
  if (!r.ok) return ''
  const m = r.map
  return [
    m.title,
    ...m.layers.map((l) => l.label),
    ...m.nodes.flatMap((n) => [n.title, n.purpose]),
    ...m.caps.flatMap((c) => [c.title, c.purpose]),
    ...m.breaks.map((b) => b.text),
    ...m.steps.flatMap((s) => [s.title, s.text]),
  ]
    .filter(Boolean)
    .join(' ')
}

// ─── Mermaid's DOM id conventions (mermaid 11) ───────────────────────────────

/** A flowchart node's group id is `<diagramId>-flowchart-<nodeId>-<counter>`. */
export function nodeIdFromDomId(domId: string | null | undefined): string | null {
  const m = (domId || '').match(/-flowchart-([A-Za-z0-9]+)-\d+$/)
  return m ? m[1] : null
}

/** An edge path carries `data-id="L_<from>_<to>_<counter>"`, its label group the same. */
export function edgeEnds(dataId: string | null | undefined): [string, string] | null {
  const m = (dataId || '').match(/^L_([A-Za-z0-9]+)_([A-Za-z0-9]+)_\d+$/)
  return m ? [m[1], m[2]] : null
}

// ─── What a diagram's own source declares ───────────────────────────────────

/**
 * The node ids a flowchart declares with a shape (`ID[...]`, `ID(...)`,
 * `ID[(...)]`, `ID{...}`, ...). Labels are removed first, so a word inside a
 * label ("TEG (money)") is never mistaken for a node; subgraph ids are removed
 * after, because `subgraph FA["..."]` has the same shape as a node.
 */
export function flowchartNodeIds(src: string): string[] {
  const noLabels = src.replace(/"[^"\n]*"/g, '""')
  const subgraphs = new Set<string>()
  for (const m of noLabels.matchAll(/^\s*subgraph\s+([A-Za-z][A-Za-z0-9_]*)/gm)) subgraphs.add(m[1])
  const ids = new Set<string>()
  const body = noLabels
    .split('\n')
    .filter((l) => !/^\s*(classDef|class|style|linkStyle|click|%%)\b/.test(l))
    .join('\n')
  for (const m of body.matchAll(/(?:^|[\s;&|>-])([A-Za-z][A-Za-z0-9_]*)\s*(?:\[|\(|\{|>)/gm)) {
    if (!subgraphs.has(m[1]) && m[1] !== 'subgraph') ids.add(m[1])
  }
  return [...ids]
}

/** Participant ids of a sequence diagram (`participant X as ...`, `actor X`). */
export function sequenceParticipantIds(src: string): string[] {
  const ids: string[] = []
  for (const m of src.matchAll(/^\s*(?:participant|actor)\s+([A-Za-z][A-Za-z0-9_]*)/gm)) {
    if (!ids.includes(m[1])) ids.push(m[1])
  }
  return ids
}

/** How many messages a sequence diagram draws (the numbers `autonumber` prints). */
export function sequenceMessageCount(src: string): number {
  let n = 0
  for (const line of src.split('\n')) {
    if (/^\s*[A-Za-z][A-Za-z0-9_]*\s*(?:-{1,2}>>|-{1,2}>|-{1,2}x|-{1,2}\))[+-]?\s*[A-Za-z][A-Za-z0-9_]*\s*:/.test(line)) n++
  }
  return n
}

// ─── The static half of an explorable figure ────────────────────────────────

export interface ArchLabels {
  components: string
  layers: string
  all: string
  expand: string
  select: string
  read: string
  walkthrough: string
  step: string
  of: string
  prev: string
  next: string
  reset: string
  start: string
  checked: string
  close: string
  /** On a diagram drawn too small to use (a phone), the pill that opens it full screen. */
  explore: string
  // A capability map (kind: map)
  /** The legend of a map's components. */
  blocks: string
  /** A map's layers are its planes. */
  planes: string
  capabilities: string
  /** The legend that lists every capability, readable with no script. */
  capabilitiesIn: string
  /** The panel at rest on a map. */
  selectMap: string
  builtFrom: string
  unlocks: string
  unlocksNothing: string
  switchOff: string
  allOn: string
  switchedOff: string
  /** Over the capabilities a switched-off block breaks, with each one's reason. */
  breaks: string
  brokenWithout: string
  without: string
  /** The lens that colours accelerators and brakes. */
  roles: string
  accelerator: string
  brake: string
  accelerators: string
  brakes: string
  /** A map's walkthrough. */
  trace: string
  wholeAct: string
  copyLink: string
  copied: string
  /** Before the names a link carried that the view does not have. */
  linkUnknown: string
}

export const DEFAULT_ARCH_LABELS: ArchLabels = {
  components: 'Components in this view',
  layers: 'Layers',
  all: 'Everything',
  expand: 'Expand',
  select: 'Select any component in the diagram or the list below to see what it does.',
  read: 'Read chapter',
  walkthrough: 'Walk through it',
  step: 'Step',
  of: 'of',
  prev: 'Previous',
  next: 'Next',
  reset: 'Reset',
  start: 'Press › to start.',
  checked: 'Checked against',
  close: 'Close',
  explore: 'Explore full screen',
  blocks: 'Building blocks in this view',
  planes: 'Planes',
  capabilities: 'Capabilities',
  capabilitiesIn: 'Capabilities in this view',
  selectMap: 'Select a capability to light what it is built from, or a building block to see what it unlocks.',
  builtFrom: 'Built from',
  unlocks: 'Unlocks',
  unlocksNothing: 'Unlocks nothing on this map.',
  switchOff: 'Switch off',
  allOn: 'All back on',
  switchedOff: 'Switched off',
  breaks: 'What breaks without it',
  brokenWithout: 'Broken without',
  without: 'Without',
  roles: 'Accelerators and brakes',
  accelerator: 'Accelerator',
  brake: 'Brake',
  accelerators: 'Accelerators lower the cost of acting',
  brakes: 'Brakes bound it',
  trace: 'Trace the act',
  wholeAct: 'The whole act',
  copyLink: 'Copy link',
  copied: 'Link copied',
  linkUnknown: 'The link names what this view does not have:',
}

type Esc = (s: string) => string

/**
 * The direction a flowchart is drawn in (LR, TB, ...), read from its first line, so the
 * keyboard can walk the components in the order the diagram reads. Sequence diagrams and
 * anything unrecognised read top to bottom.
 */
export function flowDirection(mermaidSource: string): 'LR' | 'RL' | 'TB' | 'BT' {
  const body = mermaidSource.replace(/^---\n[\s\S]*?\n---\n/, '')
  const m = body.match(/^\s*(?:flowchart|graph)\s+(LR|RL|TB|TD|BT)\b/m)
  if (!m) return 'TB'
  return m[1] === 'TD' ? 'TB' : (m[1] as 'LR' | 'RL' | 'TB' | 'BT')
}

export function chapterOf(href: string): string {
  const m = href.match(/^\/docs\/(\d{2})/)
  return m ? m[1] : ''
}

function legendHtml(map: Archmap, p: string, labels: ArchLabels, esc: Esc): string {
  const items = map.nodes
    .map((n) => {
      const link = n.href
        ? `<a class="${p}-arch-read" href="${esc(n.href)}">${esc(labels.read)} ${esc(chapterOf(n.href))} →</a>`
        : ''
      // beside the button, never inside it: a role word inside would join the button's name
      const role = roleOf(map, n.id)
      const tag = role
        ? `<span class="${p}-arch-role" data-role="${role}">${esc(role === 'accelerator' ? labels.accelerator : labels.brake)}</span>`
        : ''
      return (
        `<li class="${p}-arch-item-row">` +
        `<button type="button" class="${p}-arch-item" data-arch-node="${esc(n.id)}">` +
        `<span class="${p}-arch-item-title">${esc(n.title)}</span>` +
        `<span class="${p}-arch-item-purpose">${esc(n.purpose)}</span>` +
        `</button>${tag}${link}</li>`
      )
    })
    .join('')
  const head = map.kind === 'map' ? labels.blocks : labels.components
  return (
    `<details class="${p}-arch-legend">` +
    `<summary class="${p}-arch-legend-head">${esc(head)} <span class="${p}-arch-count">${map.nodes.length}</span></summary>` +
    `<ul class="${p}-arch-list">${items}</ul></details>`
  )
}

/**
 * Every capability with what it is built from and what breaks it, as plain text: the map read
 * with no script, in print, and by search. Each title is also a control once the page is wired.
 */
function capsLegendHtml(map: Archmap, p: string, labels: ArchLabels, esc: Esc): string {
  if (map.kind !== 'map') return ''
  const items = map.caps
    .map((c) => {
      const built = c.blocks.map((b) => esc(blockTitle(map, b))).join(' · ')
      const why = map.breaks
        .filter((b) => b.cap === c.id)
        .map((b) => `<li>${esc(labels.without)} ${esc(blockTitle(map, b.block))}: ${esc(b.text)}</li>`)
        .join('')
      return (
        `<li class="${p}-arch-item-row">` +
        `<button type="button" class="${p}-arch-item" data-arch-cap="${esc(c.id)}">` +
        `<span class="${p}-arch-item-title">${esc(c.title)}</span>` +
        `<span class="${p}-arch-item-purpose">${esc(c.purpose)}</span>` +
        `</button>` +
        `<span class="${p}-arch-capblocks">${esc(labels.builtFrom)}: ${built}</span>` +
        (why ? `<ul class="${p}-arch-capbreaks">${why}</ul>` : '') +
        `</li>`
      )
    })
    .join('')
  return (
    `<details class="${p}-arch-legend ${p}-arch-caps-legend">` +
    `<summary class="${p}-arch-legend-head">${esc(labels.capabilitiesIn)} <span class="${p}-arch-count">${map.caps.length}</span></summary>` +
    `<ul class="${p}-arch-list">${items}</ul></details>`
  )
}

function toolbarHtml(map: Archmap, p: string, labels: ArchLabels, esc: Esc): string {
  const isMap = map.kind === 'map'
  const layersWord = isMap ? labels.planes : labels.layers
  const chips = map.layers.length
    ? `<div class="${p}-arch-layers" role="group" aria-label="${esc(layersWord)}">` +
      `<span class="${p}-arch-layers-label">${esc(layersWord)}</span>` +
      `<button type="button" class="${p}-arch-chip is-on" data-arch-layer="" aria-pressed="true">${esc(labels.all)}</button>` +
      map.layers
        .map(
          (l) =>
            `<button type="button" class="${p}-arch-chip" data-arch-layer="${esc(l.id)}" aria-pressed="false">${esc(l.label)}</button>`
        )
        .join('') +
      `</div>`
    : ''
  // the map's lenses; Copy link and All back on stay hidden until the page has something to say with them
  const roles =
    isMap && map.roles.length
      ? `<button type="button" class="${p}-arch-chip ${p}-arch-roles" data-arch-action="roles" aria-pressed="false">${esc(labels.roles)}</button>`
      : ''
  const allOn = isMap ? `<button type="button" class="${p}-arch-chip ${p}-arch-allon" data-arch-action="alloff" hidden>${esc(labels.allOn)}</button>` : ''
  const link = `<button type="button" class="${p}-arch-chip ${p}-arch-link" data-arch-action="link" hidden>${esc(labels.copyLink)}</button>`
  const expand = `<button type="button" class="${p}-arch-expand" data-arch-action="expand">⤢ ${esc(labels.expand)}</button>`
  const tools = `<div class="${p}-arch-tools">${roles}${allOn}${link}${expand}</div>`
  return `<div class="${p}-arch-toolbar">${chips}${tools}</div>`
}

/** A map's capabilities, each a control that lights what it is built from. */
function capsHtml(map: Archmap, p: string, labels: ArchLabels, esc: Esc): string {
  if (map.kind !== 'map') return ''
  return (
    `<div class="${p}-arch-caps" role="group" aria-label="${esc(labels.capabilities)}">` +
    `<span class="${p}-arch-layers-label">${esc(labels.capabilities)}</span>` +
    map.caps
      .map((c) => `<button type="button" class="${p}-arch-chip ${p}-arch-cap" data-arch-cap="${esc(c.id)}" aria-pressed="false">${esc(c.title)}</button>`)
      .join('') +
    `</div>`
  )
}

function stepperHtml(map: Archmap, p: string, labels: ArchLabels, esc: Esc): string {
  if (!map.steps.length) return ''
  const isMap = map.kind === 'map'
  const act = isMap
    ? `<button type="button" class="${p}-arch-step-reset ${p}-arch-act" data-arch-action="act" aria-pressed="false">${esc(labels.wholeAct)}</button>`
    : ''
  return (
    `<div class="${p}-arch-stepper" data-arch-steps="${map.steps.length}">` +
    `<div class="${p}-arch-stepper-bar">` +
    `<span class="${p}-arch-stepper-label">${esc(isMap ? labels.trace : labels.walkthrough)}</span>` +
    `<button type="button" class="${p}-arch-step-btn" data-arch-action="prev" aria-label="${esc(labels.prev)}" disabled>‹</button>` +
    `<span class="${p}-arch-step-count" aria-live="polite">${esc(labels.step)} 0 ${esc(labels.of)} ${map.steps.length}</span>` +
    `<button type="button" class="${p}-arch-step-btn" data-arch-action="next" aria-label="${esc(labels.next)}">›</button>` +
    `<button type="button" class="${p}-arch-step-reset" data-arch-action="reset">${esc(labels.reset)}</button>` +
    act +
    `</div>` +
    `<div class="${p}-arch-narration" aria-live="polite"><span class="${p}-arch-narration-idle">${esc(labels.start)}</span></div>` +
    `</div>`
  )
}

/**
 * The figure: toolbar, the Mermaid block (unchanged, still picked up by
 * useMermaidRenderer), the walkthrough, the detail panel and the legend. The
 * parsed map rides along as JSON so the DOM half never re-parses markdown.
 */
export function renderArchFigure(
  mermaidSource: string,
  archmapSource: string,
  p: string,
  esc: Esc,
  labels: ArchLabels = DEFAULT_ARCH_LABELS
): string {
  const parsed = parseArchmap(archmapSource)
  const diagram = `<div class="${p}-mermaid mermaid">${esc(mermaidSource.replace(/\n+$/, ''))}</div>`
  if (!parsed.ok) {
    // Visible on purpose: a broken archmap must not render as a plain diagram that
    // quietly lost its explanations. The chapter test fails long before this ships.
    return (
      `<figure class="${p}-archfig ${p}-archfig-broken">${diagram}` +
      `<figcaption class="${p}-arch-error">archmap line ${parsed.line}: ${esc(parsed.error)}</figcaption></figure>`
    )
  }
  const map = parsed.map
  const title = map.title ? `<figcaption class="${p}-arch-title">${esc(map.title)}</figcaption>` : ''
  return (
    `<figure class="${p}-archfig" data-arch-id="${esc(map.id)}" data-arch-kind="${map.kind}" data-arch-dir="${flowDirection(mermaidSource)}" data-arch-json="${esc(JSON.stringify(map))}">` +
    title +
    toolbarHtml(map, p, labels, esc) +
    capsHtml(map, p, labels, esc) +
    diagram +
    `<button type="button" class="${p}-arch-explore" data-arch-action="expand">${esc(labels.explore)} ↗</button>` +
    stepperHtml(map, p, labels, esc) +
    `<div class="${p}-arch-detail" aria-live="polite"><p class="${p}-arch-detail-idle">${esc(map.kind === 'map' ? labels.selectMap : labels.select)}</p></div>` +
    legendHtml(map, p, labels, esc) +
    capsLegendHtml(map, p, labels, esc) +
    (map.checked ? `<p class="${p}-arch-checked">${esc(labels.checked)} ${esc(map.checked)}</p>` : '') +
    `</figure>`
  )
}

/** An archmap fence with no Mermaid fence right before it has nothing to explain. */
export function renderOrphanArchmap(p: string, esc: Esc): string {
  return `<div class="${p}-arch-error">archmap: no mermaid diagram directly before this block</div>`
}
