// V0680 80-TN: two member tours a visitor can take, migrating a system and TheProtocol Proxy. Every anchor a step names
// (each of its fallbacks) is a data-tour on their pages, every page a step opens is public (a route behind a sign-in
// would send a visitor to the login page, outside the layout the tour lives in), and each page suggests its tour.
import { describe, expect, it } from 'vitest'
import { migrateTour } from './migrate.tour'
import { proxyTour } from './proxy.tour'
import { getTour } from '../tourRegistry'
import router from '@/router/index.ts?raw'
import hub from '@/views/Tutorials/TutorialHub.vue?raw'
import overlay from '../GuidedTour.vue?raw'
import migrateView from '@/views/MigrateView.vue?raw'
import migrateBuilder from '@/views/MigrateBuilderView.vue?raw'
import migrateRuns from '@/views/MigrateRunsView.vue?raw'
import migrateReport from '@/views/MigrateReportView.vue?raw'
import migrateTabs from '@/components/migrate/MigrateTabs.vue?raw'
import proxyView from '@/views/ProxyView.vue?raw'
import proxyBuilder from '@/views/ProxyBuilderView.vue?raw'
import proxyTabs from '@/components/proxy/ProxyTabs.vue?raw'

const sources = {
  migrate: [migrateView, migrateBuilder, migrateRuns, migrateReport, migrateTabs].join('\n'),
  proxy: [proxyView, proxyBuilder, proxyTabs].join('\n'),
}
const tours = { migrate: migrateTour, proxy: proxyTour }
const anchors = (t: { steps: { anchor?: string }[] }) => t.steps.flatMap((s) => (s.anchor || '').split(',').map((x) => x.trim()).filter(Boolean))
const tagged = (src: string, a: string) => src.includes(`data-tour="${a}"`) || new RegExp(`:data-tour="[^"]*'${a}'`).test(src)

/** The meta of the route a path resolves to, read from the router's source: `path: '<child>'` and its meta line. */
function routeMeta(path: string): string {
  const child = path.replace(/^\//, '').split('?')[0]
  const i = router.indexOf(`path: '${child}',`)
  expect(i, `a route for ${path}`).toBeGreaterThan(-1)
  const meta = /meta: \{[^}]*\}/.exec(router.slice(i, i + 600))
  expect(meta, `the meta of ${path}`).toBeTruthy()
  return meta![0]
}

describe('the migrate and proxy tours', () => {
  for (const [name, tour] of Object.entries(tours)) {
    it(`${name}: every anchor is a data-tour on its pages`, () => {
      const all = anchors(tour)
      expect(all.length).toBeGreaterThan(9)                                       // a loop over nothing passes
      for (const a of all) expect(tagged(sources[name as keyof typeof sources], a), a).toBe(true)
    })

    it(`${name}: every page a step opens is open without a sign-in`, () => {
      const routes = [...new Set(tour.steps.map((s) => s.route).filter(Boolean) as string[])]
      expect(routes.length).toBeGreaterThan(1)                                    // proxy opens two pages, migrate four
      for (const r of routes) expect(routeMeta(r), r).toMatch(/requiresAuth: false/)
    })

    it(`${name}: it is registered, and its first step opens its page`, () => {
      expect(getTour(tour.id)).toBe(tour)
      expect(tour.steps[0].route).toBe(`/${name}`)
    })
  }

  it('migrate: offered only where the template library is on, read as closed while unknown', () => {
    expect(migrateTour.requiresRegistryFlag).toBe('workflow_templates_enabled')
    expect(routeMeta('/migrate')).toContain(`requiresRegistryFlag: 'workflow_templates_enabled'`)
    expect(hub).toMatch(/workflow_templates_enabled: false/)
    // it visits the builder, My migrations and the report reader
    expect(migrateTour.steps.map((s) => s.route).filter(Boolean)).toEqual(
      expect.arrayContaining(['/migrate', '/migrate/new', '/migrate/runs', '/migrate/report']))
  })

  it('proxy: My proxies is taught on its tab, never opened (it needs a sign-in)', () => {
    expect(routeMeta('/proxy/mine')).toMatch(/requiresAuth: true/)
    for (const s of proxyTour.steps) expect(s.route, s.id).not.toBe('/proxy/mine')
    const mine = proxyTour.steps.find((s) => s.id === 'mine')
    expect(mine?.anchor).toBe('proxy-tab-mine')
    expect(proxyTabs).toContain(`:data-tour="x.name === 'proxy-mine' ? 'proxy-tab-mine' : undefined"`)
  })

  it('each page suggests its tour to a visitor; the report reader, open where the library is off, suggests none', () => {
    expect(overlay).toContain(`if ((p === '/migrate' || p.startsWith('/migrate/')) && !p.startsWith('/migrate/report')) return 'migrate'`)
    expect(overlay).toContain(`if (p === '/proxy' || p.startsWith('/proxy/')) return 'proxy'`)
    expect(routeMeta('/migrate/report')).not.toContain('requiresRegistryFlag')
  })
})
