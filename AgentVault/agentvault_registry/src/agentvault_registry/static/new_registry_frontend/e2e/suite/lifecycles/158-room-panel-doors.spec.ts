/**
 * A room's panel, as its owner and the member it is offered to meet it (V0690 90-MV point 5; the panel and its doors are 90-RM's), at a
 * desktop width (1440 x 900) and at a phone's 390 px (Pocket, where a phone's first visit lands), and the composer at 768 too.
 *
 * Setup over the API: three throwaway people, the second and third with a handle (the person search finds a person by handle). The first
 * opens a room by invitation and posts one line, so a line of the thread can be looked for beside the open panel.
 * Wide, as the owner: the panel opens and its body keeps to clamp(10rem, 100dvh - 36rem, 36rem) (90-RM: the composer and a line of the
 * thread stay in sight); the whole composer stays in the window and a finger lands on its field and its button; the second person is
 * found by their handle and invited with one press, and the room's member list says so (pending, invited); a link is made, listed and
 * taken back, and its secret then opens nothing; the topic is changed, and the room's head says it after a reload.
 * The second person joins over the API (a room is offered to an active member) and the owner offers them the room with one press. The
 * second person's page shows the offer's own card in the panel's head with the panel folded, wide and at 390, and they say no at 390.
 * At 390, as the owner: the same doors again (the third person invited, a link made and taken back, the topic changed), and the room
 * offered again; the second person takes it on the wide page, and the room then names them its owner and the first person a moderator.
 * At 768 the composer is read with the panel open.
 *
 * Every act is read back over the API through another door than the press (the room's view GET /chat/rooms/{id}, the link list, the link
 * look), never from the press's own answer. A link's secret is never put in a row. A registry before V0690 has no links, no offers and no
 * invitation door in the room's view: those steps are NOT MEASURED there and say why, and a registry on V0690 or later without them fails.
 * On a console served at V0690 or later a missing panel fails. Sandbox dust: three throwaway people, one archived room.
 */
import crypto from 'node:crypto'
import type { Browser, BrowserContext, Page } from '@playwright/test'
import { test, expect, type Api } from '../support/fixtures'
import type { Capture } from '../support/capture'
import { ledger, passReconsentWhenever, registerDeveloper, seedSession, type Developer } from '../support/accounts'
import { deployedConsoleAtLeast, PREFIX, TARGET_RELEASE, uniqueName } from '../support/env'
import { expectReachable, watchRequests } from '../support/hygiene'
import { guardOverlays } from '../support/overlays'
import { developerId, readBack } from '../support/social'
import { NotMeasuredHere } from '../support/steps'
import { routeLocalBuild, seedReturningVisitor } from '../support/target'
import { openRoute, trackRequests } from '../support/ui'

const ACT = /\/api\/v1\/chat\/rooms\/[^/]+\/act$/
const LINKS = /\/api\/v1\/chat\/rooms\/[^/]+\/links$/
const LINK_ONE = /\/api\/v1\/chat\/rooms\/[^/]+\/links\/[^/]+$/
const WIDE: [number, number] = [1440, 900]
const PHONE: [number, number] = [390, 844]
const MIDDLE: [number, number] = [768, 1024]

interface Person { dev: Developer; key: string; handle: string }
interface Shell { c: BrowserContext; page: Page }

const hex = () => crypto.randomBytes(4).toString('hex')

async function person(api: Api, kind: string, withHandle: boolean): Promise<Person> {
  const dev = await registerDeveloper(api, kind)
  const key = `dev:${await developerId(api, dev)}`
  if (!withHandle) return { dev, key, handle: '' }
  const handle = `fes${hex()}`
  const r = await api.json('POST', '/api/v1/chat/handles/claim', { token: dev.token, body: { handle } })
  if (r.status >= 300) throw new Error(`a handle claim answered ${r.status}`)
  return { dev, key, handle }
}

/** A signed-in window of its own size, dressed as the suite's own contexts are, and watched by the run's capture. */
async function shell(browser: Browser, capture: Capture, token: string, [width, height]: [number, number]): Promise<Shell> {
  const c = await browser.newContext({ locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', viewport: { width, height } })
  await routeLocalBuild(c)
  await seedReturningVisitor(c)
  await guardOverlays(c, (what) => { test.info().annotations.push({ type: 'overlay-dismissed', description: what }) })
  await seedSession(c, token)
  const page = await c.newPage()
  trackRequests(page)
  await passReconsentWhenever(page)
  capture.attach(page)
  return { c, page }
}

/** The room as its own view tells it to one person: the other door every act here is read back through. */
async function room(api: Api, conv: string, token: string): Promise<any> {
  const r = await readBack(api, `/api/v1/chat/rooms/${encodeURIComponent(conv)}`, token)
  if (r.status !== 200) throw new Error(`the room's view answered ${r.status}`)
  return r.body
}
const seat = (view: any, key: string): any => (view?.members || []).find((m: any) => m.key === key)

async function openLinks(api: Api, conv: string, token: string): Promise<string[]> {
  const r = await readBack(api, `/api/v1/chat/rooms/${encodeURIComponent(conv)}/links`, token)
  if (r.status !== 200) throw new Error(`the room's link list answered ${r.status}`)
  return (r.body?.links || []).map((l: any) => String(l.link_id))
}

/** The room is archived by whoever may (its owner, else a moderator); the answer is read back in the room's view. */
async function archive(api: Api, conv: string, tokens: string[]): Promise<string> {
  if (!conv) return 'no room was made'
  for (const token of tokens) {
    const r = await api.json('POST', `/api/v1/chat/rooms/${encodeURIComponent(conv)}/act`, { token, body: { action: 'archive' } })
    if (r.status >= 300) continue
    const view = await room(api, conv, token).catch(() => null)
    return view?.archived ? 'the room is archived' : `the archive answered ${r.status}, yet the room's view does not say archived`
  }
  return 'the room could not be archived by its owner or a moderator: it stays open'
}

/** The panel opened with its own toggle; a console without one is NOT MEASURED, unless it is served at V0690 or later. */
async function openPanel(page: Page, what: string): Promise<NotMeasuredHere | null> {
  const panel = page.locator('[data-testid="room-panel"]')
  if (!(await panel.waitFor({ state: 'visible', timeout: 30_000 }).then(() => true, () => false))) {
    if (deployedConsoleAtLeast(690)) throw new Error(`${what}: a console served at V0690 or later shows no panel on a room`)
    return new NotMeasuredHere('this console has no room panel: it came with V0690 (90-RM)')
  }
  const toggle = page.locator('[data-testid="room-panel-toggle"]')
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click()
  await expect(toggle, `${what}: the toggle says the panel is open`).toHaveAttribute('aria-expanded', 'true')
  await expect(page.locator('[data-testid="room-panel"] .rp-body'), `${what}: the panel's body is drawn`).toBeVisible()
  await expect(page.locator('[data-testid="room-address"]'), `${what}: the body names the room's address`).toBeVisible()
  return null
}

/** The open body keeps to clamp(10rem, 100dvh - 36rem, 36rem) (90-RM): an older console's min(62vh, 36rem) reads otherwise. */
async function bodyHeight(page: Page, what: string): Promise<string> {
  const r = await page.evaluate(() => {
    const b = document.querySelector('[data-testid="room-panel"] .rp-body') as HTMLElement
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
    const want = Math.min(36 * rem, Math.max(10 * rem, window.innerHeight - 36 * rem))
    return { want, maxH: getComputedStyle(b).maxHeight, h: b.getBoundingClientRect().height, inner: window.innerHeight }
  })
  const px = /^([\d.]+)px$/.exec(r.maxH)
  expect(px, `${what}: the body's max-height reads as one length (it read "${r.maxH}")`).not.toBeNull()
  expect(Math.abs(Number(px![1]) - r.want), `${what}: the body's max-height is ${r.maxH}, the clamp asks ${r.want}px at a window ${r.inner}px high`)
    .toBeLessThanOrEqual(1)
  expect(r.h, `${what}: the body is no taller than its max-height`).toBeLessThanOrEqual(r.want + 1)
  return `body at most ${r.want}px (${Math.round(r.h)}px drawn) at a window ${r.inner}px high`
}

/** Pocket's one-time note about its new menu (90-RM) stands until a person says Got it, as a returning person does once. */
async function pastMenuNote(page: Page): Promise<boolean> {
  const ok = page.locator('[data-testid="pk-menu-intro-ok"]')
  if (!(await ok.isVisible().catch(() => false))) return false
  await ok.click()
  await expect(page.locator('[data-testid="pk-menu-intro"]'), "Pocket's menu note goes once answered").toHaveCount(0)
  return true
}

/** Where the composer lies, and how many lines of the thread (messages and room rows) show at least 8 px in the window, inside the
 *  thread's own box and above the composer. */
async function composerReading(page: Page): Promise<{ top: number; bottom: number; vh: number; lines: number; seen: number }> {
  return page.evaluate(() => {
    const f = (document.querySelector('footer.ost-composer') as HTMLElement).getBoundingClientRect()
    const region = document.querySelector('[data-testid="ost-messages"]')?.getBoundingClientRect()
    const vh = window.innerHeight
    const lines = Array.from(document.querySelectorAll('[data-testid]'))
      .filter((el) => /^ost-(msg|sysrow)-\d+$/.test(el.getAttribute('data-testid') || ''))
    const seen = lines.filter((el) => {
      const b = el.getBoundingClientRect()
      const top = Math.max(b.top, region ? region.top : 0, 0)
      const bottom = Math.min(b.bottom, region ? region.bottom : vh, vh, f.top)
      return bottom - top >= 8
    }).length
    return { top: f.top, bottom: f.bottom, vh, lines: lines.length, seen }
  })
}

/** With the panel open the whole composer stays in the window, a finger lands on its field and its button, and a line of the thread
 *  (a message or a room row) is still in sight above it. */
async function composerWhole(page: Page, what: string): Promise<string> {
  await expect(page.locator('footer.ost-composer'), `${what}: the composer is drawn`).toBeVisible()
  const r = await composerReading(page)
  expect(r.top >= 0 && r.bottom <= r.vh + 1, `${what}: the whole composer lies in the window (top ${r.top}, bottom ${r.bottom}, window ${r.vh})`).toBe(true)
  await expectReachable(page, page.locator('[data-testid="ost-input"]'), `${what}: the writing field`)
  await expectReachable(page, page.locator('[data-testid="ost-send"]'), `${what}: the send button`)
  expect(r.seen, `${what}: a line of the thread stays in sight above the composer (${r.lines} drawn)`).toBeGreaterThan(0)
  return `composer whole, ${r.seen} of ${r.lines} thread lines in sight`
}

async function inviteByName(page: Page, api: Api, conv: string, owner: Person, who: Person, what: string): Promise<string> {
  const q = page.locator('[data-testid="room-invite-q"]')
  await expect(q, `${what}: the invitation's search is shown`).toBeVisible()
  await q.fill(who.handle)
  await expect(page.locator(`[data-testid="room-invite-row-${who.key}"]`), `${what}: the search names the person by their handle`)
    .toBeVisible({ timeout: 15_000 })
  const calls = watchRequests(page, 'POST', ACT, /"invite"/)
  await page.locator(`[data-testid="room-invite-go-${who.key}"]`).click()
  await expect(page.locator('[data-testid="room-invite-done"]'), `${what}: the panel says the person is invited`).toBeVisible({ timeout: 15_000 })
  calls.stop()
  expect(calls.list.length, `${what}: one press, one call`).toBe(1)
  const s = seat(await room(api, conv, owner.dev.token), who.key)
  expect([s?.state, s?.role], `${what}: the room's view seats the person as invited`).toEqual(['pending', 'invited'])
  await expect(page.locator(`[data-testid="room-member-${who.key}"] [data-testid="room-invited"]`), `${what}: the panel lists them as invited`)
    .toBeVisible({ timeout: 15_000 })
  return 'found by handle, invited with one press, seated as invited'
}

async function linkMadeAndTakenBack(page: Page, api: Api, conv: string, owner: Person, what: string): Promise<string> {
  const made = page.waitForResponse((r) => r.request().method() === 'POST' && LINKS.test(new URL(r.url()).pathname))
  await page.locator('[data-testid="room-link-make"]').click()
  const res = await made
  expect(res.status(), `${what}: the link is made`).toBe(201)
  const body = await res.json()
  const linkId = String(body?.link_id || '')
  let secret = String(body?.secret || '')
  expect(Boolean(linkId && secret), `${what}: the answer names the link`).toBe(true)
  await expect(page.locator('[data-testid="room-link-made"]'), `${what}: the panel shows the link once`).toBeVisible()
  // the secret is compared in the page and never handed to an assertion that would print it
  const carries = await page.locator('[data-testid="room-link-url"]').evaluate(
    (el, s) => ((el as HTMLInputElement).value || el.textContent || '').includes(s), secret)
  expect(carries, `${what}: the link shown is the one made`).toBe(true)
  expect(await openLinks(api, conv, owner.dev.token), `${what}: the room's link list holds the new link`).toContain(linkId)
  const row = page.locator(`[data-testid="room-link-${linkId}"]`)
  await expect(row, `${what}: the panel lists the open link`).toBeVisible()
  const back = watchRequests(page, 'DELETE', LINK_ONE)
  await page.locator(`[data-testid="room-link-back-${linkId}"]`).click()
  await expect(row, `${what}: the link leaves the panel's list`).toHaveCount(0, { timeout: 15_000 })
  back.stop()
  expect(back.list.length, `${what}: one press, one call`).toBe(1)
  await expect(page.locator('[data-testid="room-link-made"]'), `${what}: the link shown once is gone too`).toHaveCount(0)
  expect(await openLinks(api, conv, owner.dev.token), `${what}: the room's link list no longer holds it`).not.toContain(linkId)
  const look = await api.json('POST', '/api/v1/chat/room-links/look', { token: owner.dev.token, body: { secret } })
  secret = ''
  expect(look.status, `${what}: a link taken back opens nothing`).toBe(404)
  return 'made, listed, taken back with one press; its secret opens nothing'
}

async function topicChanged(page: Page, api: Api, conv: string, owner: Person, route: string, what: string): Promise<string> {
  const topic = `${PREFIX} topic ${hex()}`
  await page.locator('[data-testid="room-topic"]').fill(topic)
  const calls = watchRequests(page, 'POST', ACT, /"topic"/)
  await page.locator('[data-testid="room-topic-save"]').click()
  await expect.poll(async () => (await room(api, conv, owner.dev.token)).topic, { timeout: 15_000, message: `${what}: the room's view holds the topic` })
    .toBe(topic)
  calls.stop()
  expect(calls.list.length, `${what}: one press, one call`).toBe(1)
  await openRoute(page, route)
  await expect(page.locator('[data-testid="ost-room-topic"]'), `${what}: the room's head says the topic after a reload`).toHaveText(topic)
  return 'saved with one press, held by the room, said by its head after a reload'
}

async function offerTo(page: Page, api: Api, conv: string, owner: Person, to: Person, what: string): Promise<string> {
  const choose = page.locator('[data-testid="room-offer-to"]')
  await expect(choose, `${what}: the offer names the members it may go to`).toBeVisible()
  await choose.selectOption(to.key)
  const calls = watchRequests(page, 'POST', ACT, /"offer_owner"/)
  await page.locator('[data-testid="room-offer-go"]').click()
  await expect(page.locator('[data-testid="room-offer-open"]'), `${what}: the panel says the room is offered`).toBeVisible({ timeout: 15_000 })
  calls.stop()
  expect(calls.list.length, `${what}: one press, one call`).toBe(1)
  const offer = (await room(api, conv, owner.dev.token)).offer
  expect(offer?.key, `${what}: the room's view holds the offer to that member`).toBe(to.key)
  await expect(page.locator('[data-testid="room-offer-open"]'), `${what}: the panel names whom it is offered to`).toContainText(String(offer.name))
  return 'offered with one press, held by the room, named in the panel'
}

/** The offered member's own page: the card stands in the panel's head with the panel folded, and a finger lands on both answers. */
async function offerCard(page: Page, route: string, ownerName: string, what: string): Promise<void> {
  await openRoute(page, route)
  await pastMenuNote(page)
  const card = page.locator('[data-testid="room-offer"]')
  await expect(card, `${what}: the offer's own card stands in the panel's head`).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-testid="room-panel-toggle"]'), `${what}: with the panel folded`).toHaveAttribute('aria-expanded', 'false')
  await expect(card, `${what}: the card names who offers the room`).toContainText(ownerName)
  await expectReachable(page, page.locator('[data-testid="room-offer-yes"]'), `${what}: Take it`)
  await expectReachable(page, page.locator('[data-testid="room-offer-no"]'), `${what}: No, thank you`)
}

let leftOpen: (() => Promise<string>) | null = null
test.afterEach(async () => {
  const cleanup = leftOpen
  leftOpen = null
  if (cleanup) test.info().annotations.push({ type: 'cleanup', description: await cleanup() })
})

test('room_panel_doors_wide_and_at_390', async ({ browser, steps, api, capture, a11y }) => {
  test.setTimeout(12 * 60_000)
  let A!: Person, B!: Person, C!: Person
  let conv = ''
  const doors = { invite: false, links: false, offers: false }
  let notHere = ''
  const desk = () => `/ourchat/${conv}`
  const pocket = () => `/pocket/ourchat/${conv}`

  await steps.run('setup', 'ui:developer', async () => {
    A = await person(api, 'rpowner', false)
    B = await person(api, 'rpheir', true)
    C = await person(api, 'rpguest', true)
    const made = await api.json('POST', '/api/v1/chat/rooms', { token: A.dev.token, body: { title: uniqueName('rproom'), join_rule: 'invited' } })
    expect(made.status, JSON.stringify(made.body).slice(0, 200)).toBeLessThan(300)
    conv = String(made.body.conversation_id)
    ledger('room', { id: conv, owner: A.dev.email, via: 'api' })
    leftOpen = () => archive(api, conv, [B.dev.token, A.dev.token])
    const line = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`,
      { token: A.dev.token, body: { kind: 'text', body: `${PREFIX}: one line of the thread`, client_ref: `fes-rp-${hex()}` } })
    expect(line.status, JSON.stringify(line.body).slice(0, 200)).toBeLessThan(300)
    // what this registry has: the invitation door in the room's view, the link list, and the offer (taking back an offer
    // nobody holds is refused in words on a registry that has offers, and touches nothing)
    doors.invite = 'can_invite' in (await room(api, conv, A.dev.token))
    doors.links = (await api.json('GET', `/api/v1/chat/rooms/${conv}/links`, { token: A.dev.token })).status === 200
    const w = await api.json('POST', `/api/v1/chat/rooms/${conv}/act`, { token: A.dev.token, body: { action: 'withdraw_offer' } })
    doors.offers = w.status === 409 && /not offered/i.test(JSON.stringify(w.body))
    const missing = Object.entries(doors).filter(([, here]) => !here).map(([name]) => name)
    if (missing.length && TARGET_RELEASE >= 690) throw new Error(`a registry on V0690 or later lacks the room's ${missing.join(', ')}`)
    notHere = missing.length ? `this registry (release ${TARGET_RELEASE || 'unknown'}) has no room ${missing.join(', ')}: they came with V0690 (90-RM)` : ''
    return `three people, one room with one line; ${missing.length ? `missing here: ${missing.join(', ')}` : 'every door is here'}`
  })

  const open: Shell[] = []
  const windowOf = async (token: string, size: [number, number]) => { const s = await shell(browser, capture, token, size); open.push(s); return s.page }
  const unless = (door: boolean, name: string, fn: () => Promise<string>) =>
    steps.check(name, 'ui:developer', async () => (door ? fn() : new NotMeasuredHere(notHere)))

  try {
    // ---- wide, as the owner
    const wa = await windowOf(A.dev.token, WIDE)
    let panelHere = true
    await steps.check('panel-opens-wide', 'ui:developer', async () => {
      await openRoute(wa, desk())
      const nm = await openPanel(wa, 'wide')
      if (nm) { panelHere = false; return nm }
      const said = await bodyHeight(wa, 'wide')
      await a11y(wa, 'room-panel-open', { scope: '[data-testid="room-panel"]' })
      return `wide: ${said}`
    })
    if (!panelHere) {
      for (const name of ['composer-whole-wide', 'invite-by-name-wide', 'link-made-and-taken-back-wide', 'topic-changed-wide', 'offer-made-wide',
        'offer-card-wide', 'offer-card-and-no-at-390', 'panel-opens-390', 'composer-whole-390', 'invite-by-name-390', 'link-made-and-taken-back-390',
        'topic-changed-390', 'offer-made-390', 'offer-taken-wide', 'composer-whole-768']) {
        steps.notMeasured(name, 'ui:developer', 'this console has no room panel: it came with V0690 (90-RM)')
      }
      steps.assertChecks()
      return
    }
    await steps.check('composer-whole-wide', 'ui:developer', async () => `wide: ${await composerWhole(wa, 'wide')}`)
    await unless(doors.invite, 'invite-by-name-wide', async () => `wide: ${await inviteByName(wa, api, conv, A, B, 'wide')}`)
    await unless(doors.links, 'link-made-and-taken-back-wide', async () => `wide: ${await linkMadeAndTakenBack(wa, api, conv, A, 'wide')}`)
    await steps.check('topic-changed-wide', 'ui:developer', async () => `wide: ${await topicChanged(wa, api, conv, A, desk(), 'wide')}`)

    // ---- the offer goes to an active member: the second person joins over the API (invited above, else here)
    let ownerName = ''
    await unless(doors.offers, 'offer-made-wide', async () => {
      if (seat(await room(api, conv, A.dev.token), B.key)?.state !== 'pending') {
        const inv = await api.json('POST', `/api/v1/chat/rooms/${conv}/act`, { token: A.dev.token, body: { action: 'invite', member: B.key } })
        expect(inv.status, 'the second person is invited over the API').toBeLessThan(300)
      }
      const join = await api.json('POST', `/api/v1/chat/rooms/${conv}/join`, { token: B.dev.token, body: {} })
      expect(join.status, `the second person joins (${JSON.stringify(join.body).slice(0, 160)})`).toBeLessThan(300)
      const view = await room(api, conv, A.dev.token)
      expect(seat(view, B.key)?.state, 'the room seats the second person as active').toBe('active')
      ownerName = String(seat(view, A.key)?.name || '')
      expect(ownerName, 'the room names its owner').not.toBe('')
      await openRoute(wa, desk())
      await openPanel(wa, 'wide')
      return `wide: ${await offerTo(wa, api, conv, A, B, 'wide')}`
    })

    // ---- the offered member: the card wide, then at 390, where they say no
    const wb = await windowOf(B.dev.token, WIDE)
    await unless(doors.offers && Boolean(ownerName), 'offer-card-wide', async () => {
      await offerCard(wb, desk(), ownerName, 'wide')
      expect((await room(api, conv, B.dev.token)).offer?.mine, "the room's view tells the second person the offer is theirs").toBe(true)
      return 'wide: the card stands in the folded panel\'s head and names who offers'
    })
    const pb = await windowOf(B.dev.token, PHONE)
    await unless(doors.offers && Boolean(ownerName), 'offer-card-and-no-at-390', async () => {
      await offerCard(pb, pocket(), ownerName, '390')
      const calls = watchRequests(pb, 'POST', ACT, /"refuse_offer"/)
      await pb.locator('[data-testid="room-offer-no"]').click()
      await expect(pb.locator('[data-testid="room-offer"]'), '390: the card goes once answered').toHaveCount(0, { timeout: 15_000 })
      calls.stop()
      expect(calls.list.length, '390: one press, one call').toBe(1)
      const view = await room(api, conv, A.dev.token)
      expect(view.offer, "390: the room's view holds no offer after the no").toBeNull()
      expect(seat(view, A.key)?.role, '390: the first person still owns the room').toBe('owner')
      return '390: the card stands folded, No answered with one press, the room keeps its owner'
    })

    // ---- at 390, as the owner
    const pa = await windowOf(A.dev.token, PHONE)
    await steps.check('panel-opens-390', 'ui:developer', async () => {
      await openRoute(pa, pocket())
      await openPanel(pa, '390')
      return `390: ${await bodyHeight(pa, '390')}`
    })
    await steps.check('composer-whole-390', 'ui:developer', async () => {
      const before = (await composerReading(pa)).seen
      const noted = await pastMenuNote(pa)
      const said = await composerWhole(pa, '390')
      return `390: ${said}${noted ? `; before Got it on Pocket's one-time menu note, ${before} thread lines were in sight` : ''}`
    })
    await unless(doors.invite, 'invite-by-name-390', async () => `390: ${await inviteByName(pa, api, conv, A, C, '390')}`)
    await unless(doors.links, 'link-made-and-taken-back-390', async () => `390: ${await linkMadeAndTakenBack(pa, api, conv, A, '390')}`)
    await steps.check('topic-changed-390', 'ui:developer', async () => `390: ${await topicChanged(pa, api, conv, A, pocket(), '390')}`)
    await unless(doors.offers && Boolean(ownerName), 'offer-made-390', async () => {
      await openPanel(pa, '390')
      return `390: ${await offerTo(pa, api, conv, A, B, '390')}`
    })

    // ---- the second person takes the room on the wide page
    await unless(doors.offers && Boolean(ownerName), 'offer-taken-wide', async () => {
      await offerCard(wb, desk(), ownerName, 'wide')
      const calls = watchRequests(wb, 'POST', ACT, /"take_offer"/)
      await wb.locator('[data-testid="room-offer-yes"]').click()
      await expect(wb.locator('[data-testid="room-offer"]'), 'wide: the card goes once answered').toHaveCount(0, { timeout: 15_000 })
      calls.stop()
      expect(calls.list.length, 'wide: one press, one call').toBe(1)
      const view = await room(api, conv, A.dev.token)
      expect([seat(view, B.key)?.role, seat(view, A.key)?.role], "wide: the room's view names the second person owner and the first a moderator")
        .toEqual(['owner', 'moderator'])
      expect(view.offer, 'wide: no offer is left open').toBeNull()
      return 'wide: Take it with one press; the second person owns the room, the first moderates it'
    })

    // ---- 768: the composer with the panel open (the first person, an owner or by now a moderator)
    const ma = await windowOf(A.dev.token, MIDDLE)
    await steps.check('composer-whole-768', 'ui:developer', async () => {
      await openRoute(ma, desk())
      await openPanel(ma, '768')
      return `768: ${await bodyHeight(ma, '768')}; ${await composerWhole(ma, '768')}`
    })
  } finally {
    for (const s of open) await s.c.close().catch(() => {})
  }
  steps.assertChecks()
})
