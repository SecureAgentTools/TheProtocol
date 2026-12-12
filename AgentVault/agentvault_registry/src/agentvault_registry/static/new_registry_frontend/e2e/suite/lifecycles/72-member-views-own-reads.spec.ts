/**
 * §FESUITE views (agentvault2-09, 2026-10-06; the request "do the admin and member ones ... do it efficiently"): the member
 * views no lifecycle and no unit test drove until now. A fresh developer with one agent opens each and the page shows what
 * its OWN read answered (support/ownReads.ts): the CI/CD fleet, the community announcements, the federation registries,
 * Pocket's AGORA listings and the frame kit. Four views carry a behaviour instead of a read: Pocket's
 * approvals picker finds the agent, Pocket's Claude page names THIS console's connector, Agent Forge's wizard steps and
 * picks a template, and the forced password change refuses a wrong current password without changing anything.
 * Since V0640 Agent Forge has a read too (agentvault2-66's fix/forge-template-choice): its picker offers only the bundle
 * templates its own GET /onboard/bundle-templates lists, so the row reads that answer, waits for the grid to offer exactly
 * those (the grid shows the whole catalogue until the answer lands, then drops what the registry cannot build), then picks
 * the registry's default (agentvault2-5b, 2026-10-25).
 */
import fs from 'node:fs'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { currentRoute, openRoute } from '../support/ui'
import { driveViews, type ViewRow } from '../support/ownReads'
import { sideScroll, widerThanTheScreen } from '../support/pages'

const list = (b: any, key: string): any[] => (Array.isArray(b) ? b : Array.isArray(b?.[key]) ? b[key] : [])

/** An Agent Forge template's name as its card prints it: the English bundle's words (the suite runs locale en, from the
 *  frontend's root). A template the bundle does not name is one the console cannot offer: the row fails saying so. */
// Template names the product renamed after this suite line's base (its own en.json is older than the consoles it
// drives): V0658 (b) 4a3de6a73 made the "minimal" template the featured starter, "Starter Agent" (was "Minimal SDK").
const FORGE_RENAMED: Record<string, string> = { minimal: 'Starter Agent' }

function forgeTemplateName(id: string): string {
  if (FORGE_RENAMED[id]) return FORGE_RENAMED[id]
  const en = JSON.parse(fs.readFileSync(path.resolve(process.cwd(), 'src/i18n/locales/en.json'), 'utf8'))
  const name = en?.agentForgeView?.steps?.templateIdentity?.templates?.[id]?.name
  if (typeof name !== 'string' || !name.trim()) throw new Error(`the console's English bundle names no Agent Forge template "${id}"`)
  return name.trim()
}

test('member_views_own_reads', async ({ page, context, steps, api, capture, openAs }) => {
  test.setTimeout(12 * 60_000)
  capture.allow(/GET \/api\/v1\/frame-kit\/me$/, 404, 'a frame that does not offer the frame kit answers 404, which the page reads as "not offered here"')
  capture.allow(/POST \/api\/v1\/auth\/change-password$/, 400, 'the forced change is refused on purpose: a wrong current password')
  capture.allow(/GET \/api\/v1\/agents\/by-did\/did%3A/, 404, "Community asks whether each sovereign of its roster lives here; 404 = not here, and it is left out (by design)")
  capture.allowConsole(/status code 400|status of 400|status code 404|status of 404/, 'the two refusals above, as the browser logs them')

  const dev = await registerDeveloper(api, 'views')
  await createAgentApi(api, dev, 'views')
  const mine = await api.json('GET', '/api/v1/developers/me/agents', { token: dev.token })
  const agentName: string = list(mine.body, 'agents')[0]?.name || ''
  await seedSession(context, dev.token)

  const ROWS: ViewRow[] = [
    { name: 'ci-cd', route: '/ci-cd', read: /^\/api\/v1\/developers\/me\/agents$/,
      pick: (b) => list(b, 'agents')[0]?.name },
    { name: 'community', route: '/community', read: /^\/api\/v1\/community\/announcements$/,
      pick: (b) => list(b, 'announcements')[0]?.title },
    // Since T10 (V0669's cut) the page lists the registries it reads from /public/topology (useFederationTopology), not from a second read of
    // /federation/registries: its cards are the topology's frames, direct peers, discovered and cloud operators, each named by `name`
    { name: 'federation-discover', route: '/federation-discover', read: /^\/api\/v1\/public\/topology$/,
      pick: (b) => [...list(b, 'frames'), ...list(b, 'direct_peers'), ...list(b, 'discovered'), ...list(b, 'cloud_operators')][0]?.name },
    // the page lists what can trade (PocketTrade: approved, trading, or no status), not a delisted one: sbx-alpha's
    // answer held 165 delisted of 169 and the first was one of them (2026-10-10, the everything-on census)
    { name: 'pocket-trade', route: '/pocket/trade', read: /^\/api\/v1\/agora\/listings$/,
      pick: (b) => list(b, 'listings').find((l: any) => !l?.status || l.status === 'approved' || l.status === 'trading')?.symbol },
    { name: 'frame-kit', route: '/frame-kit', read: /^\/api\/v1\/frame-kit\/me$/,
      answers: (s) => (s >= 200 && s < 300) || s === 404,
      // a fresh developer has asked for no frame; a frame without the lane says so instead of an error
      pick: (_b, s) => (s === 404 ? 'Frame kits are not offered here' : 'You have not asked for a frame yet') },
    { name: 'pocket-approvals', route: '/pocket/approvals',
      then: async (page: Page) => {
        expect(agentName, 'the developer has an agent to find').toBeTruthy()
        await page.locator('[data-testid="pa-picker-search"]').click()
        const row = page.locator('[data-testid="pa-picker-list"] .pa-pick-row', { hasText: agentName })
        await expect(row.first(), 'the picker lists the agent from its own search').toBeVisible({ timeout: 15_000 })
        await row.first().click()
        await expect(page.locator('[data-testid="pa-picker-search"]'), 'the picked agent names the picker')
          .toHaveAttribute('placeholder', agentName, { timeout: 10_000 })
        return `the picker finds "${agentName}" and picks it`
      } },
    { name: 'pocket-claude', route: '/pocket/claude',
      then: async (page: Page) => {
        const origin = await page.evaluate(() => location.origin)
        const url = (await page.locator('[data-testid="pc-url"]').innerText({ timeout: 15_000 })).trim()
        expect(url.startsWith(origin + '/'), `the connector URL ${url} names this console (${origin})`).toBe(true)
        expect(url, 'the connector is the MCP surface').toContain('/mcp')
        // V0684 84-PB: on a phone the page fits the screen and the whole address can be read (it was cut off)
        const was = page.viewportSize()
        await page.setViewportSize({ width: 390, height: 844 })
        try {
          expect(await sideScroll(page), 'the page does not scroll sideways at 390 px').toBe(0)
          expect((await widerThanTheScreen(page, '.pc-wrap')).over, 'nothing on the page is cut off at 390 px').toEqual([])
          const hidden = await page.locator('[data-testid="pc-url"]').evaluate((el) => el.scrollWidth - el.clientWidth)
          expect(hidden, 'the connector address is whole').toBeLessThanOrEqual(1)
        } finally { if (was) await page.setViewportSize(was) }
        return `the connector URL is this console's: ${url}; the page fits 390 px`
      } },
    // the picker offers what the page's own read listed; a pick made before that answer lands on a card the grid then
    // moves (V0640: three cards until the read answers, two after it on a frame without the full-capacity template)
    { name: 'agent-forge', route: '/agent-forge', read: /^\/api\/v1\/onboard\/bundle-templates$/,
      then: async (page: Page, body: any) => {
        const listed: string[] = Array.isArray(body?.templates) ? body.templates.filter((x: unknown) => typeof x === 'string') : []
        expect(listed.length, `GET /onboard/bundle-templates names a template this registry can build (it answered ${JSON.stringify(body ?? null).slice(0, 160)})`).toBeGreaterThan(0)
        const want = listed.map(forgeTemplateName)
        const stepsList = page.locator('.afg-stepper .afg-step')
        await expect(stepsList.first()).toHaveClass(/afg-step--active/, { timeout: 15_000 })
        const total = await stepsList.count()
        expect(total, 'the wizard names its steps').toBeGreaterThan(2)
        await page.locator('.afg-nav-btn--next').first().click()
        await expect(stepsList.nth(1), 'Next moves to the second step').toHaveClass(/afg-step--active/, { timeout: 10_000 })
        await expect(stepsList.nth(0), 'and marks the first done').toHaveClass(/afg-step--done/)
        const cards = page.locator('.afg-template-card')
        await expect(cards, `the picker offers the ${listed.length} template(s) the registry listed (${listed.join(', ')})`).toHaveCount(listed.length, { timeout: 10_000 })
        const shown = (await cards.locator('.afg-template-name').allInnerTexts()).map((s) => s.trim())
        expect([...shown].sort(), 'and those are the ones it listed').toEqual([...want].sort())
        // the registry's default is what a download without a pick takes (the first one listed): the one picked here
        const dflt = typeof body?.default === 'string' && listed.includes(body.default) ? body.default : listed[0]
        const at = shown.indexOf(forgeTemplateName(dflt))
        await cards.nth(at).click()
        await expect(cards.nth(at), 'the picked template is the selected one').toHaveClass(/afg-template-card--selected/)
        await expect(page.locator('.afg-template-card--selected'), 'and the only one').toHaveCount(1)
        await page.locator('.afg-divider-action').first().click()
        const name = await page.locator('.afg-input').first().inputValue()
        expect(name.trim(), "the template's sample fills the name").not.toBe('')
        return `${total} steps; Next; the picker offers the ${listed.length} template(s) its read listed (${shown.join(', ')}), `
          + `the registry's default "${dflt}" picked and its sample name "${name.trim()}" (nothing deployed)`
      } },
  ]
  await driveViews(page, steps, 'ui:developer', ROWS)

  // the forced password change, as a second developer of its own (a change would end that account's sessions)
  await steps.check('force-password-change-refuses', 'ui:developer', async () => {
    const other = await registerDeveloper(api, 'viewspw')
    const p2 = await openAs(other.token)
    try {
      await openRoute(p2, '/force-password-change')
      const at = await currentRoute(p2)
      expect(at, 'the page opens for a signed-in developer').toBe('/force-password-change')
      const pw = p2.locator('input[type="password"]')
      const fresh = `Fs-${Date.now().toString(36)}!Aa9x`
      await pw.nth(0).fill(`${other.password}-wrong`)
      await pw.nth(1).fill(fresh)
      await pw.nth(2).fill(fresh + 'x')
      await expect(p2.locator('.fpc-submit'), 'a confirmation that differs keeps the change closed').toBeDisabled()
      await pw.nth(2).fill(fresh)
      await expect(p2.locator('.fpc-submit')).toBeEnabled()
      await p2.locator('.fpc-submit').click()
      await expect(p2.locator('.fpc-error'), 'a wrong current password is said').toBeVisible({ timeout: 15_000 })
      expect(await currentRoute(p2), 'and the page stays').toBe('/force-password-change')
      const still = await api.json('POST', '/api/v1/auth/login', { form: { username: other.email, password: other.password } })
      expect(still.status, 'the password did not change').toBe(200)
    } finally {
      await p2.context().close()
    }
    return 'a mismatched confirmation keeps it closed; a wrong current password is refused and nothing changes'
  })
  steps.assertChecks()
})
