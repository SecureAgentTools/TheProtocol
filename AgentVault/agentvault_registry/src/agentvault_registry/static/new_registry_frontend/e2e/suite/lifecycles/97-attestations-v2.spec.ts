/**
 * Zero-knowledge attestations v2 in the console (§ZKV2, agentvault2-90's V0611; the suite's half, agentvault2-45,
 * 2026-10-13). The v1.0.0 policy circuits are retired (their limits were private inputs nothing bound) and the v2.0.0 ones
 * are active. What the console must say, read against what the registry answered the page itself: GET /circuits/ names
 * each circuit's status; a member's attestations page offers only active circuits for a new schedule and marks the
 * retired ones in its filter; the admin's attestations page marks every retired circuit in its filter and on every row
 * that names one, and says why a proof did not verify; the Oracle's chapter 10 is the v2 chapter.
 * Read-only: the pages' own loads, nothing pressed. The admin is SHARED (the MCP tester signs in as it): logged in over
 * the API, never signed out, never changed.
 */
import type { Page, Response } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { openRoute, settle } from '../support/ui'

interface Circuit { circuit_id: string; status?: string; superseded_by?: string }

// the console's own rule (services/api/attestations.ts isRetiredCircuit): the list's status when it names one, else v1.0.0
const retired = (id: string, circuits: Circuit[]): boolean => {
  const c = circuits.find((x) => x.circuit_id === id)
  return c?.status ? c.status === 'retired' : /\/v1\.0\.0$/.test(id)
}
const isCircuitsRead = (r: Response) => r.request().method() === 'GET' && /\/api\/v1\/circuits\/?(\?|$)/.test(r.url())
const isListRead = (r: Response) => r.request().method() === 'GET' && /\/api\/v1\/attestations\/?\?/.test(r.url())

async function optionsOf(page: Page, select: string): Promise<Array<{ value: string; text: string }>> {
  return page.locator(`${select} option`).evaluateAll((os) =>
    os.map((o) => ({ value: (o as HTMLOptionElement).value, text: (o.textContent || '').replace(/\s+/g, ' ').trim() })))
}

test('attestations_v2_retired_circuits_and_reasons', async ({ page, context, steps, api, openAs }) => {
  test.setTimeout(8 * 60_000)
  let listed: Circuit[] = []

  await steps.run('the-registry-names-retired-and-active-circuits', 'ui:public', async () => {
    const r = await api.json('GET', '/api/v1/circuits/')
    expect(r.status, 'GET /circuits/ answers').toBe(200)
    listed = (r.body?.circuits || []) as Circuit[]
    const old = listed.filter((c) => retired(c.circuit_id, listed))
    const live = listed.filter((c) => !retired(c.circuit_id, listed))
    if (!listed.some((c) => c.status)) return new NotMeasuredHere('the circuits list names no status (a registry before V0611)')
    expect(live.length, 'at least one active circuit').toBeGreaterThan(0)
    for (const c of old) expect(c.superseded_by || '', `${c.circuit_id} names its successor`).toMatch(/\/v2\.0\.0$/)
    return `${live.length} active (${live.map((c) => c.circuit_id).join(', ')}), ${old.length} retired`
  })

  await steps.run('a-new-schedule-offers-only-active-circuits', 'ui:agent', async () => {
    const dev = await registerDeveloper(api, 'zkv2')
    const agent = await createAgentApi(api, dev, 'zkv2-attest')
    await seedSession(context, dev.token)
    await seedActiveAgent(context, agent.did)
    const circuitsRead = page.waitForResponse(isCircuitsRead, { timeout: 60_000 })
    await openRoute(page, '/attestations')
    const circuits = ((await (await circuitsRead).json())?.circuits || []) as Circuit[]
    const schedule = page.locator('select[data-test="schedule-circuit"]')
    await expect(schedule, 'the schedule form shows (the page needs an acting agent)').toBeVisible({ timeout: 30_000 })
    await expect.poll(async () => (await optionsOf(page, 'select[data-test="schedule-circuit"]')).filter((o) => o.value).length,
      { timeout: 20_000, message: 'the schedule select lists circuits' }).toBeGreaterThan(0)
    const offered = (await optionsOf(page, 'select[data-test="schedule-circuit"]')).map((o) => o.value).filter(Boolean)
    const active = circuits.filter((c) => !retired(c.circuit_id, circuits)).map((c) => c.circuit_id)
    expect([...offered].sort(), 'a new schedule is offered exactly the active circuits').toEqual([...active].sort())
    const filter = await optionsOf(page, 'select[data-test="circuit-filter"]')
    for (const c of circuits) {
      const o = filter.find((x) => x.value === c.circuit_id)
      expect(o, `the list's filter names ${c.circuit_id}`).toBeTruthy()
      expect(/\(retired\)$/.test(o!.text), `${c.circuit_id} is marked retired in the filter exactly when it is`)
        .toBe(retired(c.circuit_id, circuits))
    }
    return `the schedule offers ${offered.length} active circuits and no retired one; the filter marks ${circuits.filter((c) => retired(c.circuit_id, circuits)).length} retired`
  })

  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('the-admin-page-marks-retired-circuits', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    steps.notMeasured('the-admin-page-says-why-a-proof-did-not-verify', 'ui:admin', 'no admin credentials were given to this run')
  } else {
    const ap = await openAs(await api.login(admin.email, admin.password))
    let items: any[] = []
    let circuits: Circuit[] = []
    let rows: Array<{ circuit: string; retired: boolean; why: string | null }> = []

    await steps.run('the-admin-page-marks-retired-circuits', 'ui:admin', async () => {
      const listRead = ap.waitForResponse(isListRead, { timeout: 60_000 })
      const circuitsRead = ap.waitForResponse(isCircuitsRead, { timeout: 60_000 })
      await openRoute(ap, '/admin/attestations')
      const list = await (await listRead).json()
      items = (list?.items || []) as any[]
      circuits = ((await (await circuitsRead).json())?.circuits || []) as Circuit[]
      await expect(ap.locator('table.adm-att-table, .adm-att-empty').first(), 'the list painted').toBeVisible({ timeout: 30_000 })
      await settle(ap)
      const filter = await optionsOf(ap, 'select[data-test="circuit-filter"]')
      for (const c of circuits) {
        const o = filter.find((x) => x.value === c.circuit_id)
        expect(o, `the filter names ${c.circuit_id}`).toBeTruthy()
        expect(/ \(retired\)$/.test(o!.text), `${c.circuit_id} is marked retired in the filter exactly when it is`)
          .toBe(retired(c.circuit_id, circuits))
      }
      rows = await ap.locator('table.adm-att-table tbody tr').evaluateAll((trs) => trs.map((tr) => ({
        circuit: (tr.querySelector('td:nth-child(3) code')?.textContent || '').trim(),
        retired: !!tr.querySelector('td:nth-child(3) [data-test="circuit-retired"]'),
        why: (tr.querySelector('td:nth-child(1) [data-test="failure-reason"]')?.textContent || '').trim() || null,
      })))
      expect(rows.length, `the table shows every attestation the page read (${items.length})`).toBe(items.length)
      rows.forEach((row, i) => {
        expect(row.circuit, `row ${i + 1} names the circuit the registry answered`).toBe(items[i].circuit_id)
        expect(row.retired, `row ${i + 1} (${row.circuit}) carries the retired badge exactly when its circuit is retired`)
          .toBe(retired(items[i].circuit_id, circuits))
      })
      const marked = rows.filter((r) => r.retired).length
      if (!marked) return new NotMeasuredHere(`the filter marks ${circuits.filter((c) => retired(c.circuit_id, circuits)).length} retired circuits; none of the ${rows.length} rows shown names one`)
      return `the filter marks the retired circuits; ${marked} of ${rows.length} rows carry the retired badge, each naming a retired circuit`
    })

    await steps.run('the-admin-page-says-why-a-proof-did-not-verify', 'ui:admin', async () => {
      if (!rows.length) return new NotMeasuredHere('no attestation rows on the page (the step above)')
      let said = 0
      rows.forEach((row, i) => {
        const a = items[i]
        const want = !a.verified && a.failure_reason ? String(a.failure_reason).trim() : null
        expect(row.why, `row ${i + 1}: the reason shows exactly when the proof did not verify and the registry kept one`).toBe(want)
        if (want) said += 1
      })
      if (!said) return new NotMeasuredHere(`none of the ${rows.length} attestations shown failed with a reason`)
      return `${said} of ${rows.length} rows say why their proof did not verify, each the registry's own reason`
    })
  }

  await steps.run('the-oracle-chapter-10-is-the-v2-chapter', 'ui:public', async () => {
    await openRoute(page, '/docs/10')
    const article = page.locator('article.orc-article')
    await expect(article, 'chapter 10 renders').toBeVisible({ timeout: 30_000 })
    // each heading carries its own anchor link ("¶") at its end: the heading's words are what come before it
    const heads = (await article.locator('h2').allInnerTexts()).map((h) => h.replace(/\s+/g, ' ').replace(/\s*¶$/, '').trim())
    for (const h of ['The Four Circuits (v2.0.0)', 'Retired: the v1.0.0 Circuits']) {
      expect(heads, `chapter 10 has "${h}"`).toContain(h)
    }
    return `chapter 10: ${heads.length} sections, the v2 circuits and the retired v1 ones among them`
  })
})
