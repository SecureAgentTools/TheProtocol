/**
 * A failed read is not "none" on the member pages V0575 fixed (§FESUITE, agentvault2-b2, 2026-10-05). Each case opens
 * one page while ONLY the read under test is answered 502 in the browser (every other read answers), and asks two
 * things: the page says that read failed (its notice, or "—" where a number was), and what it drew over the failure
 * before V0575 is absent. Red on V0574 by design (each page drew its "none", its zeros or its "Reading…" for good),
 * green from V0575. A page the console does not show here (a registry flag, a guard) reads NOT MEASURED, naming where it
 * landed (staking where the registry has it off: the route needs staking_enabled). A red says which it was: the page
 * drew its old sentence, or said neither (the case did not reach its place).
 *
 *   staking-positions     /staking/balance + my-positions  "No Active Positions · Stake Now" and 0 staked
 *   contracts-list        /contracts/v2/owned               "Nothing here." or the first-contract card ("No contracts yet.")
 *   profile-metrics       /agent-metrics                   0 requests at a red 0.00% success rate (Performance tab)
 *   details-bond          /agents/{did}/reputation          "Reading the bond…" for good
 *   pocket-blocks         /chat/blocks                      0 and "Nobody is blocked."
 *   operator-license      /operators/me/lifecycle           "No federation license on this registry"
 */
import type { Locator, Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL } from '../support/env'
import { openRoute } from '../support/ui'

interface Case {
  name: string
  path: (did: string) => string
  /** the read(s) under test, by pathname: answered 502, everything else answers */
  fail: RegExp
  /** reaches the place the read feeds (a tab, a row) once the page is open */
  open?: (page: Page) => Promise<void>
  /** what the page shows once the read failed */
  says: (page: Page) => Locator
  /** what it drew over the failure before V0575: absent now */
  claim: (page: Page) => Locator
  claimText: string
}

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** a GET answered 502 is asked once more 2 s later (the client's own retry): the page speaks after that */
const SAYS_MS = 12_000

/** Pages a release moved, the old address redirecting to the new (agentvault2-69, V0643): either is the same page. */
const MOVED: Record<string, string> = { '/staking': '/locks' }

const CASES: Case[] = [
  {
    name: 'staking-positions', path: () => '/staking',
    fail: /^\/api\/v1\/staking\/(balance|my-positions)$/,
    says: (p) => p.locator('[data-testid="stk-positions-failed"]'),
    claim: (p) => p.getByText('No Active Positions'), claimText: '"No Active Positions"',
  },
  {
    // V0689 89-CP: the Contracts tab is components/contracts/ContractList.vue, read from the owner's v2 list; a failed read is
    // its cl-failed notice, and the empty note (cl-none) or the first-contract card is drawn only once figures arrived
    name: 'contracts-list', path: () => '/guild/contracts',
    fail: /^\/api\/v1\/contracts\/v2\/owned$/,
    says: (p) => p.locator('[data-testid="cl-failed"]'),
    claim: (p) => p.locator('[data-testid="cl-none"], [data-testid="contracts-empty"]').or(p.getByText('Nothing here.', { exact: true })),
    claimText: 'the empty note ("Nothing here.") or the first-contract card',
  },
  {
    name: 'profile-metrics', path: (did) => `/agent-profile/${did}`,
    fail: /^\/api\/v1\/agent-metrics\//,
    open: async (p) => { await p.getByRole('tab', { name: 'Performance' }).click() },
    says: (p) => p.locator('[data-testid="ap-metrics-failed"]'),
    claim: (p) => p.locator('.ap-stat-grid'), claimText: 'the performance grid of zeros (0 requests, 0.00% success)',
  },
  {
    name: 'details-bond', path: (did) => `/agent/${encodeURIComponent(did)}`,
    fail: /^\/api\/v1\/agents\/[^/]+\/reputation$/,
    says: (p) => p.locator('[data-testid="agd-bond-failed"]'),
    claim: (p) => p.getByText('Reading the bond…'), claimText: '"Reading the bond…"',
  },
  {
    name: 'pocket-blocks', path: () => '/pocket/ourchat',
    fail: /^\/api\/v1\/chat\/blocks$/,
    open: async (p) => { await p.locator('[data-testid="os-you-settings"]').click(); await p.locator('[data-testid="pm-blocks"]').click() },
    says: (p) => p.locator('[data-testid="pm-blocks-box"] [data-testid="read-failed"]'),
    claim: (p) => p.getByText('Nobody is blocked.'), claimText: '"Nobody is blocked."',
  },
  {
    name: 'operator-license', path: () => '/operator-portal?tab=license',
    fail: /^\/api\/v1\/operators\/me\/lifecycle$/,
    says: (p) => p.locator('.op-license [data-testid="read-failed"]'),
    claim: (p) => p.getByText('No federation license on this registry'), claimText: '"No federation license on this registry"',
  },
]

test('member_reads_say_they_failed', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(10 * 60_000)
  const tier = 'ui:developer'
  const dev = await registerDeveloper(api, 'memberreads')
  const agent = await createAgentApi(api, dev, 'member-reads')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)

  const origin = new URL(BASE_URL).origin
  let failing: RegExp | null = null   // while set, the calls it matches are answered 502
  const handler = async (route: Route) => {
    const u = new URL(route.request().url())
    if (!failing || u.origin !== origin || !failing.test(u.pathname)) return route.fallback()
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  }
  // a page logs the failure it handles: expected here, one read per page fails on purpose
  capture.allowConsole(/[\s\S]*/, 'this lifecycle fails one read per page on purpose')
  await page.route('**/*', handler)
  try {
    for (const c of CASES) {
      const path = c.path(agent.did)
      failing = c.fail
      let landed = ''
      try {
        landed = await openRoute(page, path)
      } catch (e) {
        failing = null
        await steps.check(c.name, tier, async () => { throw new Error(`${path} did not open: ${String((e as Error)?.message || e).slice(0, 200)}`) })
        continue
      }
      // the hash keeps whatever encoding the router wrote back (a DID's colons): compare the decoded routes; a page a
      // release moved (V0643, agentvault2-69's batch 2b: /staking is /locks, its old address redirects) is the same page
      const there = decodeURIComponent(landed.split('?')[0])
      const asked = decodeURIComponent(path.split('?')[0])
      if (there !== asked && there !== MOVED[asked]) {
        failing = null
        steps.notMeasured(c.name, tier, `the console showed ${landed || 'nothing'} for ${path} (a registry flag or a guard): nothing to read here`)
        continue
      }
      await steps.check(c.name, tier, async () => {
        try {
          if (c.open) await c.open(page)
          try {
            await expect(c.says(page).first()).toBeVisible({ timeout: SAYS_MS })
          } catch (e) {
            // a red names what the page did instead: drew its old sentence (the product), or neither (the case)
            const drew = await c.claim(page).first().isVisible().catch(() => false)
            throw new Error(drew
              ? `${c.name}: the page drew ${c.claimText} over a failed read, and did not say the read failed`
              : `${c.name}: the page said neither that the read failed nor ${c.claimText}: the case did not reach its place? `
                + String((e as Error)?.message || e).slice(0, 160))
          }
          // counted ONCE, after the notice: a retrying toBeHidden() passes a claim the page draws and then hides for a
          // moment (a poll's "Loading…"; 09 measured it on V0574)
          expect(await c.claim(page).count(), `${c.name}: ${c.claimText} drawn over a failed read`).toBe(0)
          return `the read answered 502 (injected): the page said so, and ${c.claimText} was not drawn`
        } finally {
          failing = null
        }
      })
    }
  } finally {
    failing = null
    await page.unroute('**/*', handler)
  }
  steps.assertChecks()
})
