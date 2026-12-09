// V0680 80-TR: the regulator tracks. The visitor's walks the public regulator page (no sign-in): what a regulator frame is, its claim,
// checking a pasted certificate, the withdrawal list, DEMONSTRATION wherever it shows. The officials' walks the regulator frame's own page
// (the regulator flag): the binding, the permission, the four-step certificate with two people, its delivery, the public page, a
// withdrawal. Every anchor a step names is a data-tour those pages render; a regulated act is named by its words (REGULATED_ACTIONS'
// labels), never by its id.
import { describe, expect, it } from 'vitest'
import { regulatorVisitorTour, regulatorOfficialsTour } from './regulator.tour'
import { TOURS } from '../tourRegistry'
import { REGULATED_ACTIONS } from '@/services/registryCard/regulation'
import pub from '@/views/RegulatorPublic.vue?raw'
import admin from '@/views/AdminRegulator.vue?raw'
import claim from '@/components/regulator/RegulatorClaimCard.vue?raw'
import checker from '@/components/regulator/CertificateChecker.vue?raw'
import list from '@/components/regulator/WithdrawalListCard.vue?raw'
import issue from '@/components/regulator/IssueCertificate.vue?raw'
import issued from '@/components/regulator/IssuedCertificates.vue?raw'
import routes from '@/router/index.ts?raw'

const anchors = (t: { steps: { anchor?: string }[] }) => t.steps.flatMap((s) => (s.anchor || '').split(',').filter(Boolean))
const text = (t: { title: string, subtitle: string, steps: { title: string, body: string, cta?: { label: string } }[] }) =>
  [t.title, t.subtitle, ...t.steps.flatMap((s) => [s.title, s.body, s.cta?.label || ''])].join('\n')
const RAW_ACT = new RegExp(`\\b(${REGULATED_ACTIONS.map((a) => a.action.replace('.', '\\.')).join('|')})\\b`)

describe('the regulator tracks (80-TR)', () => {
  it('both tours are registered', () => {
    for (const id of ['regulator-visitor', 'regulator-officials']) expect(TOURS.map((t) => t.id), id).toContain(id)
  })

  it("the visitor's track walks the public page only, with no lock, and says DEMONSTRATION", () => {
    const t = regulatorVisitorTour
    expect(t.requireAdmin || t.requireFlag).toBeFalsy()
    const routes = t.steps.map((s) => s.route).filter(Boolean)
    expect(routes.length).toBeGreaterThan(0)
    for (const r of routes) expect(r).toBe('/regulator')
    for (const a of anchors(t)) expect(pub + claim + checker + list, a).toContain(`data-tour="${a}"`)
    expect(anchors(t).length).toBeGreaterThan(8)                                    // a loop over nothing passes
    for (const id of ['claim', 'demonstration', 'verify', 'withdrawn', 'files']) expect(t.steps.map((s) => s.id), id).toContain(id)
    expect(text(t)).toMatch(/DEMONSTRATION/)
  })

  it("the officials' track is the regulator flag's, on the regulator frame's own page", () => {
    const t = regulatorOfficialsTour
    expect(t.requireFlag).toBe('admin_regulator')
    // V0680 80-R1: a tour that needs an admin flag is an operator tour: the hub files it in the operator series (requireAdmin) and
    // locks it for a member; an official holding only the regulator flag still opens it (auth.isAdmin counts admin_regulator)
    expect(t.requireAdmin).toBe(true)
    expect(routes).toMatch(/path: 'admin\/regulator',[\s\S]{0,300}requiresAdminFlag: 'regulator'/)   // the page the tour opens is the flag's
    expect(t.steps.map((s) => s.route).filter(Boolean)).toEqual(['/admin/regulator'])
    for (const a of anchors(t)) expect(admin + claim + issue + issued, a).toContain(`data-tour="${a}"`)
    expect(anchors(t).length).toBeGreaterThan(10)
    for (const id of ['binding', 'permission', 'steps', 'facts', 'delivery', 'withdraw', 'public']) expect(t.steps.map((s) => s.id), id).toContain(id)
    const steps = t.steps.find((s) => s.id === 'steps')!.body
    for (const w of [/ask/i, /presence/i, /decide/i, /issue/i, /another person|two people/i]) expect(steps).toMatch(w)
  })

  it('every tour that needs an admin flag is an operator tour (80-R1): the hub and the lifecycle count the same series', () => {
    // TutorialHub.vue files a tour in the operator series by requireAdmin alone; 13-tours.spec.ts counts requireAdmin OR requireFlag
    const flagOnly = TOURS.filter((t) => t.requireFlag && !t.requireAdmin).map((t) => t.id)
    expect(flagOnly).toEqual([])
  })

  it('a regulated act is named by its words, never by its id', () => {
    for (const t of [regulatorVisitorTour, regulatorOfficialsTour]) expect(text(t)).not.toMatch(RAW_ACT)
    const words = text(regulatorVisitorTour) + text(regulatorOfficialsTour)
    expect(REGULATED_ACTIONS.filter((a) => words.toLowerCase().includes(a.label.toLowerCase())).length).toBeGreaterThan(0)
  })
})
