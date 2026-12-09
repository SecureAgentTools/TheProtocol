/**
 * The public status page, read the way a visitor checks it (§FESUITE): /status draws everything from one rail
 * (GET /public/status, polled every 45 s), so each claim on screen is held to that rail read at the same moment: the
 * verdict, "{up} of {total} components responding", every component's row (its state, its name, a link only where it is
 * up and public, one cell per day of the window, its availability), a component nothing scrapes saying so instead of
 * drawing a history (§STATUSCOVERAGE: no job, no history, never an invented bar), the fleet figure as the mean of the
 * components that have measured days (the page's own rule), the incidents and the measured dips (every one below the
 * threshold the rail states), and the page at phone width. Read only: no session, nothing pressed but the dips' fold.
 */
import { test, expect } from '../support/fixtures'
import { openRoute } from '../support/ui'
import { widerThanTheScreenSettled } from '../support/pages'

/** the page's own figure: a fraction as a percent with two decimals, in the console's locale (en here) */
const pctEn = (x: number) => `${new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(x * 100)}%`

test('status_page_reads_the_rail', async ({ page, steps, api, a11y }) => {
  test.setTimeout(4 * 60_000)
  const rail = async () => {
    const r = await api.json('GET', '/api/v1/public/status')
    expect(r.status, 'the status rail answers a visitor').toBe(200)
    return r.body || {}
  }
  let s: any = {}
  // The page re-reads the rail every 45 s: a comparison that straddles one of its reads sees two moments. A mismatch
  // is read once more, rail and page both, before it counts.
  const holds = async (check: (r: any) => Promise<void>) => {
    try {
      await check(s)
    } catch {
      await page.waitForTimeout(2_000)
      s = await rail()
      await check(s)
    }
  }

  await steps.run('status-opens-for-a-visitor', 'ui:public', async () => {
    await openRoute(page, '/status')
    await expect(page.getByTestId('status-root')).toBeVisible()
    // read: the summary names when the rail was checked instead of "checking…", and (from fe/status-reading) says
    // "Loading…" until the rail's first answer
    await expect(page.getByTestId('status-summary')).not.toContainText(/checking|loading/i, { timeout: 30_000 })
    s = await rail()
    await a11y(page, 'status')
    return `${(s.components || []).length} components, ${(s.incidents || []).length} incidents, `
      + `${(s.measured_dips || []).length} measured dips, overall ${s.overall}`
  })

  await steps.check('the-verdict-is-the-rails', 'ui:public', async () => {
    await holds(async (r) => {
      const comps: any[] = r.components || []
      const up = comps.filter((c) => c.status === 'up').length
      await expect(page.getByTestId('status-root')).toHaveAttribute('data-overall', String(r.overall || 'unknown'), { timeout: 5_000 })
      await expect(page.getByTestId('status-summary')).toContainText(`${up} of ${comps.length} components responding`, { timeout: 5_000 })
    })
    return `${s.overall}; ${(s.components || []).filter((c: any) => c.status === 'up').length} of ${(s.components || []).length} responding`
  })

  await steps.check('every-component-row-is-the-rails', 'ui:public', async () => {
    let unscraped = 0
    let links = 0
    let nohistory = 0
    await holds(async (r) => {
      const comps: any[] = r.components || []
      expect(comps.length, 'the rail names components').toBeGreaterThan(0)
      unscraped = 0
      links = 0
      nohistory = 0
      for (const c of comps) {
        const row = page.getByTestId(`status-comp-${c.key}`)
        await expect(row, `${c.key} has a row`).toHaveCount(1)
        await expect(row).toHaveAttribute('data-status', String(c.status))
        const label = page.getByTestId(`status-label-${c.key}`)
        await expect(label).toHaveText(String(c.name))
        const isLink = !!c.public_url && c.status === 'up'
        expect(await label.evaluate((el) => el.tagName.toLowerCase()), `${c.key}: a link only where it is up and public`).toBe(isLink ? 'a' : 'span')
        if (isLink) { links += 1; await expect(label).toHaveAttribute('href', String(c.public_url)) }
        const bar = row.locator('.st-bar')
        if (!c.days_known) {
          // V0679 79-ST: a component with no measured day draws no cells and says so in words (status.noHistory), not ninety grey cells
          nohistory += 1
          await expect(bar.locator('.st-cell'), `${c.key}: no measured day, no cells`).toHaveCount(0)
          await expect(page.getByTestId(`status-nohistory-${c.key}`), `${c.key}: no measured day, and the page says so`).toBeVisible()
        } else {
          await expect(bar.locator('.st-cell'), `${c.key}: one cell per day of the window`).toHaveCount((c.days || []).length)
          await expect(page.getByTestId(`status-nohistory-${c.key}`), `${c.key}: measured days, no "no history"`).toHaveCount(0)
        }
        if (!c.job) {
          unscraped += 1
          await expect(bar, `${c.key}: nothing scrapes it, and the bar says so`).toHaveAttribute('title', /no history/i)
        }
        await expect(row.locator('.st-avail'), `${c.key}: its availability`).toHaveText(c.availability == null ? '—' : pctEn(Number(c.availability)))
      }
      // the two cards: this registry, and everything it federates with
      const core = comps.filter((c) => c.group === 'core').length
      await expect(page.getByTestId('status-group-core').locator('.st-row')).toHaveCount(core)
      await expect(page.getByTestId('status-group-operator').locator('.st-row')).toHaveCount(comps.length - core)
    })
    return `${(s.components || []).length} rows as the rail has them; ${links} public links; `
      + `${unscraped} with nothing scraping them, each saying so; ${nohistory} with no measured day, each saying so in words`
  })

  await steps.check('the-fleet-figure-is-the-mean-of-the-measured', 'ui:public', async () => {
    let said = ''
    await holds(async (r) => {
      const known = ((r.components || []) as any[]).filter((c) => c.availability != null).map((c) => Number(c.availability))
      const want = known.length ? pctEn(known.reduce((a, b) => a + b, 0) / known.length) : '—'
      const stats = page.locator('.st-hero .st-stat .st-stat-val')
      await expect(stats.nth(0), 'the fleet figure: the mean of the components with measured days').toHaveText(want, { timeout: 5_000 })
      await expect(stats.nth(1), 'the incident count').toHaveText(String((r.incidents || []).length))
      await expect(stats.nth(2), 'the dip count').toHaveText(String((r.measured_dips || []).length))
      said = `${want} over ${known.length} measured components`
    })
    return said
  })

  await steps.check('incidents-and-dips-are-the-rails', 'ui:public', async () => {
    await holds(async (r) => {
      const inc: any[] = r.incidents || []
      const dips: any[] = r.measured_dips || []
      if (!inc.length) await expect(page.getByTestId('status-no-incidents')).toBeVisible()
      for (const i of inc) await expect(page.getByTestId(`status-inc-${i.id}`)).toHaveAttribute('data-impact', String(i.impact))
      const card = page.getByTestId('status-dips')
      const fold = card.locator('details')
      if (!(await fold.evaluate((el) => (el as HTMLDetailsElement).open))) await card.locator('summary').click()
      if (!dips.length) await expect(page.getByTestId('status-no-dips')).toBeVisible()
      else await expect(card.locator('.st-dips li')).toHaveCount(dips.length)
      // a dip is a day below the threshold the rail itself states
      const thr = Number(r.history?.dip_threshold ?? 0.999)
      expect(dips.filter((d) => !(Number(d.up) < thr)).map((d) => `${d.date} ${d.component_key} ${d.up}`), `every measured dip is below ${thr}`).toEqual([])
    })
    return `${(s.incidents || []).length} incidents, ${(s.measured_dips || []).length} dips, each below ${s.history?.dip_threshold ?? 0.999}`
  })

  await steps.check('nothing-wider-than-a-phone', 'ui:public', async () => {
    await page.setViewportSize({ width: 393, height: 852 })
    await expect(page.getByTestId('status-root')).toBeVisible()
    const seen = await widerThanTheScreenSettled(page, '[data-testid="status-root"]')   // V0654 (at): after the reflow
    expect(seen.over, seen.over.join(' | ')).toEqual([])
    await a11y(page, 'status-phone')
    return 'the page fits 393 px' + (seen.scrollers.length ? `; scrolled sideways inside its own box: ${seen.scrollers.join(', ')}` : '')
  })

  steps.assertChecks()
})
