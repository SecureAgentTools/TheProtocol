/**
 * The Guild's new pages, as a person meets them (V0690 90-MT point 4; the pages are 90-GW's): Post a task, the bids of one's own task side by
 * side, the finder that names an agent by name, and Network (the tasks of other registries), each at a desktop width and at a phone's 390 px.
 *
 * Post a task: the two sides stand (what you write, and what others will see with what happens to your units), the preview follows the
 * form, and the button names the sum it sets aside. What was typed is still there when the page is left and opened again. The task is posted
 * once, at the desktop width, with the suite's fixture tag typed into its skills (support/guildFixture.ts), so the board leaves it out.
 * Two agents of another person bid over the API, each bonded by the treasury's backstop where the registry asks a bond (it moves no units);
 * where the registry asks one and backstops none, the bids are not measured and say why, since a bond a run deposits outlives the run.
 * The poster reads the bids side by side: each bid's price, time and words, the best price and the first time said in words, and a press on
 * a column that sorts by it. Choose opens one question that names the price (its sentence changes with 90-GP: only the price is checked), and
 * Back closes it. The poster takes the task back, and the whole bounty comes back; "Post it again" on that ended task opens the form filled.
 * The finder lists an agent by its name and the choice is shown by name; Change clears it. With an agent named, the box that gives the task
 * to them at once (90-GP) is pressed where a finger lands on it: its words and the preview name the sum, Change takes the name and the box
 * away, and the same agent named again comes with the box off (the flag belongs to the name it was set for). Network names every registry that did not answer
 * and opens a task of another registry with its text, or with the sentence that its registry sent none.
 *
 * Nothing is awarded here (21-guild walks an award to its payment). Sandbox dust: two throwaway people, three agents, one cancelled task.
 */
import type { BrowserContext, Page } from '@playwright/test'
import { test, expect, type Api } from '../support/fixtures'
import { agentBalance, seedSession } from '../support/accounts'
import { partyWith, seedVault, stillFrame, waitActing, type Party } from '../support/commerce'
import { uniqueName } from '../support/env'
import { cancelIfOpen, FIXTURE_TAGS } from '../support/guildFixture'
import { fillPost, openPostPage, POST_FIELD, pressPost } from '../support/guildPost'
import { expectReachable } from '../support/hygiene'
import { layoutReading } from '../support/layout'
import { NotMeasuredHere } from '../support/steps'
import { routeLocalBuild } from '../support/target'
import { openRoute, routerPath } from '../support/ui'

const BOUNTY = 3
const WIDTHS: Array<[string, number, number]> = [['wide', 1280, 900], ['phone', 390, 1600]]
const HARD = new Set(['text-over-text', 'text-cut', 'text-spills', 'off-screen'])

/** What a person would see wrong in the part of the page that is this walk's: a page that scrolls sideways, and text that runs out. */
async function runsOut(page: Page, root: string, phone: boolean): Promise<string[]> {
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  const looks = (await layoutReading(page, phone)).filter((l) => HARD.has(l.kind) && l.where.includes(root))
  return [...(wide > 1 ? [`the page scrolls sideways by ${wide} px`] : []), ...looks.map((l) => `${l.kind} at ${l.where}: ${l.detail}`)]
}

async function widthContext(context: BrowserContext, w: number, h: number, party: Party, acting: string): Promise<{ c: BrowserContext; page: Page }> {
  const c = await context.browser()!.newContext({ locale: 'en', viewport: { width: w, height: h } })
  await routeLocalBuild(c)
  await seedSession(c, party.dev.token)
  await seedVault(c, party, acting)
  return { c, page: await c.newPage() }
}

/** The registry's bond rule, and a bond from the treasury's backstop for each bidder where it asks one: '' when they may bid, else why not. */
async function bidderBonds(api: Api, bidders: Party): Promise<string> {
  const cfg = await api.json('GET', '/api/v1/reputation-bond/config', {})
  if (cfg.status !== 200) return `the registry's bond rule could not be read (HTTP ${cfg.status})`
  if (String(cfg.body?.mode || 'off') !== 'enforce') return ''
  if (!cfg.body?.treasury_backstop) {
    return `this registry asks a bond of ${cfg.body?.amount} ${cfg.body?.currency} and backstops none from its treasury; a bond a run deposits ` +
      `stays locked past the run (its maturity rule and ${cfg.body?.release_cooldown_days} days after it), so the run deposits none`
  }
  for (const a of bidders.agents) {
    const r = await api.json('POST', `/api/v1/developers/me/agents/${encodeURIComponent(a.did)}/reputation-bond/backstop`, { token: bidders.dev.token, body: {} })
    if (r.status !== 200 || !['locked', 'matured'].includes(String(r.body?.status))) return `the treasury's backstop left a bidder without a bond (HTTP ${r.status})`
  }
  return ''
}

let leftOpen: (() => Promise<string>) | null = null
test.afterEach(async () => {
  const cleanup = leftOpen
  leftOpen = null
  if (cleanup) test.info().annotations.push({ type: 'cleanup', description: await cleanup() })
})

test('guild_post_network_bids_side_by_side', async ({ context, steps, api, a11y }) => {
  test.setTimeout(12 * 60_000)
  const poster = await partyWith(api, 'gwposter', 1)
  const bidders = await partyWith(api, 'gwbidder', 2)
  const [P] = poster.agents
  const [B1, B2] = bidders.agents
  const title = uniqueName('gwtask')
  const spec = 'Count the words of the attached note and name the three longest.'
  let oid = ''
  leftOpen = () => cancelIfOpen(api, { oid, title, devToken: poster.dev.token, agentToken: P.token })
  const bids: Record<string, number> = {}
  let noBids = ''
  let before = 0

  const order = async () => (oid ? (await api.json('GET', `/api/v1/guild/orders/${encodeURIComponent(oid)}`, { token: poster.dev.token })).body : null)

  await steps.run('setup', 'ui:developer', async () => {
    await expect.poll(() => agentBalance(api, P.token), { timeout: 45_000, message: 'the poster holds its grant' }).toBeGreaterThan(BOUNTY)
    before = await agentBalance(api, P.token)
    noBids = await bidderBonds(api, bidders)
    return `poster holds ${before}; ${noBids ? `bids: ${noBids}` : 'both bidders may bid'}`
  })

  const pages: Record<string, { c: BrowserContext; page: Page }> = {}
  for (const [label, w, h] of WIDTHS) pages[label] = await widthContext(context, w, h, poster, P.did)

  try {
    for (const [label, w] of WIDTHS) {
      const { page } = pages[label]
      const phone = label === 'phone'
      await steps.check(`post-page-${label}`, 'ui:agent', async () => {
        await openRoute(page, '/guild')
        await waitActing(page, P.did)
        await openPostPage(page)
        await fillPost(page, { title, spec, bounty: BOUNTY, stake: 0 })
        await expect(page.locator('[data-testid="gp-preview-title"]'), 'what others will see follows the title').toHaveText(title)
        await expect(page.locator('[data-testid="gp-steps"]'), 'what happens to your units names the sum').toContainText(String(BOUNTY))
        await expect(page.locator('[data-testid="gp-submit"]'), 'the button names the sum it sets aside').toContainText(String(BOUNTY))
        const form = await page.locator('[data-testid="gp-submit"]').boundingBox()
        const side = await page.locator('[data-testid="gp-side"]').boundingBox()
        expect(form && side, 'both sides are drawn').toBeTruthy()
        if (w >= 1040) expect(side!.x, 'from 1,040 px what others see stands beside the form').toBeGreaterThan(form!.x + form!.width - 1)
        else expect(side!.y, 'below 1,040 px it stands below the button').toBeGreaterThan(form!.y)
        await stillFrame(page)
        expect(await runsOut(page, 'gp', phone), 'nothing runs out of the post page').toEqual([])
        if (!phone) await a11y(page, 'guild-post-page')
        return `${label}: two sides, the preview and the button follow the form`
      })

      await steps.check(`post-keeps-what-was-typed-${label}`, 'ui:agent', async () => {
        await openRoute(page, '/guild/my-orders')
        await openPostPage(page)
        await expect(page.locator(POST_FIELD.title), 'the title is kept on this device').toHaveValue(title)
        await expect(page.locator(POST_FIELD.spec), 'and the task').toHaveValue(spec)
        await expect(page.locator(POST_FIELD.bounty), 'and what it pays').toHaveValue(String(BOUNTY))
        return `${label}: left and opened again, the draft stands`
      })
    }

    await steps.run('post-once', 'ui:agent', async () => {
      const { page } = pages.wide
      await page.locator('[data-testid="gp-more"]').click()
      for (const tag of FIXTURE_TAGS) {
        await page.locator('#gp-skill').fill(tag)
        await page.locator('#gp-skill').press('Enter')
        await expect(page.locator(`[data-testid="gp-skill-${tag}"]`), 'the fixture tag is a skill of the task').toBeVisible()
      }
      oid = await pressPost(page, BOUNTY)
      await expect.poll(async () => (await order())?.order?.status, { timeout: 30_000, message: 'the task is open' }).toBe('open')
      await expect.poll(async () => before - (await agentBalance(api, P.token)), { timeout: 30_000, message: 'the bounty is set aside once' }).toBeCloseTo(BOUNTY, 6)
      const skills = (await order())?.order?.required_skills || []
      expect(skills, 'the fixture tag rides the post').toEqual(expect.arrayContaining(FIXTURE_TAGS))
      return `posted ${oid.slice(0, 12)}; ${BOUNTY} set aside`
    })

    if (noBids) {
      for (const [label] of WIDTHS) steps.notMeasured(`bids-side-by-side-${label}`, 'ui:agent', noBids)
    } else {
      await steps.run('two-bids', 'ui:agent', async () => {
        for (const [a, price, eta, words] of [[B1, 2, 7200, 'Done within two hours, counted twice.'], [B2, 3, 3600, 'Within the hour.']] as const) {
          const r = await api.json('POST', `/api/v1/guild/orders/${encodeURIComponent(oid)}/bids`, { token: a.token, body: { price, eta_seconds: eta, pitch: words } })
          expect(r.status, `a bid of ${price}: ${JSON.stringify(r.body).slice(0, 200)}`).toBeLessThan(300)
        }
        for (const b of (await order())?.bids || []) bids[String(b.bidder_did)] = Number(b.id)
        expect(Object.keys(bids).length, 'both bids are on the task').toBe(2)
        return 'two bids: 2 in two hours, 3 in one hour'
      })

      for (const [label] of WIDTHS) {
        const { page } = pages[label]
        await steps.check(`bids-side-by-side-${label}`, 'ui:agent', async () => {
          await openRoute(page, `/guild/orders/${encodeURIComponent(oid)}`)
          const one = page.locator(`[data-testid="bss-row-${bids[B1.did]}"]`)
          const two = page.locator(`[data-testid="bss-row-${bids[B2.did]}"]`)
          await expect(one, "the first bid stands beside the other").toBeVisible({ timeout: 30_000 })
          await expect(two).toBeVisible()
          await expect(one, 'its words').toContainText('counted twice')
          await expect(one, 'the lowest price says so in words').toContainText(/lowest/i)
          await expect(two, 'the first to be done says so in words').toContainText(/first/i)
          await expect(one, 'and not the other one').not.toContainText(/first/i)
          await page.locator('[data-testid="bss-sort-price"]').click()
          await expect(page.locator('[data-testid^="bss-row-"]').first(), 'a press on Price sorts by it').toHaveAttribute('data-testid', `bss-row-${bids[B1.did]}`)
          await page.locator('[data-testid="bss-sort-eta"]').click()
          await expect(page.locator('[data-testid^="bss-row-"]').first(), 'a press on Done in sorts by it').toHaveAttribute('data-testid', `bss-row-${bids[B2.did]}`)
          await page.locator(`[data-testid="bss-choose-${bids[B1.did]}"]`).click()
          const ask = page.locator('[data-testid="bss-ask"]')
          await expect(ask, 'Choose asks one question first').toBeVisible()
          await expect(ask, 'the question names the price').toContainText('2')
          await page.locator('[data-testid="bss-back"]').click()
          await expect(ask, 'Back closes it, and nothing is given').toHaveCount(0)
          expect((await order())?.order?.status, 'the task is still open').toBe('open')
          await stillFrame(page)
          expect(await runsOut(page, 'bss', label === 'phone'), 'nothing runs out of the bids').toEqual([])
          if (label === 'wide') await a11y(page, 'guild-bids-side-by-side')
          return `${label}: two bids side by side, lowest and first in words, sorted by a press, one question and back`
        })
      }
    }

    await steps.run('take-back-and-post-again', 'ui:agent', async () => {
      const { page } = pages.wide
      await openRoute(page, `/guild/orders/${encodeURIComponent(oid)}`)
      await page.locator('[data-testid="gop-cancel"]').click()
      // V0690 90-GD: the take-back asks once first; the bounty comes back only on the yes
      await expect(page.locator('[data-testid="gop-ask"]'), 'one question before the task is taken back').toBeVisible()
      expect(String((await order())?.order?.status || ''), 'nothing is taken back before the yes').toBe('open')
      await page.locator('[data-testid="gop-ask-yes"]').click()
      await expect.poll(async () => String((await order())?.order?.status || ''), { timeout: 30_000 }).toMatch(/cancel|refund/)
      await expect.poll(async () => before - (await agentBalance(api, P.token)), { timeout: 30_000, message: 'the whole bounty comes back' }).toBeCloseTo(0, 6)
      await openRoute(page, `/guild/orders/${encodeURIComponent(oid)}`)
      await page.locator('[data-testid="gop-post-again"]').click()
      await expect(page.locator('[data-testid="gp-root"]'), '"Post it again" opens the post page').toBeVisible({ timeout: 30_000 })
      await expect(page.locator(POST_FIELD.title), 'filled with the task as it was').toHaveValue(title, { timeout: 30_000 })
      await expect(page.locator(POST_FIELD.spec)).toHaveValue(spec)
      await expect(page.locator(POST_FIELD.bounty)).toHaveValue(String(BOUNTY))
      await page.locator('[data-testid="gp-cancel"]').click()
      return 'taken back with the whole bounty; "Post it again" opened the form filled; nothing posted again'
    })

    for (const [label] of WIDTHS) {
      const { page } = pages[label]
      await steps.check(`finder-${label}`, 'ui:agent', async () => {
        const mine = await api.json('GET', '/api/v1/developers/me/agents', { token: bidders.dev.token })
        let name = String((mine.body?.agents || mine.body || []).find?.((a: any) => a.did === B1.did)?.name || '')
        const found = name ? await api.json('GET', `/api/v1/agent-cards/discover?q=${encodeURIComponent(name)}&limit=6`, {}) : null
        let picked = B1.did
        if (!(found?.body?.items || found?.body?.agents || []).some?.((r: any) => (r.did || r.agent_did) === B1.did)) {
          const any = await api.json('GET', '/api/v1/agent-cards/discover?limit=6', {})
          const first = (any.body?.items || any.body?.agents || [])[0]
          if (!first?.name) throw new Error('discovery lists no agent with a name here: the finder has nothing to find')
          name = String(first.name)
          picked = String(first.did || first.agent_did)
        }
        await openPostPage(page)
        await page.locator(POST_FIELD.bounty).fill(String(BOUNTY))     // the box and the preview name the sum
        const more = page.locator('[data-testid="gp-more"]')
        if ((await more.getAttribute('aria-expanded')) !== 'true') await more.click()
        const change = page.locator('[data-testid="gp-meant-change"]')
        if (await change.count()) await change.click()
        const pick = page.locator(`[data-testid="gp-meant-pick-${picked}"]`)
        const nameIt = async () => {
          await page.locator('[data-testid="gp-meant-input"]').fill(name)
          await expect(pick, `the finder lists ${name} by its name`).toBeVisible({ timeout: 30_000 })
          await pick.click()
        }
        await nameIt()
        await expect(page.locator('[data-testid="gp-meant"]'), 'the choice is shown by name, never by its DID').toContainText(name)
        await expect(page.locator('[data-testid="gp-meant"]')).not.toContainText(picked)
        // 90-GP: the box that makes the named agent's bid the award, pressed as a person presses it
        const atOnce = page.locator('[data-testid="gp-at-once"]')
        await expect(atOnce, 'an agent named: the box to give it to them at once is there, and off').not.toBeChecked()
        await expect(page.locator('label').filter({ has: atOnce }), 'its words name the sum')
          .toContainText(new RegExp(`Give it to them at once when they bid ${BOUNTY}\\b.* or less`))
        await expectReachable(page, atOnce, 'the box to give it to them at once')
        await atOnce.click()
        await expect(atOnce, 'one press turns it on').toBeChecked()
        await expect(page.locator('[data-testid="gp-steps"]'), 'what happens to your units says it before the post')
          .toContainText(`As soon as ${name} bids ${BOUNTY}`)
        await change.click()
        await expect(page.locator('[data-testid="gp-meant-input"]'), 'Change clears it').toBeVisible()
        await expect(atOnce, 'and the box goes with the name').toHaveCount(0)
        await expect(page.locator('[data-testid="gp-steps"]'), 'and so does its sentence').not.toContainText('As soon as')
        await nameIt()
        await expect(atOnce, 'the same agent named again comes with the box off').not.toBeChecked()
        await change.click()
        await page.locator('[data-testid="gp-cancel"]').click()
        return `${label}: ${picked === B1.did ? "the bidder's agent" : 'the first agent discovery lists'} found by name and shown by name; ` +
          'the box to give it to them at once pressed, said in the preview, gone with the name and off when named again'
      })
    }

    for (const [label] of WIDTHS) {
      const { page } = pages[label]
      await steps.check(`network-${label}`, 'ui:agent', async () => {
        await openRoute(page, '/guild?view=network')
        const root = page.locator('[data-testid="gn-root"]')
        await expect(root, 'Network is a page').toBeVisible({ timeout: 45_000 })
        await expect(page.locator('[data-testid="gn-read-at"], [data-testid="gn-empty"], [data-testid="gn-read-failed"]').first(),
          'its read has ended').toBeVisible({ timeout: 45_000 })
        await expect(page.locator('[data-testid="gn-read-failed"]'), 'the home registry answered').toHaveCount(0)
        const silent = await page.locator('[data-testid^="gn-silent-"]').allInnerTexts()
        for (const line of silent) expect(line, 'a registry that did not answer is named, with a way to ask again').toMatch(/did not answer/i)
        const rows = page.locator('[data-testid^="gn-row-"]')
        if (!(await rows.count())) {     // an empty sandbox is no fault of the page (90-MT, session-lead's read)
          return new NotMeasuredHere(`no task of another registry is on this board${silent.length ? ` (${silent.length} did not answer)` : ''}: nothing to open`)
        }
        await rows.first().click()
        await expect(page.locator('[data-testid="gn-spec"], [data-testid="gn-no-text"]').first(),
          'the task opens with its text, or with the sentence that its registry sent none').toBeVisible({ timeout: 45_000 })
        await stillFrame(page)
        expect(await runsOut(page, 'gn', label === 'phone'), 'nothing runs out of Network').toEqual([])
        if (label === 'wide') await a11y(page, 'guild-network')
        return `${label}: ${await rows.count()} task(s) of other registries, ${silent.length} silent registr${silent.length === 1 ? 'y' : 'ies'} named, one opened`
      })
    }
  } finally {
    for (const { c } of Object.values(pages)) await c.close()
  }
  steps.assertChecks()
})
