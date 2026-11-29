/**
 * V0672 72-T2: fail the registry's calls in the browser WITHOUT holding anything else.
 *
 * `page.route(...)` makes Playwright pause EVERY request of the page at the Fetch domain and decide in Node whether the route wants it, whatever its URL predicate
 * says. A request the suite holds loses Chromium's own retry of a refused HTTP/2 stream (nginx's request limit on the connection): the recovery sweep's cold loads
 * lost the ENTRY's own preloaded imports that way (fes-20261122T131607Z-b230: 16 files, before any API call, index.js never ran; Capture.interceptionDrop). This
 * installs the interception through the Fetch domain DIRECTLY with URL patterns that name only the registry's calls (support/registryCalls.ts), so a static asset
 * is never paused and Chromium retries a refused stream for it as it does for a person. A paused call that the sweep is not failing at that moment is continued.
 * The answer carries `x-fesuite-injected`, as the route's did (support/capture.ts does not judge an injected answer).
 */
import type { Page } from '@playwright/test'
import { REGISTRY_CALL, registryCallPatterns } from './registryCalls'

/** What a failer holds: the Fetch patterns it enables and the exact test a paused call must pass. Default: the registry's calls. */
export interface FailerScope { patterns: string[], match: (u: URL) => boolean }

export interface InjectedAnswer { status: number, contentType: string, headers: Record<string, string>, body: string }

export interface NarrowFailer { remove(): Promise<void> }

export async function installNarrowFailer(page: Page, origin: string, answer: InjectedAnswer, onHit: (url: URL, method: string) => void,
  active: () => boolean, scope?: FailerScope): Promise<NarrowFailer> {
  const matches = scope?.match ?? ((u: URL) => REGISTRY_CALL.test(u.pathname))
  const cdp = await page.context().newCDPSession(page)
  const headers = Object.entries({ 'content-type': answer.contentType, ...answer.headers }).map(([name, value]) => ({ name, value }))
  const body = Buffer.from(answer.body).toString('base64')
  cdp.on('Fetch.requestPaused', (ev: { requestId: string, request: { url: string, method: string } }) => {
    let hit = false
    try {
      const u = new URL(ev.request.url)
      hit = active() && u.origin === origin && matches(u)
      if (hit) onHit(u, ev.request.method)
    } catch { /* not a URL: let it through */ }
    const done = hit
      ? cdp.send('Fetch.fulfillRequest', { requestId: ev.requestId, responseCode: answer.status, responseHeaders: headers, body })
      : cdp.send('Fetch.continueRequest', { requestId: ev.requestId })
    done.catch(() => { /* the request ended (navigation, abort) before we answered it */ })
  })
  await cdp.send('Fetch.enable', { patterns: (scope?.patterns ?? registryCallPatterns(origin)).map((urlPattern) => ({ urlPattern, requestStage: 'Request' as const })) })
  return {
    async remove() {
      try { await cdp.send('Fetch.disable') } catch { /* the page closed */ }
      try { await cdp.detach() } catch { /* already detached */ }
    },
  }
}
