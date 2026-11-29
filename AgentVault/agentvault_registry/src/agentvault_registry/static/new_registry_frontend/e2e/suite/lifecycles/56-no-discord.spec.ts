/**
 * No Discord on the console's own pages (§FESUITE; his removal, agentvault2-81's §LANDINGTRUTH (13)-(13d), V0555): the
 * landing's nav bar, its footer and its community section, the beta list in every language, and /contact no longer
 * point anyone at a Discord. Operators keep a Discord field for their own registry card: that link is theirs, so this
 * holds what the console says itself, not what an operator or a member writes:
 *   - /contact, read in English and in German: no Discord in its text, no link to Discord;
 *   - every public page a visitor reaches (the router's own list): no link to Discord in the console's own frame of
 *     the page (header, nav, footer), the part that is the same on every page;
 *   - the landing page, which the suite never opens (it embeds the WebGL globe, support/pages.ts NOT_DRIVEN): its
 *     built chunk carries no Discord address and no "Discord" in its text.
 * A frame before V0555 fails this by design: that is the control.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { EXPECTED_REFUSALS, NOT_DRIVEN, appRoutes, landsOnNotDriven, publicConfig } from '../support/pages'
import { openRoute } from '../support/ui'
import { routeLocalBuild } from '../support/target'

const DISCORD_LINK = 'a[href*="discord.gg" i], a[href*="discord.com" i]'

/** The console's own built chunk for a view, by the name vite gives it (LandingPage-<hash>.js), read as text. */
async function chunkText(page: Page, view: string): Promise<{ url: string; text: string }> {
  return page.evaluate(async (name) => {
    const entry = Array.from(document.querySelectorAll('script[type="module"][src]')).map((s) => (s as HTMLScriptElement).src)
    const seen = new Set<string>()
    const queue = [...entry]
    // the entry names its lazy chunks; follow the names (bounded) until the view's own chunk turns up
    while (queue.length && seen.size < 40) {
      const url = queue.shift()!
      if (seen.has(url)) continue
      seen.add(url)
      const text = await (await fetch(url)).text()
      const own = text.match(new RegExp(`assets/${name}-[\\w-]+\\.js`))
      if (own) {
        const u = new URL(`/${own[0]}`, location.origin).href
        return { url: u, text: await (await fetch(u)).text() }
      }
      for (const m of text.matchAll(/assets\/[\w-]+\.js/g)) queue.push(new URL(`/${m[0]}`, location.origin).href)
    }
    return { url: '', text: '' }
  }, view)
}

test('no_discord_on_the_consoles_own_pages', async ({ page, browser, steps, capture }) => {
  test.setTimeout(8 * 60_000)

  await steps.check('contact-names-no-discord', 'ui:public', async () => {
    const said: string[] = []
    for (const lang of ['en', 'de']) {
      const ctx = await browser.newContext({ locale: lang === 'de' ? 'de-DE' : 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
      try {
        await routeLocalBuild(ctx)
        await ctx.addInitScript((l) => { try { localStorage.setItem('locale', l); localStorage.setItem('beta_banner_dismissed', '1') } catch { /* blocked */ } }, lang)
        const p = await ctx.newPage()
        await openRoute(p, '/contact')
        expect(await p.evaluate(() => document.documentElement.lang || ''), `the page rendered ${lang}`).toMatch(new RegExp(`^${lang}`))
        const text = await p.locator('main, #app').first().innerText()
        const links = await p.locator(DISCORD_LINK).count()
        if (/discord/i.test(text)) said.push(`${lang}: the text names Discord`)
        if (links) said.push(`${lang}: ${links} link(s) to Discord`)
      } finally {
        await ctx.close().catch(() => {})
      }
    }
    expect(said, '/contact (his removal: no Discord on the contact page)').toEqual([])
    return '/contact names no Discord and links to none, in English and German'
  })

  await steps.check('no-page-frame-links-to-discord', 'ui:public', async () => {
    await openRoute(page, '/pricing')
    const cfg = await publicConfig(page)
    const visitorRoutes = (await appRoutes(page))
      .filter((r) => r.meta.requiresAuth !== true && !r.meta.requiresRole && !r.meta.requiresAdminFlag && !r.meta.requiresMainframe)
    // a route whose registry flag is off here can redirect into the WebGL landing page (whose chunk is read below)
    const leftOut = visitorRoutes.filter((r) => landsOnNotDriven(r, cfg)).map((r) => r.path)
    const pages = visitorRoutes.map((r) => r.path)
      .filter((p) => !/^\/admin(\/|$)/.test(p) && !NOT_DRIVEN[p] && !leftOut.includes(p))
    // the refusals a public page earns by design, as the route sweep allows them
    for (const e of EXPECTED_REFUSALS.filter((x) => pages.some((r) => x.route.test(r)))) capture.allow(e.call, e.status, e.reason)
    const found: string[] = []
    for (const route of pages) {
      await openRoute(page, route)
      // the console's own frame: header, nav and footer, wherever the layout draws them
      const n = await page.locator(`header ${DISCORD_LINK}, nav ${DISCORD_LINK}, footer ${DISCORD_LINK}`).count()
      if (n) found.push(`${route}: ${n}`)
    }
    expect(found, 'pages whose header, nav or footer links to Discord').toEqual([])
    return `${pages.length} public pages: no link to Discord in their header, nav or footer`
      + (leftOut.length ? `; left out (they redirect to the landing page here): ${leftOut.join(', ')}` : '')
  })

  await steps.check('landing-chunk-names-no-discord', 'ui:public', async () => {
    await openRoute(page, '/pricing')
    const chunk = await chunkText(page, 'LandingPage')
    expect(chunk.url, 'the landing page\'s built chunk was found from the console\'s entry').not.toBe('')
    const addresses = chunk.text.match(/discord\.(?:gg|com)\/[\w./-]*/gi) || []
    const words = chunk.text.match(/\bDiscord\b/g) || []
    expect([...new Set(addresses)], 'Discord addresses in the landing page\'s chunk').toEqual([])
    expect(words.length, '"Discord" in the landing page\'s chunk (his removal: none on the landing, in any part)').toBe(0)
    return `${new URL(chunk.url).pathname}: ${chunk.text.length} characters, no Discord address, no "Discord"`
  })

  steps.assertChecks()
})
