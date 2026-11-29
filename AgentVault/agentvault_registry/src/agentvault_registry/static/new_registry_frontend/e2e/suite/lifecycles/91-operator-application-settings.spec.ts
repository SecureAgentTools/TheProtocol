/**
 * The operator application's configuration step (§FESUITE V0595, the request 2026-10-11: "we need env setup in the
 * application forms ... the env flips that are frame exclusive should be still displayed for operators but greyed out
 * and not chooseable"). A visitor on a frame's operator page:
 *   - sees what an operator runs, every setting starting as this frame runs it, and a frame-exclusive one shown with the
 *     frame's value and its reason, its options not choosable;
 *   - changes one operator setting (the guild) and applies: the application carries that one choice and nothing else
 *     (an unchanged setting is left out so the operator inherits it);
 *   - the frame admin's review lists the choice in the catalog's words.
 * The application is the suite's own, made with a throwaway address, and rejected at the end (the rail has no delete).
 * NOT MEASURED on a cloud operator (an operator is applied for on its frame) and where the catalog does not answer (a
 * registry before V0595).
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { MAIL_DOMAIN, ledger, seedSession } from '../support/accounts'
import { adminCredentials, uniqueName } from '../support/env'
import { openRoute, settle } from '../support/ui'

const CHOSEN = 'guild'           // an operator-scope yes/no setting with no pair
const LOCKED = 'staking_rewards' // a frame-exclusive one: shown, greyed, not choosable

/** The switchboard folds its groups (the first starts open): open the one a setting sits in. */
async function showSetting(page: Page, key: string, group: string): Promise<void> {
  if (await page.locator(`[data-testid="fc-feature-${key}"]`).count()) return
  const head = page.locator(`[data-testid="fc-switch-group-${group}"]`)
  await expect(head, `the switchboard's ${group} group`).toBeVisible({ timeout: 15_000 })
  if ((await head.getAttribute('aria-expanded')) !== 'true') await head.click()
  await expect(page.locator(`[data-testid="fc-feature-${key}"]`), `the ${key} setting`).toBeVisible({ timeout: 10_000 })
}

test('operator_application_carries_the_settings_chosen', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('operator-application-settings', 'ui:public', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const cat = await api.json('GET', '/api/v1/public/env-catalog')
  if (cat.status !== 200 || !Array.isArray(cat.body?.entries)) {
    steps.notMeasured('operator-application-settings', 'ui:public', `this registry answers no configuration catalog (${cat.status}): a registry before V0595`)
    test.skip(true, 'no catalog')
  }
  if (cat.body.role !== 'frame') {
    steps.notMeasured('operator-application-settings', 'ui:public', 'a cloud operator: an operator is applied for on its frame, and its page shows no configuration step')
    test.skip(true, 'not a frame')
  }
  const entry = (k: string) => (cat.body.entries as any[]).find((e) => e.key === k)
  const chosen = entry(CHOSEN)
  const locked = entry(LOCKED)
  if (!chosen || chosen.scope !== 'operator' || !locked || locked.scope !== 'frame') {
    throw new Error(`the catalog no longer holds ${CHOSEN} as an operator setting and ${LOCKED} as the frame's: this lifecycle names them`)
  }
  const frameHas = String(chosen.current ?? chosen.default)
  const pick = (chosen.options as string[]).find((o) => o !== frameHas) as string
  const name = uniqueName('opapp')
  const email = `${name}@${MAIL_DOMAIN}`
  let appId = ''

  try {
    await steps.run('the-form-shows-what-the-operator-runs', 'ui:public', async () => {
      await openRoute(page, '/operator?tab=cloud')
      const step = page.locator('[data-testid="op-env"]')
      await expect(step, 'the configuration step of the application').toBeVisible({ timeout: 20_000 })
      await expect(page.locator('[data-testid="op-env-count"]'), 'nothing changed yet').toHaveText(/as this frame runs it/i)
      await step.locator('summary').click()
      await showSetting(page, LOCKED, String(locked.group))
      const lockedNote = page.locator(`[data-testid="fc-feature-${LOCKED}-locked"]`)
      await expect(lockedNote, 'the frame-exclusive setting says it is the frame\'s').toBeVisible({ timeout: 15_000 })
      const lockedOpts = page.locator(`button[data-testid^="fc-feature-${LOCKED}-"]`)
      const n = await lockedOpts.count()
      expect(n, 'its options are shown').toBeGreaterThan(0)
      for (let i = 0; i < n; i++) await expect(lockedOpts.nth(i), 'and none can be chosen').toBeDisabled()
      const frameValue = String(locked.current ?? locked.default)
      return `the step starts as this frame runs it; ${LOCKED} shown at "${frameValue}", ${n} option(s) greyed`
    })

    await steps.run('one-setting-changed-and-applied', 'ui:public', async () => {
      await showSetting(page, CHOSEN, String(chosen.group))
      await page.locator(`[data-testid="fc-feature-${CHOSEN}-${pick}"]`).click()
      await expect(page.locator('[data-testid="op-env-count"]'), 'the step counts the change').toHaveText(/1 changed/i)
      await page.locator('#op-app-name').fill(name)
      await page.locator('#op-app-email').fill(email)
      await page.locator('.op-form-accept input[type="checkbox"]').check()
      const sent = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/v1\/operator-applications$/.test(new URL(r.url()).pathname))
      await page.locator('.op-form-actions button[type="submit"]').click()
      const body = (await sent).postDataJSON()
      expect(body?.env_choices, 'the application carries the one choice and nothing it did not change').toEqual({ [CHOSEN]: pick })
      await expect(page.locator('.op-form-msg--ok'), 'the page says the application went').toBeVisible({ timeout: 20_000 })
      ledger('operator_application', { name, email, env_choices: { [CHOSEN]: pick } })
      return `applied with ${CHOSEN}: ${frameHas} -> ${pick} (env_choices sent: one key)`
    })

    await steps.run('the-admin-review-lists-the-choice', 'ui:admin', async () => {
      const token = await api.login(admin!.email, admin!.password)
      const list = await api.json('GET', '/api/v1/admin/operator-applications?status=pending', { token })
      const rows: any[] = Array.isArray(list.body) ? list.body : (list.body?.applications || list.body?.items || [])
      const mine = rows.find((r) => r.email === email)
      if (!mine) throw new Error(`the application is not in the admin's pending list (${list.status}, ${rows.length} rows)`)
      appId = String(mine.id)
      expect(mine.env_choices, 'the registry stored the choice').toEqual({ [CHOSEN]: pick })
      await seedSession(context, token)
      // the page still holds the public application form: a hash-only change is a same-document navigation, the
      // seeded session's init script never runs and the console's stores keep no token (fes-20261011T110213Z-3f70 met
      // the sign-in page). A blank document first makes the next open a real load.
      await page.goto('about:blank')
      await openRoute(page, '/operator-management')
      const cell = page.locator(`[data-testid="opm-env-${appId}"]`)
      await expect(cell, 'the review shows the application\'s settings').toBeVisible({ timeout: 20_000 })
      await expect(cell).toContainText(new RegExp(`Settings chosen.*${pick}`, 'i'))
      return `stored and shown to the reviewer: ${(await cell.innerText()).trim()}`
    })
  } finally {
    // the suite's own application: rejected (the rail has no delete), found by its throwaway address if the steps
    // stopped before they read its id
    try {
      const token = await api.login(admin!.email, admin!.password)
      if (!appId) {
        const list = await api.json('GET', '/api/v1/admin/operator-applications?status=pending', { token })
        const rows: any[] = Array.isArray(list.body) ? list.body : (list.body?.applications || list.body?.items || [])
        appId = String(rows.find((r) => r.email === email)?.id || '')
      }
      if (appId) await api.json('POST', `/api/v1/admin/operator-applications/${appId}/reject`, { token, body: { notes: 'the console lifecycle suite\'s own application' } })
    } catch { /* the sweep's ledger names it */ }
  }
  await settle(page)
})
