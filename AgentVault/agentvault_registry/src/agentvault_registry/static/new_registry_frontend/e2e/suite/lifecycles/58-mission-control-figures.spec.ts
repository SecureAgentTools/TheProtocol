/**
 * Mission Control's Economy Pulse, read once its figures have landed (§FESUITE, 2026-10-04). The route sweeps scan a page
 * as it opens, before the tile's four figures arrive, and axe leaves the tile's texts "incomplete" (their background is a
 * gradient), so no row measured what agentvault2-09 fixed in V0569 (99058d79: the labels from 3.2:1 to 7:1, a zero
 * tile's label from 1.6:1, its figure kept readable; 09 measured the deployed tile from rendered pixels at 7.2:1 for the
 * labels, 6.2:1 for a zero figure, 15.5:1 for the rest). A member opens /mission-control and waits for the figures; every
 * label and figure, and the footer under them, is then read from the pixels the browser drew (support/pixelContrast.ts)
 * against AA, 4.5:1; and axe checks the card once more with the figures in place.
 * The card offers periods (24H, 7D, 30D, ALL): each one it offers must be read, and the period it names must be the one
 * the figures counted. The registry's analytics route reads the event store's counts of every event since its first
 * (one cached snapshot, no window): measured 2026-10-04 on V0569 at sbx-beta, 24h, 30d and 1y each answered the same
 * 1,208,418 events with the oldest event a month old, the route echoing the period it was asked for, and ALL answered
 * 422 (its pattern has no "all"). A window that was applied leaves out an event older than it, so equal counts with an
 * older first event mean the period was named and not applied.
 */
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { openRoute } from '../support/ui'
import { textContrast, type TextContrast } from '../support/pixelContrast'

const AA = 4.5
const fmt = (r: TextContrast) => `"${r.text}" ${r.ratio}:1 (${r.fg} on ${r.bg}${r.opacity < 1 ? `, opacity ${r.opacity}` : ''})`

test('mission_control_figures_read_when_loaded', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(5 * 60_000)
  // (2026-10-15) Where the frame serves the cockpit desk, Mission Control shows the desk's panes in place of the four
  // sovereign-state cards, the Economy Pulse among them (MissionControl.vue: <DeskArea v-if="cockpitDeskEnabled" />), so
  // there is no Economy Pulse to read; the desk is lifecycle 98's. sbx-beta serves it since 2026-10-14 20:40Z, and the
  // night's run then waited 60 s for a card that is not drawn. Asked of the frame, never of the screen: until the config
  // read lands the cards are drawn, then the desk replaces them. A config that could not be read decides nothing.
  const cfg = await api.json('GET', '/api/v1/public/registry-config')
  const desk = cfg.status === 200 ? cfg.body?.cockpit_desk_enabled === true : null
  if (desk !== false) {
    steps.notMeasured('the-economy-pulse-lands', 'ui:developer', desk
      ? "this frame serves the cockpit desk (registry-config cockpit_desk_enabled): its panes stand where the Economy Pulse was; the desk is lifecycle 98's"
      : `the frame's registry-config could not be read (${cfg.status}): whether its desk replaces the Economy Pulse is not known`)
    test.skip(true, desk ? 'the desk replaces the Economy Pulse on this frame' : 'the registry-config could not be read')
  }
  const dev = await registerDeveloper(api, 'mcfigures')
  const agent = await createAgentApi(api, dev, 'mc-figures')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  let zeros: string[] = []

  await steps.run('the-economy-pulse-lands', 'ui:developer', async () => {
    const landed = await openRoute(page, '/mission-control')
    expect(landed, 'the member lands on Mission Control').toBe('/mission-control')
    await expect(page.locator('.mc-card-econ .mc-econ-grid'), 'the Economy Pulse is drawn').toBeVisible({ timeout: 60_000 })
    // a dash says "not read yet": the figures have landed when none of the four is one
    await expect.poll(() => page.locator('.mc-econ-val').evaluateAll((els) => els.length === 4
      && els.every((e) => (e.textContent || '').trim() !== '—')), { timeout: 60_000, message: 'the four figures land' }).toBe(true)
    const tiles = await page.locator('.mc-econ-cell').evaluateAll((els) => els.map((e) => ({
      label: (e.querySelector('.mc-econ-lbl')?.textContent || '').trim(),
      value: (e.querySelector('.mc-econ-val')?.textContent || '').trim(),
      zero: e.classList.contains('mc-econ-zero'),
    })))
    zeros = tiles.filter((t) => t.zero).map((t) => t.label)
    return tiles.map((t) => `${t.label} ${t.value}${t.zero ? ' (zero)' : ''}`).join(', ')
  })

  await steps.check('its-texts-read-at-aa', 'ui:developer', async () => {
    const rows = await textContrast(page, '.mc-card-econ', [
      { texts: '.mc-econ-lbl, .mc-econ-val', container: '.mc-econ-cell' },
      { texts: '.mc-econ-foot-txt', container: '.mc-card-econ' },
    ])
    expect(rows.length, 'the texts measured: four labels, four figures, the footer').toBe(9)
    const unmeasured = rows.filter((r) => r.ratio === null)
    expect(unmeasured.map((r) => `"${r.text}": ${r.unmeasured}`), 'every text was measured').toEqual([])
    const low = rows.filter((r) => (r.ratio as number) < AA)
    if (low.length) throw new Error(`${low.length} of ${rows.length} text(s) under ${AA}:1: ${low.map(fmt).join(' | ')}`)
    const min = (f: (r: TextContrast) => boolean) => {
      const xs = rows.filter(f).map((r) => r.ratio as number)
      return xs.length ? `${Math.min(...xs).toFixed(2)}:1` : 'none shown'
    }
    const has = (r: TextContrast, c: string) => r.classes.split(/\s+/).includes(c)
    const inZero = (r: TextContrast) => r.containerClasses.split(/\s+/).includes('mc-econ-zero')
    return `${rows.length} texts at ${AA}:1 or more, from rendered pixels: labels min ${min((r) => has(r, 'mc-econ-lbl'))}, `
      + `figures min ${min((r) => has(r, 'mc-econ-val') && !inZero(r))}, zero figures min ${min((r) => has(r, 'mc-econ-val') && inZero(r))}, `
      + `footer ${min((r) => has(r, 'mc-econ-foot-txt'))}${zeros.length ? `; zero tile(s): ${zeros.join(', ')}` : '; no zero tile on this frame now'}`
  })

  await steps.check('axe-after-the-figures', 'ui:developer', async () => {
    const found = await a11y(page, 'mission-control-economy-pulse', { scope: '.mc-card-econ' })
    if (found.length) throw new Error(found.map((f) => `${f.id}: ${f.targets.slice(0, 2).join(' ; ')}`).join(' | '))
    return 'axe over the card with its figures in place: no serious or critical violation'
  })

  await steps.check('every-period-it-offers-is-read', 'ui:developer', async () => {
    const select = page.locator('.mc-card-econ select')
    if (!(await select.count())) return 'the card offers no period to choose'
    const offered = await select.locator('option').evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value))
    const shown = await select.inputValue()
    const out: string[] = []
    for (const v of offered.filter((x) => x !== shown).concat(offered.includes(shown) ? [shown] : [])) {
      const answered = page.waitForResponse((r) => r.url().includes('/teg/transactions/analytics')
        && new URL(r.url()).searchParams.get('period') === v, { timeout: 30_000 })
      await select.selectOption(v)
      out.push(`${v} ${(await answered).status()}`)
    }
    const refused = out.filter((x) => !x.endsWith(' 200'))
    // the refusal is this row's finding: the page-clean check is not a second row for it (allowed once seen, never before)
    for (const st of new Set(refused.map((x) => Number(x.split(' ')[1])).filter((n) => n >= 400 && n < 500))) {
      capture.allow(/^GET \/api\/v1\/teg\/transactions\/analytics$/, st, 'named by every-period-it-offers-is-read')
    }
    if (refused.length) throw new Error(`the card offers a period the registry refuses: ${refused.join(', ')} (asked: ${out.join(', ')})`)
    return `every period it offers was read: ${out.join(', ')}`
  })

  await steps.check('the-period-it-names-is-the-period-it-read', 'ui:developer', async () => {
    const read = async (period: string) => {
      const r = await api.json('GET', `/api/v1/teg/transactions/analytics?period=${period}`, { token: dev.token })
      expect(r.status, `the analytics read for ${period}`).toBe(200)
      return r.body || {}
    }
    const [day, year] = [await read('24h'), await read('1y')]
    const oldest = Date.parse(String(day.oldest_event || ''))
    const [nDay, nYear] = [Number(day.summary?.total_events), Number(year.summary?.total_events)]
    const named = String(day.period_applied ?? day.period ?? '')
    if (!Number.isFinite(oldest) || oldest > Date.now() - 24 * 3600_000) {
      return `NOT DECIDABLE here: the frame's first event (${day.oldest_event}) is within the last 24 h, so a window would leave nothing out`
    }
    if (nDay >= nYear && named !== 'all') {
      throw new Error(`asked for 24h, the registry answered ${nDay} events, the same as for 1y (${nYear}), with its first event `
        + `at ${day.oldest_event}: it names the period "${named}" and counted every event since the first; the card labels `
        + 'all-time counts with the period chosen')
    }
    // what the card says beside its figures must be the period the registry applied
    const foot = (await page.locator('.mc-econ-foot-txt').textContent() || '').trim()
    if (named === 'all' && /\b(24h|7d|30d|90d|1y)\b/i.test(foot)) throw new Error(`the registry counted every event, the card says "${foot}"`)
    return named === 'all' ? `the registry says it counted every event since the first, and the card says "${foot}"`
      : `24h ${nDay} < 1y ${nYear}: a window was applied`
  })

  steps.assertChecks()
})
