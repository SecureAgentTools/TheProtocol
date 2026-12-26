// V0686 (gwo_35926383b50067911c4d330a, 86-BP): the blueprints after the physical-AI extension. FOUNDRY LINE reads each step of its
// worked path from the code it rests on and is Tier I because none of them is only designed; CRUCIBLE FIELD widens to accountable
// specialized compute and stays Tier II because one of its steps is only designed; five chambers point to each other with a
// one-line `related` list drawn as links. Red on 60a86699b (the base): FOUNDRY LINE is Tier II with five steps, CRUCIBLE FIELD has
// five, and the Blueprint type has no `related`.
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { BLUEPRINTS, proxyRecipeUrl, type Blueprint, type RailStatus } from './index'

const PKG = path.resolve(__dirname, '../../../../..')
const bp = (id: string): Blueprint => BLUEPRINTS.find((b) => b.id === id)!
const rows = (id: string): [string, RailStatus][] => bp(id).primitives.map((p) => [p.step, p.railStatus])
const strings = (o: unknown): string[] =>
  typeof o === 'string' ? [o] : Array.isArray(o) ? o.flatMap(strings) : o && typeof o === 'object' ? Object.values(o).flatMap(strings) : []

/** every registry source file the steps can rest on, read once */
function registrySource(): string {
  const out: string[] = []
  const walk = (dir: string) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name)
      if (e.isDirectory()) { if (!['tests', '__pycache__', 'static'].includes(e.name)) walk(p) } else if (e.name.endsWith('.py')) out.push(fs.readFileSync(p, 'utf8'))
    }
  }
  for (const d of ['core', 'services', 'routers', 'middleware']) walk(path.join(PKG, d))
  return out.join('\n')
}

describe('FOUNDRY LINE: each step of its worked path, with the status the code gives it', () => {
  it('the steps, in the order of the path, each with its status', () => {
    expect(rows('foundry')).toEqual([
      ['A machine is a workload', 'LIVE'],
      ['The card says what the machine is', 'LIVE (gated)'],
      ['A shift is a permit', 'LIVE'],
      ['The permit carries the machine’s envelope', 'LIVE'],
      ['A person is present for a machine’s permit', 'LIVE (gated)'],
      ['A vehicle works a contract segment by segment', 'LIVE (gated)'],
      ['Money moves only for work reported done', 'LIVE'],
      ['The record can be checked afterwards', 'LIVE (gated)'],
      ['The owner stops the machine’s money at once', 'LIVE (gated)'],
      ['The machine is asked to stand', 'LIVE (gated)'],
      ['A delivery is signed by witnesses', 'LIVE (gated)'],
      ['Paying a machine names the machine', 'LIVE (gated)'],
      ['The rails are proven, not assumed', 'LIVE'],
      ['Emergency stop for money', 'LIVE (gated)'],
      ['Inter-cell settlement', 'LIVE'],
    ])
  })

  it('the vehicle step links the proxy recipe the SDK ships, and no other step links', () => {
    const linked = bp('foundry').primitives.filter((p) => p.href)
    expect(linked.map((p) => p.step)).toEqual(['A vehicle works a contract segment by segment'])
    expect(linked[0]!.href).toBe(proxyRecipeUrl('foundry'))
    expect(proxyRecipeUrl('foundry')).toMatch(/\/proxy\/recipes\/foundry_line$/)
  })

  it('FOUNDRY LINE is Tier I with every step built', () => {
    const f = bp('foundry')
    expect(f.tier).toBe(1)
    expect(f.primitives.some((p) => p.railStatus === 'DESIGNED')).toBe(false)
    expect(f.liveRatio).toEqual([15, 15])
  })

  it('the rule behind the tier: no Tier I chamber has a step that is only designed', () => {
    for (const b of BLUEPRINTS.filter((x) => x.tier === 1)) expect(b.primitives.filter((p) => p.railStatus === 'DESIGNED').map((p) => p.step), b.id).toEqual([])
  })

  it('what is not built, and what the walk was, is said in the chamber\'s own non-claims', () => {
    const text = bp('foundry').nonClaims.join('\n')
    expect(text).toMatch(/park request is advisory/)
    expect(text).toMatch(/emergency stop/)
    expect(text).toMatch(/fake fleet/)
    expect(text).toMatch(/No plant runs it yet/)
    expect(text).toMatch(/Not built, and not claimed: a machine’s own hardware key/)
    // 87-OU: OPC UA is built (the press cell recipe), so what stays unbuilt is named without it
    expect(text).toMatch(/beyond MQTT and OPC UA, such as ROS 2/)
    expect(text).not.toMatch(/such as OPC UA/)
    expect(text).toMatch(/Nothing of a safety controller and no motion set point is ever read or written/)
  })

  it('the vehicle is in the cast, the loom and the drawing\'s replay, and the frozen machine is a second attack that walks real edges and nodes', () => {
    const f = bp('foundry')
    expect(f.cast.map((c) => c.agent)).toContain('agv-7')
    const edges = new Set(f.loom!.edges.map((e) => e.id))
    const nodes = new Set(f.loom!.nodes.map((n) => n.id))
    expect(nodes.has('vehicle')).toBe(true)
    expect(f.loom!.script.map((s) => s.edge)).toContain('e-route')
    expect(f.attacks.map((a) => a.title)).toEqual(['The expired shift', 'The frozen machine'])
    for (const a of f.attacks) for (const s of a.script) {
      expect(edges.has(s.edge), `${a.title}: ${s.edge}`).toBe(true)
      if (s.flashNode) expect(nodes.has(s.flashNode), `${a.title}: ${s.flashNode}`).toBe(true)
    }
    // the attack's own rail is one the chamber lists, and the lift's presence rail is listed too
    expect(f.rails).toContain(f.attacks[1]!.rail)
    expect(f.rails).toContain('S06')
  })

  it('the old claim that this layer never actuates is gone: the proxy sends orders and a park request, and says what it does not send', () => {
    const text = strings(bp('foundry')).join('\n')
    expect(text).not.toMatch(/never actuates/)
    expect(text).toMatch(/sends a vehicle no stop command/)
  })
})

describe('CRUCIBLE FIELD: accountable specialized compute', () => {
  it('the steps, with the one that is only designed named', () => {
    expect(rows('crucible')).toEqual([
      ['Adversarial evaluation', 'LIVE'],
      ['Results that cannot be edited', 'LIVE'],
      ['Skin in the game', 'LIVE'],
      ['Paying reviewers per verdict', 'LIVE'],
      ['Lineage of ideas', 'LIVE'],
      ['A compute provider states what it runs', 'LIVE (gated)'],
      ['Energy and latency stay claims', 'LIVE (gated)'],
      ['Use is counted in a declared unit', 'LIVE (gated)'],
      ['A batch is checked against answers it cannot see', 'LIVE (gated)'],
      ['The buyer runs the same check', 'LIVE'],
      ['Pay only for answers that pass', 'LIVE (gated)'],
      ['The meter’s own signature is checked', 'DESIGNED'],
    ])
  })

  it('it stays Tier II while a step is only designed, and its ratio counts what is built', () => {
    const c = bp('crucible')
    expect(c.tier).toBe(2)
    expect(c.liveRatio).toEqual([11, 12])
  })

  it('the industry names the compute, and the tolerance row names the template the registry checks', () => {
    expect(bp('crucible').industry).toBe('Research, Model Evaluation and Specialized Compute')
    const template = /TEMPLATE = "([^"]+)"/.exec(fs.readFileSync(path.join(PKG, 'services/numeric_tolerance.py'), 'utf8'))![1]!
    expect(template).toBe('numeric-tolerance/v1.0')
    expect(bp('crucible').primitives.find((p) => p.step.startsWith('A batch is checked'))!.primitive).toContain(template)
  })

  it('the cheaper chip is a second attack that walks real edges and nodes under a rail the chamber lists', () => {
    const c = bp('crucible')
    expect(c.attacks.map((a) => a.title)).toEqual(['The withdrawn result', 'The cheaper chip'])
    const edges = new Set(c.loom!.edges.map((e) => e.id))
    const nodes = new Set(c.loom!.nodes.map((n) => n.id))
    for (const a of c.attacks) for (const s of a.script) {
      expect(edges.has(s.edge), `${a.title}: ${s.edge}`).toBe(true)
      if (s.flashNode) expect(nodes.has(s.flashNode), `${a.title}: ${s.flashNode}`).toBe(true)
    }
    expect(c.rails).toContain(c.attacks[1]!.rail)
    expect(c.cast.map((x) => x.agent)).toContain('accel-provider')
  })

  it('what a tolerance check does not show is a non-claim', () => {
    expect(bp('crucible').nonClaims.join('\n')).toMatch(/does not show that a model is correct/)
  })
})

describe('the steps rest on switches the registry reads', () => {
  it('every switch a FOUNDRY LINE or CRUCIBLE FIELD step names is read somewhere in the registry\'s source', () => {
    const src = registrySource()
    const named = new Set(['foundry', 'crucible'].flatMap((id) => bp(id).primitives.flatMap((p) => p.primitive.match(/\b[A-Z][A-Z_]+_(?:MODE|ENABLED)\b/g) ?? [])))
    expect([...named].sort()).toEqual(['COMPUTE_WORKLOADS_MODE', 'GUILD_ACCEPTANCE_MODE', 'MACHINE_PROXY_MODE', 'OWNER_SUSPEND_MODE', 'PHYSICAL_PRESENCE_MODE', 'PHYSICAL_PROFILES_MODE', 'READONLY_MODE'])
    for (const n of named) expect(src, n).toContain(n)
    // the control: the check finds nothing for a name no code reads
    expect(src).not.toContain('PHYSICAL_NOTHING_MODE')
  })
})

describe('related chambers', () => {
  const withRelated = BLUEPRINTS.filter((b) => b.related?.length)

  it('the five pointers, to the chambers each is downstream of or beside', () => {
    expect(Object.fromEntries(withRelated.map((b) => [b.id, b.related!.map((r) => r.id)]))).toEqual({
      dynamo: ['foundry'],
      foundry: ['dynamo', 'crucible'],
      crucible: ['collegium'],
      zephyr: ['foundry'],
      alembic: ['foundry', 'crucible'],
      enclave: ['crucible'],
    })
  })

  it('every id names a chamber in the data, none names its own, and none is listed twice', () => {
    const ids = new Set(BLUEPRINTS.map((b) => b.id))
    for (const b of withRelated) {
      const seen = b.related!.map((r) => r.id)
      for (const id of seen) { expect(ids.has(id), `${b.id} -> ${id}`).toBe(true); expect(id, `${b.id} points to itself`).not.toBe(b.id) }
      expect(new Set(seen).size, b.id).toBe(seen.length)
    }
  })

  it('each pointer is one line, a sentence, in the house register', () => {
    for (const b of withRelated) for (const r of b.related!) {
      expect(r.line, `${b.id} -> ${r.id}`).toMatch(/^[A-Z][^\n]{20,200}\.$/)
      expect(r.line).not.toMatch(/—/)
      expect(r.line).not.toMatch(/\b(would|could|imagine|moat)\b/i)
    }
  })

  it('the five chambers keep their tier and rank', () => {
    expect(['dynamo', 'zephyr', 'alembic', 'enclave', 'crucible'].map((id) => [id, bp(id).tier, bp(id).rank])).toEqual([
      ['dynamo', 2, 4], ['zephyr', 2, 24], ['alembic', 2, 22], ['enclave', 2, 27], ['crucible', 2, 10],
    ])
  })
})

describe('the register, and the rule about what a public text states', () => {
  const touched = ['foundry', 'crucible', 'dynamo', 'zephyr', 'alembic', 'enclave']
  it.each(touched)('%s: no em dash, no "moat", no conditional voice', (id) => {
    const text = strings(bp(id)).join('\n')
    expect(text).not.toMatch(/—/)
    expect(text).not.toMatch(/\bmoat\b/i)
    expect(text).not.toMatch(/\b(would|could|imagine)\b/i)
  })

  it.each(touched)('%s: no step or line states the production state of a switch', (id) => {
    const text = strings(bp(id)).join('\n')
    // a switch name followed by its state ("... MODE ... is off", "... MODE, on across ...") is the state of a security check on a
    // frame: the page says built or designed, and the frame is read from the frame
    expect(text).not.toMatch(/_MODE\b[^.\n]{0,80}\b(is off|are off|off on|off today|unset|on across|on every|enforced on|switched off)\b/i)
    expect(text).not.toMatch(/\b(on|off) (on|across|in) (every|all|the four|production)/i)
  })

  it('the check can fail: a line that names a switch and its state is found', () => {
    const bad = 'Presence proof on a permit that names a machine (PHYSICAL_PRESENCE_MODE; its switch is off on every frame today)'
    expect(bad).toMatch(/_MODE\b[^.\n]{0,80}\b(is off|are off|off on|off today|unset|on across|on every|enforced on|switched off)\b/i)
  })

  it('the compliance texts name no wire format: VDA 5050, ROS 2, OPC UA and MQTT live in the blueprints and the proxy chapter', () => {
    const dir = path.resolve(__dirname, '../../content/compliance')
    const files = fs.readdirSync(dir).filter((f) => f.endsWith('.md'))
    expect(files.length).toBeGreaterThan(5)
    for (const f of files) expect(fs.readFileSync(path.join(dir, f), 'utf8'), f).not.toMatch(/VDA ?5050|OPC ?UA|ROS ?2\b|\bMQTT\b|\bZenoh\b/i)
  })
})
