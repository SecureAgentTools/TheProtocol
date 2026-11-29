/**
 * The cockpit desk (#/desk) and the desk area Mission Control embeds (§COCKPITDESK, agentvault2-09, 2026-10-14; his ask:
 * "is there tests for https://theprotocol.cloud/#/desk if not. please write them and refine the whole view").
 * Lifecycle 86 saves and deletes one layout and 68 fails two reads on Build; this one holds the rest of the desk to what it
 * says, for a member with one agent made inside the run (NOT MEASURED where the frame does not serve the desk):
 *   - every pane on each of the starter boards settles (its body leaves "Reading…"), none says its read failed, no raw
 *     key, each freshness chip says what its class says (LIVE, AT OPEN, a number of seconds), and the board's badge counts
 *     the panes on it that can act;
 *   - Arrange: a pane added, one removed, one moved, one made taller and the board saved under a name: the registry holds
 *     the order and the height, a reload shows the same board; renamed, the registry holds the new name under the same id;
 *     maximise gives one pane the board and Escape gives it back;
 *   - the three switches: Hide amounts masks every figure the board shows and survives a reload; Compact and Frameless
 *     change the board's paint and survive a reload;
 *   - the agent door: the member's agent on "Your agents" opens the desk's one agent card, and closing it leaves the board;
 *   - Mission Control's desk area: the default four panes; a pane added and saved (the registry holds it under
 *     cockpit.dashboard and a reload says "your arrangement"); reset to the default (stored, not only shown); the door to
 *     the full desk; (fe/desk-polish, 2026-10-15) the area shows one of the desk's layouts instead of its own: the registry
 *     holds the choice beside the area's own arrangement, a reload keeps it, Arrange is not offered on a board that is not
 *     the area's own, and choosing This board again brings its own arrangement back;
 *   - (fe/desk-polish, 2026-10-15) the two admin panes (Release channel, Settlements) settle in an admin's Arrange draft,
 *     which is cancelled: the admin is shared, so nothing is saved to it;
 *   - a phone: the desk opens with no sideways scroll and its four switches within a thumb's reach;
 *   - (a console that has them, fe/desk-polish for V0616; NOT MEASURED on an older one) a pane whose newest read fails
 *     KEEPS its figures under a line that says when they were read and why the newest read failed, and Try again brings
 *     the pane back; the desk's Refresh reads every pane that can be read again; Mission Control's desk area carries Hide
 *     amounts beside the figures it hides.
 * Every write goes to the run's own throwaway account (the prefs PUT replaces the whole value).
 */
import { test, expect } from '../support/fixtures'
import type { Page } from '@playwright/test'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { OUT_DIR, RUN_ID, adminCredentials } from '../support/env'
import fs from 'node:fs'
import path from 'node:path'
import { openRoute, settle } from '../support/ui'
import { rawKeys, sideScroll } from '../support/pages'
import { expectReachable } from '../support/hygiene'
import { stillForAPicture } from '../support/layout'

/** The panes that can change something (paneRegistry's `acts`): the badge counts these. */
const ACTING = new Set(['decisions', 'quickactions', 'stop', 'channels'])
const DASHBOARD_DEFAULT = ['quickactions', 'agents', 'earnings', 'decisions']
/** The Money starter, as the desk's own constant names it: what the area shows when it follows `money`. */
const MONEY = ['money', 'earnings', 'conservation', 'decisions', 'stop']
const BOARD = '[data-testid="ckd-board"]'
const SLOT = `${BOARD} [data-pane-id]`
const MASK = '••••'
const BAD_GATEWAY = '<html><body><h1>502 Bad Gateway</h1></body></html>'
/** FESUITE_DESK_SHOTS=1 photographs each board as it settled (OUT_DIR/desk-shots), for the person reviewing the desk. */
const SHOTS = process.env.FESUITE_DESK_SHOTS === '1'
async function shot(page: Page, label: string): Promise<void> {
  if (!SHOTS) return
  const dir = path.join(OUT_DIR, 'desk-shots')
  fs.mkdirSync(dir, { recursive: true })
  await stillForAPicture(page)   // no toast, nothing reading: a photograph of the board, not of a notice passing over it
  await page.screenshot({ path: path.join(dir, `${label}.png`), fullPage: true, animations: 'disabled' })
}

async function openDesk(page: Page): Promise<NotMeasuredHere | null> {
  const at = await openRoute(page, '/desk')
  if (at !== '/desk') return new NotMeasuredHere(`this frame does not open the desk (landed on ${at}; cockpit_desk_enabled off)`)
  await expect(page.locator('[data-testid="ckd-root"]'), 'the desk draws').toBeVisible({ timeout: 30_000 })
  return null
}

/** The pane ids on the board, in the order the board draws them. */
async function boardIds(page: Page, scope = BOARD): Promise<string[]> {
  return page.locator(`${scope} [data-pane-id]`).evaluateAll((els) => els.map((e) => e.getAttribute('data-pane-id') || ''))
}

/** Wait until every pane's body holds something other than "Reading…" (an empty body is not settled either). */
async function settleBoard(page: Page, scope = BOARD, timeoutMs = 75_000): Promise<void> {
  await expect.poll(() => page.locator(`${scope} [data-pane-id]`).evaluateAll((els) => els
    .filter((e) => {
      const body = e.querySelector('.ckd-pane-body')
      if (!body) return true
      const kids = [...body.children]
      return kids.length === 0 || kids.every((c) => c.getAttribute('data-testid') === 'ckd-loading')
    })
    .map((e) => e.getAttribute('data-pane-id'))), { timeout: timeoutMs, message: 'every pane leaves "Reading…"' }).toEqual([])
}

interface PaneFact { id: string; state: string; fresh: string; kind: string; why: string }

/** What each pane says, read once after the board settled. */
async function paneFacts(page: Page, scope = BOARD): Promise<PaneFact[]> {
  return page.locator(`${scope} [data-pane-id]`).evaluateAll((els) => els.map((e) => {
    const err = e.querySelector('[data-testid="ckd-error"]')
    const state = err ? 'failed' : e.querySelector('[data-testid="ckd-unavailable"]') ? 'unavailable'
      : e.querySelector('[data-testid="ckd-empty"]') ? 'empty' : 'content'
    const chip = e.querySelector('.ckd-fresh')
    const kind = chip ? ([...chip.classList].find((c) => c.startsWith('ckd-fresh--')) || '').replace('ckd-fresh--', '') : ''
    return {
      id: e.getAttribute('data-pane-id') || '', state, fresh: (chip?.textContent || '').trim(), kind,
      why: (err?.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 140),
    }
  }))
}

/** Two layout promises every pane keeps, read as rectangles once the board settled: the corner control (maximise) never
 *  covers the freshness chip, which is a button on a pane that can read again; and a pane with only a sentence to say
 *  (empty, unavailable) says all of it without a scroll, an empty pane being one row on the board. */
async function layoutFaults(page: Page, scope = BOARD): Promise<string[]> {
  return page.locator(`${scope} [data-pane-id]`).evaluateAll((els) => els.flatMap((e) => {
    const id = e.getAttribute('data-pane-id') || ''
    const out: string[] = []
    const max = e.querySelector('.ckd-max')?.getBoundingClientRect()
    const chip = e.querySelector('.ckd-fresh')?.getBoundingClientRect()
    if (max && chip && max.width > 0 && chip.width > 0
        && max.left < chip.right && chip.left < max.right && max.top < chip.bottom && chip.top < max.bottom) {
      out.push(`${id}: the maximise control covers the freshness chip`)
    }
    const body = e.querySelector('.ckd-pane-body') as HTMLElement | null
    if (body && body.querySelector('[data-testid="ckd-empty"], [data-testid="ckd-unavailable"]')) {
      const over = body.scrollHeight - body.clientHeight
      if (over > 1) out.push(`${id}: its sentence needs ${over}px more than the pane gives it`)
    }
    return out
  }))
}

function chipLies(f: PaneFact): string | null {
  if (f.kind === 'live' && f.fresh !== 'LIVE') return `${f.id}: a LIVE chip reads "${f.fresh}"`
  if (f.kind === 'once' && f.fresh !== 'AT OPEN') return `${f.id}: an AT OPEN chip reads "${f.fresh}"`
  if (f.kind === 'poll' && !/^\d+s$/.test(f.fresh)) return `${f.id}: a poll chip reads "${f.fresh}"`
  if (!f.kind) return `${f.id}: no freshness chip`
  return null
}

test('desk_starter_boards_settle_and_say_what_they_are', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(10 * 60_000)
  const dev = await registerDeveloper(api, 'deskboards')
  const agent = await createAgentApi(api, dev, 'desk-boards')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)

  const off = await steps.run('the-desk-opens', 'ui:developer', async () => {
    const no = await openDesk(page)
    if (no) return no
    const chips = await page.locator('[data-testid="ckd-layout-chip"][data-own="0"]').allTextContents()
    expect(chips.length, 'the starter layouts are offered').toBeGreaterThanOrEqual(6)
    return `the desk with ${chips.length} starter boards: ${chips.map((c) => c.trim()).join(', ')}`
  })
  if (off instanceof NotMeasuredHere) {
    steps.notMeasured('every-starter-board-settles', 'ui:developer', off.reason)
    return
  }

  const starters = (await page.locator('[data-testid="ckd-layout-chip"][data-own="0"]').allTextContents()).map((c) => c.trim())
  for (const name of starters) {
    await steps.check(`board-${name.toLowerCase()}-settles`, 'ui:developer', async () => {
      const chip = page.locator('[data-testid="ckd-layout-chip"][data-own="0"]', { hasText: new RegExp(`^\\s*${name}\\s*$`) })
      await chip.click()
      await expect(chip, `${name} is the active board`).toHaveClass(/is-active/, { timeout: 15_000 })
      await settleBoard(page)
      const facts = await paneFacts(page)
      expect(facts.length, `${name} draws its panes`).toBeGreaterThan(0)
      const failed = facts.filter((f) => f.state === 'failed')
      expect(failed.map((f) => `${f.id}: ${f.why}`), `${name}: panes that say their read failed`).toEqual([])
      const lies = facts.map(chipLies).filter(Boolean)
      expect(lies, `${name}: freshness chips that say something else`).toEqual([])
      const raw = await rawKeys(page)
      expect(raw, `${name}: raw i18n keys on the board`).toEqual([])
      expect(await layoutFaults(page), `${name}: panes that break their layout promises`).toEqual([])
      const acting = facts.filter((f) => ACTING.has(f.id)).length
      const badge = ((await page.locator('[data-testid="ckd-acts-badge"]').textContent()) || '').trim()
      if (acting > 0) expect(badge, `${name}: the badge counts the ${acting} pane(s) that can act`).toMatch(new RegExp(`^${acting}\\b`))
      else expect(badge, `${name}: nothing on it can act`).toMatch(/read-only/i)
      await a11y(page, `desk-${name.toLowerCase()}`)
      await shot(page, `${test.info().project.name}-board-${name.toLowerCase()}`)
      const by = (s: string) => facts.filter((f) => f.state === s).length
      return `${name}: ${facts.length} panes (${by('content')} with content, ${by('empty')} empty, ${by('unavailable')} unavailable); badge "${badge}"`
    })
  }
  steps.assertChecks()
  await settle(page)
})

test('desk_arrange_holds_order_heights_and_name', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'deskarrange')
  const agent = await createAgentApi(api, dev, 'desk-arrange')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const name = `Desk ${RUN_ID.slice(-6)}`
  const renamed = `${name} b`
  const stored = async () => {
    const r = await api.json('GET', '/api/v1/developers/me/prefs/cockpit.layouts', { token: dev.token })
    const v = r.body?.value
    return (Array.isArray(v) ? v : v?.layouts || []) as any[]
  }
  let savedId = ''
  let savedOrder: string[] = []

  const off = await steps.run('a-board-is-arranged-and-saved', 'ui:developer', async () => {
    const no = await openDesk(page)
    if (no) return no
    await page.locator('[data-testid="ckd-layout-chip"][data-own="0"]', { hasText: /^\s*Money\s*$/ }).click()
    await settleBoard(page)
    const before = await boardIds(page)
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    await expect(page.locator('[data-testid="ckd-edit-bar"]'), 'Arrange is open').toBeVisible({ timeout: 15_000 })
    // add the first pane Arrange offers, remove the second pane, move the last one up, make the first one taller
    const add = page.locator('[data-testid="ckd-add-pane"]').first()
    const addLabel = ((await add.textContent()) || '').replace(/^\s*\+\s*/, '').trim()
    await add.click()
    const afterAdd = await boardIds(page)
    expect(afterAdd.length, `"${addLabel}" joins the board`).toBe(before.length + 1)
    const added = afterAdd.find((id) => !before.includes(id)) || ''
    const dropped = afterAdd[1]
    await page.locator(`${BOARD} [data-pane-id="${dropped}"] [data-testid="ckd-drop-pane"]`).click()
    const last = (await boardIds(page)).slice(-1)[0]
    await page.locator(`${BOARD} [data-pane-id="${last}"]`).getByTitle('Move up').click()
    const first = (await boardIds(page))[0]
    const rows0 = Number(await page.locator(`${BOARD} [data-pane-id="${first}"]`).getAttribute('data-rows'))
    const taller = page.locator(`${BOARD} [data-pane-id="${first}"] [data-testid="ckd-taller"]`)
    if (rows0 >= 4) await page.locator(`${BOARD} [data-pane-id="${first}"] [data-testid="ckd-shorter"]`).click()
    else await taller.click()
    const rows1 = Number(await page.locator(`${BOARD} [data-pane-id="${first}"]`).getAttribute('data-rows'))
    expect(rows1, 'the height moved by one row').toBe(rows0 >= 4 ? rows0 - 1 : rows0 + 1)
    savedOrder = await boardIds(page)
    await page.locator('[data-testid="ckd-edit-bar"] input.ckd-input').fill(name)
    await page.locator('[data-testid="ckd-save-layout"]').click()
    await expect(page.locator('[data-testid="ckd-save-msg"]'), 'the desk says it saved').toHaveText(/saved/i, { timeout: 20_000 })
    const row = (await stored()).find((l) => l.name === name)
    expect(row, 'the registry holds the layout').toBeTruthy()
    expect(row.panes, 'the registry holds the order the board showed').toEqual(savedOrder)
    expect(row.sizes?.[first], 'the registry holds the height').toBe(rows1)
    savedId = String(row.id)
    return `"${name}": +${added} −${dropped}, ${last} moved up, ${first} ${rows0}→${rows1} rows; the registry holds ${row.panes.length} panes in the board's order`
  })
  if (off instanceof NotMeasuredHere) return

  await steps.run('a-reload-shows-the-same-board', 'ui:developer', async () => {
    await page.reload({ waitUntil: 'domcontentloaded' })
    const chip = page.locator('[data-testid="ckd-layout-chip"][data-own="1"]', { hasText: name })
    await expect(chip, 'its chip is the active one after a reload').toHaveClass(/is-active/, { timeout: 30_000 })
    await expect.poll(() => boardIds(page), { timeout: 30_000, message: 'the board in the saved order' }).toEqual(savedOrder)
    return `"${name}" active after a reload, ${savedOrder.length} panes in the saved order`
  })

  await steps.run('a-rename-keeps-the-id', 'ui:developer', async () => {
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    await page.locator('[data-testid="ckd-rename-input"]').fill(renamed)
    await page.locator('[data-testid="ckd-rename-layout"]').click()
    await expect(page.locator('[data-testid="ckd-save-msg"]'), 'the desk says it renamed').toHaveText(/renamed/i, { timeout: 20_000 })
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    const row = (await stored()).find((l) => l.id === savedId)
    expect(row?.name, 'the registry holds the new name under the same id').toBe(renamed)
    expect((await stored()).some((l) => l.name === name), 'no copy under the old name').toBe(false)
    return `renamed to "${renamed}"; id ${savedId.slice(0, 18)}… unchanged`
  })

  await steps.run('maximise-gives-one-pane-the-board-and-escape-gives-it-back', 'ui:developer', async () => {
    const all = await boardIds(page)
    const target = all[0]
    await page.locator(`${BOARD} [data-pane-id="${target}"]`).hover()
    await page.locator(`${BOARD} [data-pane-id="${target}"] [data-testid="ckd-max"]`).click()
    await expect.poll(() => boardIds(page), { timeout: 10_000, message: 'one pane owns the board' }).toEqual([target])
    await page.keyboard.press('Escape')
    await expect.poll(() => boardIds(page), { timeout: 10_000, message: 'Escape gives the board back' }).toEqual(all)
    return `${target} maximised alone, Escape restored all ${all.length}`
  })
  await settle(page)
})

test('desk_switches_hide_amounts_compact_frameless', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'deskswitch')
  const agent = await createAgentApi(api, dev, 'desk-switch')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const figures = () => page.locator(`${BOARD} [data-testid="ckd-agent-balance"]`).allTextContents()

  const off = await steps.run('hide-amounts-masks-every-figure-and-survives-a-reload', 'ui:developer', async () => {
    const no = await openDesk(page)
    if (no) return no
    await page.locator('[data-testid="ckd-layout-chip"][data-own="0"]', { hasText: /^\s*Triage\s*$/ }).click()
    await settleBoard(page)
    await expect.poll(async () => (await figures()).some((s) => /\d/.test(s)), { timeout: 30_000 }).toBe(true).catch(() => {})
    const shown = await figures()
    if (!shown.some((s) => /\d/.test(s))) return new NotMeasuredHere('no balance is drawn on the Triage board here (Agents alive lists none), so a mask has nothing to hide')
    const toggle = page.locator('[data-testid="ckd-privacy"]')
    await toggle.click()
    await expect(toggle, 'the switch says it is on').toHaveAttribute('aria-pressed', 'true')
    const masked = await figures()
    expect(masked.filter((s) => /\d/.test(s)), 'a figure still shows its digits').toEqual([])
    expect(masked.every((s) => s.includes(MASK)), 'every figure reads as the mask').toBe(true)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await settleBoard(page)
    await expect(page.locator('[data-testid="ckd-privacy"]'), 'still on after a reload').toHaveAttribute('aria-pressed', 'true')
    // The balances are a read of their own after the agents': a dash means "not read yet", which proves nothing about the
    // mask. Wait until every figure is drawn (bounded), then count once.
    await expect.poll(async () => (await figures()).every((s) => s.includes(MASK)), { timeout: 30_000, message: 'every figure drawn as the mask after a reload' }).toBe(true)
    expect((await figures()).filter((s) => /\d/.test(s)), 'a figure shows its digits after the reload').toEqual([])
    await page.locator('[data-testid="ckd-privacy"]').click()
    await expect(page.locator('[data-testid="ckd-privacy"]')).toHaveAttribute('aria-pressed', 'false')
    await expect.poll(async () => (await figures()).some((s) => /\d/.test(s)), { timeout: 15_000, message: 'the figures come back' }).toBe(true)
    return `${shown.length} balance(s) masked as "${MASK}", still masked after a reload, shown again on the second press`
  })
  if (off instanceof NotMeasuredHere && /does not open the desk/.test(off.reason)) return

  await steps.run('compact-and-frameless-change-the-paint-and-survive-a-reload', 'ui:developer', async () => {
    if (!(await page.locator(BOARD).count())) return new NotMeasuredHere('the desk is not open (the step before)')
    const row = () => page.locator(BOARD).evaluate((el) => parseFloat(getComputedStyle(el).gridAutoRows))
    const paneBg = () => page.locator(`${BOARD} .ckd-pane`).first().evaluate((el) => getComputedStyle(el).backgroundColor)
    const row0 = await row(); const bg0 = await paneBg()
    await page.locator('[data-testid="ckd-density"]').click()
    await page.locator('[data-testid="ckd-chrome"]').click()
    await expect(page.locator(BOARD)).toHaveAttribute('data-density', 'compact')
    await expect(page.locator(BOARD)).toHaveAttribute('data-chrome', 'off')
    const row1 = await row(); const bg1 = await paneBg()
    expect(row1, 'compact rows are shorter').toBeLessThan(row0)
    expect(bg1, 'frameless panes have no background').toMatch(/rgba\(0, 0, 0, 0\)|transparent/)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator(BOARD), 'compact after a reload').toHaveAttribute('data-density', 'compact', { timeout: 30_000 })
    await expect(page.locator(BOARD), 'frameless after a reload').toHaveAttribute('data-chrome', 'off')
    await page.locator('[data-testid="ckd-density"]').click()
    await page.locator('[data-testid="ckd-chrome"]').click()
    await expect(page.locator(BOARD)).toHaveAttribute('data-density', 'cozy')
    await expect(page.locator(BOARD)).toHaveAttribute('data-chrome', 'on')
    return `rows ${row0}px → ${row1}px, pane background ${bg0} → ${bg1}; both kept over a reload and switched back`
  })
  await settle(page)
})

test('desk_failed_re_read_keeps_the_figures_and_refresh_reads_again', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'deskstale')
  const agent = await createAgentApi(api, dev, 'desk-stale')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const FLEET = `${BOARD} [data-pane-id="fleet"]`
  let failing = false
  await page.route('**/api/v1/metrics/network-health**', async (route) => {
    if (!failing) return route.fallback()
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  })

  const off = await steps.run('a-failed-re-read-keeps-the-figures', 'ui:developer', async () => {
    const no = await openDesk(page)
    if (no) return no
    await page.locator('[data-testid="ckd-layout-chip"][data-own="0"]', { hasText: /^\s*Incident\s*$/ }).click()
    await settleBoard(page)
    const chip = page.locator(`${FLEET} button[data-testid="ckd-fresh"]`)
    if (!(await chip.count())) return new NotMeasuredHere('this console reads a pane again only on its own timer (no read-now chip, no stale line): fe/desk-polish, V0616')
    await expect(page.locator(`${FLEET} [data-testid="ckd-fleet-score"]`), 'Fleet health shows its score').toBeVisible({ timeout: 30_000 })
    const before = ((await page.locator(`${FLEET} [data-testid="ckd-fleet-score"]`).textContent()) || '').trim()
    failing = true
    await chip.click()
    const line = page.locator(`${FLEET} [data-testid="ckd-stale"]`)
    await expect(line, 'the line says the newest read failed').toBeVisible({ timeout: 20_000 })
    await expect(line).toContainText(/\d{1,2}:\d{2}:\d{2}/)
    await expect(line).toContainText(/502/)
    expect(await page.locator(`${FLEET} [data-testid="ckd-error"]`).count(), 'not the failure state').toBe(0)
    const kept = ((await page.locator(`${FLEET} [data-testid="ckd-fleet-score"]`).textContent()) || '').trim()
    expect(kept, 'the score stays as it was read').toBe(before)
    failing = false
    await page.locator(`${FLEET} [data-testid="ckd-retry"]`).click()
    await expect(line, 'Try again brings the pane back').toHaveCount(0, { timeout: 20_000 })
    return `Fleet health kept "${before}" under the stale line through a 502; Try again cleared it`
  })
  if (off instanceof NotMeasuredHere) {
    steps.notMeasured('refresh-reads-every-pane-again', 'ui:developer', off.reason)
    return
  }

  await steps.run('refresh-reads-every-pane-again', 'ui:developer', async () => {
    const readable = await page.locator(`${BOARD} button[data-testid="ckd-fresh"]`).count()
    const seen = new Set<string>()
    const onReq = (r: import('@playwright/test').Request) => {
      const u = new URL(r.url())
      if (r.method() === 'GET' && /^\/api\/v1\//.test(u.pathname)) seen.add(u.pathname)
    }
    page.on('request', onReq)
    await page.locator('[data-testid="ckd-refresh-all"]').click()
    await expect.poll(() => seen.size, { timeout: 15_000, message: 'the board reads again' }).toBeGreaterThanOrEqual(Math.min(readable, 3))
    page.off('request', onReq)
    await settleBoard(page)
    return `Refresh: ${seen.size} reads went out for ${readable} pane(s) that can be read again`
  })
  await settle(page)
})

test('desk_agent_door_opens_the_agent_card', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'deskdoor')
  const agent = await createAgentApi(api, dev, 'desk-door')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)

  await steps.run('your-agents-opens-the-agent-card', 'ui:developer', async () => {
    const no = await openDesk(page)
    if (no) return no
    await page.locator('[data-testid="ckd-layout-chip"][data-own="0"]', { hasText: /^\s*Incident\s*$/ }).click()
    await settleBoard(page)
    const OPS = `${BOARD} [data-pane-id="agentops"]`
    const link = page.locator(`${OPS} [data-door="open"][data-did="${agent.did}"]`)
    // A console with the implicit board (fe/desk-polish, V0616) shows the agents a member owns before any pin; an older one
    // shows nothing until one is pinned, so the agent is pinned through the pane's own search first. Both paths are read.
    let how = 'shown before any pin'
    if (!(await page.locator(`${OPS} [data-testid="rat-implicit"]`).count())) {
      await page.locator(`${OPS} [data-testid="rat-search"]`).fill(agent.did)
      await page.locator(`${OPS} [data-testid="rat-search-go"]`).click()
      await page.locator(`${OPS} [data-testid="rat-pin-add"]`).first().click()
      how = 'pinned through the search (no implicit board on this console)'
    }
    await expect(link, 'Your agents names the member\'s agent as a door').toBeVisible({ timeout: 45_000 })
    await link.click()
    const dialog = page.getByRole('dialog')
    await expect(dialog, 'the agent card opens').toBeVisible({ timeout: 20_000 })
    await expect(dialog, 'it is this agent\'s card').toContainText(agent.did.slice(-8), { timeout: 20_000 })
    await page.keyboard.press('Escape')
    await expect(dialog, 'Escape closes the card').toHaveCount(0, { timeout: 10_000 })
    await expect(page.locator(BOARD), 'the board is still there').toBeVisible()
    return `the agent ${agent.did.slice(-8)} (${how}) opens its card from Your agents; Escape closes it`
  })
  await settle(page)
})

test('mission_control_desk_area_arranges_saves_and_resets', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'mcdesk')
  const agent = await createAgentApi(api, dev, 'mc-desk')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const AREA = '[data-testid="dsk-root"]'
  const storedDash = async () => {
    const r = await api.json('GET', '/api/v1/developers/me/prefs/cockpit.dashboard', { token: dev.token })
    return r.body?.value ?? null
  }
  let added = ''

  const off = await steps.run('the-area-shows-the-default-four', 'ui:developer', async () => {
    expect(await openRoute(page, '/mission-control')).toBe('/mission-control')
    const cfg = await api.json('GET', '/api/v1/public/registry-config')
    if (cfg.body?.cockpit_desk_enabled !== true) return new NotMeasuredHere('this frame does not serve the desk (cockpit_desk_enabled off): Mission Control keeps its own cards')
    await expect(page.locator(AREA), 'the desk area draws').toBeVisible({ timeout: 45_000 })
    await expect.poll(() => boardIds(page, AREA), { timeout: 30_000, message: 'the default four' }).toEqual(DASHBOARD_DEFAULT)
    await expect(page.locator(AREA)).toHaveAttribute('data-own', '0')
    await settleBoard(page, AREA)
    const failed = (await paneFacts(page, AREA)).filter((f) => f.state === 'failed')
    expect(failed.map((f) => `${f.id}: ${f.why}`), 'panes that say their read failed').toEqual([])
    await shot(page, `${test.info().project.name}-mission-control`)
    return `the default four: ${DASHBOARD_DEFAULT.join(', ')}`
  })
  if (off instanceof NotMeasuredHere) return

  await steps.run('a-pane-added-and-saved-holds', 'ui:developer', async () => {
    await page.locator('[data-testid="dsk-arrange"]').click()
    const add = page.locator('[data-testid="dsk-add-pane"]').first()
    added = String(await add.getAttribute('data-pane-id'))
    await add.click()
    await page.locator('[data-testid="dsk-save"]').click()
    await expect(page.locator('[data-testid="dsk-msg"]'), 'the area says it saved').toHaveAttribute('data-kind', 'ok', { timeout: 20_000 })
    const v = await storedDash()
    expect(v?.panes, 'the registry holds the arrangement').toEqual([...DASHBOARD_DEFAULT, added])
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('[data-testid="dsk-own"]'), 'a reload says "your arrangement"').toBeVisible({ timeout: 45_000 })
    await expect.poll(() => boardIds(page, AREA), { timeout: 30_000 }).toEqual([...DASHBOARD_DEFAULT, added])
    return `+${added}: the registry holds ${v.panes.length} panes; a reload shows them as yours`
  })

  await steps.run('reset-stores-the-default', 'ui:developer', async () => {
    await page.locator('[data-testid="dsk-arrange"]').click()
    await page.locator('[data-testid="dsk-reset"]').click()
    await expect(page.locator('[data-testid="dsk-msg"]')).toHaveAttribute('data-kind', 'ok', { timeout: 20_000 })
    const v = await storedDash()
    expect(v?.panes, 'the registry holds the default, stored').toEqual(DASHBOARD_DEFAULT)
    await expect.poll(() => boardIds(page, AREA), { timeout: 30_000 }).toEqual(DASHBOARD_DEFAULT)
    await expect(page.locator(AREA)).toHaveAttribute('data-own', '0')
    return 'reset: the registry holds the default four'
  })

  await steps.run('the-area-shows-a-desk-layout', 'ui:developer', async () => {
    const pick = page.locator('[data-testid="dsk-board"]')
    if (!(await pick.count())) return new NotMeasuredHere("this console's desk area shows only its own board: the picker is fe/desk-polish, V0616")
    await pick.selectOption('money')
    await expect(page.locator(AREA), 'the area shows the Money board').toHaveAttribute('data-follow', 'money', { timeout: 20_000 })
    await expect.poll(() => boardIds(page, AREA), { timeout: 30_000 }).toEqual(MONEY)
    await expect(page.locator('[data-testid="dsk-arrange"]'), 'no Arrange on a board that is not its own').toHaveCount(0)
    await expect(page.locator('[data-testid="dsk-follow-hint"]')).toBeVisible()
    // the screen follows the pick at once and the prefs PUT lands a few seconds later (whole-value, about 3 s): wait for the row
    await expect.poll(async () => (await storedDash())?.follow, { timeout: 20_000, message: 'the registry holds the choice' }).toBe('money')
    expect(await storedDash(), "the choice sits beside the area's own board").toMatchObject({ follow: 'money', panes: DASHBOARD_DEFAULT })
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator(AREA), 'a reload keeps the choice').toHaveAttribute('data-follow', 'money', { timeout: 45_000 })
    await settleBoard(page, AREA)
    const failed = (await paneFacts(page, AREA)).filter((f) => f.state === 'failed')
    expect(failed.map((f) => `${f.id}: ${f.why}`), 'panes that say their read failed').toEqual([])
    expect(await layoutFaults(page, AREA), 'panes that break their layout promises').toEqual([])
    await page.locator('[data-testid="dsk-board"]').selectOption('')
    await expect(page.locator(AREA)).toHaveAttribute('data-follow', '', { timeout: 20_000 })
    await expect.poll(() => boardIds(page, AREA), { timeout: 30_000, message: 'its own arrangement again' }).toEqual(DASHBOARD_DEFAULT)
    await expect(page.locator('[data-testid="dsk-arrange"]')).toBeVisible()
    await expect.poll(async () => (await storedDash())?.follow, { timeout: 20_000, message: 'back to its own: no choice stored' }).toBeUndefined()
    return `Money shown from the desk (held by the registry, kept by a reload, no Arrange), then This board again`
  })

  await steps.run('the-area-hides-amounts', 'ui:developer', async () => {
    const toggle = page.locator('[data-testid="dsk-privacy"]')
    if (!(await toggle.count())) return new NotMeasuredHere('this console has no Hide amounts on Mission Control\'s desk area: fe/desk-polish, V0616')
    const figs = () => page.locator(`${AREA} [data-testid="ckd-agent-balance"]`).allTextContents()
    // the step before switched the area back to its own board, which draws its panes anew: the agents pane lists its rows
    // first and reads their balances after ("·" while that read is out), so a read at once found no digits
    // (fes-20261025T064940Z-5eef: NOT MEASURED 0.016 s after that switch). Settle the board, then wait for every balance
    // cell to hold its answer (digits, or "—" for one that could not be read)
    await settleBoard(page, AREA)
    await expect.poll(async () => (await figs()).filter((x) => x.trim() === '·').length,
      { timeout: 30_000, message: 'every balance cell holds its answer, not "·"' }).toBe(0)
    const shown = await figs()
    if (!shown.some((x) => /\d/.test(x))) {
      const rows = await page.locator(`${AREA} [data-testid="ckd-agent"]`).count()
      return new NotMeasuredHere(`the area draws no balance here to hide (${rows} agent row(s) in it; its balance cells read ${JSON.stringify(shown.map((x) => x.trim()).slice(0, 4))})`)
    }
    await toggle.click()
    await expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect((await figs()).filter((x) => /\d/.test(x)), 'a figure still shows its digits').toEqual([])
    await toggle.click()
    await expect(toggle).toHaveAttribute('aria-pressed', 'false')
    return `${shown.length} balance(s) masked and shown again from the area's own switch`
  })

  await steps.run('the-door-opens-the-full-desk', 'ui:developer', async () => {
    await page.locator('[data-testid="dsk-open"]').click()
    await expect.poll(() => page.evaluate(() => location.hash.replace(/^#/, '').split('?')[0]), { timeout: 15_000 }).toBe('/desk')
    await expect(page.locator('[data-testid="ckd-root"]')).toBeVisible({ timeout: 30_000 })
    return 'Open the full desk lands on /desk'
  })
  await settle(page)
})

test('desk_admin_panes_settle_in_an_unsaved_draft', async ({ page, context, steps, api }) => {
  test.setTimeout(4 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('the-admin-panes-settle', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    return
  }
  // The admin is SHARED: this test never presses Save and never picks a layout (a pick writes the selection).
  const token = await api.login(admin.email, admin.password)
  await seedSession(context, token)
  await steps.run('the-admin-panes-settle', 'ui:admin', async () => {
    const no = await openDesk(page)
    if (no) return no
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    await expect(page.locator('[data-testid="ckd-edit-bar"]'), 'Arrange is open').toBeVisible({ timeout: 15_000 })
    const wanted = ['release', 'settlements']
    const offered = await page.locator('[data-testid="ckd-add-pane"]').evaluateAll((els) => els.map((e) => e.getAttribute('data-pane-id') || ''))
    const onBoard = await boardIds(page)
    const missing = wanted.filter((id) => !offered.includes(id) && !onBoard.includes(id))
    if (missing.length === wanted.length) return new NotMeasuredHere('this console has no admin panes: fe/desk-polish, V0616')
    expect(missing, 'Arrange offers the admin panes to an admin').toEqual([])
    try {
      for (const id of wanted) {
        if (!onBoard.includes(id)) await page.locator(`[data-testid="ckd-add-pane"][data-pane-id="${id}"]`).click()
      }
      const scope = `${BOARD} [data-pane-id="release"], ${BOARD} [data-pane-id="settlements"]`
      await expect.poll(() => page.locator(scope).count(), { timeout: 15_000 }).toBe(2)
      await expect.poll(() => page.locator(scope).evaluateAll((els) => els.filter((e) => {
        const body = e.querySelector('.ckd-pane-body')
        return !body || [...body.children].every((c) => c.getAttribute('data-testid') === 'ckd-loading')
      }).length), { timeout: 60_000, message: 'the admin panes leave "Reading…"' }).toBe(0)
      const facts = (await paneFacts(page)).filter((f) => wanted.includes(f.id))
      expect(facts.map((f) => f.id).sort(), 'both admin panes are on the board').toEqual(['release', 'settlements'])
      // An empty Settlements pane is an honest answer (no registry asked this one for a settlement); a failed or refused
      // read is not. The release pane always has something to say (off, unread, up to date, an update).
      expect(facts.filter((f) => f.state !== 'content' && !(f.id === 'settlements' && f.state === 'empty'))
        .map((f) => `${f.id}: ${f.state} ${f.why}`), 'the admin panes read for an admin').toEqual([])
      expect(facts.map(chipLies).filter(Boolean), 'their freshness chips').toEqual([])
      const verdict = await page.locator('[data-testid="ckd-release"]').getAttribute('data-verdict')
      const stlEmpty = facts.find((f) => f.id === 'settlements')?.state === 'empty'
      const head = stlEmpty
        ? `none ("${((await page.locator(`${BOARD} [data-pane-id="settlements"] [data-testid="ckd-empty"]`).textContent()) || '').trim()}")`
        : ((await page.locator('[data-testid="stl-head"]').textContent()) || '').trim()
      await shot(page, `${test.info().project.name}-admin-panes`)
      return `Release channel says "${verdict}"; Settlements: ${head}`
    } finally {
      await page.locator('[data-testid="ckd-edit-toggle"]').click().catch(() => {})
    }
  })
  await expect(page.locator('[data-testid="ckd-edit-bar"]'), 'the draft is cancelled, nothing saved').toHaveCount(0)
  await settle(page)
})

test('desk_on_a_phone @phone-only', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'deskphone')
  const agent = await createAgentApi(api, dev, 'desk-phone')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)

  await steps.run('the-desk-fits-a-phone', 'ui:developer', async () => {
    const no = await openDesk(page)
    if (no) return no
    await settleBoard(page)
    expect(await sideScroll(page), 'the page scrolls sideways').toBe(0)
    expect(await layoutFaults(page), 'panes that break their layout promises on a phone').toEqual([])
    await shot(page, `${test.info().project.name}-board-triage`)
    for (const id of ['ckd-privacy', 'ckd-density', 'ckd-chrome', 'ckd-edit-toggle']) {
      await expectReachable(page, page.locator(`[data-testid="${id}"]`), `the desk's ${id} switch`)
    }
    const wide = await page.locator(`${BOARD} .ckd-slot--wide`).evaluateAll((els) => els.map((e) => getComputedStyle(e).gridColumnEnd))
    expect(wide.filter((g) => g === 'span 2'), 'a wide pane still spans two columns on a phone').toEqual([])
    return `the Triage board fits (no sideways scroll), its four switches within reach, ${wide.length} wide pane(s) in one column`
  })
  await settle(page)
})
