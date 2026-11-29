/**
 * The chat list folds beside a thread, and a request waiting on you is pinned compact (§FESUITE V0653; his report in the
 * sessions' room, seq 686: the list beside the chat "is not collapsable ... and if you click the arrow ... it just leave
 * the chat and says pick a conversation ... i want it refined and the sidebar collapsable", and a new approval that showed
 * only in the side panel: "the pinned version was way more clear to spot"; order (al) gwo_2f0d7d69673b8f9c9392e5dc,
 * session-release's test ids in seq 748, its ask to pin them in seq 747).
 *
 * chat_list_folds_beside_a_thread @phone: a throwaway developer A in a thread with B, and C's thread unread:
 *   - desktop: the list's header folds the list to a narrow rail beside the open thread; the choice survives a reload;
 *     the rail opens the list again
 *   - desktop: the thread header's arrow folds and opens the list and never leaves the thread, at 1440, 1920 and 1920 at
 *     90% zoom (his window: a 2133 x 1063 CSS viewport)
 *   - desktop: with no thread open the list shows, whatever was chosen; back on the thread the choice holds
 *   - desktop: folded, the rail keeps the unread count (C's thread, not opened)
 *   - phone: one pane, so nothing folds, and the arrow leaves the thread for the list
 * chat_request_pinned_compact @phone: the frame admin's fixture room (one per frame, reused, as 139's) and two requests of
 * the run's own agent:
 *   - desktop: pinned above the history as one card, the newest, with Approve, Deny and Why, and "1 more"
 *   - desktop: "n more" opens every request with Approve all; "Show one" folds it back to the card
 *   - desktop at 1920: the side panel's WAITING ON YOU keeps the count and its door opens the list where it is pinned
 *   - phone: a one-line strip under the header; a tap opens the card, Hide folds it back
 *   The run's requests are denied at the end (denying never asks a phone) and its agent unassigned and deleted.
 * NOT MEASURED where the console predates V0653.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { agentToken, createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'

const FOLD_DESK = ['the-list-folds-to-a-rail-and-stays-folded', 'the-header-arrow-never-leaves-the-thread',
  'with-no-thread-open-the-list-shows', 'folded-the-rail-keeps-the-unread-count']
const FOLD_PHONE = ['on-a-phone-nothing-folds-and-the-arrow-leaves']
const PIN_DESK = ['a-waiting-request-is-pinned-as-one-card', 'n-more-opens-every-request-and-show-one-folds-it',
  'the-side-panel-keeps-the-count-and-opens-the-list']
const PIN_PHONE = ['on-a-phone-a-one-line-strip-opens-the-card']
const PIN_ORG = 'fesuite-pinned-room'    // the one fixture room for the pinned card, made once on each frame and reused
// the desktop sizes the arrow is read at: the suite's own, a 1920 window, and his 1920 window at 90% zoom
const SIZES = [{ label: '1440x900', width: 1440, height: 900 }, { label: '1920x1080', width: 1920, height: 1080 },
  { label: '1920 at 90% zoom', width: 2133, height: 1063 }]
const NOT_653 = 'is not on this console: before V0653 (order (al)) '

let cleanup: (() => Promise<void>) | null = null
test.afterEach(async () => {
  const c = cleanup
  cleanup = null
  if (c) await c()
})

const ref = () => `fes-fold-${crypto.randomBytes(6).toString('hex')}`
const listOf = (body: any, ...keys: string[]): any[] => {
  if (Array.isArray(body)) return body
  for (const k of keys) if (Array.isArray(body?.[k])) return body[k]
  return []
}

/** `from` starts a thread with developer `toId`, `to` accepts it; its conversation id. */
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

test('chat_list_folds_beside_a_thread @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(653)) {
    for (const s of phone ? FOLD_PHONE : FOLD_DESK) {
      steps.notMeasured(s, tier, `the list that folds beside a thread ${NOT_653}the arrow over a thread left it for "pick a ` +
        'conversation" and the list did not fold')
    }
    return
  }
  const devA = await registerDeveloper(api, 'folda')
  const devB = await registerDeveloper(api, 'foldb')
  const devC = await registerDeveloper(api, 'foldc')
  const aId = Number(await developerId(api, devA))
  const conv = await thread(api, devB, aId, devA)
  const convC = await thread(api, devC, aId, devA)
  const unread = await api.json('POST', `/api/v1/chat/conversations/${convC}/messages`, {
    token: devC.token, body: { kind: 'text', body: `${PREFIX}: C writes, A has not opened it`, client_ref: ref() },
  })
  if (unread.status >= 300) throw new Error(`C's message was refused (${unread.status})`)
  await seedSession(context, devA.token)
  const root = page.locator('[data-testid="ocs-root"]')
  const list = page.locator('[data-testid="ocs-list"]')
  const rail = page.locator('[data-testid="ocs-rail"]')
  const fold = page.locator('[data-testid="os-list-fold"]')
  const shown = page.locator('[data-testid="ost-root"]')
  const back = page.locator('[data-testid="ost-back"]')
  const onThread = async (where: string) =>
    expect(await page.evaluate(() => location.hash), `${where}: still the thread`).toContain(`/ourchat/${conv}`)

  if (phone) {
    await steps.check(FOLD_PHONE[0], tier, async () => {
      await openRoute(page, `/pocket/ourchat/${conv}`)
      await expect(shown, 'the thread draws').toBeVisible({ timeout: 30_000 })
      await settle(page)
      await expect(fold, 'no fold control on one pane').toHaveCount(0)
      await expect(rail, 'no rail on one pane').toHaveCount(0)
      await expect(back, 'on one pane the arrow leaves the thread').toHaveAttribute('data-act', 'leave')
      await back.click()
      await page.waitForFunction(() => /^#\/pocket\/ourchat\/?(\?.*)?$/.test(location.hash), null, { timeout: 15_000 })
      await expect(list, 'the arrow leads to the list').toBeVisible({ timeout: 15_000 })
      return 'phone: no fold control and no rail; the arrow (data-act leave) went back to the list'
    })
    steps.assertChecks()
    return
  }

  await steps.check(FOLD_DESK[0], tier, async () => {
    await openRoute(page, `/ourchat/${conv}`)
    await expect(shown, 'the thread draws beside the list').toBeVisible({ timeout: 30_000 })
    await settle(page)
    await expect(root, 'the list starts open').toHaveAttribute('data-list', 'open')
    await fold.click()
    await expect(root, 'the list\'s header folds it').toHaveAttribute('data-list', 'folded')
    await expect(rail, 'a rail stands in for the list').toBeVisible()
    await expect(list, 'the list itself is out of sight').toBeHidden()
    await expect(shown, 'the thread stays').toBeVisible()
    await page.reload()
    await expect(shown).toBeVisible({ timeout: 30_000 })
    await settle(page)
    await expect(root, 'the choice survives a reload').toHaveAttribute('data-list', 'folded')
    await expect(rail).toBeVisible()
    await page.locator('[data-testid="ocs-rail-open"]').click()
    await expect(root, 'the rail opens the list again').toHaveAttribute('data-list', 'open')
    await expect(list).toBeVisible()
    return '1440: the list\'s header folded it to the rail beside the thread; folded after a reload; the rail opened it'
  })

  await steps.check(FOLD_DESK[1], tier, async () => {
    const read: string[] = []
    const first = page.viewportSize()
    try {
      for (const s of SIZES) {
        await page.setViewportSize({ width: s.width, height: s.height })
        await settle(page)
        await expect(root, `${s.label}: the list is open`).toHaveAttribute('data-list', 'open')
        await expect(back, `${s.label}: beside the list the arrow folds it`).toHaveAttribute('data-act', 'fold-list')
        await back.click()
        await expect(root, `${s.label}: the arrow folded the list`).toHaveAttribute('data-list', 'folded')
        await onThread(s.label)
        await expect(shown, `${s.label}: the thread stays`).toBeVisible()
        await expect(back, `${s.label}: folded, the arrow opens the list`).toHaveAttribute('data-act', 'open-list')
        await back.click()
        await expect(root, `${s.label}: the arrow opened the list`).toHaveAttribute('data-list', 'open')
        await onThread(s.label)
        await expect(shown).toBeVisible()
        read.push(`${s.label}: folded and opened, the thread kept`)
      }
    } finally {
      if (first) await page.setViewportSize(first)
    }
    return read.join('; ')
  })

  await steps.check(FOLD_DESK[2], tier, async () => {
    await expect(root).toHaveAttribute('data-list', 'open')
    await fold.click()
    await expect(root).toHaveAttribute('data-list', 'folded')
    await openRoute(page, '/ourchat')
    await expect(list, 'with no thread open the list shows').toBeVisible({ timeout: 30_000 })
    await expect(root, 'and no rail stands in for it').toHaveAttribute('data-list', 'open')
    await expect(rail).toHaveCount(0)
    await openRoute(page, `/ourchat/${conv}`)
    await expect(shown).toBeVisible({ timeout: 30_000 })
    await settle(page)
    await expect(root, 'back on the thread the choice holds').toHaveAttribute('data-list', 'folded')
    return 'folded beside the thread; with no thread open the list showed; on the thread again: folded'
  })

  await steps.check(FOLD_DESK[3], tier, async () => {
    await expect(root).toHaveAttribute('data-list', 'folded')
    const badge = page.locator('[data-testid="ocs-rail-unread"]')
    await expect(badge, 'the rail keeps the unread count').toBeVisible({ timeout: 30_000 })
    const said = ((await badge.textContent()) || '').replace(/\s+/g, ' ').trim()
    const n = Number(said.replace(/\D+/g, ''))
    expect(n, `the rail's count reads a number: ${JSON.stringify(said)}`).toBeGreaterThanOrEqual(1)
    return `folded, the rail reads ${JSON.stringify(said)} (C's thread, not opened)`
  })
  steps.assertChecks()
})

test('chat_request_pinned_compact @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:admin'
  const admin = adminCredentials()
  if (!admin || !deployedConsoleAtLeast(653)) {
    const why = !admin ? 'no frame admin is configured (FESUITE_ADMIN_EMAIL): the fixture room is the admin\'s'
      : `a request pinned compact ${NOT_653}a wide screen showed them only in the side panel`
    for (const s of phone ? PIN_PHONE : PIN_DESK) steps.notMeasured(s, tier, why)
    return
  }
  const adminToken = await api.login(admin.email, admin.password)
  const owner = { email: admin.email, token: adminToken } as any
  const mine = listOf((await api.json('GET', '/api/v1/organizations', { token: adminToken })).body, 'organizations', 'items')
  let org = mine.find((o) => o?.name === PIN_ORG)
  if (!org) {
    const made = await api.json('POST', '/api/v1/organizations', {
      token: adminToken,
      body: { name: PIN_ORG, description: 'The console suite\'s pinned-requests room: one per frame, reused by every run' },
    })
    if (made.status >= 300 || !made.body?.id) throw new Error(`the fixture organization could not be made (${made.status})`)
    org = made.body
  }
  const oid = String(org.id)
  const agent = await createAgentApi(api, owner, 'fesuite-pinned')
  const asked: string[] = []
  let conv = ''
  cleanup = async () => {
    if (conv && asked.length) {
      await api.json('POST', `/api/v1/chat/conversations/${conv}/approvals/decide`, {
        token: adminToken, body: { decision: 'deny', approval_ids: asked, note: 'the console suite\'s own requests' },
      })
    }
    await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/unassign`, { token: adminToken, body: {} })
    await api.json('DELETE', `/api/v1/developers/me/agents/${agent.did}`, { token: adminToken })
  }
  const assigned = await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/assign`, { token: adminToken, body: {} })
  if (assigned.status >= 300) throw new Error(`assigning the run's agent answered ${assigned.status}`)
  const room = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: adminToken, body: {} })
  conv = String(room.body?.conversation_id || '')
  if (!conv) throw new Error(`the fixture room did not open (${room.status})`)
  const aJwt = await agentToken(api, agent)
  const joined = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: aJwt, body: {} })
  if (joined.status >= 300) throw new Error(`the run's agent did not join the room (${joined.status})`)
  for (const n of [1, 2]) {
    const sha = crypto.createHash('sha256').update(`${PREFIX}-${n}-${crypto.randomBytes(8).toString('hex')}`).digest('hex')
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/approvals`, {
      token: aJwt,
      body: {
        client_ref: `fes-pin-${crypto.randomBytes(6).toString('hex')}`, title: `${PREFIX}: the console suite asks (${n} of 2)`,
        expires_in_seconds: 600, production_impact: false, artifact_sha256: sha, artifact_label: 'the console suite\'s act',
      },
    })
    const id = String(r.body?.approval?.id || r.body?.id || '')
    if (r.status >= 300 || !id) throw new Error(`the agent's request ${n} was refused (${r.status})`)
    asked.push(id)
  }
  const [older, newest] = asked
  await seedSession(context, adminToken)
  const pin = page.locator('[data-testid="ost-approvals"]')
  const item = (id: string) => page.locator(`[data-testid="oca-item-${id}"]`)

  if (phone) {
    await steps.check(PIN_PHONE[0], tier, async () => {
      await openRoute(page, `/pocket/ourchat/${conv}`)
      await expect(pin, 'the requests are pinned under the header').toBeVisible({ timeout: 30_000 })
      await settle(page)
      await expect(pin, 'as the one-line strip').toHaveAttribute('data-view', 'strip')
      const strip = page.locator('[data-testid="oca-strip"]')
      await expect(strip).toBeVisible()
      await expect(item(newest), 'no card yet').toHaveCount(0)
      const sb = await strip.boundingBox()
      expect(!!sb && sb.height <= 72, `the strip is one line: ${JSON.stringify(sb)}`).toBe(true)
      await strip.click()
      await expect(pin, 'a tap opens the card').toHaveAttribute('data-view', 'card')
      await expect(item(newest), 'on the newest request').toBeVisible()
      await page.locator('[data-testid="oca-hide"]').click()
      await expect(pin, 'Hide folds it back to the strip').toHaveAttribute('data-view', 'strip')
      return `phone: the one-line strip (${Math.round(sb?.height || 0)} px) opened the card on the newest request; Hide ` +
        'folded it back'
    })
    steps.assertChecks()
    return
  }

  await steps.check(PIN_DESK[0], tier, async () => {
    await openRoute(page, `/ourchat/${conv}`)
    await expect(pin, 'the requests are pinned above the history').toBeVisible({ timeout: 30_000 })
    await settle(page)
    await expect(pin, 'as one card').toHaveAttribute('data-view', 'card')
    await expect(item(newest), 'the card shows the newest request').toBeVisible()
    await expect(item(older), 'and not the older one').toHaveCount(0)
    for (const id of [`oca-approve-${newest}`, `oca-deny-${newest}`, `oca-why-${newest}`]) {
      await expect(page.locator(`[data-testid="${id}"]`), `the card offers ${id.split('-')[1]}`).toBeVisible()
    }
    const more = page.locator('[data-testid="oca-more"]')
    await expect(more, '"n more" names the others').toBeVisible()
    const says = ((await more.textContent()) || '').replace(/\s+/g, ' ').trim()
    expect(says, 'how many more wait').toMatch(/^\d+ more$/)
    const box = await pin.boundingBox()
    const vp = page.viewportSize()
    expect(!!box && !!vp && box.y >= 0 && box.y < vp.height, `the card is in view: ${JSON.stringify(box)}`).toBe(true)
    return `desktop: one card (the newest) with Approve, Deny and Why, and "${says}"`
  })

  await steps.check(PIN_DESK[1], tier, async () => {
    await page.locator('[data-testid="oca-more"]').click()
    await expect(pin, '"n more" opens the list').toHaveAttribute('data-view', 'list')
    await expect(item(older)).toBeVisible()
    await expect(item(newest)).toBeVisible()
    await expect(page.locator('[data-testid="oca-approve-all"]'), 'the list offers Approve all').toBeVisible()
    await page.locator('[data-testid="oca-less"]').click()
    await expect(pin, '"Show one" folds it back').toHaveAttribute('data-view', 'card')
    await expect(item(older)).toHaveCount(0)
    return 'desktop: "n more" listed both with Approve all; "Show one" folded it back to the card'
  })

  await steps.check(PIN_DESK[2], tier, async () => {
    const first = page.viewportSize()
    try {
      await page.setViewportSize({ width: 1920, height: 1080 })
      await settle(page)
      const note = page.locator('[data-testid="ost-side-approvals-pinned"]')
      await expect(note, 'the side panel says the requests are pinned above the chat').toBeVisible({ timeout: 15_000 })
      const said = ((await note.textContent()) || '').replace(/\s+/g, ' ').trim()
      const n = Number((said.match(/\d+/) || ['0'])[0])
      expect(n, `its count: ${JSON.stringify(said)}`).toBeGreaterThanOrEqual(2)
      await page.locator('[data-testid="ost-side-approvals-open"]').click()
      await expect(pin, 'its door opens the list where it is pinned').toHaveAttribute('data-view', 'list')
      await expect(item(older)).toBeVisible()
      await page.locator('[data-testid="oca-less"]').click()
      await expect(pin).toHaveAttribute('data-view', 'card')
      return `1920: the side panel said ${JSON.stringify(said)} and its door opened the pinned list`
    } finally {
      if (first) await page.setViewportSize(first)
    }
  })
  steps.assertChecks()
})
