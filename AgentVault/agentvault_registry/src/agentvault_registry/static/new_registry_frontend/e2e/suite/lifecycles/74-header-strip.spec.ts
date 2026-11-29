/**
 * §ALERTS header strip (agentvault2-09, 2026-10-06). The request: "check why alerts are not connected to the header thing
 * where the broadcasts are displayed", then "can we make the new announcement bar optional in the settings? i really
 * like the led but polishing it would be cool additionally".
 *
 * What V0579 did, and what this lifecycle holds the console to (red on V0579 by design, green on V0580):
 *  - the LED's ALERTS mode asked /admin/health/prometheus-metrics, a path that does not exist: a 404 on every scroll
 *    loop, each a global "Not Found / Not Found" toast, under "NO ALERTS // MONITORING ACTIVE". It asks GET
 *    /admin/alerts/active now (vmalert's state) and says what that read answered;
 *  - no "Not Found" toast and no call to the dead path while the strip runs;
 *  - Settings > Preferences > Header strip switches to the announcement bar and back (the LED stays the default);
 *  - a press on a broadcast opens THAT broadcast in the bell's modal (the event's id was ignored before), and the bar's
 *    x marks it read. The broadcast is a notice for the admin alone (target_developer_id), retracted at the end;
 *  - the alert chip opens the Health Monitor on its Prometheus tab (?tab=prometheus), whose alert count is a number read
 *    from the same source, never a calm "—" or a "0" over a failed read.
 * Desktop only: the phone project lands in Pocket, which has no header strip.
 */
import { test, expect } from '../support/fixtures'
import { seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { openRoute, pageNow, recordToasts, routerArrives, toastsSince } from '../support/ui'

const RUN = Date.now().toString(36)
const DEAD_PATH = /\/api\/v1\/admin\/health\/prometheus-metrics/

test('header_strip_alerts_and_bar', async ({ page, context, steps, api }, testInfo) => {
  test.skip(testInfo.project.name !== 'desktop', 'the header strip is the desktop console\'s; the phone lands in Pocket')
  test.setTimeout(10 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('header-strip', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    return
  }
  // the shared frame admin: logged in over the API, never signed out (a sign-out ends every session of the account)
  const token = await api.login(admin.email, admin.password)
  await seedSession(context, token)
  await recordToasts(page)
  // the LED in its ALERTS mode, once per tab (a later reload keeps what the lifecycle chose in Settings)
  await context.addInitScript(() => {
    if (sessionStorage.getItem('fes74')) return
    localStorage.setItem('theprotocol:ledTickerMode', 'alerts')
    localStorage.setItem('theprotocol:header-strip', 'led')
    sessionStorage.setItem('fes74', '1')
  })
  const dead: string[] = []
  page.on('request', (req) => { if (DEAD_PATH.test(req.url())) dead.push(req.url()) })

  type Alert = { state?: string, severity?: string, title?: string }
  type AlertsRead = { readable?: boolean, configured?: boolean, counts?: { firing?: number }, alerts?: Alert[] }
  let read: AlertsRead = {}
  // every answer the strip's poll got, newest last: the alert population moves under a roll (a registry going down is
  // pending, then firing), so the strip is held to the NEWEST read, never to the first one (2026-10-09)
  const reads: AlertsRead[] = []
  page.on('response', async (r) => {
    if (!/\/api\/v1\/admin\/alerts\/active$/.test(new URL(r.url()).pathname) || r.status() !== 200) return
    const body = await r.json().catch(() => null)
    if (body) reads.push(body)
  })
  const norm = (s: string | null) => (s || '').replace(/\s+/g, ' ').trim()
  /** 'agrees', or what differs: every state of the read (a read with nothing firing and alerts pending lists them as
   *  "PENDING: <title>", which is right: "NO ALERTS FIRING" only when the read lists no alert at all) */
  const agreement = async (x: AlertsRead): Promise<string> => {
    const text = norm(await page.locator('[data-testid="led-text"]').textContent())
    const badge = norm(await page.locator('[data-testid="led-badge"]').textContent())
    if (x.configured === false) return text.includes('NOT CONFIGURED') ? 'agrees' : `the strip says "${text.slice(0, 100)}" over a read that says not configured`
    if (x.readable !== true) return text.includes('COULD NOT BE READ') ? 'agrees' : `the strip says "${text.slice(0, 100)}" over a read that was not readable`
    const firing = Number(x.counts?.firing ?? 0)
    // the badge is the count alone: "ALERTS 1" must not pass for "ALERTS 12", and nothing firing shows no count
    const wantBadge = firing > 0 ? `ALERTS ${firing}` : 'ALERTS'
    if (badge !== wantBadge) return `the badge says "${badge}", the read wants "${wantBadge}"`
    const listed = Array.isArray(x.alerts) ? x.alerts : []
    if (!listed.length) return text.includes('NO ALERTS FIRING') ? 'agrees' : `the strip says "${text.slice(0, 100)}" over a read that lists no alert`
    if (/NO ALERTS/.test(text)) return `the strip says "no alerts" over ${listed.length} listed`
    const missing = listed.map((a) => `${a.state === 'firing' ? String(a.severity || 'alert').toUpperCase() : 'PENDING'}: ${a.title}`)
      .filter((w) => !text.includes(w))
    return missing.length ? `the strip lacks ${missing.slice(0, 3).map((m) => `"${m}"`).join(', ')}` : 'agrees'
  }
  await steps.check('led-reads-vmalerts', 'ui:admin', async () => {
    const answered = page.waitForResponse((r) => /\/api\/v1\/admin\/alerts\/active$/.test(new URL(r.url()).pathname), { timeout: 30_000 })
      .catch(() => null)
    await openRoute(page, '/mission-control')
    const r = await answered
    expect(r, 'the strip asks GET /admin/alerts/active (vmalert\'s state)').not.toBeNull()
    await expect(page.locator('[data-testid="led-ticker"]')).toHaveAttribute('data-mode', 'alerts', { timeout: 15_000 })
    // bounded: the strip must agree with the newest read within 20 s, or the check fails naming what differs
    await expect.poll(async () => (reads.length ? agreement(reads[reads.length - 1]) : 'no read yet'),
      { timeout: 20_000, intervals: [500] }).toBe('agrees')
    read = reads[reads.length - 1]
    await expect(page.locator('[data-testid="led-text"]')).not.toContainText('MONITORING ACTIVE')
    const listed = Array.isArray(read.alerts) ? read.alerts : []
    return `${reads.length} read(s); the newest: configured ${read.configured}, readable ${read.readable}, `
      + `firing ${Number(read.counts?.firing ?? 0)}, ${listed.length} listed; the strip says the same`
  })

  await steps.check('no-not-found-toast', 'ui:admin', async () => {
    const since = await pageNow(page)
    await page.waitForTimeout(25_000)            // the old ticker asked the dead path once per scroll loop (~20 s)
    const notFound = (await toastsSince(page, since)).filter((x) => /Not Found/i.test(x))
    expect(notFound, 'a header read raised a global toast').toEqual([])
    expect(dead, 'a call to the alerts path that does not exist').toEqual([])
    return 'no toast and no call to the dead path in 25 s'
  })

  await steps.check('settings-switches-to-bar', 'ui:admin', async () => {
    await openRoute(page, '/settings?tab=preferences')
    const bar = page.locator('[data-testid="st-header-strip-bar"]')
    await expect(bar).toBeVisible({ timeout: 15_000 })
    await bar.click()
    await expect(page.locator('[data-testid="announcement-bar"]')).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('[data-testid="led-ticker"]')).toHaveCount(0)
    expect(await page.evaluate(() => localStorage.getItem('theprotocol:header-strip'))).toBe('bar')
    return 'Preferences > Header strip > Announcement bar: the bar replaces the LED, and the choice is kept'
  })

  let made: number | null = null
  try {
    await steps.check('bar-opens-a-notice', 'ui:admin', async () => {
      const me = await api.json('GET', '/api/v1/developers/me', { token })
      const devId = Number(me.body?.id)
      expect(devId, 'the admin\'s own id').toBeGreaterThan(0)
      const title = `fesuite header strip ${RUN}`
      const res = await api.json('POST', '/api/v1/admin/broadcasts', { token, body: {
        title, body: 'A notice for this test only; it is retracted when the test ends.', broadcast_type: 'info',
        target_developer_id: devId, send_email: false,
      } })
      expect([200, 201], `the notice was not made: ${res.status}`).toContain(res.status)
      made = Number(res.body?.id) || null
      await openRoute(page, '/mission-control')
      const titleEl = page.locator('[data-testid="ab-title"]')
      await expect(page.locator('[data-testid="announcement-bar"]')).toHaveAttribute('data-state', 'items', { timeout: 30_000 })
      // the bar shows the most urgent first: step to this test's notice
      for (let i = 0; i < 25 && (await titleEl.textContent())?.trim() !== title; i++) {
        const next = page.locator('[data-testid="ab-pager"] button').last()
        if (!(await next.count())) break
        await next.click()
      }
      await expect(titleEl).toHaveText(title)
      await page.locator('[data-testid="ab-open"]').click()
      await expect(page.locator(`.nb-modal[aria-label="${title}"]`), 'the press opened THAT broadcast').toBeVisible({ timeout: 10_000 })
      await page.locator('#nb-modal-overlay').click({ position: { x: 5, y: 5 } })
      await expect(page.locator('.nb-modal')).toHaveCount(0)
      await page.locator('[data-testid="ab-mark-read"]').click()
      await expect(titleEl.filter({ hasText: title })).toHaveCount(0, { timeout: 10_000 })
      return `the notice opened in the bell's modal from the bar, and the x marked it read (broadcast ${made})`
    })
  } finally {
    if (made) await api.json('DELETE', `/api/v1/admin/broadcasts/${made}`, { token }).catch(() => undefined)
  }

  await steps.check('chip-opens-the-alerts', 'ui:admin', async () => {
    const chip = page.locator('[data-testid="ab-alerts"]')
    await expect(chip).toBeVisible({ timeout: 15_000 })
    if (read.readable !== true) return `the chip reads "${(await chip.textContent())?.trim()}" (the alert read was not answered)`
    await chip.click()
    expect(await routerArrives(page, '/health-monitor')).toBe('/health-monitor')
    await expect(page.locator('.hm-tab.active')).toContainText('Prometheus', { timeout: 15_000 })
    const count = page.locator('[data-testid="hm-alerts"]')
    await expect(count).toHaveText(/^\d+$/, { timeout: 30_000 })
    return `the chip opened the Prometheus tab; its alert count reads ${(await count.textContent())?.trim()}`
  })

  await steps.check('back-to-the-led', 'ui:admin', async () => {
    await openRoute(page, '/settings?tab=preferences')
    await page.locator('[data-testid="st-header-strip-led"]').click()
    await expect(page.locator('[data-testid="led-ticker"]')).toBeVisible({ timeout: 10_000 })
    await page.evaluate(() => localStorage.setItem('theprotocol:ledTickerMode', 'broadcasts'))
    return 'the LED is back (the default), in broadcasts mode'
  })

  steps.assertChecks()
})
