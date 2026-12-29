/**
 * 90-MV point 5: a statement with a refused transfer in it adds up (V0690 90-HL). The ledger keeps some moves it refused as rows
 * of their own with the status `failed` and "Insufficient balance", and the registry's history passes the status on. Before 90-HL
 * My Agents' Statement counted every row it listed, so such a row took its amount out of the running balance and the panel said
 * "Mismatch" over a balance that was right. Since 90-HL only a completed row moves anything: a failed or a waiting one is listed,
 * says which it is, shows its amount without a sign, and counts nowhere.
 *
 * Agent A (holding its grant) sends B more than it holds and is refused, both balances unchanged; then half a unit, which
 * settles. The ledger refuses a plain transfer it cannot cover without writing a row (sbx-beta, 2026-12-27: a 400 with the
 * ledger's own sentence, A's history all completed). The failed rows the sandbox ledgers hold are the fee collector's payouts
 * and the agents' exchange and FX settlement legs ("exref:", "fxref:"), none a plain transfer, none a walk makes by itself.
 * When A's history holds a failed row for the send, the walk reads that one; otherwise the page's own history answer gets one:
 * the settled send's row from the same answer, with the refused send's id, amount and status `failed`, just older than it, and
 * the step says so. On My Agents, acting as A, against the live balance, the Statement must read "Reconciled", never "Mismatch";
 * the failed row says "failed" in the bundle's words, its amount has no sign and the muted class, its state is reachable, and
 * the running balance passes through it unchanged. A console without the state pill (older than 90-HL) is NOT MEASURED,
 * unless the deployed console is V0690 or later, where it fails. Sandbox dust: half a unit from A to B.
 */
import * as fs from 'node:fs'
import * as path from 'node:path'
import { randomUUID } from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, seedSession } from '../support/accounts'
import { deployedConsoleAtLeast } from '../support/env'
import { expectReachable } from '../support/hygiene'
import { partyWith, seedVault, waitActing } from '../support/commerce'
import { openRoute } from '../support/ui'

const SETTLED = 0.5
const BEYOND = 1000          // more than any grant: the send is refused for want of units

type Row = { transaction_id: string; status: string; amount: string | number; sender_agent_id?: string; receiver_agent_id?: string }

function bundleWord(): string {
  const en = JSON.parse(fs.readFileSync(path.resolve(process.cwd(), 'src/i18n/locales/en.json'), 'utf8'))
  const word = en?.statement?.stateFailed
  if (typeof word !== 'string' || !word) throw new Error('the English bundle has no statement.stateFailed')
  return word
}

test('statement_with_a_refused_send_adds_up', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const party = await partyWith(api, 'refusedst', 2)
  const [A, B] = party.agents
  const word = bundleWord()
  let asked = 0
  let refusedId = ''
  let injected = false
  let settledAt = ''
  let aBefore = 0
  let bBefore = 0

  const send = (amount: number | string) => api.json('POST', '/api/v1/teg/transfer', {
    token: A.token, body: { receiver_agent_id: B.did, amount: String(amount), message: 'fesuite 159' },
    headers: { 'Idempotency-Key': randomUUID() },
  })
  const said = (r: { body: any }) => JSON.stringify(r.body?.detail ?? r.body ?? '').slice(0, 240)
  const history = async (): Promise<Row[]> => {
    const r = await api.json('GET', '/api/v1/teg/transactions?limit=50&offset=0', { token: A.token })
    if (r.status !== 200) throw new Error(`A's history answered ${r.status}: ${said(r)}`)
    return (r.body?.transactions || []) as Row[]
  }

  await steps.run('the-send-beyond-the-balance-is-refused', 'ui:agent', async () => {
    await expect.poll(() => agentBalance(api, A.token), { timeout: 45_000, message: 'A holds its grant' }).toBeGreaterThan(1)
    aBefore = await agentBalance(api, A.token)
    bBefore = await agentBalance(api, B.token)
    asked = Math.ceil(aBefore) + BEYOND
    const r = await send(asked)
    expect(r.status, `a send of ${asked} from a balance of ${aBefore} was refused (it answered ${r.status}: ${said(r)})`)
      .toBeGreaterThanOrEqual(400)
    expect(r.status, `the refusal is the caller's (4xx), not an outage: ${said(r)}`).toBeLessThan(500)
    expect(await agentBalance(api, A.token), 'A holds what it held').toBeCloseTo(aBefore, 6)
    expect(await agentBalance(api, B.token), 'B holds what it held').toBeCloseTo(bBefore, 6)
    return `${asked} asked from ${aBefore}: ${r.status}, both balances unchanged`
  })

  await steps.run('a-small-send-settles', 'ui:agent', async () => {
    const r = await send(SETTLED)
    expect(r.status, `half a unit settles (${said(r)})`).toBeLessThan(300)
    settledAt = String(r.body?.timestamp || '')
    await expect.poll(() => agentBalance(api, B.token), { timeout: 30_000, message: 'B was paid' }).toBeCloseTo(bBefore + SETTLED, 6)
    return `B ${bBefore} -> ${bBefore + SETTLED}`
  })

  await steps.run('the-refused-send-in-the-history', 'ui:agent', async () => {
    const rows = await history()
    expect(rows.length, 'A\'s history lists its grant and the settled send').toBeGreaterThanOrEqual(2)
    const hit = rows.filter((t) => String(t.status).toLowerCase() === 'failed' && t.receiver_agent_id === B.did
      && Number(t.amount) === asked)
    expect(hit.length, 'at most one row for one refused send').toBeLessThanOrEqual(1)
    if (hit.length) {
      refusedId = hit[0].transaction_id
      return `the ledger's own failed row ${refusedId.slice(0, 8)} for ${asked}, among ${rows.length}`
    }
    refusedId = `fesuite-159-${randomUUID()}`
    injected = true
    return `no row in A's history for the refused send (${rows.length} rows, all ${[...new Set(rows.map((t) => t.status))].join(', ')}): `
      + 'the ledger refused it without a row; the page\'s history answer gets one in its own rows\' shape'
  })

  /** One failed row for the refused send in the page's own answer: the settled send's row (same answer, same shape) with the
   *  refused send's id, amount and status, just older than it. */
  const withTheRefusedRow = async () => {
    await page.route(/\/api\/v1\/teg\/transactions(\?|$)/, async (route) => {
      const url = new URL(route.request().url())
      const offset = url.searchParams.get('offset')
      if (offset !== null && offset !== '0') return route.continue()      // the first page only: a later one never repeats it
      // the page's own request (its bearer, its query) goes to the registry through the suite's API client: the browser server
      // runs in the run's network namespace, where route.fetch cannot resolve the console's host (as in walk 95)
      const r = await api.json('GET', `/api/v1/teg/transactions${url.search}`, {
        headers: { authorization: route.request().headers()['authorization'] || '' },
      })
      const body = r.body
      const list: any[] = Array.isArray(body?.transactions) ? body.transactions : []
      if (r.status !== 200 || !list.length || list.some((t) => t.transaction_id === refusedId)) {
        return route.fulfill({ status: r.status, contentType: 'application/json', body: JSON.stringify(body ?? {}) })
      }
      const like = list.find((t) => t.receiver_agent_id === B.did && Number(t.amount) === SETTLED) || list[0]
      const at = list.indexOf(like)
      const newest = Date.parse(String(like.timestamp || settledAt)) || Date.now()
      const asWritten = (v: unknown, n: number) => (typeof v === 'number' ? n : String(n))
      const row = {
        ...like, transaction_id: refusedId, amount: asWritten(like.amount, asked), fee_amount: asWritten(like.fee_amount, 0),
        status: 'failed', timestamp: new Date(newest - 1000).toISOString(), error_message: 'Insufficient balance',
      }
      const json = { ...body, transactions: [...list.slice(0, at + 1), row, ...list.slice(at + 1)], total: Number(body.total || list.length) + 1 }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(json) })
    })
  }

  const statement = page.locator('.st-header')
  const pill = () => page.locator(`[data-testid="st-state-${refusedId}"]`)
  const row = () => page.locator('.st-row').filter({ has: pill() })

  await steps.check('the-statement-reconciles', 'ui:agent', async () => {
    if (!refusedId) return new NotMeasuredHere('no refused row to show (the step before)')
    await seedSession(context, party.dev.token)
    await seedVault(context, party, A.did)
    if (injected) await withTheRefusedRow()
    await openRoute(page, '/my-agents')
    await waitActing(page, A.did)
    await statement.first().click()
    await expect(page.locator('.st-row').first(), 'the Statement listed its rows').toBeVisible({ timeout: 30_000 })
    if (!(await pill().count())) {
      const why = 'the console draws no state on a row that moved nothing (it is older than 90-HL)'
      if (deployedConsoleAtLeast(690)) throw new Error(why)
      return new NotMeasuredHere(why)
    }
    await expect(page.locator('.st-pill--ok'), 'the header reads Reconciled').toBeVisible({ timeout: 20_000 })
    expect(await page.locator('.st-pill--err').count(), 'no Mismatch pill over a balance that is right').toBe(0)
    expect(await page.getByText(/Mismatch/).count(), 'no "Mismatch" anywhere in the panel').toBe(0)
    return `Reconciled with the refused send listed${injected ? ' (its row put into the page\'s answer)' : ' (the ledger\'s row)'}`
  })

  await steps.check('the-refused-row-says-what-it-is', 'ui:agent', async () => {
    if (!refusedId || !(await pill().count())) return new NotMeasuredHere('no refused row on this console (the step before)')
    await expect(pill(), 'the row says it failed, in the bundle\'s words').toHaveText(word)
    await pill().scrollIntoViewIfNeeded()
    await expectReachable(page, pill(), 'the state of the refused row')
    const amount = row().locator('.st-cell--amount')
    const text = (await amount.innerText()).trim()
    expect(text, 'its amount carries no sign (it moved nothing)').not.toMatch(/^[+−-]/)
    expect(Number(text.replace(/[^\d.]/g, '')), 'its amount is the one asked').toBe(asked)
    await expect(amount, 'its amount is muted').toHaveClass(/st-amount--none/)
    return `"${word}", amount ${text} without a sign`
  })

  await steps.check('the-running-balance-passes-it-unchanged', 'ui:agent', async () => {
    if (!refusedId || !(await pill().count())) return new NotMeasuredHere('no refused row on this console (the step before)')
    const rows = page.locator('.st-row')
    const n = await rows.count()
    let at = -1
    for (let i = 0; i < n; i++) if (await rows.nth(i).locator(`[data-testid="st-state-${refusedId}"]`).count()) at = i
    expect(at, 'the refused row is in the list').toBeGreaterThanOrEqual(0)
    expect(at, 'an older row stands below the refused one (the grant)').toBeLessThan(n - 1)
    const bal = async (i: number) => (await rows.nth(i).locator('.st-cell--bal').innerText()).trim()
    const [mine, below] = [await bal(at), await bal(at + 1)]
    expect(mine, 'the balance after the refused row is the balance before it').toBe(below)
    return `balance ${mine} on both sides of the refused row`
  })
  steps.assertChecks()
})
