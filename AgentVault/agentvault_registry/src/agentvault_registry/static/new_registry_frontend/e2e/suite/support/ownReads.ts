/**
 * §FESUITE views (agentvault2-09, 2026-10-06): "the page shows what its own read answered", one row per view.
 *
 * A row opens its route and catches the GET the page itself makes (never a second call of the suite's own, so the claim
 * is about the answer the page received): the read must be asked and answered, then a name from that answer must be on
 * screen, or the page's honest empty state when it answered none. A row may add one behaviour of its own (`then`).
 * A guard that sends the route elsewhere on this registry (a switched-off lane) is NOT MEASURED with the route it
 * landed on, never a pass.
 */
import type { Page } from '@playwright/test'
import { expect } from '@playwright/test'
import type { Steps, Tier } from './steps'
import { currentRoute, hashTo, openRoute } from './ui'

export type ViewRow = {
  /** the step names start with it */
  name: string
  /** the route a person opens (a query is kept) */
  route: string
  /** the pathname of the page's own GET that carries what it shows; none: the row has only `then` */
  read?: RegExp
  /** the statuses the read may answer (default: 2xx) */
  answers?: (status: number) => boolean
  /** the text the page must show for this answer; null or '' when the answer names nothing */
  pick?: (body: any, status: number) => string | null | undefined
  /** what the page says when the answer named nothing */
  empty?: string | RegExp
  /** one behaviour of the view, after its read */
  then?: (page: Page, body: any) => Promise<string>
}

/** A visible element carrying `text` (a hidden <option> or a closed drawer does not count). */
export async function onScreen(page: Page, text: string | RegExp, timeout = 15_000): Promise<void> {
  await expect(page.getByText(text).and(page.locator(':visible')).first()).toBeVisible({ timeout })
}

/** The part of a long name a cell shows whole. */
export function cut(s: string): string {
  const t = s.trim()
  return t.length > 40 ? t.slice(0, 40) : t
}

function routePath(route: string): string {
  return route.split('?')[0]
}

/**
 * Drive `rows` in one document: the first row (and any row after a failed one) loads the console; the others move the
 * hash, as a person's navigation does. Each row is a `<name>-reads` step, then `<name>-shows` and `<name>-acts`.
 */
export async function driveViews(page: Page, steps: Steps, tier: Tier, rows: ViewRow[]): Promise<void> {
  let fresh = true
  for (const row of rows) {
    const box: { status?: number; body?: any; path?: string; at?: string } = {}
    const caught = row.read
      ? page.waitForResponse((r) => r.request().method() === 'GET' && row.read!.test(new URL(r.url()).pathname), { timeout: 30_000 })
        .catch(() => null)
      : Promise.resolve(null)
    try {
      if (fresh || row.route.includes('?')) await openRoute(page, row.route)
      else await hashTo(page, row.route)
    } catch { /* a guard may refuse the route: read where the console went below */ }
    box.at = await currentRoute(page).catch(() => '')
    if (box.at !== routePath(row.route)) {
      // (the pending wait settles to null on its own: nothing awaits a read a guard never let happen)
      steps.notMeasured(`${row.name}-reads`, tier, `the console sends ${routePath(row.route)} to ${box.at || 'nothing'} on this registry (a guard or a switched-off lane)`)
      fresh = true
      continue
    }
    if (row.read) {
      const ok = await steps.check(`${row.name}-reads`, tier, async () => {
        const r = await caught
        expect(r, `the page asked nothing matching ${row.read} within 30 s`).not.toBeNull()
        box.status = r!.status()
        box.path = new URL(r!.url()).pathname
        try { box.body = await r!.json() } catch { box.body = null }
        const good = row.answers ? row.answers(box.status) : box.status >= 200 && box.status < 300
        expect(good, `${box.path} answered ${box.status}`).toBe(true)
        return `${row.route} asked GET ${box.path}: ${box.status}`
      })
      fresh = false
      if (!ok) { fresh = true; continue }
      if (row.pick) {
        const want = (row.pick(box.body, box.status!) || '').trim()
        if (want) {
          await steps.check(`${row.name}-shows`, tier, async () => {
            await onScreen(page, cut(want))
            return `shows "${cut(want)}" from its own read`
          })
        } else if (row.empty) {
          await steps.check(`${row.name}-shows`, tier, async () => {
            await onScreen(page, row.empty!)
            return `the read answered none, and the page says so (${row.empty})`
          })
        } else {
          steps.notMeasured(`${row.name}-shows`, tier, `${box.path} answered nothing to name on this registry`)
        }
      }
    } else {
      fresh = false
    }
    if (row.then) {
      const ok = await steps.check(`${row.name}-acts`, tier, () => row.then!(page, box.body))
      if (!ok) fresh = true
    }
  }
}

/**
 * Every in-app link on the page leads to a route the console has (the not-found page is the catch-all, so a link to a
 * page that does not exist resolves to it): asks the app's own router, never a guess at the route table.
 */
export async function deadLinks(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const app = (document.querySelector('#app') as any)?.__vue_app__
    const router = app?.config?.globalProperties?.$router
    if (!router) return ['the app router was not found']
    const hrefs = [...new Set([...document.querySelectorAll('a[href^="#/"]')].map((a) => (a as HTMLAnchorElement).getAttribute('href')!))]
    return hrefs.filter((h) => {
      const r = router.resolve(h.replace(/^#/, ''))
      const last = r.matched[r.matched.length - 1]
      return !last || String(last.path).includes('pathMatch')
    })
  })
}
