/**
 * §FESUITE views (agentvault2-09, 2026-10-06; the request "do the admin and member ones ... do it efficiently"): the admin
 * views no lifecycle and no unit test drove until now (the census: view_tests_census.py in the session scratchpad).
 * Each opens as the shared frame admin (logged in over the API, never signed out) and shows what its OWN read answered
 * (support/ownReads.ts): the broadcasts, the eval suites, the reactors, the release channel, the API tester's endpoint
 * groups, the Command Center's targets, the federation test's stack, the settlement peers and the IRONHAND identities.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { driveViews, onScreen, type ViewRow } from '../support/ownReads'
import { nameShownAsWritten } from '../support/shownNames'

const list = (b: any, key: string): any[] => (Array.isArray(b) ? b : Array.isArray(b?.[key]) ? b[key] : [])

const ROWS: ViewRow[] = [
  { name: 'broadcasts', route: '/admin/broadcasts', read: /^\/api\/v1\/admin\/broadcasts$/,
    pick: (b) => list(b, 'broadcasts')[0]?.title },
  { name: 'evals', route: '/admin/evals', read: /^\/api\/v1\/admin\/evals\/suites$/,
    pick: (b) => list(b, 'suites')[0]?.name, empty: 'No suites yet' },
  { name: 'reactors', route: '/admin/reactors', read: /^\/api\/v1\/admin\/reactor\/status$/,
    pick: (b) => list(b, 'reactors')[0]?.name },
  { name: 'release-channel', route: '/admin/release-channel', read: /^\/api\/v1\/admin\/release-channel\/status$/,
    pick: (b) => b?.channel_url },
  { name: 'api-tester', route: '/api-tester', read: /^\/api\/v1\/admin\/api-test\/endpoints$/,
    then: async (page: Page, body: any) => {
      // the groups open to endpoints that came from the read (each row shows the endpoint's path)
      const known = Object.values(body?.endpoints || {}).flat().map((e: any) => String(e?.path || '')).filter(Boolean)
      expect(known.length, 'the read named endpoints').toBeGreaterThan(0)
      await page.locator('.category-card').first().click()
      const text = await page.locator('.endpoints-section').first().innerText({ timeout: 15_000 })
      const hit = known.find((d) => text.includes(d))
      expect(hit, "the first group lists an endpoint from the tester's own read").toBeTruthy()
      return `the first group lists "${hit}" from GET /admin/api-test/endpoints`
    } },
  { name: 'command-center', route: '/command-center', read: /^\/api\/v1\/admin\/diagnostics\/targets$/,
    pick: (b) => list(b, 'targets')[0]?.display_name,
    then: async (page: Page, body: any) => {
      const n = list(body, 'targets').length
      await onScreen(page, new RegExp(`\\b${n} target\\(s\\) under watch`))
      return `"${n} target(s) under watch", the count its read answered`
    } },
  // the page reads its stack through the sandbox proxy path (…/sandbox/a/api/v1/stack-health) and shows the operators,
  // the sandbox ones when there are any (its own filter)
  { name: 'federation-test', route: '/federation-test', read: /\/stack-health$/,
    pick: (b) => {
      const ops = list(b, 'services').filter((s: any) => s?.group === 'operator')
      const sbx = ops.filter((o: any) => /sandbox|registry[- ]test/i.test(String(o?.name || '')))
      return (sbx.length ? sbx : ops)[0]?.name
    } },
  { name: 'settlements', route: '/settlements', read: /^\/api\/v1\/federation\/disputes\/peer-slash-config$/,
    then: async (page: Page, body: any) => {
      const peer = list(body, 'peers')[0]?.name
      expect(peer, 'the read named a peer').toBeTruthy()
      // the peers' auto-slash list opens on its own toggle
      await page.locator('[aria-controls="peer-auto-slash-list"]').first().click()
      await expect(page.locator('#peer-auto-slash-list')).toBeVisible({ timeout: 10_000 })
      await onScreen(page, peer)
      return `the peer list opens on its toggle and names "${peer}" from its own read`
    } },
  { name: 'ironhand', route: '/admin/ironhand', read: /^\/api\/v1\/admin\/ironhand\/identities$/,
    // the monitor shows an identity named by its DID under the DID's host part, so the first name the page carries as written is the pick
    pick: (b) => nameShownAsWritten(list(b, 'enrolled'), list(b, 'revoked')) },
]

test('admin_views_own_reads', async ({ page, context, steps, api }) => {
  test.setTimeout(10 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    for (const r of ROWS) steps.notMeasured(`${r.name}-reads`, 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    return
  }
  // the shared frame admin: logged in over the API, never signed out (a sign-out ends every session of the account)
  await seedSession(context, await api.login(admin.email, admin.password))
  await driveViews(page, steps, 'ui:admin', ROWS)
  steps.assertChecks()
})
