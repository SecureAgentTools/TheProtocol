/**
 * The architecture chapter (oracle 35) as a gate. A view whose diagram and
 * explanation disagree, a link to a chapter that does not exist, or a port or
 * a container name in a public page fails here, in the build, instead of on
 * someone's screen.
 */
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import chapter from '@/assets/docs/oracle/35_architecture.md?raw'
import {
  parseArchmap,
  flowchartNodeIds,
  sequenceParticipantIds,
  sequenceMessageCount,
  staleStampWarning,
  type Archmap,
} from './archmap'
import { renderDocsMarkdown } from './useDocsMarkdown'

const chapterFiles = Object.keys(import.meta.glob('@/assets/docs/oracle/*.md'))

interface Fence { lang: string; body: string }

function fences(md: string): Fence[] {
  const out: Fence[] = []
  let cur: Fence | null = null
  for (const line of md.split('\n')) {
    const m = line.match(/^```(\S*)\s*$/)
    if (m && !cur) { cur = { lang: m[1], body: '' }; continue }
    if (m && cur && m[1] === '') { out.push(cur); cur = null; continue }
    if (cur) cur.body += line + '\n'
  }
  return out
}

const all = fences(chapter)
const pairs: { mermaid: string; map: Archmap }[] = []
const warnings: string[] = []
all.forEach((f, i) => {
  if (f.lang !== 'archmap') return
  const r = parseArchmap(f.body)
  if (!r.ok) throw new Error(`archmap ${i}: line ${r.line}: ${r.error}`)
  pairs.push({ mermaid: all[i - 1]?.lang === 'mermaid' ? all[i - 1].body : '', map: r.map })
  for (const w of r.warnings) warnings.push(`${r.map.id} line ${w.line}: ${w.text}`)
})
const mapOf = (id: string) => pairs.find((p) => p.map.id === id)!.map

// The release the image carries (the constant every build bumps), for the stamps' age. A path, not a URL: the
// test environment brings its own URL type, which the file reader does not take.
function imageTag(): string | null {
  try {
    const here = dirname(fileURLToPath(import.meta.url))
    const src = readFileSync(resolve(here, '../../../../../core/registry_identity.py'), 'utf8')
    return src.match(/^BUNDLED_IMAGE_TAG\s*=\s*"([^"]+)"/m)?.[1] ?? null
  } catch {
    return null
  }
}

// What a reader would miss, said without failing the build: a block that unlocks nothing, a view checked ten or more
// releases ago. vitest keeps a passing test's console to itself, so each one is also a todo in the run's summary.
const tag = imageTag()
const said = [
  ...warnings,
  ...(tag
    ? pairs.map((p) => staleStampWarning(p.map, tag)).filter((w): w is string => !!w)
    : ['the image release was not readable here, so the stamps were not aged']),
]

describe('oracle 35, The Architecture', () => {
  it('explains every diagram it draws', () => {
    expect(pairs.map((p) => p.map.id)).toEqual([
      'network', 'frame', 'frame-kit', 'operator', 'federation-setup', 'federation-call', 'transfer', 'identity', 'machines', 'lifecycle',
      'capabilities', 'change', 'rules-readers-regulators', 'treaty',
    ])
    const mermaidCount = all.filter((f) => f.lang === 'mermaid').length
    expect(mermaidCount).toBe(pairs.length)
    for (const p of pairs) expect(p.mermaid, `${p.map.id} has no mermaid block right before it`).not.toBe('')
  })

  it.each(pairs.map((p) => [p.map.id, p] as const))('%s: the diagram and its explanation name the same components', (_id, p) => {
    const mapped = p.map.nodes.map((n) => n.id).sort()
    const drawn = (p.map.kind === 'sequence' ? sequenceParticipantIds(p.mermaid) : flowchartNodeIds(p.mermaid)).sort()
    expect(drawn).toEqual(mapped)
  })

  it('walks the transfer message by message, each message in exactly one step', () => {
    const t = pairs.find((p) => p.map.id === 'transfer')!
    const count = sequenceMessageCount(t.mermaid)
    expect(count).toBeGreaterThan(8)
    const seen = t.map.steps.flatMap((s) => s.messages)
    expect([...seen].sort((a, b) => a - b)).toEqual(Array.from({ length: count }, (_, i) => i + 1))
  })

  it('stamps every view with the release it was checked against', () => {
    // V0676 76-AX: a view carries the release IT was checked against (View 11 is checked against V0675, the others against V0668); each stamp is aged
    // on its own (staleStampWarning), so one view rechecked does not restamp the views nobody rechecked
    for (const p of pairs) expect(p.map.checked, p.map.id).toMatch(/^V\d{4} · \d{4}-\d{2}-\d{2}$/)
  })

  it('links only to chapters that exist', () => {
    const hrefs = [
      ...pairs.flatMap((p) => p.map.nodes.map((n) => n.href).filter(Boolean) as string[]),
      ...[...chapter.matchAll(/\]\((\/docs\/\d{2})[^)]*\)/g)].map((m) => m[1]),
    ]
    expect(hrefs.length).toBeGreaterThan(40)
    for (const h of hrefs) {
      const num = h.slice(6, 8)
      expect(chapterFiles.some((f) => f.includes(`/oracle/${num}_`)), `${h} names no chapter`).toBe(true)
    }
  })

  it('is safe to publish: no ports, no host or container names, house style', () => {
    const text = chapter.split('\n').filter((l) => !/^\s*classDef\b/.test(l)).join('\n')
    expect(text).not.toMatch(/:\d{2,5}\b/)
    expect(text).not.toMatch(/localhost|127\.0\.0\.1|0\.0\.0\.0/)
    const hosts = [...text.matchAll(/\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:cloud|com|net|io|org|dev|local)\b/gi)].map((m) => m[0])
    expect(hosts.filter((h) => h !== 'theprotocol.cloud')).toEqual([])
    // container names, not concepts: "cross-registry" is a word, "eu-registry" is a container
    expect(text).not.toMatch(/nginx-|redpanda|pgbouncer|cert-writer|\b(?!cross-)[a-z0-9]+-(?:registry|teg|event-store|db|redis)\b/i)
    expect(chapter).not.toContain('—') // no em dashes in outward text
  })

  for (const w of said) it.todo(`warns: ${w}`)

  it('reads the release the image carries, so the stamps can be aged', () => {
    expect(tag).toMatch(/V\d{4}$/)
    for (const w of said) console.warn(`oracle 35: ${w}`)
  })


  // Batch B P7 (B1-b): the views of what the pieces make together, checked as content, not only as grammar
  it('maps what the pieces make together: every block in a capability, every capability a combination', () => {
    const m = mapOf('capabilities')
    expect(m.kind).toBe('map')
    expect(m.layers.map((l) => l.id)).toEqual(['authority', 'policy', 'coordination', 'conservation', 'proof'])
    expect(m.caps.length).toBeGreaterThanOrEqual(7)
    for (const c of m.caps) expect(new Set(c.blocks).size, `${c.id} is one feature, not a combination`).toBeGreaterThan(1)
    const inSome = new Set(m.caps.flatMap((c) => c.blocks))
    for (const n of m.nodes) expect(inSome.has(n.id), `${n.id} unlocks nothing on the map`).toBe(true)
    for (const n of m.nodes) expect(m.layers.some((l) => l.nodes.includes(n.id)), `${n.id} is in no plane`).toBe(true)
    const roles = new Set(m.roles.map((r) => r.role))
    expect([...roles].sort()).toEqual(['accelerator', 'brake'])
    // every capability says what breaks without at least one of its blocks: the point of switching a block off
    for (const c of m.caps) expect(m.breaks.some((b) => b.cap === c.id), `${c.id} says nothing breaks without any block`).toBe(true)
  })

  // V0676 76-AX: View 11, the three layers V0671 to V0675 built, each with its trust crossings and its state
  it('draws the rules, the readers and the regulator, and lists their crossings and their state', () => {
    const m = mapOf('rules-readers-regulators')
    expect(m.layers.map((l) => l.id)).toEqual(['rules', 'readers', 'regulator'])
    for (const n of m.nodes) expect(n.href, `${n.id} links its chapter`).toMatch(/^\/docs\/(40|42|43|44|45)$/)
    const view = chapter.slice(chapter.indexOf('## View 11'), chapter.indexOf('## What Crosses a Trust Boundary'))
    // V0685 85-DB: the view states no frame's switch (it said "switched off for now"); each frame's registry-config says where it stands
    expect(view).toMatch(/Each frame decides whether each of the three is on/)
    expect(view).not.toMatch(/switched off/)
    const crossings = chapter.slice(chapter.indexOf('## What Crosses a Trust Boundary'), chapter.indexOf('## Where the State Lives'))
    for (const w of ['residency pack', 'Auditor on another registry', 'authority\'s domain', 'Regulator frame to the frame it certifies']) expect(crossings, w).toContain(w)
    const state = chapter.slice(chapter.indexOf('## Where the State Lives'), chapter.indexOf('## Reading On'))
    for (const w of ['compliance packs', 'Audit grants', 'Certificates a regulator issued', 'Certificates a frame holds', 'binding']) expect(state, w).toContain(w)
  })

  it('walks one code change plane by plane', () => {
    const m = mapOf('change')
    expect(m.kind).toBe('map')
    expect(m.steps.map((s) => s.n)).toEqual(Array.from({ length: m.steps.length }, (_, i) => i + 1))
    expect(m.steps.length).toBeGreaterThanOrEqual(8)
    const planes = new Set(m.layers.map((l) => l.id))
    for (const s of m.steps) expect(planes.has(s.plane ?? ''), `step ${s.n} names no plane of this map`).toBe(true)
    const walked = new Set(m.steps.flatMap((s) => s.nodes))
    for (const n of m.nodes) expect(walked.has(n.id), `${n.id} is never walked`).toBe(true)
  })

  it('renders as fourteen explorable figures and nothing broken', () => {
    const html = renderDocsMarkdown(chapter, { classPrefix: 'orc', headingAnchors: true })
    expect(html.match(/<figure class="orc-archfig"/g)).toHaveLength(14)
    expect(html).not.toContain('orc-arch-error')
    expect(html).not.toContain('language-archmap')
  })
})
