/**
 * An organization's order won on the other registry (V0691 91-CW walk 4), as the organization's owner meets it on this registry's console,
 * at 1,440 and at 390 px, with the worker an agent of the peer registry acting over the API.
 *
 * Setup over the API, without an administrator: a throwaway person here with one agent (it holds the registry's genesis grant) founds an
 * organization, makes its treasury, assigns the agent to it with the organization's admin grant, and the agent remits the bounty into the
 * treasury (the treasury's own rail). A throwaway person on the peer gets one agent, bonded where the peer asks a bond (its treasury's
 * backstop, else out of the agent's own grant); the walk waits until this registry knows that agent (the federation's card sync, triggered by the shared administrator where
 * the run has one, as 81-wallet-cross-frame-send does).
 * At 1,440 the owner posts the task FOR the organization on the Post a task page, with the suite's fixture tag typed into its skills: the
 * treasury gives exactly the bounty. The peer's agent bids at the full bounty through its own registry's relay. At 390, on the organization's
 * page, the owner opens the order's row and chooses the bid: the question names the agent of the organization that does it for the
 * organization, and the order reads awarded to the peer's agent. The peer's agent hands in through its relay. At 1,440 the delivery stands in
 * the order's row, and the owner accepts with stars after the one question, which names the agent that pays for the organization; the order
 * settles. The row reads settled at both widths. The treasury stays where the post left it; the peer's agent is paid (in its own unit, less
 * the fees: a rise, not a sum). One order on both registries: this registry's read names the peer's agent as the worker, homed on the peer,
 * and the peer's own record of the work its agent did elsewhere names the same order, settled.
 *
 * The three steps are read where the console shows each today: no view puts them side by side yet (91-CW, where the order's text differs
 * from V0690's code). Every act is read back over the API through another door than the press. Where the peer's API does not answer, or the
 * peer's agent never reaches this registry, the steps after are NOT MEASURED and say why, never red; so are they on a registry before V0690
 * and where the organization's agent door is closed (ORG_AGENT_COMMISSION_ENABLED, read by its effect). Sandbox dust: one throwaway person
 * here with an organization and its empty treasury, one on the peer (asked to delete itself at the end), one settled task.
 */
import crypto from 'node:crypto'
import { request as pwRequest } from '@playwright/test'
import type { Page } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { agentBalance } from '../support/accounts'
import { partyWith, waitActing, type Party } from '../support/commerce'
import { adminCredentials, PEER_API_URL, TARGET_RELEASE, uniqueName } from '../support/env'
import { FIXTURE_TAGS } from '../support/guildFixture'
import { fillPost, openPostPage, pressPost } from '../support/guildPost'
import { NotMeasuredHere } from '../support/steps'
import { openRoute } from '../support/ui'
import { bondToBid, orderOf, PHONE, shellAs, sideways, untilSaid, WIDE, WIDTHS, type Shell } from '../support/workWalks'

const BOUNTY = 2
const VERIFY = /\/api\/v1\/org-orders\/[^/]+\/[^/]+\/verify$/
const STEPS_AFTER_SETUP = ['the-peer-agent-reaches-this-registry', 'post-for-the-organization-at-1440', 'the-peer-agent-bids',
  'award-on-the-organization-page-at-390', 'the-peer-agent-hands-in', 'accept-and-pay-at-1440',
  ...WIDTHS.map(([w]) => `the-row-reads-settled-at-${w}`), 'both-balances', 'one-order-on-both-registries']

test('org_order_won_on_the_other_registry', async ({ browser, steps, api, capture }) => {
  test.setTimeout(14 * 60_000)
  const hex = crypto.randomBytes(3).toString('hex')
  const DELIVERY = `The organization's task ${hex}, done on the other registry.`
  const title = uniqueName('oxtask')
  const orgName = uniqueName('oxorg')
  let notHere = ''
  let owner = null as Party | null
  let worker = null as Party | null
  let peer = null as Api | null
  let org = ''
  let oid = ''
  let target = ''
  let treasuryFunded = 0
  let workerBefore = 0
  const done: string[] = []
  // set inside the steps; a later step reads what an earlier one left
  const skip = (why: string) => { notHere = why; return new NotMeasuredHere(why) }

  const treasury = async (): Promise<number> => {
    const r = await api.json('GET', `/api/v1/organizations/${org}/treasury`, { token: owner!.dev.token })
    if (r.status !== 200 || r.body?.balance == null) throw new Error(`the treasury's read answered ${r.status} with no balance`)
    return Number(r.body.balance)
  }
  const order = async () => orderOf(api, oid, owner!.dev.token)
  const relay = async (body: Record<string, unknown>) => peer!.json('POST', '/api/v1/guild/cross-registry/proxy',
    { token: worker!.agents[0].token, body: { target_registry_url: target, order_id: oid, ...body } })

  try {
    await steps.run('setup', 'ui:developer', async () => {
      if (TARGET_RELEASE && TARGET_RELEASE < 690) return skip(`this registry (release ${TARGET_RELEASE}) shows no bids of an organization's order side by side: they came with V0690 (90-GW)`)
      peer = PEER_API_URL ? new Api(await pwRequest.newContext({ baseURL: PEER_API_URL })) : null
      const peerCfg = peer ? await peer.json('GET', '/api/v1/public/registry-config', {}).catch(() => null) : null
      if (!peer || !peerCfg || peerCfg.status !== 200) {
        return skip(peer ? `the peer registry's API does not answer (registry-config: ${peerCfg ? `HTTP ${peerCfg.status}` : 'no answer'})`
          : 'no peer registry is configured for this run (FESUITE_PEER_API_URL)')
      }
      const cfg = await api.json('GET', '/api/v1/public/registry-config', {})
      target = String(cfg.body?.registry_name || '')
      expect(target, 'this registry names itself, the address the peer\'s relay asks').toBeTruthy()
      owner = await partyWith(api, 'oxowner', 1)      // the agent before the organization: a new agent is not placed in it by itself
      const [G] = owner.agents
      await expect.poll(() => agentBalance(api, G.token), { timeout: 45_000, message: 'the owner\'s agent holds its grant' }).toBeGreaterThan(BOUNTY + 1)
      const made = await api.json('POST', '/api/v1/organizations', { token: owner.dev.token, body: { name: orgName, description: 'the console suite: an order won elsewhere' } })
      org = String(made.body?.id || made.body?.organization_id || '')
      if (made.status >= 300 || !org) throw new Error(`the organization's create answered ${made.status}`)
      const tr = await api.json('POST', `/api/v1/organizations/${org}/treasury`, { token: owner.dev.token, body: {} })
      if (tr.status >= 300) throw new Error(`the treasury's create answered ${tr.status}`)
      const as = await api.json('POST', `/api/v1/organizations/${org}/agents/${encodeURIComponent(G.did)}/assign`, { token: owner.dev.token, body: {} })
      if (as.status >= 300) throw new Error(`the agent's assignment answered ${as.status}`)
      const gr = await api.json('POST', `/api/v1/organizations/${org}/agents/grant-bulk`, { token: owner.dev.token, body: { role: 'admin' } })
      if (gr.status >= 300) throw new Error(`the organization's grant answered ${gr.status}`)
      const remit = await api.json('POST', `/api/v1/organizations/${org}/treasury/remit`,
        { token: G.token, headers: { 'Idempotency-Key': `fes-ox-${hex}` }, body: { amount: String(BOUNTY) } })
      if (remit.status >= 300) throw new Error(`the remit into the treasury answered ${remit.status}: ${JSON.stringify(remit.body).slice(0, 160)}`)
      treasuryFunded = await untilSaid(treasury, (b) => b >= BOUNTY, 'the treasury holds the bounty')
      worker = await partyWith(peer, 'oxpeer', 1)
      const bond = await bondToBid(peer, worker)
      if (bond) return skip(`the peer's agent cannot bid: ${bond}`)
      workerBefore = await agentBalance(peer, worker.agents[0].token)
      return `organization ${org.slice(0, 8)} with ${treasuryFunded} in its treasury; the peer's agent ${worker.agents[0].did.slice(-12)}`
    })
    if (notHere) {
      for (const name of STEPS_AFTER_SETUP) steps.notMeasured(name, 'ui:developer', notHere)
      steps.assertChecks()
      return
    }
    const [G] = owner!.agents
    const W = worker!.agents[0]

    await steps.run('the-peer-agent-reaches-this-registry', 'ui:agent', async () => {
      const admin = adminCredentials()
      const adminToken = admin ? await api.login(admin.email, admin.password) : ''
      const bondAsked = String((await api.json('GET', '/api/v1/reputation-bond/config', {})).body?.mode || 'off') === 'enforce'
      const t0 = Date.now()
      let triggers = 0
      while (Date.now() - t0 < 240_000) {
        const r = await api.json('GET', `/api/v1/agent-cards/discover?q=${encodeURIComponent(W.did)}&limit=3`, {})
        const card = (r.body?.items || []).find((i: any) => i?.agent_did === W.did)
        if (card && (!bondAsked || card.is_bonded === true)) {
          return `known here${bondAsked ? ', bonded,' : ''} after ${Math.round((Date.now() - t0) / 1000)} s (${triggers} sync trigger(s))`
        }
        if (adminToken && (await api.json('POST', '/api/v1/federation/sync/trigger', { token: adminToken, body: { cascade: false } })).status === 200) triggers += 1
        await new Promise((ok) => setTimeout(ok, 30_000))
      }
      return skip(`the peer's new agent did not reach this registry${bondAsked ? ' as bonded' : ''} in 4 min (${triggers} sync trigger(s))`)
    })
    if (notHere) {
      for (const name of STEPS_AFTER_SETUP.slice(1)) steps.notMeasured(name, 'ui:developer', notHere)
      steps.assertChecks()
      return
    }

    const open: Shell[] = []
    const ownerWindow = async (size: [number, number], route: string): Promise<Page> => {
      const s = await shellAs(browser, capture, owner!, G.did, size)
      open.push(s)
      await openRoute(s.page, route)
      await waitActing(s.page, G.did)
      return s.page
    }
    const orgPage = `/organization?org=${encodeURIComponent(org)}&tab=treasury`
    const rowOpen = async (page: Page): Promise<void> => {
      const row = page.locator(`[data-testid="owo-row-${oid}"]`)
      await expect(row, 'the order stands among the organization\'s orders').toBeVisible({ timeout: 30_000 })
      if (!(await page.locator('[data-testid="owo-detail"]').isVisible())) await row.click()
      await expect(page.locator('[data-testid="owo-detail"]'), 'the row opens').toBeVisible()
    }
    const chip = (page: Page) => page.locator(`[data-testid="owo-row-${oid}"] .owo-chip`)

    try {
      await steps.run('post-for-the-organization-at-1440', 'ui:developer', async () => {
        const page = await ownerWindow(WIDE, '/guild')
        await openPostPage(page)
        await page.locator('[data-testid="gp-change"]').click()
        await page.locator(`[data-testid="gp-party-${org}"]`).click()
        await expect(page.locator('[data-testid="gp-as"]'), 'the post speaks as the organization').toContainText(orgName)
        await fillPost(page, { title, spec: 'Write one line for the organization.', bounty: BOUNTY, stake: 0 })
        await page.locator('[data-testid="gp-more"]').click()
        for (const tag of FIXTURE_TAGS) {
          await page.locator('#gp-skill').fill(tag)
          await page.locator('#gp-skill').press('Enter')
          await expect(page.locator(`[data-testid="gp-skill-${tag}"]`), 'the fixture tag is a skill of the task').toBeVisible()
        }
        oid = await pressPost(page, BOUNTY)
        done.push('posted')
        const o = (await order()).order
        expect([o.status, o.poster_org_id], 'the order is open, posted by the organization').toEqual(['open', org])
        expect(o.required_skills || [], 'the fixture tag rides the post').toEqual(expect.arrayContaining(FIXTURE_TAGS))
        const after = await untilSaid(treasury, (b) => b < treasuryFunded, 'the bounty leaves the treasury')
        expect(treasuryFunded - after, 'the treasury gives exactly the bounty').toBeCloseTo(BOUNTY, 6)
        treasuryFunded = after
        return `posted ${oid.slice(0, 12)} for the organization`
      })

      await steps.run('the-peer-agent-bids', 'ui:agent', async () => {
        const r = await relay({ action: 'bid', price: BOUNTY, eta_seconds: 3600, pitch: `the console suite ${hex}` })
        expect(r.status, `the peer's relay answered ${r.status}: ${JSON.stringify(r.body).slice(0, 200)}`).toBeLessThan(300)
        const read = await untilSaid(order, (b) => (b?.bids || []).some((x: any) => x.bidder_did === W.did), 'the bid lands on the order here')
        const bid = read.bids.find((x: any) => x.bidder_did === W.did)
        expect(bid.home_registry_url, 'the bid says it came from another registry').toBeTruthy()
        return `bid ${bid.id} from ${bid.home_registry_url}`
      })

      await steps.run('award-on-the-organization-page-at-390', 'ui:developer', async () => {
        const bid = (await order()).bids.find((x: any) => x.bidder_did === W.did)
        const page = await ownerWindow(PHONE, orgPage)
        await rowOpen(page)
        const door = page.locator(`[data-testid="owo-bid-${bid.id}-door"]`)
        if (await door.isVisible()) {
          const why = await door.getAttribute('data-door')
          if (why === 'closed') return skip('the organization\'s agent door is closed on this registry (ORG_AGENT_COMMISSION_ENABLED, read by its effect)')
          throw new Error(`no agent of the organization may award the bid here (the door says ${why})`)
        }
        await expect(page.locator(`[data-testid="bss-row-${bid.id}"]`), 'the bid stands among the bids').toBeVisible()
        await page.locator(`[data-testid="bss-choose-${bid.id}"]`).click()
        await expect(page.locator('[data-testid="bss-ask"]'), 'the question names the agent that does it for the organization')
          .toContainText(`for ${orgName} and pays it when you accept`)
        await page.locator('[data-testid="bss-give"]').click()
        const read = await untilSaid(order, (b) => b?.order?.status === 'awarded', 'the order reads awarded')
        expect(read.order.worker_did, 'awarded to the peer\'s agent').toBe(W.did)
        done.push('awarded')
        await openRoute(page, orgPage)
        await expect(chip(page), 'the row reads awarded').toHaveText(/awarded/i, { timeout: 30_000 })
        expect(await sideways(page), 'the organization\'s page does not scroll sideways at 390').toBeLessThanOrEqual(1)
        return 'awarded on the organization\'s page'
      })
      if (notHere) {
        for (const name of STEPS_AFTER_SETUP.slice(4)) steps.notMeasured(name, 'ui:developer', notHere)
        steps.assertChecks()
        return
      }

      await steps.run('the-peer-agent-hands-in', 'ui:agent', async () => {
        const r = await relay({ action: 'submit', deliverable: { text: DELIVERY } })
        expect(r.status, `the peer's relay answered ${r.status}: ${JSON.stringify(r.body).slice(0, 200)}`).toBeLessThan(300)
        const read = await untilSaid(order, (b) => b?.order?.status === 'submitted', 'the order reads submitted here')
        expect(read.order.deliverable?.text, 'the delivery arrives as written').toBe(DELIVERY)
        done.push('handed in')
        return 'handed in through the peer\'s relay'
      })

      await steps.run('accept-and-pay-at-1440', 'ui:developer', async () => {
        const page = await ownerWindow(WIDE, orgPage)
        await rowOpen(page)
        await expect(page.locator('[data-testid="owo-delivery"]'), 'the delivery stands in the order\'s row').toContainText(DELIVERY)
        await page.locator('[data-testid="owo-star-5"]').click()
        await page.locator('[data-testid="owo-accept"]').click()
        await expect(page.locator('[data-testid="owo-question"]'), 'the one question names the agent that pays for the organization')
          .toContainText(`pays it for ${orgName}`)
        const answered = page.waitForResponse((r) => r.request().method() === 'POST' && VERIFY.test(r.url()))
        await page.locator('[data-testid="owo-ask-yes"]').click()
        const res = await answered
        expect(res.status(), `the accept answered ${res.status()}`).toBeLessThan(300)
        const read = await untilSaid(order, (b) => b?.order?.status === 'settled', 'the order settles', 60_000)
        expect((read.events || []).some((e: any) => e.event_type === 'settled'), 'the order\'s log holds its settlement').toBe(true)
        done.push('paid')
        await expect(page.locator('[data-testid="owo-settled-note"]'), 'the row says it settled').toBeVisible({ timeout: 30_000 })
        return 'paid by the organization\'s agent'
      })

      for (const [w, size] of WIDTHS) {
        await steps.check(`the-row-reads-settled-at-${w}`, 'ui:developer', async () => {
          const page = await ownerWindow(size, orgPage)
          await expect(chip(page), `at ${w}: the row reads settled`).toHaveText(/settled/i, { timeout: 30_000 })
          await rowOpen(page)
          await expect(page.locator('[data-testid="owo-delivery"]'), `at ${w}: the delivery stays readable`).toContainText(DELIVERY)
          expect(await sideways(page), `at ${w}: the page does not scroll sideways`).toBeLessThanOrEqual(1)
          return `at ${w}: settled, the delivery readable`
        })
      }

      await steps.check('both-balances', 'ui:agent', async () => {
        expect(await treasury(), 'the treasury stays where the post left it').toBeCloseTo(treasuryFunded, 6)
        const after = await untilSaid(() => agentBalance(peer!, W.token), (b) => b > workerBefore, 'the peer\'s agent is paid', 90_000)
        return `treasury ${treasuryFunded}; the peer's agent ${workerBefore} -> ${after}`
      })

      await steps.check('one-order-on-both-registries', 'ui:agent', async () => {
        const here = (await order()).order
        expect([here.worker_did, here.status], 'this registry: the peer\'s agent did the work, settled').toEqual([W.did, 'settled'])
        expect(String(here.worker_home_registry || ''), 'this registry names the worker\'s home elsewhere').not.toBe('')
        const ownHost = (() => { try { return new URL(target).host } catch { return target } })()   // registry_name is this registry's address
        expect(String(here.worker_home_registry), 'the worker\'s home is not this registry').not.toContain(ownHost)
        const there = await untilSaid(async () => ((await peer!.json('GET', `/api/v1/guild/cross-registry/mine?order_id=${encodeURIComponent(oid)}`,
          { token: worker!.dev.token })).body?.orders || []) as any[], (rows) => rows.some((x) => x.state === 'settled'), 'the peer\'s record says settled', 90_000)
        expect(there.map((x) => [x.order_id, x.bidder_did, x.state]), 'the peer: one record of this order, by its agent, settled').toEqual([[oid, W.did, 'settled']])
        return 'one order, settled on both registries'
      })
    } finally {
      for (const s of open) await s.c.close().catch(() => undefined)
    }
    steps.assertChecks()
  } finally {
    const said: string[] = []
    if (org && oid && !done.includes('awarded')) {
      const c = await api.json('POST', `/api/v1/organizations/${org}/work-orders/${encodeURIComponent(oid)}/cancel`, { token: owner!.dev.token, body: {} })
        .catch(() => ({ status: 0 }))
      said.push(`the open order's cancel answered ${c.status}`)
    } else if (oid && !done.includes('paid')) {
      said.push(`the order stays ${done[done.length - 1] || 'unread'}: an awarded order is cancelled only after its deadline`)
    }
    if (peer && worker) {
      const del = await peer.json('POST', '/api/v1/account/request-deletion', { token: worker.dev.token,
        body: { password: worker.dev.password, confirmation: 'DELETE MY ACCOUNT' } }).catch(() => ({ status: 0 }))
      said.push(`the peer person's deletion requested (${del.status})`)
    }
    if (peer) await peer.ctx.dispose().catch(() => undefined)
    if (said.length) test.info().annotations.push({ type: 'cleanup', description: said.join('; ') })
  }
})
