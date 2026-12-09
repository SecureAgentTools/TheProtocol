import { describe, it, expect } from 'vitest'
import console_ from './AdminEnforcement.vue?raw'
import blog from './BlogView.vue?raw'
import { civitas } from '@/data/blueprints/civitas'
import { deep as civitasDeep } from '@/data/blueprints/arch/civitas'
import { enforcementTour } from './Tutorials/guided/tours/enforcement.tour'

/**
 * V0683 83-SM: the texts about the enforcement console's written reason say what the console does, which they did not.
 *
 * The console's subtitle, the journal post's enforcement sector and the tour's step title said every action (every mutator)
 * wants a written reason. AdminEnforcement.vue's own confirm dialogs ask for one on a slash, a payout pause and resume, a
 * suspension and reinstatement, a policy edit and a rejection, and for none on RECORDING AN OFFENSE and on APPROVING a held
 * action (reasonRequired: false; the approval is the execution, on the record under the approving admin's name). The set is
 * read from the console's code here, so a third action without a reason, or a reason where there was none, names these texts.
 *
 * The CIVITAS blueprint's grants case said "Disbursement where no single officer can act alone": a two-person rule the
 * console no longer has (V0682 82-S2, D30), and one that enforcementOneAdmin.texts.v0682.test.ts's pattern did not catch.
 */
function reasonFlags(): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  for (const m of console_.matchAll(/case '(\w+)': return \{[\s\S]*?reasonRequired: (true|false)/g)) out[m[1]] = m[2] === 'true'
  return out
}

const flags = reasonFlags()
const sector = blog.slice(blog.indexOf('<h2>Sector 6 &middot; The enforcement console</h2>'), blog.indexOf('<h2>Sector 7'))
const subtitle = console_.slice(console_.indexOf('<p class="enf-sub">'), console_.indexOf('</p>', console_.indexOf('<p class="enf-sub">')))
const reasonsStep = enforcementTour.steps.find((s) => s.id === 'reasons')!
const EVERY = /every (action|mutator)(?! but two)[^.]{0,80}reason/i
const ALONE = /no single (officer|admin|administrator|identity|person)[^.]{0,40}alone|where no (one|single)[^.]{0,30}alone/i

function strings(x: unknown, out: string[] = []): string[] {
  if (typeof x === 'string') out.push(x)
  else if (Array.isArray(x)) x.forEach((v) => strings(v, out))
  else if (x && typeof x === 'object') Object.values(x).forEach((v) => strings(v, out))
  return out
}

describe("the enforcement console's reason: the texts say what the dialogs do", () => {
  it("reads the console's dialogs: two actions ask for no reason, the rest do", () => {
    const none = Object.keys(flags).filter((k) => !flags[k]).sort()
    expect(Object.keys(flags).length).toBeGreaterThanOrEqual(8)
    expect(none, 'a third action without a reason (or a reason on one of these): update the subtitle, the post and the tour title').toEqual(['approve', 'offense'])
  })

  it('the subtitle says every action but two, and names them', () => {
    expect(subtitle.length).toBeGreaterThan(0)
    expect(subtitle).not.toMatch(EVERY)
    expect(subtitle).toContain('Every action but two (recording an offense and approving a held action) requires a reason')
  })

  it("the journal post's enforcement sector says every mutator but two, and names them", () => {
    expect(sector.length).toBeGreaterThan(0)
    expect(sector).not.toMatch(EVERY)
    expect(sector).toContain('Every mutator but two demands a written reason')
    expect(sector).toContain('recording an offense and approving a held action are the two that ask for none')
  })

  it('the tour step names the four levers its body lists, and each of them asks for a reason', () => {
    expect(reasonsStep.title).not.toMatch(/every/i)
    expect(reasonsStep.title).toBe('Slash, pause, suspend and reinstate want a reason')
    for (const kind of ['slash', 'pause', 'suspend', 'reinstate']) expect(flags[kind], `${kind} asks for a reason`).toBe(true)
    expect(reasonsStep.body).toContain('Slash, pause payouts, suspend, reinstate')
  })
})

describe('the CIVITAS blueprint claims no officer-alone rule on a disbursement', () => {
  it('the grants case says what the escrow and the milestone do', () => {
    const grants = civitas.cases.find((c) => c.role === 'Grants administration')!
    expect(grants.line).not.toMatch(ALONE)
    expect(grants.line).toBe('Grants released against verified milestones, from escrow the council can see.')
  })

  it('no string of the blueprint or its architecture page names one', () => {
    expect(strings(civitas).filter((s) => ALONE.test(s))).toEqual([])
    expect(strings(civitasDeep).filter((s) => ALONE.test(s))).toEqual([])
  })

  it('the patterns catch the sentences they were written for (a control)', () => {
    expect('Disbursement where no single officer can act alone.').toMatch(ALONE)
    expect('Vendors paid from escrow the council can see.').not.toMatch(ALONE)
    expect('Every action requires a reason and lands in the audit trail.').toMatch(EVERY)
    expect('Every action but two (recording an offense and approving a held action) requires a reason').not.toMatch(EVERY)
  })
})
