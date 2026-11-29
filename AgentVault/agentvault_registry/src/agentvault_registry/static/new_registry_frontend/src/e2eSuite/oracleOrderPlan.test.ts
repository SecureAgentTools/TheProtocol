// V0678 78-LC: lifecycle 103 (the Oracle's chapters in the declared order) reads its expectations from the docs' own
// order file, assets/docs/oracle/_order.json, the file the console renders its menu from. Its hand copy stopped at chapter
// 41 while V0676 published 42 to 45 into Operate, so every sandbox console run carried 6 reds, and its "no such chapter"
// probe, #/docs/42, became a real chapter. These pin the plan the lifecycle derives, and that a new chapter needs no edit
// to the lifecycle.
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import oracleOrder from '@/assets/docs/oracle/_order.json'
import { orderPlan, readDeclaredOrder, type DeclaredOrder } from '../../e2e/suite/support/oracleOrder'

const FE = path.resolve(__dirname, '../..')
const order = oracleOrder as DeclaredOrder

describe('lifecycle 103 plans from the docs order file', () => {
  it('reads the very file the console bundles', () => {
    expect(readDeclaredOrder(FE)).toEqual(order)
  })

  it('expects every section and every chapter in the declared order', () => {
    const plan = orderPlan(order)
    expect(plan.sections).toEqual(order.sections.map((s) => s.name))
    expect(plan.declared).toEqual(order.sections.flatMap((s) => s.ids))
    expect(plan.declared).toContain('45')
  })

  it('walks across every section boundary, and the last step inside each section', () => {
    const plan = orderPlan(order)
    const s = order.sections
    expect(plan.boundaries).toHaveLength(s.length - 1)
    s.slice(0, -1).forEach((sec, i) => {
      expect(plan.boundaries[i]).toEqual({ from: sec.ids[sec.ids.length - 1], to: s[i + 1].ids[0], label: `${sec.name} leads into ${s[i + 1].name}` })
    })
    for (const step of plan.lastSteps) {
      const sec = s.find((x) => x.name === step.section)!
      expect([step.from, step.to]).toEqual(sec.ids.slice(-2))
    }
  })

  it('probes a chapter number nothing declares, published or internal', () => {
    const plan = orderPlan(order)
    const known = new Set([...plan.declared, ...(order.internal || [])])
    expect(known.has(plan.unknownId)).toBe(false)
    expect(plan.unknownId).toMatch(/^\d{2}$/)
    expect(Number(plan.unknownId)).toBeGreaterThan(Math.max(...[...known].map(Number)))
  })

  it('a new chapter needs no edit to the lifecycle: the plan follows the file', () => {
    const before = orderPlan(order)
    const grown: DeclaredOrder = JSON.parse(JSON.stringify(order))
    const operate = grown.sections.find((x) => x.name === 'Operate')!
    const added = String(Number(before.unknownId)).padStart(2, '0')
    operate.ids.push(added)
    const after = orderPlan(grown)
    expect(after.declared).toContain(added)
    expect(after.declared).toHaveLength(before.declared.length + 1)
    expect(after.boundaries.find((b) => b.from === added)?.to).toBe(grown.sections[grown.sections.indexOf(operate) + 1].ids[0])
    expect(after.unknownId).not.toBe(added)
    expect(Number(after.unknownId)).toBeGreaterThan(Number(added))
  })

  it('an internal chapter is never the probe and never expected in the menu', () => {
    const grown: DeclaredOrder = JSON.parse(JSON.stringify(order))
    const next = orderPlan(order).unknownId
    grown.internal = [...(grown.internal || []), next]
    const plan = orderPlan(grown)
    expect(plan.declared).not.toContain(next)
    expect(plan.unknownId).not.toBe(next)
  })

  it('the lifecycle holds no chapter number of its own', () => {
    const spec = fs.readFileSync(path.join(FE, 'e2e/suite/lifecycles/103-oracle-chapters-in-declared-order.spec.ts'), 'utf8')
    const code = spec.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '')
    expect(code.match(/['"`]\d{2}['"`]/g) || [], 'a quoted two-digit chapter number in the lifecycle is a copy of the order').toEqual([])
    expect(code).toMatch(/readDeclaredOrder\(/)
  })
})
