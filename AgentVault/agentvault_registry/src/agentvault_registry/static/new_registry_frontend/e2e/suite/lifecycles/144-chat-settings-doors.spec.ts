/**
 * Your chat settings open from both doors, and the list's gear is whole (§FESUITE V0653; session-release's ask in the
 * sessions' room, seq 714, for V0652 order (ak) gwo_8c69cc0fd1f3033a35f47969; his report, seq 665 and his screenshot
 * seq 673: "the 'your chat settings gear button' next to requests and threads button is only half visible and the chat
 * window is overlapping it half", in a 1920 px window at 90% zoom). A throwaway developer A in a thread with B, on the
 * desktop and on the phone (@phone):
 *   - the list's gear is whole: on screen, and every point of it answers to the gear (elementFromPoint), not to the
 *     thread beside it or a toast over it; read as the list draws (when the realtime "Connected" toast shows, session-
 *     lead's seq 685: on a phone it covered the chat's header), then with no toast on the desktop at 1440, 1920 and 1920
 *     at 90% zoom (a 2133 x 1063 CSS viewport: browser zoom widens the viewport in CSS pixels), on the phone at its width
 *   - the gear opens "Your chat settings": a drawer on the desktop, a sheet on the phone, closed by its close button
 *   - the thread's settings menu opens the same panel from its "Your chat settings" row
 * The gear step is NOT MEASURED where the console predates V0653: measured on V0652 (2026-11-01, sbx-beta), the open
 * thread's back button and header lie over it on the desktop at 1440 and 1920 alike, and on the phone the Connected toast
 * covers its top as the list draws. The doors are NOT MEASURED where the console predates V0652.
 */
import crypto from 'node:crypto'
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'

const STEPS = ['the-lists-gear-is-whole', 'the-lists-gear-opens-your-chat-settings', 'the-threads-menu-opens-your-chat-settings']
// the desktop sizes the gear is read at: the suite's own, a 1920 window, and his 1920 window at 90% zoom
const DESKTOP_SIZES = [{ label: '1440x900', width: 1440, height: 900 }, { label: '1920x1080', width: 1920, height: 1080 },
  { label: '1920 at 90% zoom', width: 2133, height: 1063 }]

/** Whether the gear is whole: its box on screen and five points inside its shape (the centre, and 30% of its size
 *  toward each side, inside a round button too) answering to it, not to what lies over it. */
async function gearWhole(page: Page): Promise<{ ok: boolean; why: string }> {
  return page.evaluate(() => {
    const g = document.querySelector('[data-testid="os-you-settings"]') as HTMLElement | null
    if (!g) return { ok: false, why: 'no gear' }
    const r = g.getBoundingClientRect()
    if (!(r.width > 0 && r.height > 0)) return { ok: false, why: 'the gear has no box' }
    const onScreen = r.left >= 0 && r.top >= 0 && r.right <= window.innerWidth && r.bottom <= window.innerHeight
    const cx = r.left + r.width / 2
    const cy = r.top + r.height / 2
    const pts: Array<[string, number, number]> = [['centre', cx, cy], ['left', cx - r.width * 0.3, cy],
      ['right', cx + r.width * 0.3, cy], ['top', cx, cy - r.height * 0.3], ['bottom', cx, cy + r.height * 0.3]]
    const covered = pts.filter(([, x, y]) => {
      const e = document.elementFromPoint(x, y)
      return !(e && (e === g || g.contains(e)))
    }).map(([name, x, y]) => {
      const e = document.elementFromPoint(x, y) as HTMLElement | null
      const own = e?.closest('[data-testid]') as HTMLElement | null
      const who = e ? `${e.tagName.toLowerCase()}${e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\s+/)[0] : ''}` +
        `${own ? ` in [${own.getAttribute('data-testid')}]` : ''}` : 'nothing'
      return `${name} under ${who}`
    })
    const box = `${Math.round(r.left)},${Math.round(r.top)} ${Math.round(r.width)}x${Math.round(r.height)} of ` +
      `${window.innerWidth}x${window.innerHeight}`
    return { ok: onScreen && covered.length === 0, why: `${box}${onScreen ? '' : ' (off screen)'}${covered.length ? '; ' + covered.join(', ') : ''}` }
  })
}

test('chat_settings_from_the_gear_and_the_thread @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(652)) {
    for (const s of STEPS) {
      await steps.run(s, tier, async () => new NotMeasuredHere('your chat settings from the list and the thread (V0652 ' +
        'order (ak)) are not on this console: before V0652 the console reached them nowhere'))
    }
    return
  }
  const devA = await registerDeveloper(api, 'geara')
  const devB = await registerDeveloper(api, 'gearb')
  const aId = Number(await developerId(api, devA))
  const ref = () => `fes-gr-${crypto.randomBytes(6).toString('hex')}`
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: devB.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: aId },
            first_message: { kind: 'text', body: `${PREFIX}: B starts the thread`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`B's thread to A was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: devA.token, body: {} })
  if (accepted.status >= 300) throw new Error(`A's accept answered ${accepted.status}`)
  await seedSession(context, devA.token)
  const gear = page.locator('[data-testid="os-you-settings"]')
  const panel = page.locator('[data-testid="chat-you-panel"]')
  const surface = phone ? 'cyp-sheet' : 'cyp-drawer'
  // the desktop reads the gear beside an open thread (his case); the phone's list is a page of its own
  const listRoute = phone ? '/pocket/ourchat' : `/ourchat/${conv}`
  await openRoute(page, listRoute)
  await expect(gear, 'the list draws its gear').toBeVisible({ timeout: 30_000 })
  // the first reading, as the list draws: the realtime "Connected" toast, when it shows, shows now (session-lead's seq 685:
  // on a phone it covered the chat's header)
  const toasts = page.locator('[data-testid="toast"]:visible')
  const early = await gearWhole(page)
  const toastEarly = await toasts.count()
  await settle(page)

  if (!deployedConsoleAtLeast(653)) {
    await steps.run(STEPS[0], tier, async () => new NotMeasuredHere('the gear made whole (V0653, his report seq 665) is not ' +
      'on this console: V0652 draws it under the open thread on the desktop (1440 and 1920 alike) and under the Connected ' +
      'toast on the phone as the list draws'))
  } else {
    await steps.check(STEPS[0], tier, async () => {
      const read: string[] = [`at first draw${toastEarly ? ' (a toast showing)' : ' (no toast)'}: ${early.ok ? 'whole' : 'NOT whole'} (${early.why})`]
      const bad: string[] = early.ok ? [] : [`at first draw: ${early.why}`]
      await expect(toasts, 'the toasts go').toHaveCount(0, { timeout: 20_000 })
      const sizes = phone ? [{ label: 'phone', width: 0, height: 0 }] : DESKTOP_SIZES
      const first = page.viewportSize()
      try {
        for (const s of sizes) {
          if (!phone) {
            await page.setViewportSize({ width: s.width, height: s.height })
            await settle(page)
          }
          await expect(gear).toBeVisible()
          const w = await gearWhole(page)
          read.push(`${s.label}: ${w.ok ? 'whole' : 'NOT whole'} (${w.why})`)
          if (!w.ok) bad.push(`${s.label}: ${w.why}`)
        }
      } finally {
        if (!phone && first) await page.setViewportSize(first)
      }
      expect(bad, `the gear is whole at every size: ${read.join('; ')}`).toEqual([])
      return read.join('; ')
    })
  }

  await steps.check(STEPS[1], tier, async () => {
    await gear.click()
    await expect(panel, 'the gear opens your chat settings').toBeVisible({ timeout: 15_000 })
    await expect(panel, phone ? 'as a sheet on the phone' : 'as a drawer on the desktop').toHaveClass(new RegExp(surface))
    await expect(panel, 'its title').toContainText('Your chat settings')
    const box = await panel.boundingBox()
    const vp = page.viewportSize()
    expect(!!box && !!vp && box.width > 0 && box.x >= -1 && box.x + box.width <= vp.width + 1, 'the panel is on screen').toBe(true)
    await page.locator('[data-testid="cyp-close"]').click()
    await expect(panel, 'its close button closes it').toHaveCount(0)
    return `${phone ? 'phone' : 'desktop'}: the list's gear opened the panel as a ${phone ? 'sheet' : 'drawer'}; closed`
  })

  await steps.check(STEPS[2], tier, async () => {
    if (phone) {
      await openRoute(page, `/pocket/ourchat/${conv}`)
      await settle(page)
    }
    const menuBtn = page.locator('[data-testid="ost-menu"]')
    await expect(menuBtn, 'the thread draws its settings button').toBeVisible({ timeout: 30_000 })
    await menuBtn.click()
    const menu = page.locator('[data-testid="ost-menu-sheet"]')
    await expect(menu, 'the thread\'s settings open').toBeVisible({ timeout: 15_000 })
    await expect(menu, phone ? 'a sheet on the phone' : 'a menu under its button on the desktop')
      .toHaveAttribute('data-surface', phone ? 'sheet' : 'popover')
    await menu.locator('[data-testid="ost-you-settings"]').click()
    await expect(panel, 'its "Your chat settings" row opens the panel').toBeVisible({ timeout: 15_000 })
    await expect(panel).toHaveClass(new RegExp(surface))
    await expect(panel).toContainText('Your chat settings')
    await page.locator('[data-testid="cyp-close"]').click()
    await expect(panel, 'closed again').toHaveCount(0)
    return `${phone ? 'phone' : 'desktop'}: the thread's menu (${phone ? 'sheet' : 'popover'}) opened the panel as a ` +
      `${phone ? 'sheet' : 'drawer'}; closed`
  })
  steps.assertChecks()
})
