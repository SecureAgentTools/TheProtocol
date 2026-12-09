// V0680 80-TC: the two governed-code tours. Every anchor a step names (each of its fallbacks) is a data-tour on their pages; every page
// the visitor's tour opens is public (a route behind a sign-in would send a visitor to the login page, outside the layout the tour
// lives in) and the member's needs a sign-in; the seven steps are anchored on the page's own explainer; each page suggests its tour;
// every tour a step names is named by its title; the governance tour names this one.
import { describe, expect, it } from 'vitest'
import { codeChangesBacklogTour, codeChangesTour } from './codeChanges.tour'
import { governanceTour } from './governance.tour'
import { getTour, TOURS } from '../tourRegistry'
import { stepWords } from '@/services/codeChanges/flow'
import router from '@/router/index.ts?raw'
import overlay from '../GuidedTour.vue?raw'
import icons from '@/components/Icon.vue?raw'
import en from '@/i18n/locales/en.json'
import listView from '@/views/CodeChanges.vue?raw'
import newView from '@/views/CodeChangeNew.vue?raw'
import trackView from '@/views/ContributorTrack.vue?raw'
import backlogView from '@/views/Backlog.vue?raw'
import tabs from '@/components/codeChanges/CodeChangesTabs.vue?raw'
import stepper from '@/components/codeChanges/ChangeStepper.vue?raw'

const STEP_KEYS = stepWords((_k: string, f?: string) => f || '').map((w) => w.key as string)
const sources = {
  visitor: [listView, newView, trackView, tabs].join('\n'),
  member: [backlogView, tabs].join('\n'),
}
const tours = { visitor: codeChangesTour, member: codeChangesBacklogTour }
const anchors = (t: { steps: { anchor?: string }[] }) => t.steps.flatMap((s) => (s.anchor || '').split(',').map((x) => x.trim()).filter(Boolean))
const tagged = (src: string, a: string) => src.includes(`data-tour="${a}"`)
/** The explainer's anchors are `cc-step-<key>`, set on each step of ChangeStepper while it explains. */
const isStepAnchor = (a: string) => a.startsWith('cc-step-') && STEP_KEYS.includes(a.slice('cc-step-'.length))

function routeMeta(path: string): string {
  const child = path.replace(/^\//, '').split('?')[0]
  const i = router.indexOf(`path: '${child}',`)
  expect(i, `a route for ${path}`).toBeGreaterThan(-1)
  const meta = /meta: \{[^}]*\}/.exec(router.slice(i, i + 600))
  expect(meta, `the meta of ${path}`).toBeTruthy()
  return meta![0]
}

describe('the governed-code tours', () => {
  for (const [who, tour] of Object.entries(tours)) {
    it(`${tour.id}: every anchor is a data-tour on its pages`, () => {
      const all = anchors(tour)
      expect(all.length).toBeGreaterThan(who === 'visitor' ? 15 : 3)          // a loop over nothing passes
      for (const a of all) expect(tagged(sources[who as keyof typeof sources], a) || isStepAnchor(a), a).toBe(true)
    })

    it(`${tour.id}: it is registered, and its first step opens its page`, () => {
      expect(getTour(tour.id)).toBe(tour)
      expect(tour.steps[0].route).toBe(who === 'visitor' ? '/code-changes' : '/code-changes/backlog')
    })

    it(`${tour.id}: every tour a step names is named by its title`, () => {
      const titles = new Set(TOURS.map((t) => t.title))
      const named = tour.steps.flatMap((s) => [...s.body.matchAll(/\*\*([^*]+)\*\* tour/g)].map((m) => m[1]))
      expect(named.length).toBeGreaterThan(0)
      for (const n of named) expect(titles.has(n), n).toBe(true)
    })

    it(`${tour.id}: its icon is in the console's own icon map`, () => {
      expect(icons).toContain(`'${tour.icon}'`)
    })
  }

  it('the visitor\'s tour opens public pages only, and never the Backlog', () => {
    const routes = [...new Set(codeChangesTour.steps.map((s) => s.route).filter(Boolean) as string[])]
    expect(routes).toEqual(['/code-changes', '/code-changes/new', '/code-changes/track'])
    for (const r of routes) expect(routeMeta(r), r).toMatch(/requiresAuth: false/)
  })

  it('the member\'s tour is the Backlog, which needs a sign-in', () => {
    const routes = [...new Set(codeChangesBacklogTour.steps.map((s) => s.route).filter(Boolean) as string[])]
    expect(routes).toEqual(['/code-changes/backlog'])
    expect(routeMeta('/code-changes/backlog')).toMatch(/requiresAuth: true/)
    // the gate a person meets before the account is linked, and the list once it is: both optional, so either page state passes
    for (const id of ['link', 'scopes', 'items']) expect(codeChangesBacklogTour.steps.find((s) => s.id === id)?.optional, id).toBe(true)
  })

  it('the seven steps are taught on the page\'s own explainer, which shows them with no change at all', () => {
    expect(stepper).toContain(':data-tour="explain ? `cc-step-${s.key}` : undefined"')
    expect(listView).toMatch(/<ChangeStepper :steps="explain" explain \/>/)
    const taught = codeChangesTour.steps.map((s) => (s.anchor || '').split(',')[0]).filter(isStepAnchor).map((a) => a.slice(8))
    expect(taught).toEqual(['propose', 'checks', 'review', 'ballot', 'veto'])
    for (const k of ['merge', 'release']) expect(STEP_KEYS).toContain(k)                 // taught with the veto window, in one step
  })

  it('a note shown only in some states is an optional step', () => {
    for (const id of ['governed', 'passport', 'signin']) expect(codeChangesTour.steps.find((s) => s.id === id)?.optional, id).toBe(true)
    expect(listView).toContain('<GovernedElsewhere v-if="authorityView_.readOnly" :view="authorityView_" data-tour="cc-governed" />')
  })

  it('the code-changes page links the roadmap, and the label is in en.json', () => {
    expect(listView).toContain('<RouterLink to="/roadmap" class="ccl-btn" data-testid="ccl-roadmap" data-tour="cc-roadmap">')
    expect((en as any).codeChanges.roadmapLink).toBe('The roadmap')
    const top = router.indexOf(`path: '/roadmap',`)                              // a top-level route, outside DashboardLayout
    expect(top).toBeGreaterThan(-1)
    expect(/meta: \{[^}]*\}/.exec(router.slice(top, top + 400))?.[0]).toMatch(/requiresAuth: false/)
    for (const t of Object.values(tours)) for (const s of t.steps) expect(s.route, s.id).not.toBe('/roadmap')   // outside the layout
  })

  it('each page suggests its tour: the Backlog its member tour, the other code-changes pages the visitor\'s', () => {
    expect(overlay).toContain(`if (p === '/code-changes/backlog') return 'code-changes-backlog'`)
    expect(overlay).toContain(`if (p === '/code-changes' || p.startsWith('/code-changes/')) return 'code-changes'`)
    expect(overlay.indexOf(`return 'code-changes-backlog'`)).toBeLessThan(overlay.indexOf(`return 'code-changes'\n`))
  })

  it('the governance tour names this one by its title', () => {
    const outro = governanceTour.steps.find((s) => s.id === 'outro')
    expect(outro?.body).toContain(`the **${codeChangesTour.title}** tour`)
  })
})
