/**
 * The Oracle's header and the beta banner (V0670 70-V4; the Commander's seq 6444 and his screenshot of the docs): the header was fixed at the top over the
 * banner, so the banner's text ran under the header's controls and its dismiss button could not be pressed; and the chapter pill, centred on the viewport,
 * ran under Search at 1280. A person's test of each control is "does a press at its centre land on it": document.elementFromPoint, never a rectangle.
 *
 * At 1280, 1440 and 1920 (desktop) and 393 (a phone), on chapter 35, in a fresh browser context (the banner shows until dismissed):
 *   shown   - the banner's dismiss, the search control and Chapters (and, where the page draws them, Previous, Next and Exit) each receive a press at their centre;
 *             the header sits below the banner; the chapter pill overlaps no control.
 *   dismiss - pressing the dismiss removes the banner and the header returns to the top, its controls still receiving presses.
 * Previous and Next are not drawn under 600 px and Exit under 768 px (the drawer and the article's own cards replace them): a control the page does not draw is not asked for.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { openRoute } from '../support/ui'
import { routeLocalBuild } from '../support/target'

const SIZES: Array<[number, number]> = [[1280, 800], [1440, 900], [1920, 1000], [393, 852]]
const CONTROLS: Array<[string, string]> = [['the search control', '.orc-search-btn'], ['Chapters', '.orc-nav-controls .orc-nav-btn:nth-of-type(3)'], ['Previous', '.orc-nav-controls .orc-nav-btn:nth-of-type(2)'], ['Next', '.orc-nav-controls .orc-nav-btn:nth-of-type(4)'], ['Exit', '.orc-exit-btn']]

/** What a press at the centre of each selector lands on: 'own' (the control or inside it), a description of what covers it, or 'not drawn'. */
async function pressTargets(page: Page, selectors: Array<[string, string]>): Promise<Record<string, string>> {
  return page.evaluate((sels) => {
    const out: Record<string, string> = {}
    for (const [label, sel] of sels) {
      const el = document.querySelector(sel) as HTMLElement | null
      if (!el) { out[label] = 'not drawn'; continue }
      const r = el.getBoundingClientRect()
      if (!r.width || !r.height || getComputedStyle(el).display === 'none') { out[label] = 'not drawn'; continue }
      const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) as HTMLElement | null
      out[label] = !t ? 'nothing' : el.contains(t) ? 'own' : `${t.tagName.toLowerCase()}.${String(t.className).split(' ')[0]}`
    }
    return out
  }, selectors)
}

async function geometry(page: Page) {
  return page.evaluate(() => {
    const box = (s: string) => { const e = document.querySelector(s) as HTMLElement | null; if (!e) return null; const r = e.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height } }
    const hit = (a: any, b: any) => !!a && !!b && a.w > 0 && b.w > 0 && !(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y)
    const pill = box('.orc-chapter-pill')
    const controls = ['.orc-search-btn', '.orc-nav-controls .orc-nav-btn', '.orc-exit-btn', '.orc-logo'].flatMap((s) => Array.from(document.querySelectorAll(s)).map((e) => { const r = (e as HTMLElement).getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height } }))
    return { header: box('.orc-header'), banner: box('.beta-banner'), pillHits: controls.filter((c) => hit(pill, c)).length, pillDrawn: !!pill && pill.w > 0 }
  })
}

test('oracle_header_clears_the_beta_banner', async ({ context, steps }) => {
  test.setTimeout(4 * 60_000)
  for (const [w, h] of SIZES) {
    const c = await context.browser()!.newContext({ locale: 'en', viewport: { width: w, height: h } })
    await routeLocalBuild(c)
    const page = await c.newPage()
    await openRoute(page, '/docs/35')
    await page.locator('.orc-header').waitFor({ state: 'visible', timeout: 30_000 })
    await page.locator('[data-testid="beta-dismiss"]').waitFor({ state: 'visible', timeout: 15_000 })
    await page.waitForTimeout(1200)   // the header's own transition and the banner's measure settle

    await steps.check(`banner-shown-${w}`, 'ui:public', async () => {
      const t = await pressTargets(page, [['the banner dismiss', '[data-testid="beta-dismiss"]'], ...CONTROLS])
      const covered = Object.entries(t).filter(([, v]) => v !== 'own' && v !== 'not drawn')
      expect(covered, `at ${w} px a press at the centre of these lands on something else: ${JSON.stringify(covered)}`).toEqual([])
      expect(t['the banner dismiss']).toBe('own')
      expect(t['the search control']).toBe('own')
      expect(t['Chapters']).toBe('own')
      const g = await geometry(page)
      expect(g.banner, 'the banner shows').not.toBeNull()
      expect(g.header!.y, `the header sits below the banner (header top ${g.header!.y}, banner bottom ${g.banner!.y + g.banner!.h})`).toBeGreaterThanOrEqual(g.banner!.y + g.banner!.h - 1)
      expect(g.pillHits, `the chapter pill overlaps ${g.pillHits} control(s) at ${w} px`).toBe(0)
      return `at ${w} px each drawn control and the banner's dismiss receive a press; the header is below the banner; the pill overlaps nothing`
    })

    await steps.check(`banner-dismissed-${w}`, 'ui:public', async () => {
      await page.locator('[data-testid="beta-dismiss"]').click({ timeout: 5_000 })
      await expect(page.locator('.beta-banner')).toHaveCount(0)
      await page.waitForTimeout(500)
      const g = await geometry(page)
      expect(g.header!.y, `after the dismiss the header returns to the top (it sits at ${g.header!.y})`).toBeLessThanOrEqual(1)
      const t = await pressTargets(page, CONTROLS)
      const covered = Object.entries(t).filter(([, v]) => v !== 'own' && v !== 'not drawn')
      expect(covered, `after the dismiss at ${w} px: ${JSON.stringify(covered)}`).toEqual([])
      expect(g.pillHits).toBe(0)
      return `at ${w} px the dismiss removes the banner, the header is back at the top and its controls receive presses`
    })
    await c.close()
  }
})
