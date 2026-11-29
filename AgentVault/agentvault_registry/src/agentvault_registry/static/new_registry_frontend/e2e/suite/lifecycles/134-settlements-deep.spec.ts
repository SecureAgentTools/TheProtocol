/**
 * Settlements, the two admin pages over the federation's dispute settlements (§FESUITE, agentvault2-5b, 2026-10-15; his
 * list of views for deep tests, through agentvault2-61). /settlements and /admin/settlements read the same registry list
 * (GET /federation/disputes/settlements); 71 only reads the second once. The frame admin is shared: logged in over the
 * API, never signed out.
 *   - The tiles are the registry's stats, and each filter shows exactly the settlements of its statuses.
 *   - No amount is named in another currency: the frame's own currency is what registry-config says (SBXA here), so a
 *     label that says AVT on these pages is wrong.
 *   - The second page's numbers are the first page's: two pages over one list must agree.
 *   - The per-peer panel is the registry's peer config; a peer's auto-slash switch and its ceiling reach the registry and
 *     go back. A refused switch (the registry's answer replaced in the browser, so nothing reaches the server) must leave
 *     the switch where the registry holds it and say so where the person is looking.
 *   - A decision (approve or reject) moves a peer's stake: pressed only on a settlement this run made, and making one
 *     needs a peer frame's slash request (NOT MEASURED); the decision door opens and cancels with nothing sent.
 *   - On a phone: the page fits, and the filters and Refresh come free for a finger.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { openRoute } from '../support/ui'
import { sideScroll } from '../support/pages'
import { expectReachable } from '../support/hygiene'

const LIST = '/api/v1/federation/disputes/settlements'
const PEERS = '/api/v1/federation/disputes/peer-slash-config'
// V0660 (k) a1cb74460: three end states of a settlement no peer holds (NOT_DELIVERED, REFUSED, CLOSED), shown as their own
// badge and counted in the Failed filter (stores/settlements.ts)
const STATUS_WORDS = /\b(PENDING_ADMIN_APPROVAL|PENDING_SLASH|SLASHING|SLASHED|SETTLED|FAILED|REJECTED|EXPIRED|NOT_DELIVERED|REFUSED|CLOSED)\b/
const FILTERS: Record<string, string[] | null> = {
  All: null,
  Pending: ['PENDING_SLASH', 'SLASHING', 'PENDING_ADMIN_APPROVAL'],
  Settled: ['SETTLED', 'SLASHED'],
  Failed: ['FAILED', 'EXPIRED', 'REJECTED', 'NOT_DELIVERED', 'REFUSED', 'CLOSED'],
}

/** The value printed above a stats label on /settlements (the label is the value's next sibling). */
const tile = (page: Page, label: RegExp) => page.locator('div.text-sm.text-gray-400', { hasText: label }).first().locator('xpath=preceding-sibling::div[1]')
/** each settlement card's status badge (its own small span) */
const badges = (page: Page) => page.locator('span.rounded-sm.text-xs').filter({ hasText: STATUS_WORDS })

test('settlements_pages_agree_with_the_registry', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(8 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('settlements', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const list = await api.json('GET', LIST, { token })
  if (list.status !== 200) throw new Error(`the settlements list (${list.status}): ${JSON.stringify(list.body).slice(0, 160)}`)
  const all = (list.body?.settlements || []) as any[]
  const stats = list.body?.stats || {}
  const currency = String((await api.json('GET', '/api/v1/public/registry-config')).body?.local_currency || '')
  const peersRead = async () => ((await api.json('GET', PEERS, { token })).body?.peers || []) as any[]
  const peersBefore = await peersRead()
  let touched: any = null

  try {
    await steps.run('the-tiles-are-the-registrys-stats', 'ui:admin', async () => {
      expect(await openRoute(page, '/settlements')).toBe('/settlements')
      await expect(tile(page, /^Total$/), 'the total').toHaveText(String(stats.total ?? 0), { timeout: 20_000 })
      await expect(tile(page, /^Pending$/), 'pending').toHaveText(String(stats.pending ?? 0))
      await expect(tile(page, /^Settled$/), 'settled').toHaveText(String(stats.settled ?? 0))
      await expect(tile(page, /^Failed\/Expired$/), 'failed and expired').toHaveText(String((stats.failed ?? 0) + (stats.expired ?? 0)))
      await a11y(page, 'settlements')
      return `${stats.total ?? 0} settlements (${stats.pending ?? 0} pending, ${stats.settled ?? 0} settled, ${(stats.failed ?? 0) + (stats.expired ?? 0)} failed/expired), as the registry counts`
    })

    for (const [name, statuses] of Object.entries(FILTERS)) {
      await steps.check(`the-${name.toLowerCase()}-filter-shows-its-settlements`, 'ui:admin', async () => {
        await page.locator('button').filter({ hasText: new RegExp(`^${name}$`) }).first().click()
        const want = statuses ? all.filter((s) => statuses.includes(s.status)) : all
        if (!want.length) {
          await expect(badges(page), 'no settlement shown').toHaveCount(0)
          return `${name}: none, as the registry holds`
        }
        await expect(badges(page), `${name}: the settlements of its statuses`).toHaveCount(want.length, { timeout: 15_000 })
        for (const s of want.slice(0, 5)) await expect(page.locator(`a[href$="dispute-${s.dispute_id}"]`).first(), `dispute #${s.dispute_id}`).toBeVisible()
        return `${name}: ${want.length}`
      })
    }

    await steps.check('no-amount-is-named-in-another-currency', 'ui:admin', async () => {
      if (!currency || currency === 'AVT') return new NotMeasuredHere(`the frame's currency is ${currency || 'not said'}: AVT is not another currency here`)
      await page.locator('button').filter({ hasText: /^All$/ }).first().click()
      const text = await page.locator('main, #app').first().innerText()
      const hits = (text.match(/[^\n]{0,30}\bAVT\b[^\n]{0,20}/g) || []).map((h) => h.trim())
      expect(hits, `the frame's currency is ${currency}; these labels name AVT`).toEqual([])
      return `every amount label names ${currency}`
    })

    await steps.check('the-second-page-agrees', 'ui:admin', async () => {
      expect(await openRoute(page, '/admin/settlements')).toBe('/admin/settlements')
      await expect(page.locator('.as-stat-val--cyan').first(), 'its total').toHaveText(Number(stats.total ?? 0).toLocaleString('en-US'), { timeout: 20_000 })
      const pills = (await page.locator('.as-stat-sub-grid').first().innerText()).replace(/\s+/g, ' ')
      expect(pills, 'its settled count').toContain(`✓ ${stats.settled ?? 0}`)
      if (currency && currency !== 'AVT') {
        const text = await page.locator('main, #app').first().innerText()
        const hits = (text.match(/[^\n]{0,30}\bAVT\b[^\n]{0,20}/g) || []).map((h) => h.trim())
        expect(hits, `the frame's currency is ${currency}; these labels on /admin/settlements name AVT`).toEqual([])
      }
      await a11y(page, 'admin-settlements')
      return `/admin/settlements: total ${stats.total ?? 0}, settled ${stats.settled ?? 0}, as on /settlements`
    })

    await steps.run('the-peer-panel-is-the-registrys', 'ui:admin', async () => {
      expect(await openRoute(page, '/settlements')).toBe('/settlements')
      if (!peersBefore.length) return new NotMeasuredHere('no peer has a slash config on this frame (the panel is not drawn)')
      await page.locator('button[aria-controls="peer-auto-slash-list"]').click()
      const panel = page.locator('#peer-auto-slash-list')
      await expect(panel).toBeVisible()
      for (const p of peersBefore) {
        const row = panel.locator('div.flex.items-center.justify-between').filter({ hasText: String(p.name) }).first()
        if (p.auto_slash_enabled) await expect(row.locator('input[type="checkbox"]')).toBeChecked()
        else await expect(row.locator('input[type="checkbox"]')).not.toBeChecked()
        await expect(row.locator('input[type="number"]'), `${p.name}: its ceiling`).toHaveValue(String(p.auto_slash_max_avt ?? 0))
      }
      return `${peersBefore.length} peers, each as the registry holds it`
    })

    await steps.run('a-peer-switch-reaches-the-registry-and-goes-back', 'ui:admin', async () => {
      if (!peersBefore.length) return new NotMeasuredHere('no peer has a slash config on this frame')
      const p = peersBefore[0]
      const row = page.locator('#peer-auto-slash-list div.flex.items-center.justify-between').filter({ hasText: String(p.name) }).first()
      const box = row.locator('input[type="checkbox"]')
      const held = async () => (await peersRead()).find((x) => x.id === p.id)
      touched = p
      const put = () => page.waitForResponse((r) => new URL(r.url()).pathname === `${PEERS}/${p.id}` && r.request().method() === 'PUT')
      let w = put()
      await box.click()
      expect((await w).status(), 'the registry took the switch').toBeLessThan(300)
      expect((await held())?.auto_slash_enabled, 'the registry holds it switched').toBe(!p.auto_slash_enabled)
      w = put()
      await box.click()
      expect((await w).status(), 'and took it back').toBeLessThan(300)
      expect((await held())?.auto_slash_enabled, 'the registry holds it as it was').toBe(!!p.auto_slash_enabled)
      touched = null
      return `${p.name}: auto-slash ${p.auto_slash_enabled ? 'on' : 'off'} -> ${p.auto_slash_enabled ? 'off' : 'on'} -> back`
    })

    await steps.check('a-refused-switch-stays-where-the-registry-holds-it-and-says-so', 'ui:admin', async () => {
      if (!peersBefore.length) return new NotMeasuredHere('no peer has a slash config on this frame')
      const p = peersBefore[0]
      const row = page.locator('#peer-auto-slash-list div.flex.items-center.justify-between').filter({ hasText: String(p.name) }).first()
      const box = row.locator('input[type="checkbox"]')
      // the registry's answer is replaced in the browser: nothing reaches the server
      capture.allow(/^PUT \/api\/v1\/federation\/disputes\/peer-slash-config\/\d+$/, 409, 'the refusal this step makes in the browser')
      await page.route(`**${PEERS}/${p.id}`, (r) => r.request().method() === 'PUT'
        ? r.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'the suite refused this write in the browser' }) })
        : r.continue())
      try {
        await box.click()
        await page.waitForTimeout(1_500)
        const shown = await box.isChecked()
        const said = page.locator('.text-red-400, [role="alert"]').filter({ hasText: /fail|could not|refused|update/i }).first()
        const saidShown = await said.isVisible().catch(() => false)
        const inView = saidShown ? await said.evaluate((el) => { const r = el.getBoundingClientRect(); return r.top < window.innerHeight && r.bottom > 0 }) : false
        expect({ switchShows: shown, refusalSaid: saidShown, saidInView: inView }, 'the switch shows the registry\'s state and the refusal is said in view')
          .toEqual({ switchShows: !!p.auto_slash_enabled, refusalSaid: true, saidInView: true })
      } finally {
        await page.unroute(`**${PEERS}/${p.id}`)
      }
      expect(((await peersRead()).find((x) => x.id === p.id))?.auto_slash_enabled, 'the registry never moved').toBe(!!p.auto_slash_enabled)
      return 'refused: the switch stays as the registry holds it and the page says so in view'
    })

    await steps.run('a-decision-door-opens-and-cancels', 'ui:admin', async () => {
      await page.reload({ waitUntil: 'domcontentloaded' })
      const pending = all.filter((s) => s.status === 'PENDING_ADMIN_APPROVAL')
      if (!pending.length) return new NotMeasuredHere('no settlement waits for an admin decision on this frame')
      let posted = 0
      const count = (r: any) => { if (/\/settlements\/[^/]+\/(approve|reject)$/.test(new URL(r.url()).pathname)) posted++ }
      page.on('request', count)
      await page.locator('button').filter({ hasText: /approve/i }).first().click()
      const modal = page.locator('textarea').first()
      await expect(modal, 'the decision door asks for a reason').toBeVisible()
      await page.locator('button').filter({ hasText: /^cancel$/i }).first().click()
      await expect(modal, 'cancelled, it closes').toHaveCount(0)
      page.off('request', count)
      expect(posted, 'nothing was sent').toBe(0)
      return 'the door opened on a pending settlement and cancelled with nothing sent'
    })

    await steps.run('a-decision-on-a-settlement-of-our-own', 'ui:admin', async () =>
      new NotMeasuredHere('approve or reject moves a peer\'s stake; the suite presses it only on a settlement it made, and making one needs a peer frame\'s slash request'))
  } finally {
    if (touched) {
      await api.json('PUT', `${PEERS}/${touched.id}`, { token, body: { auto_slash_enabled: !!touched.auto_slash_enabled, auto_slash_max_avt: touched.auto_slash_max_avt } })
    }
  }
  steps.assertChecks()
})

test('settlements_on_a_phone @phone-only', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(3 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('settlements-phone', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  await seedSession(context, await api.login(admin!.email, admin!.password))
  await steps.run('the-page-fits-a-phone', 'ui:admin', async () => {
    expect(await openRoute(page, '/settlements')).toBe('/settlements')
    await expect(tile(page, /^Total$/)).toBeVisible({ timeout: 20_000 })
    expect(await sideScroll(page), 'nothing wider than the screen').toBeLessThanOrEqual(1)
    for (const name of ['All', 'Pending', 'Settled', 'Failed']) {
      const b = page.locator('button').filter({ hasText: new RegExp(`^${name}$`) }).first()
      await b.scrollIntoViewIfNeeded()
      await expectReachable(page, b, name)
    }
    const refresh = page.locator('button').filter({ hasText: /refresh/i }).first()
    await refresh.scrollIntoViewIfNeeded()
    await expectReachable(page, refresh, 'Refresh')
    await a11y(page, 'settlements')
    return 'fits; the four filters and Refresh come free'
  })
})
