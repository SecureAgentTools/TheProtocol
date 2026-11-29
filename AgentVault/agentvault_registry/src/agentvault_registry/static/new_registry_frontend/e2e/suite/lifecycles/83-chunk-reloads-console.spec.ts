/**
 * A chunk of the console that cannot load reloads the console (§FESUITE, 2026-10-10; fe/batch-v0591 (1)). The quick-create
 * sheet loads on its own with every dashboard page (DashboardLayout's async component). Its chunk is failed once, as after
 * a deploy that removed it under a page opened before:
 *   - the console reloads itself for a fresh bundle, as the router always did for a view's chunk, and no error panel
 *     stays;
 *   - after the reload the page works: the sheet opens from My Agents.
 * Red on V0590 by design: the error boundary kept its panel ("Failed to fetch dynamically imported module") until the
 * person reloaded (V0590's deployed proof saw it through the suite's own interception).
 */
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { openRoute, settle } from '../support/ui'

test('a_component_chunk_that_cannot_load_reloads_the_console', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'chunkheal')
  await createAgentApi(api, dev, 'chunk-heal')
  await seedSession(context, dev.token)
  // the chunk is failed on purpose, once: the browser and the boundary say so, and the page is not at fault
  capture.allowConsole(/Failed to fetch dynamically imported module|Error caught by boundary|^Failed to load resource: net::ERR_FAILED$/,
    'this lifecycle fails the quick-create sheet\'s chunk once on purpose (Chromium logs the aborted resource too)')
  let asked = 0
  await page.route(/\/assets\/QuickAgentModal-[^/]+\.js$/, (route) => (asked++ === 0 ? route.abort('failed') : route.fallback()))
  let loads = 0
  page.on('load', () => { loads += 1 })
  const panel = page.locator('[data-testid="error-boundary"]')

  await steps.run('the-console-reloads-itself-instead-of-its-error-panel', 'ui:developer', async () => {
    // the reload may cut openRoute's own waits short; what follows waits for the reloaded console
    await openRoute(page, '/mission-control').catch(() => '')
    await expect.poll(() => asked, { timeout: 20_000, message: 'the sheet\'s chunk was asked for' }).toBeGreaterThan(0)
    await expect.poll(() => loads, { timeout: 30_000, message: 'the console reloaded itself' }).toBeGreaterThanOrEqual(2)
    await page.waitForFunction(() => { const app = document.querySelector('#app'); return !!app && app.children.length > 0 },
      undefined, { timeout: 30_000 })
    await settle(page)
    expect(await panel.count(), 'no error panel after the reload').toBe(0)
    return `the sheet's chunk failed once (${asked} ask(s)); the console reloaded (${loads} loads) and shows no error panel`
  })

  await steps.run('after-the-reload-the-sheet-opens', 'ui:developer', async () => {
    await openRoute(page, '/my-agents')
    await page.locator('button.fleet-deploy-btn').filter({ hasText: /deploy agent/i }).first().click()
    await expect(page.locator('.qa-scrim[role="dialog"]'), 'the quick-create sheet opens').toBeVisible({ timeout: 20_000 })
    return 'the quick-create sheet opened from My Agents'
  })
  await settle(page)
})
