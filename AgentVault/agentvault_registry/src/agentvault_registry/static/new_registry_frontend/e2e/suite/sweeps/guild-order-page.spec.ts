/**
 * The Guild order page, /guild/orders/:id, as a visitor sees it (V0669 T14; the console proof's page sweep). The route sweep reads every page the router
 * lists without a parameter; this page has one, so its sweep is its own: a real order of this registry (any state; a visitor reads the board), the page's row
 * the way a sweep row is made: where it landed (never NotFound), what it said (no console error, no refused call), what it showed (no raw translation key,
 * no sideways scroll, nothing cut off at a 360 px window, the order's title and its sections) and whether axe finds anything serious. A sweep never clicks: it reads. Where the registry holds no
 * order at all the row is NOT MEASURED, never a pass.
 */
import { test, expect } from '../support/fixtures'
import { openRoute } from '../support/ui'
import { adminProblems, adminTallyLines, rawKeys, resetAdminTally, resolvedRoute, sideScroll } from '../support/pages'

test.beforeEach(() => { resetAdminTally() })
test.afterEach(() => { for (const l of adminTallyLines()) console.log(l) })

test('guild_order_page_sweep_visitor', async ({ page, steps, capture, a11y, api }) => {
  test.setTimeout(5 * 60_000)
  let order: any = null
  for (const status of ['settled', 'open', 'awarded', 'submitted', 'cancelled']) {
    const r = await api.json('GET', `/api/v1/guild/orders?status_filter=${status}&limit=1`, {})
    const hit = (r.body?.orders || [])[0]
    if (hit) { order = hit; break }
  }
  if (!order) {
    steps.notMeasured('page/guild/orders/:id', 'ui:public', 'this registry holds no Guild order to open (the page needs one)')
    steps.assertChecks()
    return
  }
  await openRoute(page, '/login')
  await steps.check('page/guild/orders/:id', 'ui:public', async () => {
    const cp = capture.checkpoint()
    const landed = await openRoute(page, `/guild/orders/${encodeURIComponent(String(order.id))}`)
    const resolved = await resolvedRoute(page)
    const problems: string[] = []
    if (/notfound|not-found|404/i.test(resolved.name)) problems.push(`landed on NotFound (${resolved.path})`)
    if (resolved.name !== 'guild-order') problems.push(`landed on ${resolved.name || landed}, not the order page`)
    await expect(page.locator('[data-testid="gop-title"]'), 'the order\'s title is on the page').toBeVisible({ timeout: 20_000 })
    for (const section of ['gop-bids', 'gop-handin', 'gop-verification', 'gop-money', 'gop-room', 'gop-history']) {
      if (!(await page.locator(`[data-testid="${section}"]`).count())) problems.push(`the ${section} section is missing`)
    }
    const keys = await rawKeys(page)
    if (keys.length) problems.push(`raw keys: ${keys.slice(0, 5).join(', ')}`)
    const side = await sideScroll(page)
    if (side > 1) problems.push(`scrolls sideways by ${side}px`)
    const noise = capture.since(cp)
    if (noise.length) problems.push(...noise.slice(0, 6))
    problems.push(...adminProblems(capture, cp, 'visitor'))
    await a11y(page, 'visitor-guild-order')
    // 83-GV: a narrow window cuts nothing off (the app frame clips what runs past its edge, so no sideways scroll would show it)
    const size = page.viewportSize()
    await page.setViewportSize({ width: 360, height: 900 })
    const countPast = () => page.locator('[data-testid="gop-root"] *').evaluateAll(
      (els) => els.filter((e) => e.getBoundingClientRect().right > window.innerWidth + 1).length)
    // the layout reflows after the resize (measured on Sandbox Beta: 10 to 18 elements right after it, 0 within 1.5 s): poll until none, for up to 3 s,
    // then assert, so a real overflow, which never settles, still goes red
    let past = await countPast()
    for (let waited = 0; past > 0 && waited < 3000; waited += 100) {
      await page.waitForTimeout(100)
      past = await countPast()
    }
    if (past) problems.push(`${past} elements run past the right edge at 360 px`)
    if (size) await page.setViewportSize(size)
    if (problems.length) throw new Error(problems.join(' | '))
    return `landed on ${landed}`
  })
  steps.assertChecks()
})
