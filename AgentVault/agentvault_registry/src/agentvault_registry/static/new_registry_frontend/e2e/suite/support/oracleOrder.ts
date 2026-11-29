/**
 * V0678 78-LC: what lifecycle 103 expects of the Oracle's menu, derived from the docs' own order file
 * (src/assets/docs/oracle/_order.json, the file the console bundles and renders its menu from) and never from a copy.
 * The suite runs from a whole worktree (CONSOLE_NIGHTLY_TREE, or the cut a proof builds from), so the file is read from
 * that tree, the way lifecycle 13 reads the tours. A chapter added, moved or published in the order file needs no edit
 * here or in the lifecycle (src/e2eSuite/oracleOrderPlan.test.ts pins that).
 */
import fs from 'node:fs'
import path from 'node:path'

export interface DeclaredSection { name: string; front?: string[]; ids: string[] }
export interface DeclaredOrder { note?: string; sections: DeclaredSection[]; internal?: string[] }

export interface OrderPlan {
  /** the section names, in the declared order: one menu header each */
  sections: string[]
  /** every published chapter id, in the declared order: the menu's numbers */
  declared: string[]
  /** Next from the last chapter of a section opens the first of the next one */
  boundaries: Array<{ from: string; to: string; label: string }>
  /** Next from a section's second-last chapter opens its last (a section of one chapter has none) */
  lastSteps: Array<{ section: string; from: string; to: string }>
  /** a two-digit chapter number above every declared or internal one: the console must say there is no such chapter */
  unknownId: string
  /** a declared chapter written with a leading zero, and the same number without it (#/docs/5 opens 05) */
  shortForm: { route: string; id: string } | null
}

/** The order file of the tree the suite runs from (cwd is the console's folder, as Playwright is started there). */
export function readDeclaredOrder(root: string = process.cwd()): DeclaredOrder {
  return JSON.parse(fs.readFileSync(path.join(root, 'src/assets/docs/oracle/_order.json'), 'utf8')) as DeclaredOrder
}

export function orderPlan(order: DeclaredOrder): OrderPlan {
  const sections = order.sections.map((s) => s.name)
  const declared = order.sections.flatMap((s) => s.ids)
  const boundaries = order.sections.slice(0, -1)
    .filter((s, i) => s.ids.length > 0 && order.sections[i + 1].ids.length > 0)
    .map((s) => {
      const nextSec = order.sections[order.sections.indexOf(s) + 1]
      return { from: s.ids[s.ids.length - 1], to: nextSec.ids[0], label: `${s.name} leads into ${nextSec.name}` }
    })
  const lastSteps = order.sections.filter((s) => s.ids.length >= 2)
    .map((s) => ({ section: s.name, from: s.ids[s.ids.length - 2], to: s.ids[s.ids.length - 1] }))
  const known = [...declared, ...(order.internal || [])].map(Number).filter((n) => Number.isFinite(n))
  const unknownId = String((known.length ? Math.max(...known) : -1) + 1).padStart(2, '0')
  const lead = declared.find((id) => /^0[1-9]$/.test(id))
  const shortForm = lead ? { route: lead.slice(1), id: lead } : null
  return { sections, declared, boundaries, lastSteps, unknownId, shortForm }
}
