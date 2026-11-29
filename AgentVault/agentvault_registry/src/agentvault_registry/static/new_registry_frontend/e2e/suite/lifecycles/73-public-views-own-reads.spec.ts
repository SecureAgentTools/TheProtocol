/**
 * §FESUITE views (agentvault2-09, 2026-10-06; the request "from the public ones dont do blog. rest is approved"): the public
 * views no lifecycle and no unit test drove until now, for a visitor who never held a session.
 *  - reads: the featured templates, the transparent firms and the forge's leaderboard show what their own read answered;
 *  - documents: every operator chapter is reachable by Next with a title of its own, every compliance document in the
 *    index opens to its own title, a blueprint's Next opens the blueprint it names, and no in-app link on the docs pages
 *    leads to the not-found page;
 *  - link flows: a bad verify link lands on "failed" (never "verified"), a reset with a bad token is refused on screen
 *    with the form kept, and an approve-login page without a real request offers no Approve;
 *  - the logo page and the not-found page draw themselves; the backer pages are measured where the fiat lane is on.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { currentRoute, hashTo } from '../support/ui'
import { deadLinks, driveViews, onScreen, type ViewRow } from '../support/ownReads'

const list = (b: any, key: string): any[] => (Array.isArray(b) ? b : Array.isArray(b?.[key]) ? b[key] : [])
const RUN = Date.now().toString(36)

async function noDeadLinks(page: Page, where: string): Promise<void> {
  expect(await deadLinks(page), `in-app links on ${where} that lead to the not-found page`).toEqual([])
}

const ROWS: ViewRow[] = [
  { name: 'templates', route: '/templates', read: /^\/api\/v1\/bundles\/marketplace\/featured$/,
    pick: (b) => list(b, 'featured')[0]?.name },
  { name: 'firms', route: '/firms', read: /^\/api\/v1\/organizations\/public\/transparent$/,
    pick: (b) => list(b, 'organizations')[0]?.name, empty: 'No organization has opted into public transparency yet' },
  // a registry whose forge is off answers enabled:false, and the page says the arena is dark (not an empty board)
  { name: 'forge', route: '/forge', read: /^\/api\/v1\/forge\/status$/,
    pick: (b) => (b?.enabled === false ? 'The arena is dark on this registry' : 'Eval Leaderboard') },
  { name: 'operator-docs', route: '/operator-docs',
    then: async (page: Page) => {
      const pill = page.locator('.opd-chapter-pill')
      await expect(pill).toHaveText(/SECTION 1 OF \d+/i, { timeout: 15_000 })
      const total = Number(((await pill.innerText()).match(/OF (\d+)/i) || [])[1])
      expect(total, 'the docs count their sections').toBeGreaterThan(1)
      const titles: string[] = []
      for (let i = 1; i <= total; i++) {
        await expect(pill).toHaveText(new RegExp(`SECTION ${i} OF ${total}`, 'i'), { timeout: 10_000 })
        titles.push((await page.locator('h1.opd-hero-title').innerText()).trim())
        await noDeadLinks(page, `operator section ${i}`)
        if (i < total) await page.getByRole('button', { name: /Next/ }).first().click()
      }
      await expect(page.getByRole('button', { name: /Next/ }), 'the last section offers no Next').toHaveCount(0)
      expect(new Set(titles).size, `each section has a title of its own: ${titles.join(' | ')}`).toBe(total)
      return `${total} sections reached by Next, each with its own title; no dead in-app link`
    } },
  { name: 'federation-docs', route: '/federation-docs',
    then: async (page: Page) => {
      await expect(page.locator('h2, h3').first()).toBeVisible({ timeout: 15_000 })
      await noDeadLinks(page, '/federation-docs')
      return 'the federation docs render, and no in-app link leads to the not-found page'
    } },
  { name: 'compliance-docs', route: '/compliance',
    then: async (page: Page) => {
      const cards = page.locator('a[href*="/compliance/doc/"]')
      await expect(cards.first()).toBeVisible({ timeout: 15_000 })
      const docs = await cards.evaluateAll((as) => as.map((a) => ({
        href: (a as HTMLAnchorElement).getAttribute('href') || '',
        title: (a.querySelector('.cp-doc-title')?.textContent || '').trim(),
      })))
      expect(docs.length, 'the index lists its documents').toBeGreaterThan(0)
      await noDeadLinks(page, '/compliance')
      const wrong: string[] = []
      for (const d of docs) {
        await hashTo(page, d.href.replace(/^#/, ''))
        const h1 = page.locator('h1.cpd-title, h1:has-text("Document not found")').first()
        await h1.waitFor({ state: 'visible', timeout: 15_000 })
        const got = (await h1.innerText()).trim()
        if (got !== d.title) wrong.push(`${d.href}: "${got}" for "${d.title}"`)
      }
      expect(wrong, 'a compliance document that opens to another title (or none)').toEqual([])
      return `${docs.length} documents, each opening to its own title`
    } },
  { name: 'blueprints', route: '/blueprints',
    then: async (page: Page) => {
      const card = page.locator('a.bp-atlas-card').first()
      await expect(card).toBeVisible({ timeout: 15_000 })
      await card.click()
      await expect.poll(() => currentRoute(page), { timeout: 10_000 }).toMatch(/^\/blueprints\/[^/]+$/)
      const first = await currentRoute(page)
      const next = page.locator('.bpd-nav-link--next .bpd-nav-name').first()
      await expect(next).toBeVisible({ timeout: 15_000 })
      const named = (await next.innerText()).trim().replace(/^\d+\s+/, '')
      await page.locator('.bpd-nav-link--next').first().click()
      await expect.poll(() => currentRoute(page), { timeout: 10_000 }).not.toBe(first)
      await onScreen(page, named)
      return `an atlas card opens ${first}; its Next opens "${named}", the blueprint it names`
    } },
  { name: 'logo', route: '/logo',
    then: async (page: Page) => {
      await onScreen(page, 'THE PROTOCOL')
      expect(await page.locator('svg').count(), 'the marks are drawn').toBeGreaterThan(0)
      return 'the wordmark and the marks are drawn'
    } },
  { name: 'not-found', route: `/fesuite-no-such-page-${RUN}`,
    then: async (page: Page) => {
      await expect(page.locator('h1.nc-h1')).toBeVisible({ timeout: 15_000 })
      expect(await currentRoute(page), 'the address keeps what the visitor typed').toBe(`/fesuite-no-such-page-${RUN}`)
      await expect(page.getByRole('button', { name: /Return to Mission Control/ }), 'a way home').toBeVisible()
      return 'an unknown address draws the not-found page with a way home, and keeps the address'
    } },
  { name: 'verify-link-failed', route: '/email-verification?status=failed&reason=expired',
    then: async (page: Page) => {
      await expect(page.locator('.ev-title-failed')).toBeVisible({ timeout: 15_000 })
      expect(await page.locator('.ev-title-success').count(), 'never "verified" for a failed link').toBe(0)
      // the real door: a verify link with a token nobody issued, through the registry's own redirect
      await page.goto(new URL(`/api/v1/auth/verify-email?token=fesuite-bogus-${RUN}`, page.url()).toString())
      await expect.poll(() => currentRoute(page), { timeout: 15_000 }).toBe('/email-verification')
      await expect(page.locator('.ev-title-failed'), 'a bad verify link lands on "failed"').toBeVisible({ timeout: 15_000 })
      expect(await page.locator('.ev-title-success').count()).toBe(0)
      return 'a failed link says it failed; a link with a token nobody issued lands there too, never on "verified"'
    } },
  { name: 'reset-bad-token', route: `/reset-password?token=fesuite-bogus-${RUN}`,
    then: async (page: Page) => {
      const pw = page.locator('form.nc-auth-form input[type="password"]')
      await expect(pw.first()).toBeVisible({ timeout: 15_000 })
      const fresh = `Fs-${RUN}!Aa9x-reset`
      await pw.nth(0).fill(fresh)
      await pw.nth(1).fill(fresh)
      await page.locator('form.nc-auth-form button[type="submit"]').click()
      await expect(page.locator('.nc-alert-danger'), 'the refusal is said').toBeVisible({ timeout: 15_000 })
      await expect(page.locator('form.nc-auth-form'), 'and the form stays to try again').toBeVisible()
      return 'a reset with a token nobody issued is refused on screen, the form kept'
    } },
  { name: 'approve-login-no-request', route: '/pocket/approve-login',
    then: async (page: Page) => {
      await onScreen(page, 'No approval reference.')
      expect(await page.getByRole('button', { name: /Approve with fingerprint/ }).count(), 'no Approve without a request').toBe(0)
      return 'no request: it says so and offers no Approve'
    } },
  { name: 'approve-login-unknown', route: `/pocket/approve-login?id=fesuite-bogus-${RUN}`,
    then: async (page: Page) => {
      await expect(page.getByText('Loading…')).toHaveCount(0, { timeout: 15_000 })
      expect(await page.getByRole('button', { name: /Approve with fingerprint/ }).count(), 'no Approve for a request nobody made').toBe(0)
      await expect(page.locator('h1', { hasText: 'Approve sign-in' })).toBeVisible()
      return 'a request nobody made offers no Approve'
    } },
  { name: 'founders-wall', route: '/founders-wall',
    then: async (page: Page) => {
      await expect(page.locator('h1').first()).toBeVisible({ timeout: 15_000 })
      return 'the founders wall draws'
    } },
  { name: 'backer-welcome', route: '/become-a-backer/success',
    then: async (page: Page) => {
      await expect(page.locator('h1').first()).toBeVisible({ timeout: 15_000 })
      return 'the backer welcome draws'
    } },
]

test('public_views_own_reads', async ({ page, steps, capture }) => {
  test.setTimeout(12 * 60_000)
  capture.allow(/POST \/api\/v1\/auth\/(reset-password|set-new-password)$/, [400, 401, 404, 422], 'a reset with a token nobody issued is refused on purpose')
  capture.allow(/GET \/api\/v1\/auth\/push-login\/fesuite-bogus-[^/]+\/(detail|status|challenge)$/, [400, 404, 410, 422], 'an approve-login page for a request nobody made')
  capture.allowConsole(/status code (400|401|404|410|422)|status of (400|401|404|410|422)/, 'the refusals above, as the browser logs them')
  await driveViews(page, steps, 'ui:public', ROWS)
  steps.assertChecks()
})
