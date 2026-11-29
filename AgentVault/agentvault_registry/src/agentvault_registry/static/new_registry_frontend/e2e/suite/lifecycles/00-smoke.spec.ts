/**
 * The suite's own smoke (§FESUITE): the console loads for a visitor with no session, its login form is there and usable,
 * and the page is clean (no console error, no refused call, nothing serious for axe). If this fails, every lifecycle
 * after it would fail for the same reason, so it runs first.
 */
import { request as pwRequest } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { BASE_URL, PEER_API_URL, PEER_URL, consoleUrl } from '../support/env'
import { coverOf, expectReachable, reachable, untilReachable } from '../support/hygiene'
import { widerThanTheScreen, widerThanTheScreenSettled } from '../support/pages'

test('console_smoke', async ({ page, steps, a11y }) => {
  await steps.run('login-page-renders', 'ui:public', async () => {
    await page.goto(consoleUrl('/login'))
    const email = page.locator('input[type="email"], input[name="email"], input[autocomplete="username"]').first()
    await expect(email).toBeVisible()
    await expect(page.locator('input[type="password"]').first()).toBeVisible()
    return `title "${await page.title()}"`
  })
  await a11y(page, 'login')
})

/**
 * The suite's controls: a capture that has never seen a console error or a refused call proves nothing by reporting
 * zero. This plants one of each and requires the capture to have seen both, then accounts for them, so the page-clean
 * row of every other lifecycle means something. The reach wait gets the same: a planted cover that stays must fail it
 * and be named, and one that goes must be waited out, or "nothing a thumb can reach" means nothing either way.
 */
test('suite_controls', async ({ page, steps, capture }) => {
  await page.goto(consoleUrl('/login'))
  await expect(page.locator('input[type="password"]').first()).toBeVisible()
  await steps.run('capture-sees-a-console-error', 'ui:public', async () => {
    capture.allowConsole(/fesuite-control: planted/, 'the control plants it')
    await page.evaluate(() => console.error('fesuite-control: planted'))
    await expect.poll(() => capture.seenConsoleError(/fesuite-control: planted/)).toBe(true)
    return 'seen'
  })
  await steps.run('capture-sees-a-refused-call', 'ui:public', async () => {
    capture.allow(/GET \/api\/v1\/fesuite-control-404$/, 404, 'the control asks for a path that does not exist')
    await page.evaluate(async () => { await fetch('/api/v1/fesuite-control-404').catch(() => null) })
    await expect.poll(() => capture.seenRefusal(/\/api\/v1\/fesuite-control-404$/, 404)).toBe(true)
    return 'seen'
  })
  // V0674 74-AC: the member and visitor sweeps fail a page that asks an admin route. A sweep that has never seen the capture name one proves nothing by
  // reporting none, so the control plants both ways a page asks (a request that leaves the browser; the console guard's refusal line) and requires each named,
  // and an open entry to accept exactly its own call on its own page.
  await steps.run('capture-sees-an-admin-call-and-the-guard-line', 'ui:public', async () => {
    capture.allow(/GET \/api\/v1\/admin\/fesuite-control-admin$/, null, 'the control asks an admin route that does not exist')
    const cp = capture.checkpoint()
    await page.evaluate(async () => {
      await fetch('/api/v1/admin/fesuite-control-admin').catch(() => null)
      console.warn('[admin guard] not sent: GET /admin/fesuite-control-guarded needs admin_events, which this session does not hold. The page should not ask (planted by the suite).')
    })
    await expect.poll(() => capture.adminSince(cp, []).problems.length).toBe(2)
    const named = capture.adminSince(cp, []).problems
    expect(named.some((p) => /GET \/api\/v1\/admin\/fesuite-control-admin was sent to the registry/.test(p)), 'the request that left the browser is named').toBe(true)
    expect(named.some((p) => /GET \/api\/v1\/admin\/fesuite-control-guarded was asked .*guard refused it/.test(p)), 'the guard refusal is named').toBe(true)
    const route = new URL(page.url()).hash.replace(/^#/, '').split('?')[0]
    const open = [
      { route: new RegExp(`^${route.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`), call: /^GET \/api\/v1\/admin\/fesuite-control-admin$/, sample: 'GET /api/v1/admin/fesuite-control-admin', reason: 'the control names its own call on its own page' },
      { route: /^\/not-this-page$/, call: /^GET \/api\/v1\/admin\/fesuite-control-guarded$/, sample: 'GET /api/v1/admin/fesuite-control-guarded', reason: 'the control names another page' },
    ]
    const judged = capture.adminSince(cp, open)
    expect(judged.hits, 'each entry says what it matched').toEqual([1, 0])
    expect(judged.problems, 'an entry that names another page accepts nothing here').toHaveLength(1)
    expect(judged.problems[0]).toContain('fesuite-control-guarded')
    return 'an admin request and the guard line named; an open entry accepts its own call on its own page only'
  })
  await steps.run('reach-wait-fails-a-cover-that-stays-and-waits-out-one-that-goes', 'ui:public', async () => {
    await page.evaluate(() => {
      const b = document.createElement('button')
      b.id = 'fesuite-reach-control'
      b.textContent = 'x'
      Object.assign(b.style, { position: 'fixed', left: '8px', top: '8px', width: '40px', height: '40px', zIndex: '2147483000' })
      const c = document.createElement('div')
      c.id = 'fesuite-reach-cover'
      c.className = 'fesuite-cover'
      Object.assign(c.style, { position: 'fixed', left: '0', top: '0', width: '120px', height: '120px', zIndex: '2147483001' })
      document.body.append(b, c)
    })
    const control = page.locator('#fesuite-reach-control')
    try {
      expect(await reachable(page, control), 'the planted cover lies over the planted control').toBe(false)
      expect(await coverOf(page, control), 'the cover is named').toMatch(/^div\.fesuite-cover/)
      const t0 = Date.now()
      expect(await untilReachable(page, [control], 1_500), 'a cover that stays the whole wait').toBe(-1)
      const held = Date.now() - t0
      expect(held, 'the wait ran its whole bound before it said so').toBeGreaterThanOrEqual(1_500)
      const said = await expectReachable(page, control, 'the planted control', 1_000).then(() => 'resolved', (e) => String(e?.message ?? e))
      expect(said, 'a cover that stays fails the expectation, named').toMatch(/^the planted control: under div\.fesuite-cover/)
      await page.evaluate(() => { setTimeout(() => document.getElementById('fesuite-reach-cover')?.remove(), 800) })
      const t1 = Date.now()
      expect(await untilReachable(page, [control], 5_000), 'a cover that goes is waited out').toBe(0)
      const waited = Date.now() - t1
      expect(waited, 'it waited for the cover to go').toBeGreaterThanOrEqual(700)
      expect(await coverOf(page, control), 'nothing covers it any more').toBeNull()
      await expectReachable(page, control, 'the planted control, uncovered', 1_000)
      return `a cover that stayed: -1 after ${held} ms ("${said.slice(0, 60)}"); a cover that went: free after ${waited} ms`
    } finally {
      await page.evaluate(() => {
        document.getElementById('fesuite-reach-control')?.remove()
        document.getElementById('fesuite-reach-cover')?.remove()
      })
    }
  })
  // V0654 (at), Guild order gwo_a4be529fdaa3e5f38143606e: the phone reads (47, 50, 55) take the settled read, which must
  // wait out a layout that narrows late (the one read cannot) and still report an overflow that stays, or its green
  // means nothing either way
  await steps.run('phone-read-waits-out-a-late-reflow-and-fails-an-overflow-that-stays', 'ui:public', async () => {
    const wide = () => `${document.documentElement.clientWidth + 240}px`
    await page.evaluate((w) => {
      const box = document.createElement('div')
      box.id = 'fesuite-wide-scope'
      const child = document.createElement('div')
      child.id = 'fesuite-wide-child'
      child.className = 'fesuite-wide'
      Object.assign(child.style, { display: 'block', width: w, minWidth: w, height: '4px', flexShrink: '0' })
      box.append(child)
      document.body.append(box)
    }, await page.evaluate(wide))
    try {
      const once = await widerThanTheScreen(page, '#fesuite-wide-scope')
      expect(once.over.length, 'one read sees the planted overflow').toBeGreaterThan(0)
      await page.evaluate(() => {
        setTimeout(() => {
          const c = document.getElementById('fesuite-wide-child')
          if (c) Object.assign(c.style, { width: '40px', minWidth: '40px' })
        }, 800)
      })
      const t0 = Date.now()
      const late = await widerThanTheScreenSettled(page, '#fesuite-wide-scope', 6_000)
      const waited = Date.now() - t0
      expect(late.over, 'a layout that narrows late is waited out').toEqual([])
      expect(waited, 'it waited for the reflow').toBeGreaterThanOrEqual(700)
      await page.evaluate((w) => {
        const c = document.getElementById('fesuite-wide-child')
        if (c) Object.assign(c.style, { width: w, minWidth: w })
      }, await page.evaluate(wide))
      const t1 = Date.now()
      const stays = await widerThanTheScreenSettled(page, '#fesuite-wide-scope', 1_500)
      const held = Date.now() - t1
      expect(stays.over.length, 'an overflow that stays is still the answer').toBeGreaterThan(0)
      expect(held, 'it read for its whole bound first').toBeGreaterThanOrEqual(1_500)
      return `one read: ${once.over.length} over; a late reflow: clean after ${waited} ms (${late.reads} reads); an overflow ` +
        `that stayed: ${stays.over.length} over after ${held} ms`
    } finally {
      await page.evaluate(() => document.getElementById('fesuite-wide-scope')?.remove())
    }
  })
})

/** The other half of the controls: an error nobody announced must fail the lifecycle. Expected to fail. */
test('suite_control_unannounced_error_fails', async ({ page }) => {
  test.fail(true, 'a control: the capture must refuse an unannounced console error')
  await page.goto(consoleUrl('/login'))
  await expect(page.locator('input[type="password"]').first()).toBeVisible()
  await page.evaluate(() => console.error('fesuite-control: unannounced'))
  await page.waitForTimeout(200)
})

/**
 * The peer frame's half of the shared ledger feed (§FESUITE): the console reads the peer's public event feed from the
 * browser, so the peer must accept this console's origin. Measured once here, as a deployment fact of the peer; the
 * capture counts the refused calls apart on every other page instead of failing each of them for it.
 */
test('peer_accepts_this_console', async ({ steps }) => {
  if (!PEER_URL) { steps.notMeasured('peer-cors', 'ui:public', 'no peer frame configured (FESUITE_PEER_URL)'); return }
  const origin = new URL(BASE_URL).origin
  const ok = await steps.check('peer-cors', 'ui:public', async () => {
    const ctx = await pwRequest.newContext({ baseURL: PEER_API_URL, ignoreHTTPSErrors: false })
    try {
      const r = await ctx.get('/api/v1/public/eventstore-recent?limit=1', { headers: { Origin: origin } })
      const acao = r.headers()['access-control-allow-origin'] || ''
      expect(r.status(), 'the peer answers its public feed').toBeLessThan(400)
      expect([origin, '*'], `the peer's Access-Control-Allow-Origin for ${origin}`).toContain(acao)
      return `the peer accepts ${origin}`
    } finally { await ctx.dispose() }
  })
  if (!ok) steps.markLastAsEnv(`the peer frame does not accept this console's origin (${origin}): its ALLOWED_ORIGINS needs it, or the cross-frame ledger feed stays empty here`)
})
