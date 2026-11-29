/**
 * The Emission policy page (agentvault2-5b, 2026-10-25; W3 and W5 of sessionlogs2026/PLAN_2026-10-25_COMPLIANT_OPENING.md,
 * the request, through agentvault2-69: "the event emission policy which needs hardening and a fe page to check the exact
 * configuration from the fe. i really need it visualized"). The read is agentvault2-d6's GET
 * /api/v1/admin/event-emission-policies/effective (admin_treasury, as its siblings), the page agentvault2-69's
 * /admin/emission-policy (views/AdminEmissionPolicy.vue). The frame admin opens the page and it is held to the read it
 * drew: one row per type the read lists and no other, the gates' modes, every count as the read gave it, the legend
 * against the rows' own marks, each filter against the read (balance, every finding the read counts, a search, the
 * emitter), a row's facts, the comparison with the other frames, and reading again. Then a read that fails: the first
 * one failing says so and its retry reads; a later one failing keeps the last read and says it is old; what the read
 * could not reach (an answer doctored in this browser only: the store and the shadow counts not read) is drawn as not
 * read, never as a number. The page only reads: no write to the policy rows is asked. Last, who opens it: a developer
 * holding admin_treasury alone opens it and its read answers (the grant withdrawn in afterEach); a member is turned away
 * and the read refuses it. Red before V0643, which carries the read and the page.
 */
import type { BrowserContext, Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { registerDeveloper, seedSession } from '../support/accounts'
import type { Developer } from '../support/accounts'
import { BASE_URL, RUN_ID, adminCredentials } from '../support/env'
import { routeLocalBuild } from '../support/target'
import { openRoute, recordToasts, routerPath, toastsSince } from '../support/ui'

const ROUTE = '/admin/emission-policy'
const READ = '/api/v1/admin/event-emission-policies/effective'
const ROWS = '/api/v1/admin/event-emission-policies'
/** the read takes the store's cached counts and asks each peer, every ask bounded by its own timeout */
const READ_MS = 90_000
const SEVERITIES = ['bad', 'warn', 'note', 'clean'] as const
const NOT_READ = 'not read'
const fmt = (n: number) => new Intl.NumberFormat('en').format(n)
const countOf = (n: number | null | undefined) => (n === null || n === undefined ? NOT_READ : fmt(n))

interface Drawn { type: string; sev: string; read: string; store: string; bar: boolean; shadow: string; balance: boolean; noRow: boolean; by: string }

/** The table as the page drew it: one entry per row, in its order. */
async function drawn(page: Page): Promise<Drawn[]> {
  return page.evaluate(() => Array.from(document.querySelectorAll('tr.ep-row')).map((tr) => {
    const store = tr.querySelector('[data-testid="ep-cell-store"]')
    return {
      type: (tr.getAttribute('data-testid') || '').replace(/^ep-row-/, ''),
      sev: tr.getAttribute('data-sev') || '',
      read: store?.getAttribute('data-read') || '',
      store: (store?.querySelector('.ep-count')?.textContent || '').trim(),
      bar: !!store?.querySelector('.ep-mini'),
      shadow: (tr.querySelector('[data-testid="ep-cell-shadow"]')?.textContent || '').trim(),
      balance: !!tr.querySelector('.ep-tag:not(.ep-tag--norow)'),
      noRow: !!tr.querySelector('.ep-tag--norow'),
      by: (tr.querySelector('[data-testid="ep-emitted-by"]')?.textContent || '').replace(/\s+/g, ' ').trim(),
    }
  }))
}
const shownTypes = async (page: Page) => (await drawn(page)).map((r) => r.type).sort()

const isRead = (url: string, method: string) => {
  try { return method === 'GET' && new URL(url).pathname === READ } catch { return false }
}

/** The next answer to the read from now on; null when none came (never rejects, so a page that never asks fails the
 *  step that expected it, not the test's teardown). */
function nextRead(page: Page): Promise<{ status: number; body: any } | null> {
  return page.waitForResponse((r) => isRead(r.url(), r.request().method()), { timeout: READ_MS })
    .then(async (r) => ({ status: r.status(), body: await r.json().catch(() => null) }))
    .catch(() => null)
}

/** Answer the read in this browser only, until the returned undo: with `doctor`, a real answer (`real`, read through
 *  the suite's own API client: route.fetch() runs on the browser server, whose namespace resolves no frame's name) as
 *  `doctor` changes it; without, a 503. Nothing reaches the registry but the real read. */
async function answerRead(page: Page, doctor: ((body: any) => any) | null, real: any = null): Promise<() => Promise<void>> {
  if (doctor && !real) throw new Error('a doctored answer needs the real one to change')
  const origin = new URL(BASE_URL).origin
  const handler = async (route: Route) => {
    const req = route.request()
    if (new URL(req.url()).origin !== origin || !isRead(req.url(), req.method())) return route.fallback()
    if (!doctor) {
      return route.fulfill({ status: 503, contentType: 'application/json', headers: { 'x-fesuite-injected': '503' },
        body: JSON.stringify({ detail: 'injected by the console suite' }) })
    }
    const body = doctor(JSON.parse(JSON.stringify(real)))
    return route.fulfill({ status: 200, contentType: 'application/json', headers: { 'x-fesuite-injected': 'doctored' },
      body: JSON.stringify(body) })
  }
  await page.route('**/api/v1/admin/event-emission-policies/**', handler)
  return async () => { await page.unroute('**/api/v1/admin/event-emission-policies/**', handler) }
}

/** A page of its own for another account (its own context, serving the build under test as the test's does). */
async function pageAs(context: BrowserContext, token: string): Promise<Page> {
  const c = await context.browser()!.newContext({ locale: 'en' })
  await routeLocalBuild(c)
  await seedSession(c, token)
  return c.newPage()
}

async function developerId(api: any, dev: Developer): Promise<number> {
  const me = await api.json('GET', '/api/v1/developers/me', { token: dev.token })
  if (me.status !== 200) throw new Error(`developers/me answered ${me.status}`)
  return Number(me.body.id)
}

let cleanup: (() => Promise<void>) | null = null
test.afterEach(async () => {
  const c = cleanup
  cleanup = null
  if (c) await c()
})

test('admin_emission_policy_page', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('emission-policy', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  capture.allowConsole(/status of 503|status code 503|Service Unavailable/, 'this lifecycle answers the policy read 503 on purpose')
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const writes: string[] = []
  page.on('request', (r) => {
    try {
      const p = new URL(r.url()).pathname
      if (p.startsWith(ROWS) && r.method() !== 'GET') writes.push(`${r.method()} ${p}`)
    } catch { /* not a URL this reads */ }
  })

  let view: any = null
  await steps.run('the-page-draws-the-read', 'ui:admin', async () => {
    const answered = nextRead(page)
    expect(await openRoute(page, ROUTE), 'the frame admin opens the page').toBe(ROUTE)
    const r = await answered
    expect(r, 'the page asks the read').not.toBeNull()
    expect(r!.status, `the read answers (${JSON.stringify(r!.body).slice(0, 160)})`).toBe(200)
    view = r!.body
    expect(Array.isArray(view?.matrix) && view.matrix.length > 0, 'the read lists event types').toBe(true)
    await expect(page.getByTestId('ep-matrix'), 'the table is drawn').toBeVisible({ timeout: 30_000 })
    const n = view.matrix.length
    await expect(page.getByTestId('ep-shown')).toHaveText(`${fmt(n)} of ${fmt(n)} shown`)
    return `${n} types, ${view.summary?.rows} rows in the table; the registry's gate ${view.modes?.registry?.mode}, the TEG's ${view.modes?.teg?.mode}`
  })
  const matrix: any[] = view.matrix
  const byType = new Map<string, any>(matrix.map((r) => [r.event_type, r]))
  const want = (f: (r: any) => boolean) => matrix.filter(f).map((r) => r.event_type).sort()

  await steps.check('one-row-per-type-and-no-other', 'ui:admin', async () => {
    const rows = await drawn(page)
    const seen = new Set(rows.map((r) => r.type))
    const missing = matrix.map((r) => r.event_type).filter((t) => !seen.has(t))
    const extra = rows.map((r) => r.type).filter((t) => !byType.has(t))
    expect({ missing: missing.slice(0, 10), extra: extra.slice(0, 10) }, `${missing.length} missing, ${extra.length} not in the read`)
      .toEqual({ missing: [], extra: [] })
    expect(rows.length, 'each type once').toBe(matrix.length)
    const untagged = rows.filter((r) => byType.get(r.type)?.row === null && !r.noRow).map((r) => r.type)
    const mistagged = rows.filter((r) => byType.get(r.type)?.row && r.noRow).map((r) => r.type)
    expect({ untagged, mistagged }, 'a type with no row in the table says so, and only such a type').toEqual({ untagged: [], mistagged: [] })
    const balance = rows.filter((r) => r.balance !== !!byType.get(r.type)?.balance_moving).map((r) => r.type)
    expect(balance, 'the balance mark on exactly the balance-moving types').toEqual([])
    return `${rows.length} rows drawn, ${rows.filter((r) => r.noRow).length} with no row in the table`
  })

  await steps.check('the-modes-and-reads-as-the-read-says', 'ui:admin', async () => {
    await expect(page.getByTestId('ep-mode-registry')).toHaveAttribute('data-mode', String(view.modes.registry.mode))
    await expect(page.getByTestId('ep-mode-teg')).toHaveAttribute('data-mode', String(view.modes.teg.mode))
    await expect(page.getByTestId('ep-store-read')).toHaveAttribute('data-ok', String(view.store_read === 'ok'))
    await expect(page.getByTestId('ep-shadow-read')).toHaveAttribute('data-ok', String(view.shadow_read === 'ok'))
    return `registry ${view.modes.registry.mode}, TEG ${view.modes.teg.mode}; the store: ${view.store_read}; the shadow counts: ${view.shadow_read}`
  })

  await steps.check('every-count-as-the-read-gave-it', 'ui:admin', async () => {
    const wrong: string[] = []
    for (const d of await drawn(page)) {
      const r = byType.get(d.type)
      if (!r) continue
      const store = countOf(r.store_count)
      if (d.store !== store || d.read !== (store === NOT_READ ? 'no' : 'yes')) wrong.push(`${d.type}: store "${d.store}" (${d.read}), read ${store}`)
      if (store === NOT_READ && d.bar) wrong.push(`${d.type}: a bar for a count not read`)
      const shadow = countOf(r.shadow_would_refuse)
      if (d.shadow !== shadow) wrong.push(`${d.type}: shadow "${d.shadow}", read ${shadow}`)
    }
    expect(wrong.slice(0, 8), `${wrong.length} count(s) drawn otherwise than read`).toEqual([])
    return `${matrix.length} store and shadow counts as read (${matrix.filter((r) => r.store_count === null).length} not read)`
  })

  await steps.check('the-legend-counts-the-rows', 'ui:admin', async () => {
    const rows = await drawn(page)
    const got: Record<string, number> = {}
    for (const s of SEVERITIES) {
      got[s] = Number((await page.getByTestId(`ep-sev-${s}`).locator('b').innerText()).replace(/[^\d]/g, ''))
      expect(got[s], `the legend's ${s} against the rows marked ${s}`).toBe(rows.filter((r) => r.sev === s).length)
    }
    expect(SEVERITIES.reduce((a, s) => a + got[s], 0), 'every type in one bucket').toBe(matrix.length)
    return SEVERITIES.map((s) => `${s} ${got[s]}`).join(', ')
  })

  await steps.check('each-filter-shows-what-the-read-says', 'ui:admin', async () => {
    const said: string[] = []
    await page.getByTestId('ep-filter-balance').click()
    await expect(page.getByTestId('ep-filter-balance')).toHaveAttribute('aria-pressed', 'true')
    await expect.poll(() => shownTypes(page), { message: 'balance: the balance-moving types' }).toEqual(want((r) => r.balance_moving))
    said.push(`balance ${want((r) => r.balance_moving).length}`)
    const codes = Object.entries(view.summary?.findings || {}).filter(([, n]) => Number(n) > 0).map(([c]) => c)
    for (const c of codes) {
      const rows = want((r) => (r.findings || []).includes(c))
      expect(rows.length, `${c}: the read's own count against its rows`).toBe(Number(view.summary.findings[c]))
      const chip = page.getByTestId(`ep-filter-${c}`)
      await expect(chip, `a chip for ${c}`).toBeVisible()
      await chip.click()
      await expect.poll(() => shownTypes(page), { message: `${c}: the types carrying it` }).toEqual(rows)
      await expect(page.getByTestId('ep-finding-text'), `${c}: its sentence`).not.toBeEmpty()
      said.push(`${c} ${rows.length}`)
    }
    await page.getByTestId('ep-filter-any').click()
    await expect.poll(async () => (await drawn(page)).length, { message: 'all types again' }).toBe(matrix.length)

    const probe = String(matrix[Math.floor(matrix.length / 2)].event_type)
    const q = probe.slice(0, Math.max(4, Math.ceil(probe.length / 2))).toLowerCase()
    await page.getByTestId('ep-search').fill(q)
    const found = want((r) => r.event_type.toLowerCase().includes(q) || String(r.row?.description || '').toLowerCase().includes(q))
    await expect.poll(() => shownTypes(page), { message: `the search "${q}"` }).toEqual(found)
    said.push(`"${q}" ${found.length}`)
    await page.getByTestId('ep-search').fill(`no-such-type-${RUN_ID.slice(-6)}`)
    await expect(page.getByTestId('ep-none'), 'a search that matches nothing says so').toBeVisible()
    await page.getByTestId('ep-search').fill('')

    const EMITTERS: Record<string, (r: any) => boolean> = {
      registry: (r) => r.emitted_by.includes('registry'),
      teg: (r) => r.emitted_by.includes('teg'),
      both: (r) => r.emitted_by.includes('registry') && r.emitted_by.includes('teg'),
      none: (r) => !r.emitted_by.length,
    }
    for (const [e, f] of Object.entries(EMITTERS)) {
      await page.getByTestId('ep-emitter').selectOption(e)
      const w = want(f)
      await expect.poll(() => shownTypes(page), { message: `emitted by ${e}` }).toEqual(w)
      if (!w.length) await expect(page.getByTestId('ep-none'), `emitted by ${e}: none, said`).toBeVisible()
      if (e === 'none') {
        const named = (await drawn(page)).filter((r) => !/no code here/.test(r.by)).map((r) => r.type)
        expect(named, 'a type no code here emits says so').toEqual([])
      }
      said.push(`${e} ${w.length}`)
    }
    await page.getByTestId('ep-emitter').selectOption('any')
    await expect.poll(async () => (await drawn(page)).length, { message: 'all types again' }).toBe(matrix.length)
    return said.join(', ')
  })

  await steps.check('a-row-opens-its-facts', 'ui:admin', async () => {
    const said: string[] = []
    const yn = (v: boolean) => (v ? 'yes' : 'no')
    for (const r of [matrix.find((x) => x.row), matrix.find((x) => !x.row)].filter(Boolean)) {
      const et = r.event_type
      const button = page.getByTestId(`ep-row-${et}`).locator('button.ep-et')
      await button.click()
      await expect(button).toHaveAttribute('aria-expanded', 'true')
      const facts = page.getByTestId(`ep-detail-${et}`)
      await expect(facts).toBeVisible()
      const text = (await facts.innerText()).replace(/\s+/g, ' ')
      if (r.row) {
        expect(text).toContain(`the registry may emit: ${yn(r.row.emit_from_registry)}`)
        expect(text).toContain(`the TEG may emit: ${yn(r.row.emit_from_teg)}`)
        expect(text).toContain(`skipped by the projection: ${yn(r.row.skip_in_projection)}`)
        said.push(`${et}: its row's three switches`)
      } else {
        expect(text).toContain('none: each gate decides by its mode')
        said.push(`${et}: no row, said`)
      }
      await button.click()
      await expect(facts).toBeHidden()
    }
    return said.join('; ')
  })

  await steps.check('the-other-frames-are-compared', 'ui:admin', async () => {
    const drift = view.drift
    if (!Array.isArray(drift)) return new NotMeasuredHere('the read carried no comparison with the other frames')
    await expect(page.getByTestId('ep-drift')).toBeVisible()
    if (!drift.length) {
      await expect(page.getByTestId('ep-drift-none')).toBeVisible()
      return 'this registry names no peer to compare with: said'
    }
    const said: string[] = []
    for (const d of drift) {
      await expect(page.getByTestId(`ep-drift-${d.peer}`), `the comparison with ${d.peer}`).toHaveAttribute('data-read', d.read === 'ok' ? 'ok' : 'failed')
      said.push(d.read === 'ok'
        ? `${d.peer}: ${(d.only_here || []).length} only here, ${(d.only_there || []).length} only there, ${(d.differing || []).length} differ`
        : `${d.peer} not read`)
    }
    return said.join('; ')
  })

  await steps.check('read-again-reads-again', 'ui:admin', async () => {
    const answered = nextRead(page)
    await page.getByTestId('ep-refresh').click()
    const r = await answered
    expect(r?.status, 'the second read answers').toBe(200)
    await expect(page.getByTestId('ep-refresh')).toBeEnabled({ timeout: READ_MS })
    await expect(page.getByTestId('ep-matrix')).toBeVisible()
    await expect(page.getByTestId('ep-stale')).toHaveCount(0)
    return `read again: ${r!.body?.matrix?.length} types`
  })

  await steps.check('a-failed-read-says-so-and-its-retry-reads', 'ui:admin', async () => {
    const undo = await answerRead(page, null)
    try {
      const answered = nextRead(page)
      expect(await openRoute(page, ROUTE)).toBe(ROUTE)
      expect((await answered)?.status, 'the refusal reached the page').toBe(503)
      await expect(page.getByTestId('ep-unread'), 'the page says it could not read').toBeVisible({ timeout: 30_000 })
      await expect(page.getByTestId('ep-matrix'), 'and draws no table').toHaveCount(0)
    } finally {
      await undo()
    }
    const answered = nextRead(page)
    await page.getByTestId('ep-unread').getByTestId('read-failed-retry').click()
    expect((await answered)?.status, 'its retry reads').toBe(200)
    await expect(page.getByTestId('ep-matrix'), 'and the table is drawn').toBeVisible({ timeout: 30_000 })
    await expect(page.getByTestId('ep-unread')).toHaveCount(0)
    return 'not read: said, no table; the retry read it'
  })

  await steps.check('a-failed-refresh-keeps-the-last-read', 'ui:admin', async () => {
    const before = (await drawn(page)).length
    const undo = await answerRead(page, null)
    try {
      const answered = nextRead(page)
      await page.getByTestId('ep-refresh').click()
      expect((await answered)?.status).toBe(503)
      await expect(page.getByTestId('ep-stale'), 'the page says this is the read before').toBeVisible({ timeout: 30_000 })
      await expect(page.getByTestId('ep-matrix'), 'and keeps it').toBeVisible()
      expect((await drawn(page)).length).toBe(before)
    } finally {
      await undo()
    }
    const answered = nextRead(page)
    await page.getByTestId('ep-refresh').click()
    expect((await answered)?.status).toBe(200)
    await expect(page.getByTestId('ep-stale'), 'a read that answers clears it').toHaveCount(0, { timeout: 30_000 })
    return `kept the ${before} rows and said they were old; the next read cleared it`
  })

  await steps.check('what-the-read-could-not-reach-is-never-a-number', 'ui:admin', async () => {
    const WHY = 'ReadTimeout: injected by the console suite'
    const real = await api.json('GET', `${READ}?include_drift=true`, { token })
    expect(real.status, 'the read answers the suite\'s own client').toBe(200)
    const undo = await answerRead(page, (body) => {
      body.store_read = WHY
      body.shadow_read = WHY
      for (const r of body.matrix || []) { r.store_count = null; r.shadow_would_refuse = null }
      return body
    }, real.body)
    try {
      const answered = nextRead(page)
      await page.getByTestId('ep-refresh').click()
      expect((await answered)?.status).toBe(200)
      await expect(page.getByTestId('ep-store-read')).toHaveAttribute('data-ok', 'false', { timeout: 30_000 })
      await expect(page.getByTestId('ep-store-read')).toContainText(WHY)
      await expect(page.getByTestId('ep-shadow-read')).toContainText(WHY)
      const rows = await drawn(page)
      const asNumber = rows.filter((r) => r.read !== 'no' || r.store !== NOT_READ || r.bar || r.shadow !== NOT_READ)
        .map((r) => `${r.type}: "${r.store}"/"${r.shadow}"`)
      expect(asNumber.slice(0, 8), `${asNumber.length} count(s) not read drawn as something else`).toEqual([])
    } finally {
      await undo()
    }
    const answered = nextRead(page)
    await page.getByTestId('ep-refresh').click()
    expect((await answered)?.status).toBe(200)
    await expect(page.getByTestId('ep-store-read')).toHaveAttribute('data-ok', String(view.store_read === 'ok'), { timeout: 30_000 })
    return `${matrix.length} counts not read: each "not read", none drawn as 0, no bar`
  })

  await steps.check('the-page-only-reads', 'ui:admin', async () => {
    expect(writes, 'no write to the policy rows was asked').toEqual([])
    return 'every request to the policy rows was a GET'
  })

  const holder = await registerDeveloper(api, 'eptreasury')
  const holderId = await developerId(api, holder)
  cleanup = async () => {
    await api.json('PUT', `/api/v1/admin/developers/${holderId}/admin-flags`, { token, body: { admin_treasury: false } })
  }
  await steps.check('the-treasury-flag-alone-opens-it', 'ui:admin', async () => {
    const g = await api.json('PUT', `/api/v1/admin/developers/${holderId}/admin-flags`, { token, body: { admin_treasury: true } })
    expect(g.status, `the grant (${JSON.stringify(g.body).slice(0, 120)})`).toBeLessThan(300)
    const read = await api.json('GET', `${READ}?include_drift=false`, { token: holder.token })
    if (read.status === 403 && /2FA|second factor/i.test(JSON.stringify(read.body))) {
      return new NotMeasuredHere('this frame asks an admin for a second factor and a fresh account has none (REQUIRE_ADMIN_2FA)')
    }
    expect(read.status, `the read answers a treasury-only admin (${JSON.stringify(read.body).slice(0, 120)})`).toBe(200)
    const p2 = await pageAs(context, holder.token)
    try {
      const answered = nextRead(p2)
      expect(await openRoute(p2, ROUTE), 'a treasury-only admin opens the page').toBe(ROUTE)
      expect((await answered)?.status).toBe(200)
      await expect(p2.getByTestId('ep-matrix')).toBeVisible({ timeout: 30_000 })
    } finally {
      await p2.context().close()
    }
    return 'admin_treasury alone: the read answers and the page draws it'
  })

  await steps.check('a-member-is-turned-away', 'ui:developer', async () => {
    const member = await registerDeveloper(api, 'epmember')
    const read = await api.json('GET', `${READ}?include_drift=false`, { token: member.token })
    expect(read.status, 'the read refuses a member').toBe(403)
    const p3 = await pageAs(context, member.token)
    try {
      let asked = 0
      p3.on('request', (r) => { if (isRead(r.url(), r.method())) asked++ })
      await recordToasts(p3)
      const since = Date.now()
      const landed = await openRoute(p3, ROUTE)
      // the guard refuses a member's navigation (router/index.ts: requiresRole 'admin', next(false)): on a first load the
      // address still names the page while the router stays where it was, so the ROUTER is asked, never the address
      const at = await routerPath(p3)
      expect(at, 'the console\'s router does not take a member to the page').not.toBe(ROUTE)
      expect(await p3.getByTestId('ep-root').count(), 'the page never draws for a member').toBe(0)
      expect(asked, 'and never asks the read').toBe(0)
      const said = (await toastsSince(p3, since)).filter((t) => /Access Restricted|requires admin/i.test(t))
      expect(said.length, 'the console says why it turned the member away').toBeGreaterThan(0)
      const shown = await p3.evaluate(() => (document.querySelector('#app')?.textContent || '').replace(/\s+/g, ' ').trim().length)
      return `a member: the read answers 403; the console refuses the route (router at ${at || 'no route'}, address ${landed}, ` +
        `${shown} characters on screen) and says: ${said[0]}`
    } finally {
      await p3.context().close()
    }
  })
  steps.assertChecks()
})
