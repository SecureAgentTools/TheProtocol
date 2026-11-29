/**
 * The status page, the backer page and the Invitations panel say a failed read failed (§FESUITE, 2026-10-05;
 * agentvault2-09, the V0577 batch).
 *
 * Only the page's own read is answered 502 in the browser (marked injected). The claims V0576 drew over a failed read:
 *  - /status: "Nothing probed yet." in both component groups, under a header that said the rail did not answer;
 *  - /become-a-backer: "No agents — create one first" in the receiving-agent picker, with a link to create one;
 *  - Settings, Invitations (an invite-gated registry, an admin): "No invite codes yet." under "Could not load invite codes.".
 * A claim's absence is counted once, after the notice's bounded wait (never a retrying toHaveCount(0)). A registry that
 * shows no purchase form, or is not invite-gated, or a run with no admin, reads NOT MEASURED with its reason.
 * Red on V0576 by design; green on fe/status-groups-read 00dbb76d, fe/backer-agents-read 9d6ab0ff and
 * fe/invitations-read eaf70d00.
 */
import type { Locator, Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { routeLocalBuild } from '../support/target'
import { createAgentApi, registerDeveloper, seedSession, seedVault, seedActiveAgent } from '../support/accounts'
import { BASE_URL, adminCredentials, deployedConsoleAtLeast } from '../support/env'
import { NotMeasuredHere } from '../support/steps'
import { currentRoute, hashTo, openRoute, settle } from '../support/ui'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** a notice appears once the read and the client's one GET retry (2 s later) failed */
const NOTICE_MS = 12_000

/** Answer only the GETs `pattern` names 502 (marked as injected) until the returned function lets them through. */
async function failReads(page: Page, pattern: RegExp): Promise<() => Promise<void>> {
  const origin = new URL(BASE_URL).origin
  const handler = async (route: Route) => {
    const req = route.request()
    const u = new URL(req.url())
    if (req.method() === 'GET' && u.origin === origin && pattern.test(u.pathname)) {
      return route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
    }
    return route.fallback()
  }
  await page.route('**/api/v1/**', handler)
  return async () => { await page.unroute('**/api/v1/**', handler) }
}

/** Wait (bounded) for the first notice; the assertions below read what the page drew meanwhile. */
async function noticeOrTimeout(notice: Locator): Promise<void> {
  await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
}

/** A fresh page on a quiet route: nothing the next page reads has answered yet in this document. */
async function freshQuietPage(page: Page, route = '/contact'): Promise<void> {
  await openRoute(page, route)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settle(page)
}

test('public_and_settings_reads_v0577', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(8 * 60_000)
  capture.allowConsole(/status of 502|status code 502|Bad Gateway|failed to load agents/, 'this lifecycle answers some reads 502 on purpose')

  await steps.check('status-groups-read-failed', 'ui:public', async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, /^\/api\/v1\/public\/status$/)
    const error = page.locator('[data-testid="status-error"]')
    try {
      await hashTo(page, '/status')
      await noticeOrTimeout(error)
      expect(await page.getByText('Nothing probed yet.').count(), 'no "Nothing probed yet." over a failed status read (V0576 drew it in both groups)').toBe(0)
      await expect(error, 'the header says the status rail did not answer').toBeVisible()
    } finally {
      await letThrough()
    }
    // the page reads again on its own poll (45 s) or a visit: a reload reads it now
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('[data-testid="status-summary"]'), 'once the read answers, the summary counts what it read')
      .toContainText(/components responding/, { timeout: 20_000 })
    return 'no "Nothing probed yet." over a failed status read; the next read drew the summary'
  })

  const dev = await registerDeveloper(api, 'v0577reads')
  const agent = await createAgentApi(api, dev, 'v0577-backer')
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [agent])
  await seedActiveAgent(context, agent.did)

  // the receiving-agent picker sits in the purchase form, which a registry without the fiat lane does not show
  await freshQuietPage(page)
  await hashTo(page, '/become-a-backer')
  const formShown = await page.locator('.bav-field select').first().waitFor({ state: 'visible', timeout: 15_000 }).then(() => true, () => false)
  if (!formShown) {
    steps.notMeasured('backer-agents-read-failed', 'ui:developer', 'this registry shows no purchase form on /become-a-backer (the fiat lane is off): no agent picker to read')
  } else {
    await steps.check('backer-agents-read-failed', 'ui:developer', async () => {
      await freshQuietPage(page)
      const letThrough = await failReads(page, /^\/api\/v1\/developers\/me\/agents$/)
      const notice = page.locator('[data-testid="bav-agents-failed"]')
      try {
        await hashTo(page, '/become-a-backer')
        await noticeOrTimeout(notice)
        expect(await page.getByText(/No agents — create one first/).count(), 'no "No agents — create one first" over a failed agent read (V0576 drew it)').toBe(0)
        await expect(notice, 'the picker says the agents could not be read').toBeVisible()
      } finally {
        await letThrough()
      }
      await notice.locator('[data-testid="read-failed-retry"]').click()
      await expect(notice, 'Try again read the agents').toHaveCount(0, { timeout: 20_000 })
      await expect(page.locator(`.bav-field select option[value="${agent.did}"]`), 'and the picker lists the agent it read')
        .toHaveCount(1, { timeout: 15_000 })
      expect(await page.getByText(/No agents — create one first/).count(), 'still no "No agents" once the agents answered').toBe(0)
      return 'no "No agents" over a failed agent read; Try again read the agents'
    })
  }

  // the Invitations tab: an admin with the right to list invite codes. A console before V0595 shows the tab only where
  // registration needs a code; V0595 shows it to every admin (an open registry's panel says what a code is worth there)
  const reg = await api.json('GET', '/api/v1/auth/registration-config')
  const admin = adminCredentials()
  const inviteGated = reg.body?.beta_invite_required === true
  if (!admin) {
    steps.notMeasured('invitations-read-failed', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
  } else {
    // the shared frame admin: logged in over the API, never signed out; one document, no reload (the legal re-consent
    // modal meets the shared admin on each new document)
    const token = await api.login(admin.email, admin.password)
    const admPage = await context.browser()!.newContext().then((c) => c.newPage())
    await routeLocalBuild(admPage.context())   // a context of its own serves the build under test too
    await seedSession(admPage.context(), token)
    await steps.check('invitations-read-failed', 'ui:admin', async () => {
      await openRoute(admPage, '/api-keys')
      if (!inviteGated) {
        // an open registry: V0595 shows the tab there too; a console before it did not (looked for in this document,
        // while the reads still answer)
        await hashTo(admPage, '/settings')
        const tab = await admPage.locator('.st-tab-bar .st-tab').filter({ hasText: /invitations/i }).first()
          .waitFor({ state: 'visible', timeout: 15_000 }).then(() => true, () => false)
        if (!tab && deployedConsoleAtLeast(595)) throw new Error('registration is open here and this console (V0595 or later, as deployed) shows no Invitations tab: V0595 shows it to every admin')
        if (!tab) return new NotMeasuredHere('this registry is not invite-gated and this console shows no Invitations tab there (a console before V0595)')
      }
      const letThrough = await failReads(admPage, /^\/api\/v1\/admin\/invite-codes$/)
      try {
        await hashTo(admPage, '/settings?tab=invitations')
        const at = await currentRoute(admPage)
        if (!at.startsWith('/settings')) throw new Error(`the console showed ${at} for /settings`)
        await noticeOrTimeout(admPage.locator('.iv-banner--err'))
        expect(await admPage.getByText('No invite codes yet.').count(), 'no "No invite codes yet." under the failure banner (V0576 drew it)').toBe(0)
        await expect(admPage.locator('.iv-banner--err'), 'the banner says the codes could not be loaded').toBeVisible()
      } finally {
        await letThrough()
      }
      return 'no "No invite codes yet." under a failed read; the banner says why'
    })
    await admPage.context().close()
  }

  steps.assertChecks()
})
