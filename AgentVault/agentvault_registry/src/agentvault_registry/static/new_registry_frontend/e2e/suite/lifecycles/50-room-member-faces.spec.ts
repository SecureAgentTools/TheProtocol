/**
 * V0672 72-W2 (order gwo_a420167ad4815d2fdf12bdd0; the report in the work room, seq 627, two screenshots): in a room with members on both frames, every member wears
 * the face it wears everywhere else, a member homed on the other frame says which registry and links to itself there, and every member has Message,
 * Mention and Profile; on the desktop in the side panel, on a phone (which has no side panel) in the room's own panel.
 *
 * Setup over the API (what two people do): an owner on this frame opens a room that asks the operators; a developer on the peer frame joins it by its
 * address; the owner accepts. Then the page, as the owner: the owner's row is homed here, the peer's row is homed on the peer (by the registry's name
 * in this frame's manifest) and links to its profile on the peer's console; Mention writes the peer's handle into the composer; Message opens the
 * direct thread with the peer (a cross-registry thread, hosted here). Read back from the API: the room's member list carries each member's kind, id and
 * home. Without a peer frame (FESUITE_PEER_URL) the lifecycle is NOT MEASURED.
 */
import { request as pwRequest } from '@playwright/test'
import type { Page } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { newPassword, registerDeveloper, seedSession, type Developer } from '../support/accounts'
import { PEER_API_URL, PEER_URL, uniqueName } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { sideScroll } from '../support/pages'
import { steady } from '../support/social'

interface Pair { owner: Developer; ownerKey: string; conv: string
  peer: { api: Api; handle: string; email: string; password: string; token: string; key: string } }

/** The id part of a remote address (`handle@https://its.registry`): how its home names it. */
const addressId = (key: string) => key.slice(0, Math.max(0, key.lastIndexOf('@')))

async function roomOnBothFrames(api: Api, kind: string): Promise<Pair> {
  const owner = await registerDeveloper(api, kind)
  const made = await api.json('POST', '/api/v1/chat/rooms', { token: owner.token,
    body: { title: uniqueName(`${kind}-room`), topic: 'the room member faces lifecycle', join_rule: 'request' } })
  if (made.status !== 201 || !made.body?.conversation_id) throw new Error(`room create answered ${made.status}`)
  const conv = String(made.body.conversation_id)
  // a developer on the peer frame (registered there; asks for its own deletion at the end: the sweep reads this frame's ledger only)
  const peerApi = new Api(await pwRequest.newContext({ baseURL: PEER_API_URL }))
  const name = uniqueName(`${kind}-peer`)
  const email = `${name}@throwaway-pl.example.com`
  const password = newPassword()
  const reg = await peerApi.json('POST', '/api/v1/auth/register', { body: { name, email, password, tos_accepted: true, age_confirmed: true } })
  if (reg.status !== 200 && reg.status !== 201) throw new Error(`peer register answered ${reg.status}`)
  const token = await peerApi.login(email, password)
  const join = await peerApi.json('POST', '/api/v1/chat/rooms/join', { token, body: { address: String(made.body.address) } })
  if (join.status !== 200) throw new Error(`peer join answered ${join.status}: ${JSON.stringify(join.body).slice(0, 200)}`)
  // the owner accepts the request: its key is the one the room's list names
  let key = ''
  let ownerKey = ''
  await expect.poll(async () => {
    const info = await api.json('GET', `/api/v1/chat/rooms/${conv}`, { token: owner.token })
    key = String((info.body?.members || []).find((m: any) => m.remote && m.state === 'pending')?.key || '')
    ownerKey = String((info.body?.members || []).find((m: any) => m.role === 'owner')?.key || '')
    return key
  }, { timeout: 30_000, message: 'the peer developer\'s request reaches the room' }).not.toBe('')
  const acc = await api.json('POST', `/api/v1/chat/rooms/${conv}/act`, { token: owner.token, body: { action: 'accept', member: key } })
  if (acc.status !== 200) throw new Error(`accept answered ${acc.status}`)
  return { owner, ownerKey, conv, peer: { api: peerApi, handle: addressId(key), email, password, token, key } }
}

async function cleanUp(api: Api, p: Pair): Promise<string> {
  const closed = await api.json('POST', `/api/v1/chat/rooms/${p.conv}/close`, { token: p.owner.token })
  const del = await p.peer.api.json('POST', '/api/v1/account/request-deletion', { token: p.peer.token,
    body: { password: p.peer.password, confirmation: 'DELETE MY ACCOUNT' } })
  await p.peer.api.ctx.dispose()
  return `room close ${closed.status}; the peer developer's deletion requested (${del.status})`
}

async function readBackMembers(api: Api, p: Pair): Promise<void> {
  const info = (await api.json('GET', `/api/v1/chat/rooms/${p.conv}`, { token: p.owner.token })).body
  const peer = (info?.members || []).find((m: any) => m.key === p.peer.key)
  expect(peer, 'the room names the peer member').toBeTruthy()
  expect([peer.ptype, peer.pid, new URL(String(peer.home)).origin]).toEqual(['remote', p.peer.key, new URL(PEER_URL).origin])   // the public home a person is shown; PEER_API_URL is the suite's own setup address (127.0.0.1:port on the sandbox)
  const owner = (info?.members || []).find((m: any) => m.role === 'owner')
  expect([owner?.ptype, owner?.name]).toEqual(['developer', p.owner.name])   // the member's NAME is the developer's name; `handle` is the claimed chat handle, null until one is claimed
}

/** The rows' facts on the page: each row homed here or elsewhere, the peer's home link, its doors. */
async function rowsSay(page: Page, prefix: 'csp-member' | 'room-member', p: Pair): Promise<string> {
  const peerRow = page.locator(`[data-testid="${prefix}-${p.peer.key}"]`)
  await expect(peerRow, 'the peer member\'s row').toBeVisible()
  const home = page.locator(`[data-testid="${prefix}-home-${p.peer.key}"]`)
  await expect(home, 'the peer member is marked as homed on the peer').toContainText(/homed on /)
  const href = await home.getAttribute('href')
  expect(href && new URL(href).origin, 'the mark links to the peer member there').toBe(new URL(PEER_URL).origin)
  expect(href).toContain(`profile=${encodeURIComponent(p.peer.handle)}`)
  await expect(page.locator(`[data-testid="${prefix}-dm-${p.peer.key}"]`)).toBeVisible()
  await expect(page.locator(`[data-testid="${prefix}-mention-${p.peer.key}"]`)).toBeVisible()
  await expect(page.locator(`[data-testid="${prefix}-profile-${p.peer.key}"]`)).toHaveAttribute('href', String(href))
  // a face on every row: the identity mount draws an avatar (an image or the initial), never a blank; the owner's own row is homed here and has no
  // Message or Mention of itself
  const ownRow = page.locator(`[data-testid="${prefix}-${p.ownerKey}"]`)
  await expect(ownRow, 'the owner\'s own row').toBeVisible()
  await expect(peerRow.locator('.ua')).toBeVisible()
  await expect(ownRow.locator('.ua')).toBeVisible()
  await expect(page.locator(`[data-testid="${prefix}-home-${p.ownerKey}"]`)).toHaveCount(0)
  await expect(page.locator(`[data-testid="${prefix}-dm-${p.ownerKey}"]`)).toHaveCount(0)
  return `the peer row is homed on ${new URL(String(href)).host}, links there, and has Message, Mention and Profile`
}

test('room_member_faces_on_both_frames', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(5 * 60_000)
  if (!PEER_URL) {
    steps.notMeasured('room-member-faces', 'ui:developer', 'no peer frame configured (FESUITE_PEER_URL): a member homed elsewhere needs one')
    return
  }
  const p = await roomOnBothFrames(api, 'roomfaces')
  await seedSession(context, p.owner.token)
  try {
    await steps.run('the-side-panel-draws-every-member', 'ui:developer', async () => {
      // the side panel shows where the thread pane is wide enough for it beside the column (his screenshots: 1684 and 1920 px wide)
      await page.setViewportSize({ width: 1920, height: 1080 })
      expect(await openRoute(page, `/ourchat/${p.conv}`)).toBe(`/ourchat/${p.conv}`)
      await expect(page.locator('[data-testid="csp-room-members"]'), 'the side panel lists the room\'s members').toBeVisible({ timeout: 30_000 })
      const said = await rowsSay(page, 'csp-member', p)
      await readBackMembers(api, p)
      await steady(page)
      await a11y(page, 'ourchat-room-member-faces')
      return said
    })

    await steps.run('mention-and-message-the-peer', 'ui:developer', async () => {
      await page.locator(`[data-testid="csp-member-mention-${p.peer.key}"]`).click()
      await expect(page.locator('[data-testid="ost-input"]'), 'the composer names the peer member').toHaveValue(new RegExp(`@${p.peer.handle}\\s*$`))
      await page.locator(`[data-testid="csp-member-dm-${p.peer.key}"]`).click()
      const win = page.locator('[data-testid="cdw"]')
      await expect(win, 'the direct message window opens over the room').toBeVisible()
      await expect.poll(() => win.getAttribute('data-conv'), { timeout: 20_000, message: 'the direct thread opened' }).not.toBe('')
      await settle(page)
      return 'Mention wrote the peer\'s handle; Message opened the cross-registry direct thread'
    })
  } finally {
    await steps.run('close-the-room-and-delete-the-peer', 'ui:developer', async () => cleanUp(api, p))
  }
})

test('room_member_faces_on_both_frames_on_the_phone @phone-only', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(5 * 60_000)
  if (!PEER_URL) {
    steps.notMeasured('room-member-faces-phone', 'ui:developer', 'no peer frame configured (FESUITE_PEER_URL): a member homed elsewhere needs one')
    return
  }
  const p = await roomOnBothFrames(api, 'roomfacesph')
  await seedSession(context, p.owner.token)
  try {
    await steps.run('the-room-panel-draws-every-member', 'ui:developer', async () => {
      expect(await openRoute(page, `/pocket/ourchat/${p.conv}`)).toBe(`/pocket/ourchat/${p.conv}`)
      await expect(page.locator('[data-testid="csp-room-members"]'), 'a phone has no side panel').toHaveCount(0)
      await page.locator('[data-testid="room-panel-toggle"]').tap()
      await expect(page.locator('[data-testid="room-members"]')).toBeVisible()
      const said = await rowsSay(page, 'room-member', p)
      expect(await sideScroll(page), 'the panel does not scroll sideways').toBeLessThanOrEqual(1)
      await steady(page)
      await a11y(page, 'pocket-room-member-faces')
      return `${said} (${page.viewportSize()?.width} px)`
    })

    await steps.run('message-opens-the-direct-thread', 'ui:developer', async () => {
      await page.locator(`[data-testid="room-member-dm-${p.peer.key}"]`).tap()
      await page.waitForFunction((id) => /^#\/pocket\/ourchat\/[^/?]+/.test(location.hash) && !location.hash.includes(id), p.conv, { timeout: 20_000 })
      await settle(page)
      return 'Message opened the direct thread with the peer member'
    })
  } finally {
    await steps.run('close-the-room-and-delete-the-peer', 'ui:developer', async () => cleanUp(api, p))
  }
})
