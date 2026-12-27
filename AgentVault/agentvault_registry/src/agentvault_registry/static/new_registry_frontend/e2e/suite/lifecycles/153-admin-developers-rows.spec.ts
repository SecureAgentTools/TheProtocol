/**
 * V0676 76-FX: the Developers admin page draws the rows its own count names, in Chromium and in Firefox (tagged @firefox: the firefox project runs it too),
 * and with a content blocker's generic element hiding applied. A member's Firefox read "Showing 1-21 of 21" over an empty table (2026-11-25, and op-london's
 * 2026-06-18): the page's classes began with "ad-", and EasyList's generic `##.ad-table` and `##.ad-row` hid the table while the count line, outside it,
 * stayed. Playwright's browsers load no extension, so the blocker is stood in for by the rule family it uses, injected as a stylesheet: every element whose
 * class begins with "ad-" is hidden. Read-only: the shared admin signs in over the API and only reads.
 */
import { test, expect } from '../support/fixtures'
import { seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { openRoute } from '../support/ui'

const BLOCKER_CSS = '[class^="ad-"], [class*=" ad-"] { display: none !important; }'

/** the N of "Showing 1-N of M" (0 when the page shows none, as "Showing 0-0 of 0" while the list loads) and the developer rows a person can see: a row of
 *  the table with all nine cells, drawn */
async function countAndRows(page: import('@playwright/test').Page): Promise<{ shown: number; drawn: number }> {
  return page.evaluate(() => {
    const m = document.body.innerText.match(/Showing\s+(\d+)\s*[–-]\s*(\d+)\s+of/)
    const shown = m && Number(m[1]) > 0 ? Number(m[2]) - Number(m[1]) + 1 : 0
    const drawn = [...document.querySelectorAll('main table tbody tr')].filter((tr) => {
      if (tr.querySelectorAll(':scope > td').length < 9) return false
      const b = tr.getBoundingClientRect()
      const s = getComputedStyle(tr)
      return b.width > 0 && b.height > 0 && s.visibility !== 'hidden' && tr.checkVisibility?.({ checkOpacity: true, checkVisibilityCSS: true }) !== false
    }).length
    return { shown, drawn }
  })
}

test('admin_developers_rows_drawn @firefox', async ({ page, context, steps, api, browserName }) => {
  test.setTimeout(3 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('developers-rows', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)

  // the count the page shows before any blocker rule applies: the blocker's family hides "ad-" elements, the count line among them on a page that used
  // the prefix, so the second step compares with THIS count and never with one read under the blocker (0 rows against a hidden count of 0 is no pass)
  let counted = 0
  await steps.run(`developers-rows-drawn-${browserName}`, 'ui:admin', async () => {
    await openRoute(page, '/admin/developers')
    await expect.poll(async () => (await countAndRows(page)).shown, { message: 'the page counts its developers', timeout: 60_000 }).toBeGreaterThan(0)
    const { shown, drawn } = await countAndRows(page)
    counted = shown
    expect(drawn, `the page counts ${shown} developers and draws ${drawn} rows`).toBe(shown)
  })

  await steps.run(`developers-rows-drawn-under-a-content-blocker-${browserName}`, 'ui:admin', async () => {
    expect(counted, 'the page counted its developers before the blocker rules applied').toBeGreaterThan(0)
    await page.addStyleTag({ content: BLOCKER_CSS })
    const { drawn } = await countAndRows(page)
    expect(drawn, `with the blocker's "ad-" rules the page draws ${drawn} of the ${counted} rows it counted`).toBe(counted)
  })
})
