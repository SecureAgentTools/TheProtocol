/**
 * The console suite page, read (§MCPTEST30 V0555, agentvault2-09; the request 2026-10-03 "make sure to make the frontend suite
 * runs also visible"): the frame admin opens the console suite's history and reads it the way a person checks the suite:
 * the history count against the API's, the newest run's lifecycles and steps against the run's own record (every step on
 * the page once, under its lifecycle and screen; the failed lifecycles open), each filter's number against the rows it
 * leaves, and the page at a phone's width. Read only: nothing is recorded, started or changed. A frame whose image has no
 * console-suite history (before V0555) reads NOT MEASURED, and so does an empty history. Drafted by agentvault2-09,
 * taken into the suite by agentvault2-45: the count read as whole numbers (a total of 1 is not "in" a cap of 120), a
 * history read that answers anything but 200 or 404 is a failure (never an "empty history"), and axe on the page at both
 * widths.
 */
import { test, expect } from '../support/fixtures'
import { seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { currentRoute, openRoute, settle } from '../support/ui'
import { widerThanTheScreenSettled } from '../support/pages'

const LATER = ['history-count-matches', 'the-newest-run-reads-whole', 'the-filters-count-what-they-leave', 'the-two-histories-link-each-other',
  'nothing-wider-than-a-phone']

test('console_suite_page_reads_a_run', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(6 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('console-suite-page', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const list = await api.json('GET', '/api/v1/admin/console-suite/runs?limit=120', { token })
  if (list.status === 404) {
    for (const n of ['console-suite-page-opens', ...LATER]) {
      steps.notMeasured(n, 'ui:admin', "this frame's image has no console-suite history (V0555 and later)")
    }
    return
  }
  // a refusal or a failure is not an empty history: say what the read answered
  if (list.status !== 200) throw new Error(`the history read answered ${list.status}`)
  const runs: any[] = Array.isArray(list.body?.runs) ? list.body.runs : []

  await steps.run('console-suite-page-opens', 'ui:admin', async () => {
    await openRoute(page, '/admin/console-suite')
    await expect(page.locator('[data-testid="cs-runs"], [data-testid="cs-empty"]').first()).toBeVisible({ timeout: 60_000 })
    await a11y(page, 'admin-console-suite')
    return runs.length ? `${runs.length} run(s) in the history (${list.body.total} of ${list.body.cap})` : 'the history is empty'
  })
  if (!runs.length) {
    for (const n of LATER) steps.notMeasured(n, 'ui:admin', 'the console suite holds no run on this frame')
    return
  }

  await steps.check('history-count-matches', 'ui:admin', async () => {
    const shown = (await page.locator('[data-testid="cs-history-count"]').innerText()).trim()
    // whole numbers, not substrings: "120 of 120" contains the text "1" but does not say a total of 1
    const numbers = (shown.replace(/[.,\u00a0\u202f](?=\d{3}\b)/g, '').match(/\d+/g) || []).map(Number)
    expect(numbers, 'the count names the API total').toContain(Number(list.body.total))
    expect(numbers, 'the count names the cap').toContain(Number(list.body.cap))
    await expect(page.locator('[data-testid="cs-run-row"]')).toHaveCount(runs.length)
    return shown
  })

  await steps.check('the-newest-run-reads-whole', 'ui:admin', async () => {
    const first = runs[0]
    const run = (await api.json('GET', `/api/v1/admin/console-suite/runs/${encodeURIComponent(first.run_id)}`, { token })).body
    const detail = page.locator(`[data-testid="cs-run-detail"][data-run="${first.run_id}"]`)
    await expect(detail.locator('[data-testid="cs-lifecycles"]')).toBeVisible({ timeout: 30_000 })
    const want = new Set<string>((run.lifecycles || []).map((l: any) => `${l.lifecycle}|${l.project || 'desktop'}`))
    const shownLc = await detail.locator('[data-testid="cs-lifecycle"]').evaluateAll(
      (els) => els.map((e) => `${e.getAttribute('data-lifecycle')}|${e.getAttribute('data-project')}`))
    const missing = [...want].filter((k) => !shownLc.includes(k))
    expect(missing, 'every lifecycle the run recorded is on the page').toEqual([])
    // every step row the run recorded is on the page once (steps of a closed lifecycle are in the DOM, folded)
    const shownSteps = await detail.locator('[data-testid="cs-step"]').evaluateAll((els) => els.map((e) => e.getAttribute('data-step')))
    const wantSteps = (run.results || []).map((r: any) => String(r.tool))
    expect(shownSteps.length, 'one row per step').toBe(wantSteps.length)
    expect([...new Set(shownSteps)].sort(), 'the same steps').toEqual([...new Set(wantSteps)].sort())
    // a failed lifecycle is open
    const closedFailed = await detail.locator('[data-testid="cs-lifecycle"].is-failed:not([open])').count()
    expect(closedFailed, 'a failed lifecycle opens by itself').toBe(0)
    return `${shownLc.length} lifecycle(s), ${shownSteps.length} step(s) for run ${first.run_id}`
  })

  await steps.check('the-filters-count-what-they-leave', 'ui:admin', async () => {
    const said: string[] = []
    for (const f of ['whole', 'failed', 'all']) {
      const chip = page.locator(`[data-testid="cs-filter-${f}"]`)
      const n = Number(await chip.locator('.cs-filter-n').getAttribute('data-count'))
      await chip.click()
      await expect(chip).toHaveAttribute('aria-pressed', 'true')
      await expect.poll(async () => page.locator('[data-testid="cs-run-row"]').count(), { timeout: 15_000 }).toBe(n)
      said.push(`${f} ${n}`)
    }
    return said.join(', ')
  })

  // §FESUITE (agentvault2-09's ask, 2026-10-03: he looked for these runs in the MCP tester's history and missed this page):
  // each history links the other. An image whose link back opens the tester's page and not its History tab (before V0568)
  // reads NOT MEASURED here, never a failure.
  const back = page.locator('[data-testid="cs-to-mcp-tester"]')
  const href = (await back.getAttribute('href')) || ''
  if (!href.includes('tab=history')) {
    steps.notMeasured('the-two-histories-link-each-other', 'ui:admin',
      `this image's link back opens the tester's page, not its History tab (${href || 'no link'}; V0568 and later)`)
  } else {
    await steps.check('the-two-histories-link-each-other', 'ui:admin', async () => {
      await back.click()
      await expect.poll(() => currentRoute(page), { timeout: 15_000 }).toBe('/admin/mcp-tester')
      // the History tab is the open one: its card's link to this page is on screen
      const toSuite = page.locator('[data-testid="mcp-history-to-console-suite"]')
      await expect(toSuite).toBeVisible({ timeout: 30_000 })
      await toSuite.click()
      await expect.poll(() => currentRoute(page), { timeout: 15_000 }).toBe('/admin/console-suite')
      await expect(page.locator('[data-testid="cs-runs"], [data-testid="cs-empty"]').first()).toBeVisible({ timeout: 60_000 })
      return "this page opens the tester's History tab, and that tab links back here"
    })
  }

  await steps.check('nothing-wider-than-a-phone', 'ui:admin', async () => {
    await page.setViewportSize({ width: 393, height: 852 })
    await settle(page)
    // V0654 (at): read until the reflow is done (one read right after the resize failed once under the proof's load)
    const w = await widerThanTheScreenSettled(page, '[data-testid="cs-page"]')
    expect(w.over, 'no element wider than the phone').toEqual([])
    await a11y(page, 'admin-console-suite-phone')
    return 'nothing wider than 393 px'
  })
  steps.assertChecks()
})
