import { describe, it, expect } from 'vitest'
import MarkdownIt from 'markdown-it'
import {
  parseArchmap,
  nodeIdFromDomId,
  edgeEnds,
  flowchartNodeIds,
  sequenceParticipantIds,
  sequenceMessageCount,
  renderArchFigure,
  DEFAULT_ARCH_LABELS,
  flowDirection,
  capsOf,
  brokenCaps,
  roleOf,
  stampLag,
  staleStampWarning,
  archmapWords,
} from './archmap'
import { renderDocsMarkdown } from './useDocsMarkdown'

const esc = new MarkdownIt().utils.escapeHtml

const GOOD = `
# a comment
id: frame
title: Inside one frame
checked: V0446 · 2026-09-25
layer money | Money | TEG GW
node TEG | TEG | Holds every balance. | /docs/02
node GW | TEG gateway | mTLS in front of the TEG. | /docs/08#service-to-service-mtls
node REG | Registry | Takes every request.
`

describe('parseArchmap', () => {
  it('reads ids, layers, nodes, links and the stamp', () => {
    const r = parseArchmap(GOOD)
    expect(r.ok).toBe(true)
    if (!r.ok) return
    expect(r.map.id).toBe('frame')
    expect(r.map.kind).toBe('flow')
    expect(r.map.checked).toBe('V0446 · 2026-09-25')
    expect(r.map.nodes.map((n) => n.id)).toEqual(['TEG', 'GW', 'REG'])
    expect(r.map.nodes[1].href).toBe('/docs/08#service-to-service-mtls')
    expect(r.map.nodes[2].href).toBeNull()
    expect(r.map.layers).toEqual([{ id: 'money', label: 'Money', nodes: ['TEG', 'GW'] }])
  })

  it('reads a sequence walkthrough', () => {
    const r = parseArchmap(`id: t\nkind: sequence\nnode A | A | a.\nnode B | B | b.\nstep 1 | Ask | A asks. | m1 A\nstep 2 | Answer | B answers. | m2 m3 B`)
    expect(r.ok).toBe(true)
    if (!r.ok) return
    expect(r.map.steps).toEqual([
      { n: 1, title: 'Ask', text: 'A asks.', messages: [1], nodes: ['A'] },
      { n: 2, title: 'Answer', text: 'B answers.', messages: [2, 3], nodes: ['B'] },
    ])
  })

  it.each([
    ['node REG_A | R | r.', /letters and digits only/], // an underscore would make L_<from>_<to>_<n> ambiguous
    ['node R | R | r. | https://evil.example/x', /link must be/],
    ['node R | R | r. | javascript:alert(1)', /link must be/],
    ['node R | R | r.\nnode R | R2 | r2.', /declared twice/],
    ['layer money | Money | NOPE\nnode R | R | r.', /unknown node NOPE/],
    ['node R | R | r.\nstep 2 | S | s. | R', /count 1, 2, 3/],
    ['node R | R | r.\nstep 1 | S | s. | m1', /need kind: sequence/],
    ['node R | R | r.\nwhat is this', /unknown line/],
    ['kind: tree\nnode R | R | r.', /unknown kind/],
  ])('refuses %s', (body, err) => {
    const r = parseArchmap(`id: x\n${body}`)
    expect(r.ok).toBe(false)
    if (r.ok) return
    expect(r.error).toMatch(err)
    expect(r.line).toBeGreaterThan(0)
  })

  it('refuses a map with no id or no nodes', () => {
    expect(parseArchmap('node R | R | r.').ok).toBe(false)
    expect(parseArchmap('id: x').ok).toBe(false)
  })
})

describe("mermaid's id conventions", () => {
  it('finds the node id in a flowchart group id', () => {
    expect(nodeIdFromDomId('mermaid-1727-flowchart-REG-12')).toBe('REG')
    expect(nodeIdFromDomId('mermaid-9-flowchart-GWTEG-0')).toBe('GWTEG')
    expect(nodeIdFromDomId('mermaid-9-flowchart-A1-3')).toBe('A1')
    expect(nodeIdFromDomId('subGraph0')).toBeNull()
    expect(nodeIdFromDomId(null)).toBeNull()
  })

  it('splits an edge id into its two ends', () => {
    expect(edgeEnds('L_REG_GWTEG_0')).toEqual(['REG', 'GWTEG'])
    expect(edgeEnds('L_A1_B2_17')).toEqual(['A1', 'B2'])
    expect(edgeEnds('L_REG_A_B_0')).toBeNull() // why node ids may not contain underscores
    expect(edgeEnds('')).toBeNull()
  })
})

describe('what a diagram source declares', () => {
  it('lists shaped nodes, ignoring labels, subgraphs and class lines', () => {
    const src = `flowchart TB
    PPL(["People (and agents)"]):::people
    subgraph EUZONE["EU frame"]
        EU["EU frame<br/>TEG (money)"]:::frame
    end
    DB[("Ledger DB")]:::data
    PPL -->|"TEG[x]"| EU
    EU <==>|"federation"| DB
    classDef people fill:#1a2234,stroke:#3B82F6
    style EU stroke-width:2px`
    expect(flowchartNodeIds(src).sort()).toEqual(['DB', 'EU', 'PPL'])
  })

  it('lists participants and counts messages of a sequence', () => {
    const src = `sequenceDiagram
    autonumber
    participant AG as Agent
    participant REG as Registry
    AG->>REG: POST /api/v1/teg/transfer
    REG->>REG: decides
    REG-->>AG: 200`
    expect(sequenceParticipantIds(src)).toEqual(['AG', 'REG'])
    expect(sequenceMessageCount(src)).toBe(3)
  })
})

describe('renderArchFigure', () => {
  const html = renderArchFigure('flowchart LR\n  TEG["TEG"] --> GW["GW"]\n  REG["R"]\n', GOOD, 'orc', esc)

  it('keeps the mermaid block where the renderer looks for it', () => {
    expect(html).toContain('<div class="orc-mermaid mermaid">flowchart LR')
    expect(html.startsWith('<figure class="orc-archfig"')).toBe(true)
  })

  it('renders chips, legend, stamp and the map as JSON', () => {
    expect(html).toContain('data-arch-layer="money"')
    expect(html).toContain(`>${DEFAULT_ARCH_LABELS.all}</button>`)
    expect(html).toContain('data-arch-node="GW"')
    expect(html).toContain('href="/docs/02"')
    expect(html).toContain('Checked against V0446')
    const m = html.match(/data-arch-json="([^"]*)"/)
    expect(m).not.toBeNull()
    const decoded = m![1].replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
    expect(JSON.parse(decoded).nodes).toHaveLength(3)
  })

  it('escapes what the chapter wrote', () => {
    const out = renderArchFigure('flowchart LR\n  A["A"]', 'id: x\nnode A | <img src=x onerror=alert(1)> | "quoted" & <b>bold</b>', 'orc', esc)
    expect(out).not.toContain('<img')
    expect(out).not.toContain('<b>')
    expect(out).toContain('&lt;img')
  })

  it('shows a broken map instead of silently dropping it', () => {
    const out = renderArchFigure('flowchart LR\n  A["A"]', 'id: x\nnode A_B | A | a.', 'orc', esc)
    expect(out).toContain('orc-archfig-broken')
    expect(out).toContain('archmap line 2')
    expect(out).toContain('<div class="orc-mermaid mermaid">')
  })

  it('renders a walkthrough only for a map with steps', () => {
    expect(html).not.toContain('orc-arch-stepper')
    const seq = renderArchFigure('sequenceDiagram\n  A->>B: hi', 'id: s\nkind: sequence\nnode A | A | a.\nnode B | B | b.\nstep 1 | Hi | A says hi. | m1', 'orc', esc)
    expect(seq).toContain('data-arch-steps="1"')
    expect(seq).toContain('data-arch-action="next"')
  })
})

describe('the markdown pipeline', () => {
  it('pairs a mermaid block with the archmap right after it', () => {
    const out = renderDocsMarkdown('```mermaid\nflowchart LR\n  A["A"]\n```\n\n```archmap\nid: x\nnode A | A | a.\n```\n', { classPrefix: 'orc' })
    expect(out.match(/<figure class="orc-archfig"/g)).toHaveLength(1)
    expect(out).not.toContain('orc-arch-error')
    expect(out).not.toContain('language-archmap')
  })

  it('leaves a plain mermaid block exactly as before', () => {
    const out = renderDocsMarkdown('```mermaid\nflowchart LR\n  A --> B\n```\n', { classPrefix: 'orc' })
    expect(out.trim()).toBe('<div class="orc-mermaid mermaid">flowchart LR\n  A --&gt; B</div>')
  })

  it('flags an archmap that explains nothing', () => {
    const out = renderDocsMarkdown('Some text.\n\n```archmap\nid: x\nnode A | A | a.\n```\n', { classPrefix: 'orc' })
    expect(out).toContain('orc-arch-error')
  })

  it('uses the labels the view hands it', () => {
    const out = renderDocsMarkdown('```mermaid\nflowchart LR\n  A["A"]\n```\n\n```archmap\nid: x\nlayer l | L | A\nnode A | A | a.\n```\n', {
      classPrefix: 'orc',
      archLabels: { ...DEFAULT_ARCH_LABELS, all: 'Alles', layers: 'Ebenen' },
    })
    expect(out).toContain('>Alles</button>')
    expect(out).toContain('>Ebenen</span>')
  })
})

describe('flowDirection', () => {
  it('reads the direction a flowchart is drawn in, past its frontmatter', () => {
    expect(flowDirection('flowchart LR\n  A --> B')).toBe('LR')
    expect(flowDirection('graph TD\n  A --> B')).toBe('TB')
    expect(flowDirection('---\nconfig:\n  flowchart:\n    rankSpacing: 38\n---\nflowchart TB\n  A --> B')).toBe('TB')
    expect(flowDirection('    flowchart RL\n  A --> B')).toBe('RL')
    expect(flowDirection('sequenceDiagram\n  A->>B: hi')).toBe('TB')
  })

  it('a figure carries its direction and a way to open it full screen', () => {
    const html = renderArchFigure('flowchart LR\n  A --> B', 'id: x\nnode A | A | a.\nnode B | B | b.', 'orc', esc)
    expect(html).toContain('data-arch-dir="LR"')
    expect(html).toContain('class="orc-arch-explore" data-arch-action="expand"')
    expect(html).toContain(DEFAULT_ARCH_LABELS.explore)
  })
})

// ─── Batch B P7: the capability map (kind: map) ─────────────────────────────

const MAP = `
id: capmap
title: What the pieces make together
kind: map
checked: V0668 · 2026-11-20
layer coord | Coordination | CHAT GUILD
layer money | Conservation | TEG BOND
node CHAT | OurChat | Rooms and typed cards. | /docs/34
node GUILD | The Guild | Orders, bids and escrow. | /docs/41
node TEG | TEG | Holds every balance. | /docs/02
node BOND | The bond | What a provider stands to lose. | /docs/12
node OPA | OPA | Policy beside every decision. | /docs/08
cap commission | Commissioning work across registries | One organization posts, a stranger elsewhere delivers. | CHAT GUILD TEG BOND
cap liable | A liable agent | A named person stands behind the agent. | OPA TEG
role CHAT | accelerator
role BOND | brake
role OPA | brake
breaks BOND | commission | With no bond, a stranger bids with nothing to lose.
trace 1 | The order | The organization posts in its room. | CHAT GUILD | coord
trace 2 | The escrow | The bounty is held. | GUILD TEG | money
trace 3 | The payout | The verified work is paid. | TEG
`

const mapOk = (src: string) => {
  const r = parseArchmap(src)
  if (!r.ok) throw new Error(`line ${r.line}: ${r.error}`)
  return r
}

describe('a capability map (kind: map)', () => {
  it('reads its blocks, capabilities, roles, breaks and a trace across planes', () => {
    const r = mapOk(MAP)
    expect(r.map.kind).toBe('map')
    expect(r.map.caps).toEqual([
      { id: 'commission', title: 'Commissioning work across registries', purpose: 'One organization posts, a stranger elsewhere delivers.', blocks: ['CHAT', 'GUILD', 'TEG', 'BOND'] },
      { id: 'liable', title: 'A liable agent', purpose: 'A named person stands behind the agent.', blocks: ['OPA', 'TEG'] },
    ])
    expect(r.map.roles).toEqual([
      { block: 'CHAT', role: 'accelerator' },
      { block: 'BOND', role: 'brake' },
      { block: 'OPA', role: 'brake' },
    ])
    expect(r.map.breaks).toEqual([{ block: 'BOND', cap: 'commission', text: 'With no bond, a stranger bids with nothing to lose.' }])
    expect(r.map.steps).toEqual([
      { n: 1, title: 'The order', text: 'The organization posts in its room.', messages: [], nodes: ['CHAT', 'GUILD'], plane: 'coord' },
      { n: 2, title: 'The escrow', text: 'The bounty is held.', messages: [], nodes: ['GUILD', 'TEG'], plane: 'money' },
      { n: 3, title: 'The payout', text: 'The verified work is paid.', messages: [], nodes: ['TEG'] },
    ])
    expect(r.map.steps[2]).not.toHaveProperty('plane')
    expect(r.warnings).toEqual([])
  })

  it('gives the other kinds empty map parts, so every figure reads the same shape', () => {
    const r = parseArchmap(GOOD)
    expect(r.ok).toBe(true)
    if (!r.ok) return
    expect(r.map.caps).toEqual([])
    expect(r.map.roles).toEqual([])
    expect(r.map.breaks).toEqual([])
    expect(r.warnings).toEqual([])
  })

  it('warns, and does not fail, when a block unlocks nothing on the map', () => {
    const r = mapOk(MAP + 'node DIR | The Directory | Indexes every frame. | /docs/30\n')
    expect(r.warnings).toEqual([{ line: 22, text: 'block DIR unlocks nothing on the map' }])
  })

  const M = (extra: string) => `id: x\nkind: map\nnode A | A | a. | /docs/01\nnode B | B | b. | /docs/02\nnode C | C | c. | /docs/03\nlayer pl | Plane | A B\ncap ab | AB | a and b. | A B\n${extra}`

  it.each([
    ['cap one | One | o. | A', /capability one is one feature, not a combination/],
    ['cap none | None | n. | ', /cap wants|capability none names no block/],
    ['cap dup | Dup | d. | A A', /capability dup names block A twice/],
    ['cap far | Far | f. | A NOPE', /capability far names unknown block NOPE/],
    ['cap ab | Again | a. | A C', /capability ab declared twice/],
    ['cap Bad_Id | Bad | b. | A B', /bad capability id/],
    ['cap long | L | ' + 'x'.repeat(321) + ' | A B', /capability long: what it makes possible is missing or too long/],
    ['role NOPE | brake', /role names unknown block NOPE/],
    ['role A | engine', /role of A must be accelerator or brake/],
    ['role A | brake\nrole A | accelerator', /block A has two roles/],
    ['breaks NOPE | ab | gone.', /breaks names unknown block NOPE/],
    ['breaks A | nope | gone.', /breaks names unknown capability nope/],
    ['breaks C | ab | gone.', /C is not in capability ab/],
    ['breaks A | ab | gone.\nbreaks A | ab | again.', /breaks A for ab declared twice/],
    ['breaks A | ab', /breaks wants/],
    ['trace 1 | T | t. | NOPE', /trace 1 names unknown block NOPE/],
    ['trace 1 | T | t. | A | nope', /trace 1 names unknown plane nope/],
    ['trace 1 | T | t. | m1 A', /trace 1: its targets are blocks/],
    ['trace 2 | T | t. | A', /trace steps must count 1, 2, 3/],
    ['trace 1 | T | t. | A\nstep 2 | S | s. | B', /walks with step lines or with trace lines, not both/],
    ['step 1 | S | s. | A', /a map walks with trace lines, not step lines/],
    ['node D | D | d.', /block D names no chapter/],
  ])('refuses on a map: %s', (extra, err) => {
    const r = parseArchmap(M(extra))
    expect(r.ok).toBe(false)
    if (r.ok) return
    expect(r.error).toMatch(err)
    expect(r.line).toBeGreaterThan(0)
  })

  it('refuses a map that names no capability', () => {
    const r = parseArchmap('id: x\nkind: map\nnode A | A | a. | /docs/01')
    expect(r.ok).toBe(false)
    if (!r.ok) expect(r.error).toMatch(/a map names no capability/)
  })

  it.each([
    ['cap ab | AB | a and b. | A B', /cap lines need kind: map/],
    ['role A | brake', /role lines need kind: map/],
    ['breaks A | ab | gone.', /breaks lines need kind: map/],
    ['trace 1 | T | t. | A', /trace lines need kind: map/],
  ])('keeps a map part off every other kind: %s', (extra, err) => {
    const r = parseArchmap(`id: x\nnode A | A | a. | /docs/01\nnode B | B | b. | /docs/02\n${extra}`)
    expect(r.ok).toBe(false)
    if (!r.ok) expect(r.error).toMatch(err)
  })
})

describe('what a map answers', () => {
  const map = mapOk(MAP).map

  it('names what a block unlocks, its role, and what breaks when blocks are off', () => {
    expect(capsOf(map, 'TEG').map((c) => c.id)).toEqual(['commission', 'liable'])
    expect(capsOf(map, 'CHAT').map((c) => c.id)).toEqual(['commission'])
    expect(roleOf(map, 'BOND')).toBe('brake')
    expect(roleOf(map, 'TEG')).toBeNull()
    expect(roleOf(map, 'constructor')).toBeNull() // a name, never a prototype property
    expect(brokenCaps(map, []).map((c) => c.id)).toEqual([])
    expect(brokenCaps(map, ['OPA']).map((c) => c.id)).toEqual(['liable'])
    expect(brokenCaps(map, ['TEG']).map((c) => c.id)).toEqual(['commission', 'liable'])
  })

  it('says how many releases a stamp is behind the image, and warns from ten', () => {
    expect(stampLag('V0618 · 2026-10-16', 'TheProtocolReleaseV0668')).toBe(50)
    expect(stampLag('V0668 · 2026-11-20', 'TheProtocolReleaseV0668')).toBe(0)
    expect(stampLag('', 'TheProtocolReleaseV0668')).toBeNull()
    expect(stampLag('V0618 · 2026-10-16', 'stable')).toBeNull()
    expect(staleStampWarning({ ...map, checked: 'V0618 · 2026-10-16' }, 'TheProtocolReleaseV0668')).toBe('view capmap last checked against V0618')
    expect(staleStampWarning({ ...map, checked: 'V0659 · 2026-11-07' }, 'TheProtocolReleaseV0668')).toBeNull()
    expect(staleStampWarning({ ...map, checked: 'V0658 · 2026-11-07' }, 'TheProtocolReleaseV0668')).toBe('view capmap last checked against V0658')
  })
})

describe('renderArchFigure for a map', () => {
  const html = renderArchFigure('flowchart LR\n  CHAT["OurChat"] --> GUILD["Guild"]\n', MAP, 'orc', esc)

  it('renders each capability as a control, and the planes under their own name', () => {
    expect(html).toContain('data-arch-kind="map"')
    expect(html).toContain('<button type="button" class="orc-arch-chip orc-arch-cap" data-arch-cap="commission" aria-pressed="false">Commissioning work across registries</button>')
    expect(html).toContain(`>${DEFAULT_ARCH_LABELS.capabilities}</span>`)
    expect(html).toContain(`>${DEFAULT_ARCH_LABELS.planes}</span>`)
    expect(html).not.toContain(`>${DEFAULT_ARCH_LABELS.layers}</span>`)
    expect(html).toContain('data-arch-action="roles" aria-pressed="false"')
    expect(html).toMatch(/data-arch-action="alloff" hidden>/)
    expect(html).toMatch(/data-arch-action="link" hidden>/)
  })

  it('lists every capability with what it is built from and what breaks it, readable with no script at all', () => {
    const legend = html.slice(html.indexOf('orc-arch-caps-legend'))
    expect(legend).toContain(`${DEFAULT_ARCH_LABELS.capabilitiesIn} <span class="orc-arch-count">2</span>`)
    expect(legend).toContain('One organization posts, a stranger elsewhere delivers.')
    expect(legend).toContain(`${DEFAULT_ARCH_LABELS.builtFrom}: OurChat · The Guild · TEG · The bond`)
    expect(legend).toContain(`${DEFAULT_ARCH_LABELS.without} The bond: With no bond, a stranger bids with nothing to lose.`)
    expect(html).toContain(`${DEFAULT_ARCH_LABELS.blocks} <span class="orc-arch-count">5</span>`)
  })

  it("marks a block's role beside its button, never inside its name", () => {
    // each pattern stays inside one legend row (never past its </li>)
    expect(html).toMatch(/data-arch-node="BOND">(?:(?!<\/li>).)*?<\/button><span class="orc-arch-role" data-role="brake">Brake<\/span>/)
    expect(html).toMatch(/data-arch-node="CHAT">(?:(?!<\/li>).)*?<\/button><span class="orc-arch-role" data-role="accelerator">Accelerator<\/span>/)
    expect(html).not.toMatch(/data-arch-node="TEG">(?:(?!<\/li>).)*?<\/button><span class="orc-arch-role"/)
  })

  it('calls its walkthrough the trace, and offers the whole act at once', () => {
    expect(html).toContain(`>${DEFAULT_ARCH_LABELS.trace}</span>`)
    expect(html).toContain('data-arch-action="act" aria-pressed="false"')
    expect(html).toContain('data-arch-steps="3"')
  })

  it('leaves a flow without any map control', () => {
    const flow = renderArchFigure('flowchart LR\n  TEG["TEG"]', GOOD, 'orc', esc)
    expect(flow).not.toContain('data-arch-cap=')
    expect(flow).not.toContain('data-arch-action="roles"')
    expect(flow).not.toContain('data-arch-action="alloff"')
    expect(flow).not.toContain('orc-arch-caps-legend')
    expect(flow).toMatch(/data-arch-action="link" hidden>/) // a flow can be linked to as well
  })
})

describe('the words a figure adds to search', () => {
  it('are its title, layers, blocks, capabilities, breaks and steps', () => {
    const words = archmapWords(MAP)
    for (const w of ['What the pieces make together', 'Conservation', 'Orders, bids and escrow.', 'A liable agent',
      'A named person stands behind the agent.', 'With no bond, a stranger bids with nothing to lose.', 'The escrow', 'The bounty is held.']) {
      expect(words).toContain(w)
    }
    expect(archmapWords('id: x\nnode A_B | broken | b.')).toBe('')
  })
})
