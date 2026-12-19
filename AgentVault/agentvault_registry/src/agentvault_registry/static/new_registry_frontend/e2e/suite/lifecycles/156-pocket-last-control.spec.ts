/**
 * The last control on a Pocket page is one a thumb lands on, with and without the one-time note, and the note is never shown to a first visit
 * (§FESUITE V0685 85-PM3; the console proof of cut 6 read the note fixed above the tab bar over the chat composer's row, the support box's open-ticket
 * button and the last lines of Home and Needs you at 360 to 430 px wide, on a returning visitor's storage).
 * pocket_last_control_above_the_bar @phone-only: a throwaway developer with a thread, the suite's returning-visitor storage (the old Pocket's walkthrough
 * finished, the note not yet said), at 360, 390 and 430 px, once with the note showing and once with it said:
 *   - the note is drawn in the page's flow (not fixed, not absolute, not sticky), on a background with no see-through part, and no control of the page
 *     lies under its box
 *   - Menu with Contact support open scrolled to its end, the Chat thread's composer row (the You chip and the send button), Home and Needs you each
 *     scrolled to their end: the last control's bottom edge is above the tab bar's top edge, and elementFromPoint at its centre is the control itself
 *   - V0686 86-CF: the end is the end of the page once it has stopped growing. Home and Needs you read their queue 1.2 s after they are drawn and grow
 *     when its rows land (the console proof of cut 9: two open votes on sandbox-b put the Emergency door 3 px under the bar on a page scrolled to its
 *     end BEFORE they arrived), so the step waits for the queue's own word (data-ready on the attention panel), scrolls to the end until the page's
 *     height is steady, and scrolls again just before it measures a control
 * pocket_first_visit_has_no_note @phone-only @first-visit: a signed-in developer on a device with nothing stored (the suite's returning-visitor seed is off):
 * the note is not drawn on the first Pocket page, nor after a reload, and the device records the note as said.
 */
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import type { Locator, Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { OUT_DIR, PREFIX } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'
import { expectReachable } from '../support/hygiene'

const WIDTHS = [360, 390, 430]
const NOTE = '[data-testid="pk-menu-intro"]'
const SAID = 'pk_menu_intro_v1'
const CONTROLS = 'button, a[href], input:not([type="hidden"]), textarea, select, [role="button"]'
const ref = () => `fes-pm3-${crypto.randomBytes(6).toString('hex')}`

async function thread(api: any, from: { token: string }, toId: number, to: { token: string }): Promise<string> {
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: from.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: toId },
            first_message: { kind: 'text', body: `${PREFIX}: a thread starts`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`a thread to developer ${toId} was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: to.token, body: {} })
  if (accepted.status >= 300) throw new Error(`the thread's accept answered ${accepted.status}`)
  return conv
}

/** The device holds the note as said, or not said; the page is read again at this width. */
async function arrive(page: Page, route: string, width: number, noteShows: boolean): Promise<void> {
  await page.setViewportSize({ width, height: 800 })
  await openRoute(page, route)
  await page.evaluate(([key, said]) => { if (said) localStorage.setItem(key, '1'); else localStorage.removeItem(key) }, [SAID, !noteShows] as const)
  await page.reload()
  await page.locator('.pk-bar').waitFor({ state: 'visible', timeout: 30_000 })
  await settle(page)
  if (noteShows) await expect(page.locator(NOTE), 'the note shows for a visitor who knew the old Pocket').toBeVisible({ timeout: 15_000 })
  else await expect(page.locator(NOTE), 'a note that was said is not drawn').toHaveCount(0)
}

/**
 * The page scrolled to its end, wherever the scrolling is (the window, or the main area), once it has stopped growing: a page with the attention
 * queue on it (Home, Needs you) is first drawn without the queue's rows, so the queue's word that it has read them comes first, and then the
 * scrolling goes on until the height has been the same three times running.
 */
async function toTheEnd(page: Page): Promise<void> {
  const queue = page.locator('[data-testid="bridge-attention"]')
  if (await queue.count()) {
    await expect(queue.first(), 'the attention queue has read its rows (data-ready)').toHaveAttribute('data-ready', 'true', { timeout: 30_000 })
  }
  let last = -1
  let steady = 0
  for (let i = 0; i < 40 && steady < 3; i++) {
    const height = await page.evaluate(() => {
      window.scrollTo(0, document.documentElement.scrollHeight)
      const m = document.querySelector('main'); if (m) m.scrollTop = m.scrollHeight
      return document.documentElement.scrollHeight + (m ? m.scrollHeight : 0)
    })
    steady = height === last ? steady + 1 : 0
    last = height
    await page.waitForTimeout(250)
  }
  if (steady < 3) throw new Error('the page kept growing for 10 s: its end could not be read')
}

/** The visible control of the main area whose bottom edge is lowest, marked so it can be asked about. */
async function markLast(page: Page): Promise<Locator> {
  const what = await page.evaluate((sel) => {
    document.querySelectorAll('[data-fes-last]').forEach((e) => e.removeAttribute('data-fes-last'))
    let best: Element | null = null; let at = -Infinity
    for (const el of Array.from(document.querySelectorAll(`main ${sel}`))) {
      const r = el.getBoundingClientRect(); const cs = getComputedStyle(el)
      if (r.width <= 0 || r.height <= 0 || cs.visibility === 'hidden' || cs.display === 'none' || el.closest('.pk-bar')) continue
      if (r.bottom + window.scrollY > at) { at = r.bottom + window.scrollY; best = el }
    }
    if (!best) return null
    best.setAttribute('data-fes-last', '1')
    return best.getAttribute('data-testid') || best.tagName.toLowerCase()
  }, CONTROLS)
  if (!what) throw new Error('the page has no control in its main area')
  return page.locator('[data-fes-last="1"]')
}

/** The control's bottom edge is above the tab bar's top edge, and a finger at its centre lands on it. */
async function sitsAboveTheBar(page: Page, control: Locator, what: string): Promise<void> {
  await toTheEnd(page)                       // anything that arrived since the sweep scrolled has pushed the end down
  await control.scrollIntoViewIfNeeded()
  await expectReachable(page, control, `${what}: a thumb lands on it`, 5_000)
  const gap = await control.evaluate((el) => {
    const bar = document.querySelector('.pk-bar'); const r = el.getBoundingClientRect()
    return bar ? Math.round(bar.getBoundingClientRect().top - r.bottom) : 9999
  })
  expect(gap, `${what}: its bottom edge is ${-gap} px under the tab bar's top edge`).toBeGreaterThanOrEqual(0)
}

/** The note sits in the flow, is opaque, and no control of the page lies under its box. */
async function noteCoversNothing(page: Page, what: string): Promise<void> {
  const seen = await page.evaluate(([noteSel, sel]) => {
    const note = document.querySelector(noteSel)
    if (!note) return { missing: true } as const
    const cs = getComputedStyle(note); const nr = note.getBoundingClientRect()
    const m = /rgba?\(([^)]+)\)/.exec(cs.backgroundColor); const parts = m ? m[1].split(',').map((s) => parseFloat(s)) : []
    const alpha = parts.length === 4 ? parts[3] : 1
    const under: string[] = []
    for (const el of Array.from(document.querySelectorAll(`main ${sel}`))) {
      const r = el.getBoundingClientRect(); const c = getComputedStyle(el)
      if (r.width <= 0 || r.height <= 0 || c.visibility === 'hidden' || c.display === 'none') continue
      if (r.left < nr.right && r.right > nr.left && r.top < nr.bottom && r.bottom > nr.top) under.push(el.getAttribute('data-testid') || el.tagName.toLowerCase())
    }
    return { missing: false, position: cs.position, alpha: m ? alpha : 0, under } as const
  }, [NOTE, CONTROLS] as const)
  if (seen.missing) throw new Error(`${what}: the note is not drawn`)
  const found: string[] = []
  if (!['static', 'relative'].includes(seen.position)) found.push(`the note's position is ${seen.position}`)
  if (seen.alpha !== 1) found.push('the note\'s background is see-through')
  if (seen.under.length) found.push(`controls under the note's box: ${seen.under.join(', ')}`)
  if (found.length) throw new Error(`${what}: ${found.join('; ')}`)
}

test('pocket_last_control_above_the_bar @phone-only', async ({ page, context, steps, api }) => {
  test.setTimeout(10 * 60_000)
  const tier = 'ui:developer'
  const devA = await registerDeveloper(api, 'pmlasta')
  const devB = await registerDeveloper(api, 'pmlastb')
  const conv = await thread(api, devA, Number(await developerId(api, devB)), devB)
  await seedSession(context, devA.token)

  const sweep = async (route: string, what: string, shot: string, prepare: () => Promise<void>, controls: () => Promise<Locator[]>) => {
    const read: string[] = []
    const findings: string[] = []    // every width and both states are read; what was found is said together, at the end
    for (const width of WIDTHS) {
      for (const noteShows of [true, false]) {
        const at = `${what} at ${width} px, ${noteShows ? 'with' : 'without'} the note`
        try {
          await arrive(page, route, width, noteShows)
          await prepare()
          await toTheEnd(page)
          // the one picture of each page that is kept: 390 px, the note showing, scrolled to its end (taken before the checks, so a failing build still has its shot)
          if (width === 390 && noteShows) {
            const dir = path.join(OUT_DIR, 'pocket-last-control'); fs.mkdirSync(dir, { recursive: true })
            await page.screenshot({ path: path.join(dir, `${shot}.png`) })
          }
          const before = findings.length
          const soft = async (what2: () => Promise<void>) => { try { await what2() } catch (e) { findings.push(String((e as Error).message || e).split('\n')[0].slice(0, 200)) } }
          if (noteShows) await soft(() => noteCoversNothing(page, at))
          for (const c of await controls()) await soft(() => sitsAboveTheBar(page, c, at))
          if (findings.length === before) read.push(`${width}${noteShows ? '+' : '-'}`)
        } catch (e) {
          findings.push(String((e as Error).message || e).split('\n')[0].slice(0, 200))
        }
      }
    }
    if (findings.length) throw new Error(`${findings.length} of ${WIDTHS.length * 2} reads failed: ${findings.join(' | ')}`)
    return `${what}: ${read.join(' ')} (+ with the note, - without)`
  }

  await steps.check('menu-contact-support-open-ticket-button', tier, () => sweep('/pocket/menu', 'Menu, Contact support open', 'menu-contact-support',
    async () => { const door = page.locator('[data-testid="pm-support"]'); await door.scrollIntoViewIfNeeded(); await door.tap(); await expect(page.locator('[data-testid="pm-support-box"]')).toBeVisible() },
    async () => [page.locator('[data-testid="pm-support-send"]'), await markLast(page)]))

  await steps.check('chat-composer-you-chip-and-send', tier, () => sweep(`/pocket/ourchat/${conv}`, 'the Chat thread', 'chat',
    async () => { await expect(page.locator('[data-testid="ost-speaker"]')).toBeVisible({ timeout: 30_000 }) },
    async () => [page.locator('[data-testid="ost-speaker"]'), page.locator('[data-testid="ost-send"]')]))

  await steps.check('home-last-control', tier, () => sweep('/pocket', 'Home', 'home', async () => {}, async () => [await markLast(page)]))

  await steps.check('needs-you-last-control', tier, () => sweep('/pocket/needs-you', 'Needs you', 'needs-you', async () => {}, async () => [await markLast(page)]))

  steps.assertChecks()
})

test('pocket_first_visit_has_no_note @phone-only @first-visit', async ({ page, context, steps, api }) => {
  test.setTimeout(3 * 60_000)
  const dev = await registerDeveloper(api, 'pmfirst')
  await seedSession(context, dev.token)
  await page.setViewportSize({ width: 390, height: 800 })

  await steps.run('first-visit-draws-no-note-and-records-it-said', 'ui:developer', async () => {
    await openRoute(page, '/pocket')
    await page.locator('.pk-bar').waitFor({ state: 'visible', timeout: 30_000 })
    await page.waitForTimeout(3_000)                              // a note that comes late is caught too
    await expect(page.locator(NOTE), 'a first visit never shows the note').toHaveCount(0)
    expect(await page.evaluate((k) => localStorage.getItem(k), SAID), 'the device records the note as said').toBe('1')
    await page.reload()
    await page.locator('.pk-bar').waitFor({ state: 'visible', timeout: 30_000 })
    await page.waitForTimeout(3_000)
    await expect(page.locator(NOTE), 'nor on the next visit').toHaveCount(0)
    return 'no note on the first Pocket page nor after a reload; the device holds pk_menu_intro_v1'
  })
})
