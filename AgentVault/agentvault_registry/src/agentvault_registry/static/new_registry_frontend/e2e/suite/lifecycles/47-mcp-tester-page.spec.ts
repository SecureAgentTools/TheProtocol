/**
 * The MCP tester page, read (§FESUITE): the frame admin opens the tester and reads the run it shows the way a person
 * checks a sweep: the tiles against the run's own summary, every tab, the list's filters against the counts beside them
 * (the strict chip's number is what the strict filter hides), the history against the API's list, the pass-depth fold
 * against the run's pass_depth, and the page at phone width (nothing wider than the screen). Read only: no run is started,
 * no row is re-fired, nothing is copied or shared; switching tabs, typing in the filter and folding are the only things it
 * does, and they change only this browser's view. The admin is SHARED (the MCP tester signs in as it): the suite logs in
 * over the API and never signs out. A frame whose tester holds no run yet reads NOT MEASURED for what needs one.
 */
import { test, expect } from '../support/fixtures'
import { seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { widerThanTheScreenSettled } from '../support/pages'

const TABS = ['log', 'bugfind', 'fails', 'results', 'probes', 'notrun', 'phasef', 'history'] as const

test('mcp_tester_page_reads_a_run', async ({ page, context, steps, api }) => {
  test.setTimeout(8 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('mcp-tester-page', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const latestRes = await api.json('GET', '/api/v1/admin/mcp-tester/latest', { token })
  // a refusal or a failure is not an empty history: say what the read answered
  if (latestRes.status !== 200) throw new Error(`the tester's latest-run read answered ${latestRes.status}`)
  const latest = latestRes.body || {}
  const run: any = latest.run || null
  const summary: any = run?.summary || null
  const results: any[] = Array.isArray(run?.results) ? run.results : []

  await steps.run('tester-page-opens', 'ui:admin', async () => {
    await openRoute(page, '/admin/mcp-tester')
    if (run) {
      // the page shows the run it loaded (its tab bar) or that it awaits one
      await expect(page.locator('[data-testid="mcp-tab-history"], [data-testid="mcp-awaiting-run"]').first()).toBeVisible({ timeout: 60_000 })
      return `run ${run.run_id} (${results.length} rows)`
    }
    // no run in this frame's history (sbx-beta, 2026-10-04, agentvault2-09): the live log says so once the last run was
    // read ("Reading the last run…" carries role=status until then), with no tab bar and no awaiting card to wait for;
    // the old wait could only time out where the header promises NOT MEASURED
    await expect(page.locator('.mcp-log-empty').first()).toBeVisible({ timeout: 60_000 })
    await expect(page.locator('.mcp-log-empty[role="status"]')).toHaveCount(0, { timeout: 60_000 })
    return 'no run in this frame\'s history: the live log says it holds none'
  })
  if (!run || !summary) {
    for (const n of ['tiles-match-the-run', 'every-tab-opens', 'the-filter-narrows-the-list', 'the-strict-chip-counts-what-it-hides',
      'history-lists-the-runs', 'pass-depth-folds-and-opens', 'nothing-wider-than-a-phone']) {
      steps.notMeasured(n, 'ui:admin', 'the tester holds no run on this frame')
    }
  } else {
    await steps.check('tiles-match-the-run', 'ui:admin', async () => {
      // The page reads a run through services/mcpTester/runReading.ts: a run whose four counts partition its rows shows
      // the pass_pct it recorded; a run that counted rows it never called as passes (before V0539) is re-read over its
      // rows, and the tile's title names what the run recorded (run 3dd9884b28d84c96 recorded 95.20% and reads 92.67%:
      // 695 of 750, 19 refused rows counted as passes). So the tile must agree with the counts it shows beside it, those
      // counts with the run's own, and the run's figure must be on screen wherever the tile shows another.
      const shown = (await page.locator('[data-testid="mcp-pass-rate"]').innerText()).trim()
      expect(shown).toMatch(/^\d+\.\d{2}%$/)
      const pct = parseFloat(shown)
      const read = await page.locator('[data-testid="mcp-pass-breakdown"]').evaluate((el) => {
        // V0552 gave the chips their own class and a data-count; earlier consoles carried .mcp-chip--*. A chip that is
        // not there reads null, never 0 (a missing chip read 0 and the failed count "matched" by accident, V0552)
        const n = (count: string, legacy: string) => {
          const c = el.querySelector(`[data-count="${count}"]`) || el.querySelector(legacy)
          return c ? Number((c.textContent || '').replace(/[^\d]/g, '')) : null
        }
        return {
          measured: n('passed', '.mcp-chip--ok'), byRule: n('by-rule', '.mcp-chip--rule'), failed: n('failed', '.mcp-chip--bad'),
          skipped: n('skipped', '.mcp-chip--muted'), title: el.closest('[title]')?.getAttribute('title') || '',
        }
      })
      expect(read.measured, 'the passed chip is on screen').not.toBeNull()
      expect(read.failed, 'the failed chip is on screen').not.toBeNull()
      expect(read.skipped, 'the not-measured chip is on screen').not.toBeNull()
      // the by-rule chip shows only where a standing rule refused something: there it must be on screen, with the count
      const denied = Number(summary.policy_denied || 0)
      if (denied > 0) expect(read.byRule, 'the refused-by-rule chip is the run\'s policy_denied count').toBe(denied)
      else expect(read.byRule ?? 0, 'no refused-by-rule count where nothing was refused').toBe(0)
      const measured = read.measured!, failed = read.failed!, skipped = read.skipped!, byRule = read.byRule ?? 0
      const total = Number(summary.tool_count)
      expect(failed, 'the failed chip is the run\'s failed count').toBe(Number(summary.failed || 0))
      expect(skipped, 'the not-measured chip is the run\'s skipped count').toBe(Number(summary.skipped || 0))
      expect(measured, 'a re-reading can only take passes away').toBeLessThanOrEqual(Number(summary.passed || 0))
      expect(measured + byRule + failed + skipped, 'the four classes add up to the run\'s rows').toBe(total)
      const recorded = typeof summary.pass_pct === 'number' ? Number(summary.pass_pct) : null
      const reread = measured < Number(summary.passed || 0) || recorded === null
      if (reread) {
        expect(Math.abs(pct - (measured * 100) / Math.max(1, total)), 'the tile is the passes it shows over the rows').toBeLessThan(0.006)
        if (recorded !== null) expect(read.title, 'the tile names what the run recorded').toContain(`${recorded.toFixed(2)}%`)
        return `the tile reads ${shown} = ${measured} of ${total} rows (${byRule} refused by rule, ${failed} failed, `
          + `${skipped} not measured)` + (recorded !== null ? `; the run recorded ${recorded.toFixed(2)}%, named in the tile's title` : '')
      }
      expect(Math.abs(pct - recorded!), 'the tile is the run\'s own figure').toBeLessThan(0.006)
      return `the tile reads ${shown}, the run's own figure (${measured} passed, ${byRule} refused by rule, `
        + `${failed} failed, ${skipped} not measured of ${total})`
    })

    await steps.check('every-tab-opens', 'ui:admin', async () => {
      const opened: string[] = []
      for (const id of TABS) {
        const tab = page.locator(`[data-testid="mcp-tab-${id}"]`)
        if (!(await tab.count())) continue
        await tab.click()
        await expect(tab).toHaveAttribute('aria-selected', 'true')
        await settle(page)
        // a tab that opened shows a section of its own under the tab bar
        await expect.poll(async () => page.locator('section.mcp-section').count(), { timeout: 15_000 }).toBeGreaterThan(1)
        opened.push(id)
      }
      expect(opened.length).toBeGreaterThanOrEqual(6)
      return opened.join(', ')
    })

    // the All tools list, every category open, counted against the run's rows (a table row: the Rows tile's breakdown is
    // `mcp-row-kinds`, which the bare prefix also matched, run fes-20261002T210346Z-7aa3)
    const rows = page.locator('tr[data-testid^="mcp-row-"]')
    const openAll = async () => {
      await page.locator('[data-testid="mcp-tab-results"]').click()
      const toggle = page.locator('[data-testid="mcp-toggle-all-categories"]')
      if ((await toggle.getAttribute('title'))?.startsWith('Expand')) await toggle.click()
      await settle(page)
    }

    await steps.check('the-filter-narrows-the-list', 'ui:admin', async () => {
      await openAll()
      // the rows the list shows unfiltered (by their own testids), and the run's rows the API holds
      const listed = await rows.evaluateAll((els) => els.map((e) => (e.getAttribute('data-testid') || '').replace(/^mcp-row-/, '')))
      const apiTools = new Set(results.map((r) => String(r.tool || '')))
      const notInRun = listed.filter((t) => !apiTools.has(t))
      expect(notInRun, 'the list shows rows the run does not hold').toEqual([])
      const term = 'agent'
      const want = listed.filter((t) => t.toLowerCase().includes(term)).length
      const filter = page.locator('[data-testid="mcp-filter-input"]')
      await filter.fill(`  ${term.toUpperCase()} `)
      await expect.poll(async () => rows.count(), { timeout: 15_000 }).toBe(want)
      await filter.fill('')
      await expect.poll(async () => rows.count(), { timeout: 15_000 }).toBe(listed.length)
      const unlisted = results.length - listed.length
      return `"${term}" (any case, padded) leaves ${want} of the ${listed.length} rows listed`
        + (unlisted ? `; the run holds ${unlisted} row(s) the list does not show` : '')
    })

    await steps.check('the-strict-chip-counts-what-it-hides', 'ui:admin', async () => {
      await openAll()
      const strict = page.locator('button.mcp-chip', { hasText: 'strict pass' })
      const num = strict.locator('.mcp-chip-num')
      // read without waiting (count() then innerText() races an element that leaves: agentvault2-0f's class)
      const said = await num.evaluateAll((els) => (els.length ? Number((els[0].textContent || '').trim()) : 0))
      const before = await rows.count()
      await strict.click()
      await expect.poll(async () => before - (await rows.count()), { timeout: 15_000 }).toBe(said)
      await strict.click()
      await expect.poll(async () => rows.count(), { timeout: 15_000 }).toBe(before)
      return `the chip says ${said} and strict mode hides ${said} of ${before}`
    })

    await steps.check('history-lists-the-runs', 'ui:admin', async () => {
      const listed = (await api.json('GET', '/api/v1/admin/mcp-tester/runs', { token })).body || {}
      const runs: any[] = Array.isArray(listed.runs) ? listed.runs : []
      await page.locator('[data-testid="mcp-tab-history"]').click()
      await settle(page)
      const shown = page.locator('.mcp-history-table tbody tr')
      await expect.poll(async () => shown.count(), { timeout: 15_000 }).toBe(runs.length)
      // the run the page loaded is among them, by its id
      if (runs.length) await expect(page.locator('.mcp-history-table code', { hasText: run.run_id }).first()).toBeVisible()
      return `${runs.length} runs, as the API lists them; the loaded run ${run.run_id} among them`
    })

    await steps.check('pass-depth-folds-and-opens', 'ui:admin', async () => {
      const pd = summary.pass_depth
      const depth = page.locator('[data-testid="mcp-pass-depth"]')
      if (!pd) {
        // a run before V0549 carries no pass_depth: the tile must show nothing, never four zeros
        await expect(depth).toHaveCount(0)
        return 'a run before V0549: no breakdown, as it should be'
      }
      const parts = ['success_contract', 'success_default', 'refusal_contract', 'refusal_default']
      const total = parts.reduce((s, k) => s + Number(pd[k] || 0), 0)
      if (total === 0) {
        await expect(depth).toHaveCount(0)
        return 'no passing tool rows: no breakdown'
      }
      await expect(depth).toBeVisible()
      await depth.locator('summary').click()
      for (const k of parts) {
        await expect(depth.locator(`li[data-depth="${k}"] .mcp-depth-n`)).toHaveText(String(pd[k]))
      }
      const contract = Number(pd.success_contract) + Number(pd.refusal_contract)
      await expect(depth.locator('summary')).toContainText(`${contract} of ${total}`)
      await depth.locator('summary').click()
      return `${contract} of ${total} checked against a written contract, the four kinds as the run counts them`
    })

    await steps.check('nothing-wider-than-a-phone', 'ui:admin', async () => {
      await page.setViewportSize({ width: 393, height: 852 })
      const wide: string[] = []
      const scrollers: string[] = []
      for (const id of TABS) {
        const tab = page.locator(`[data-testid="mcp-tab-${id}"]`)
        if (!(await tab.count())) continue
        await tab.click()
        await settle(page)
        const seen = await widerThanTheScreenSettled(page, 'section.mcp-section')   // V0654 (at): after the reflow
        if (seen.over.length) wide.push(`${id}: ${seen.over.join('; ')}`)
        if (seen.scrollers.length) scrollers.push(`${id}: ${seen.scrollers.join(', ')}`)
      }
      expect(wide, wide.join(' | ')).toEqual([])
      return 'every tab fits 393 px' + (scrollers.length ? `; scrolled sideways inside its own box: ${scrollers.join(' | ')}` : '')
    })
  }
  steps.assertChecks()
})
