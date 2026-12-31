/**
 * V0691 91-CW: what the walks of work share (160 to 163: a second delivery after a failed test, work looked at before it is paid, a line
 * erased on two registries, an organization's order won on the other registry). Setup and read-back only: what a walk is about it drives
 * through the page.
 *
 * Every walk here meets the page at two widths, 1,440 and 390 (the phone a person carries; the suite's phone project is wider), each in a
 * window of its own dressed as the suite's own contexts are. A window on the peer registry's console is opened only where the peer's
 * console answers: where it does not, the walk says NOT MEASURED with the reason (peerConsoleAnswers), never red.
 */
import type { Browser, BrowserContext, Page } from '@playwright/test'
import { expect, test, type Api } from './fixtures'
import type { Capture } from './capture'
import { passReconsentWhenever, seedSession } from './accounts'
import { bondFrom, seedVault, type Party } from './commerce'
import { CONSOLE_PATH, PEER_API_URL, PEER_URL } from './env'
import { guardOverlays } from './overlays'
import { routeLocalBuild, seedReturningVisitor } from './target'
import { trackRequests } from './ui'

export const WIDE: [number, number] = [1440, 900]
export const PHONE: [number, number] = [390, 844]
/** The two widths, by the name a step carries. */
export const WIDTHS: Array<[string, [number, number]]> = [['1440', WIDE], ['390', PHONE]]

export interface Shell { c: BrowserContext; page: Page }

/** Who a window is signed in as: a party (a developer with agents), or a developer alone (a person on the peer registry). */
export type Signed = Party | { dev: { token: string } }

/**
 * A signed-in window of its own size, as `who`'s developer, acting as `acting` (one of the party's agents) when one is named. The local
 * build is served only for this registry's own console (support/target.ts): a window on the peer's console (onPeer) is its deployed console.
 */
export async function shellAs(browser: Browser, capture: Capture, who: Signed, acting: string | null, [width, height]: [number, number],
  onPeer = false): Promise<Shell> {
  const c = await browser.newContext({ locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', viewport: { width, height } })
  if (!onPeer) await routeLocalBuild(c)
  await seedReturningVisitor(c)
  await guardOverlays(c, (what) => { test.info().annotations.push({ type: 'overlay-dismissed', description: what }) })
  await seedSession(c, who.dev.token)
  if (acting && 'agents' in who) await seedVault(c, who, acting)
  const page = await c.newPage()
  trackRequests(page)
  await passReconsentWhenever(page)
  capture.attach(page)
  return { c, page }
}

/** A route of the peer registry's own console, the way consoleUrl names one here: <peer origin>/ui/#/route. The bare origin and
 * route (<peer origin>/ourchat/...) is a 404 page: the console lives under its path, and its routes after the '#'. */
export const peerConsoleUrl = (route: string): string =>
  `${PEER_URL.replace(/\/+$/, '')}${CONSOLE_PATH.endsWith('/') ? CONSOLE_PATH : `${CONSOLE_PATH}/`}#${route.startsWith('/') ? route : `/${route}`}`

/**
 * Whether the peer registry's console and API answer: '' when both do, else the reason a walk says NOT MEASURED (no peer configured, or
 * one that does not answer). A peer that does not answer is never a red of this walk.
 */
export async function peerConsoleAnswers(peer: Api | null): Promise<string> {
  if (!PEER_URL || !PEER_API_URL || !peer) return 'no peer registry is configured for this run (FESUITE_PEER_URL)'
  const api = await peer.json('GET', '/api/v1/public/registry-config', {}).catch(() => null)
  if (!api || api.status !== 200) return `the peer registry's API does not answer (registry-config: ${api ? `HTTP ${api.status}` : 'no answer'})`
  const page = await fetch(peerConsoleUrl('/'), { redirect: 'follow', signal: AbortSignal.timeout(20_000) }).catch(() => null)
  if (!page || page.status >= 400) return `the peer registry's console does not answer (${page ? `HTTP ${page.status}` : 'no answer'})`
  return ''
}

/** The order as its own read tells it to `token` (the developer's read names the parties and shows the delivery to them). */
export async function orderOf(api: Api, oid: string, token: string): Promise<any> {
  const r = await api.json('GET', `/api/v1/guild/orders/${encodeURIComponent(oid)}`, { token })
  if (r.status !== 200) throw new Error(`the order's read answered ${r.status}`)
  return r.body
}

/** The agreed test's verdicts as the registry recorded them, oldest first: what each one said and which delivery it judged. */
export async function verdictsOf(api: Api, oid: string): Promise<Array<{ outcome: string; delivery_digest: string }>> {
  const r = await api.json('GET', `/api/v1/acceptance/guild_work_order/${encodeURIComponent(oid)}`, {})
  if (r.status !== 200) throw new Error(`the order's acceptance read answered ${r.status}`)
  return (r.body?.verdicts || []).map((v: any) => v?.verdict || v)
}

/** A time as the order's page prints it (views/GuildOrderPage.vue `when`: toLocaleString in the console's language, here English). */
export const asThePagePrints = (page: Page, iso: string): Promise<string> => page.evaluate((s) =>
  new Date(s).toLocaleString('en', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }), iso)   // 91-CH: services/guild/rounds shortWhen

/**
 * The registry's bond rule, and a bond for each of `bidders`' agents where it asks one: '' when they may bid, else why not. The treasury's
 * backstop where it offers one (it moves no units); else each agent bonds out of its own grant, as 11 deposits one; NOT MEASURED only
 * where neither works. A walk reads its balances after this, so the bond is not counted as a payment.
 */
export async function bondToBid(api: Api, bidders: Party): Promise<string> {
  const cfg = await api.json('GET', '/api/v1/reputation-bond/config', {})
  if (cfg.status !== 200) return `the registry's bond rule could not be read (HTTP ${cfg.status})`
  if (String(cfg.body?.mode || 'off') !== 'enforce') return ''
  for (const a of bidders.agents) {
    let backstop = 'the treasury offers no backstop'
    if (cfg.body?.treasury_backstop) {
      const r = await api.json('POST', `/api/v1/developers/me/agents/${encodeURIComponent(a.did)}/reputation-bond/backstop`, { token: bidders.dev.token, body: {} })
      if (r.status === 200 && ['locked', 'matured'].includes(String(r.body?.status))) continue
      backstop = `the treasury's backstop answered HTTP ${r.status}`
    }
    try {
      await bondFrom(api, bidders.dev, a.did, a.did)
    } catch (e: any) {
      return `this registry asks a bond of ${cfg.body?.amount} ${cfg.body?.currency}: ${backstop}, and a bond out of the bidder's own grant ` +
        `failed (${String(e?.message || e).slice(0, 160)})`
    }
  }
  return ''
}

/** What the order's settlement says it paid (its `settled` event: the payout, the Guild's fee, the payee), as numbers. */
export function settledTerms(read: any): { payout: number; fee: number; payee: string } {
  const e = (read?.events || []).find((x: any) => x?.event_type === 'settled')
  if (!e) throw new Error('the order\'s log holds no settlement')
  const p = typeof e.payload === 'string' ? JSON.parse(e.payload) : (e.payload || {})
  const payout = Number(p.payout)
  const fee = Number(p.fee)
  if (!Number.isFinite(payout) || !Number.isFinite(fee)) throw new Error('the settlement names no payout and fee')
  return { payout, fee, payee: String(p.payee || '') }
}

/** How far the page scrolls sideways (a person at 390 px sees that as a page that runs out). */
export async function sideways(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
}

/** Wait for the registry to say what `read` returns, as a poll with a message (a delivery's verdict is recorded with the delivery). */
export async function untilSaid<T>(read: () => Promise<T>, ok: (v: T) => boolean, message: string, timeout = 30_000): Promise<T> {
  let last: T | undefined
  await expect.poll(async () => { last = await read(); return ok(last) }, { timeout, message }).toBe(true)
  return last as T
}
