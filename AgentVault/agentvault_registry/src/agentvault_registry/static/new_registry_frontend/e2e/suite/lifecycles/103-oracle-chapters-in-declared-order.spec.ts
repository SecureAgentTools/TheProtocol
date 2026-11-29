/**
 * The Oracle's chapters in the ONE declared order (V0672 72-OR2, order gwo_3b3e84c7; the Commander's work room seq 567, 71-OR1's audit): the menu drew six group
 * headers for four sections (chapter 38 sat inside the Build run) and Previous/Next jumped with it. The order is now assets/docs/oracle/_order.json, read by the
 * console; this reads the REAL page against that file, at a desktop width and at a phone's 393 (the phone opens the same menu from its floating button):
 *   menu    - one group header per declared section, in the declared order, and every published chapter number in the declared order;
 *   walk    - Next from the last chapter of each section opens the first of the next section, and from each section's second-last chapter its last;
 *   unknown - a chapter number nothing declares and #/docs/abc say "no such chapter" with the list, instead of silently showing Welcome; a chapter
 *             written with a leading zero still opens without it (#/docs/5 opens 05).
 * A visitor: no sign-in. Nothing is written.
 * V0678 78-LC: every expectation comes from the docs' own order file in the tree the suite runs from (support/oracleOrder.ts), never a copy: the hand
 * copy this file held stopped at chapter 41 when V0676 published 42 to 45, and its "no such chapter" probe, 42, became a chapter.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { routeLocalBuild } from '../support/target'
import { openRoute } from '../support/ui'
import { orderPlan, readDeclaredOrder } from '../support/oracleOrder'

// The declared order is the docs' own file (assets/docs/oracle/_order.json, the file the console renders its menu from), read from the tree the suite
// runs from: a chapter added, moved or published there needs no edit here, and a console that no longer matches its file fails this lifecycle by name.
// (services/oracleOrder.test.ts pins the file against the console's own table; src/e2eSuite/oracleOrderPlan.test.ts pins this plan.)
const PLAN = orderPlan(readDeclaredOrder())
const DECLARED = PLAN.declared
const SECTIONS = PLAN.sections

async function openMenu(page: Page): Promise<void> {
  const phone = page.locator('.orc-mobile-toc-btn').first()
  if (await phone.isVisible().catch(() => false)) await phone.click()
  else await page.locator('.orc-nav-btn', { hasText: /chapters/i }).first().click()
  await page.locator('.orc-menu.orc-menu-open .orc-menu-item').first().waitFor({ state: 'visible', timeout: 15_000 })
}

/** The menu's overlay covers the page while it is open (a person closes it before reading on): close it, so the next step presses the page, not the overlay. */
async function closeMenu(page: Page): Promise<void> {
  await page.locator('.orc-menu-close').click()
  await page.locator('.orc-menu.orc-menu-open').waitFor({ state: 'hidden', timeout: 15_000 })
}

async function chapterShown(page: Page): Promise<string> {
  return page.evaluate(() => (document.querySelector('.orc-hero-bg-num')?.textContent || '').trim())
}

for (const [label, w, h] of [['desktop', 1280, 900], ['phone', 393, 852]] as Array<[string, number, number]>) {
  test(`oracle_chapters_in_declared_order_${label}`, async ({ context, steps }) => {
    test.setTimeout(3 * 60_000)
    const c = await context.browser()!.newContext({ locale: 'en', viewport: { width: w, height: h } })
    await routeLocalBuild(c)
    const page = await c.newPage()

    await steps.check(`menu-${label}`, 'ui:public', async () => {
      await openRoute(page, '/docs/00')
      await openMenu(page)
      const headers = await page.locator('.orc-menu-group').allTextContents()
      expect(headers.map((x) => x.trim()), 'one header per section, in the declared order').toEqual(SECTIONS)
      const nums = await page.locator('.orc-menu-item .orc-menu-num').allTextContents()
      expect(nums.map((x) => x.trim()), `the ${DECLARED.length} chapters, in the declared order`).toEqual(DECLARED)
      await closeMenu(page)
      return `${label}: ${headers.length} headers (${headers.map((x) => x.trim()).join(', ')}), ${nums.length} chapters in the declared order`
    })

    await steps.check(`walk-${label}`, 'ui:public', async () => {
      const goto = async (id: string) => { await openRoute(page, `/docs/${id}`); await page.locator('.orc-article').first().waitFor({ state: 'visible', timeout: 15_000 }) }
      const nextOf = async (id: string) => {
        await goto(id)
        const next = page.locator('.orc-chapter-nav button').last()
        await next.scrollIntoViewIfNeeded()
        await next.click()
        await page.waitForFunction((from) => (document.querySelector('.orc-hero-bg-num')?.textContent || '').trim() !== from, id, { timeout: 15_000 })
        return chapterShown(page)
      }
      const seen: string[] = []
      for (const st of PLAN.lastSteps) {
        expect(await nextOf(st.from), `chapter ${st.to} ends ${st.section} after ${st.from}`).toBe(st.to)
        seen.push(`${st.from} to ${st.to}`)
      }
      for (const b of PLAN.boundaries) {
        expect(await nextOf(b.from), `${b.label}: Next from ${b.from} opens ${b.to}`).toBe(b.to)
        seen.push(`${b.from} to ${b.to}`)
      }
      return `Next from ${seen.join(', ')}`
    })

    await steps.check(`unknown-${label}`, 'ui:public', async () => {
      for (const bad of [PLAN.unknownId, 'abc']) {
        await openRoute(page, `/docs/${bad}`)
        const note = page.locator('[data-testid="orc-unknown-chapter"]')
        await expect(note, `#/docs/${bad} says there is no such chapter`).toBeVisible({ timeout: 15_000 })
        await expect(note).toContainText(bad)
        await page.locator('[data-testid="orc-unknown-list"]').click()
        await page.locator('.orc-menu.orc-menu-open .orc-menu-item').first().waitFor({ state: 'visible', timeout: 15_000 })
        await closeMenu(page)
      }
      const short = PLAN.shortForm
      if (short) {
        await openRoute(page, `/docs/${short.route}`)
        expect(await chapterShown(page), 'a leading zero is optional').toBe(short.id)
        await expect(page.locator('[data-testid="orc-unknown-chapter"]')).toHaveCount(0)
      }
      return `${PLAN.unknownId} and abc say so with the list` + (short ? `; ${short.route} opens chapter ${short.id}` : '; no chapter has a leading zero')
    })
    await c.close()
  })
}
