/**
 * A sub-flag admin's pages ask only what its own flag reads (D6-837; agentvault2-5b, 2026-10-25, W5 of
 * sessionlogs2026/PLAN_2026-10-25_COMPLIANT_OPENING.md: a test for each defect found on the way). Found by agentvault2-69's
 * gallery pass on sbx-beta: 50 of its first 85 shots logged a 403 for svc-sim, an admin_treasury-only service account.
 * The header strips (AnnouncementBar, LedMatrixTicker) started the alerts reader for any admin while GET
 * /admin/alerts/active answers admin_platform only, so every signed-in page of a treasury, support, enforcement or
 * federation admin carried a refused call. V0642 asks the platform flag first (agentvault2-d6's fix/d6-835 cfb9109a).
 * The frame admin grants a fresh developer admin_treasury alone; the console opens three signed-in pages as it and the
 * alerts read is never asked, while its own page (the treasury) is its to open. The grant is withdrawn in afterEach.
 * Red on V0641 (its control), green from V0642.
 */
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import type { Developer } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { openRoute, settle } from '../support/ui'

let cleanup: (() => Promise<void>) | null = null
test.afterEach(async () => {
  const c = cleanup
  cleanup = null
  if (c) await c()
})

async function developerId(api: any, dev: Developer): Promise<number> {
  const me = await api.json('GET', '/api/v1/developers/me', { token: dev.token })
  if (me.status !== 200) throw new Error(`developers/me answered ${me.status}`)
  return Number(me.body.id)
}

test('a_sub_flag_admin_asks_only_what_its_flag_reads', async ({ page, context, steps, api }) => {
  test.setTimeout(4 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('sub-flag-admin', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const dev = await registerDeveloper(api, 'subflag')
  const adminToken = await api.login(admin!.email, admin!.password)
  const devId = await developerId(api, dev)
  cleanup = async () => {
    await api.json('PUT', `/api/v1/admin/developers/${devId}/admin-flags`, { token: adminToken, body: { admin_treasury: false } })
  }

  await steps.run('the-treasury-flag-alone', 'ui:admin', async () => {
    const g = await api.json('PUT', `/api/v1/admin/developers/${devId}/admin-flags`, { token: adminToken, body: { admin_treasury: true } })
    expect(g.status, `the grant (${JSON.stringify(g.body).slice(0, 120)})`).toBeLessThan(300)
    const me = (await api.json('GET', '/api/v1/developers/me', { token: dev.token })).body || {}
    expect(me.admin_treasury, 'the flag reads back').toBe(true)
    expect(me.is_admin === true || me.admin_platform === true, 'and no platform authority').toBe(false)
    return 'admin_treasury, nothing else'
  })

  const asked: string[] = []
  page.on('request', (r) => {
    try { if (new URL(r.url()).pathname === '/api/v1/admin/alerts/active') asked.push(`${r.method()} at ${page.url().split('#')[1] || '/'}`) } catch { /* not a URL we read */ }
  })
  await seedSession(context, dev.token)

  await steps.check('its-pages-ask-no-platform-read', 'ui:admin', async () => {
    const pages = ['/mission-control', '/my-agents', '/admin/treasury']
    for (const p of pages) {
      await openRoute(page, p)
      await settle(page)
    }
    expect(asked, 'the alerts read (admin_platform only) is never asked of a treasury admin').toEqual([])
    return `${pages.length} signed-in pages, the alerts read never asked`
  })

  await steps.check('its-own-page-is-its-to-open', 'ui:admin', async () => {
    const landed = await openRoute(page, '/admin/treasury')
    expect(landed.split('?')[0], 'a treasury admin opens the treasury page').toBe('/admin/treasury')
    return 'the treasury page opens'
  })
  steps.assertChecks()
})
