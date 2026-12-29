/**
 * V0690 90-MT (point 4): "Post a task" is a page of the work desk since 90-GW (/guild?view=post, components/guild/PostTask.vue), no longer
 * the board's dialog. A post lands on the order's own page (/guild/orders/<id>?posted=1), where the poster also chooses a bid (bids side
 * by side), rates and accepts, or takes the task back.
 */
import { expect, type Page } from '@playwright/test'
import { openRoute, routerPath } from './ui'

export const POST_ROUTE = '/guild?view=post'

/** The post page's own fields, by the ids its labels point to. */
export const POST_FIELD = { title: '#gp-title', spec: '#gp-spec', bounty: '#gp-bounty', stake: '#gp-stake' } as const

export interface PostWords { title: string; spec?: string; bounty: number | string; stake?: number | string }

/** Opens the post page and waits for its form: it stands once the acting agent and what it holds were read. */
export async function openPostPage(page: Page): Promise<void> {
  await openRoute(page, POST_ROUTE)
  await expect(page.locator('[data-testid="gp-root"]'), 'the post page stands').toBeVisible({ timeout: 45_000 })
  await expect(page.locator(POST_FIELD.title), 'its form is there').toBeVisible({ timeout: 45_000 })
}

/** Fills what a post needs; a field left out of `w` is left as the page has it. */
export async function fillPost(page: Page, w: PostWords): Promise<void> {
  await page.locator(POST_FIELD.title).fill(w.title)
  if (w.spec !== undefined) await page.locator(POST_FIELD.spec).fill(w.spec)
  await page.locator(POST_FIELD.bounty).fill(String(w.bounty))
  if (w.stake !== undefined) await page.locator(POST_FIELD.stake).fill(String(w.stake))
}

/** The order's id once the page has gone to it after a post, else ''. */
export async function postedOrder(page: Page, timeoutMs = 45_000): Promise<string> {
  await expect.poll(() => routerPath(page), { timeout: timeoutMs, message: "the post goes to the order's own page" })
    .toMatch(/^\/guild\/orders\/[^/]+$/)
  return decodeURIComponent((await routerPath(page)).split('/').pop() || '')
}

/** Presses the post button, whose words name the sum that is set aside, and returns the order's id. */
export async function pressPost(page: Page, bounty: number | string): Promise<string> {
  const button = page.locator('[data-testid="gp-submit"]')
  await expect(button, 'the button names the sum it sets aside').toContainText(String(bounty))
  await button.click()
  const oid = await postedOrder(page)
  await expect(page.locator('[data-testid="gop-posted"]'), 'the order page says it was posted').toBeVisible({ timeout: 30_000 })
  return oid
}
