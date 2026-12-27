/**
 * A payment whose answer is lost on its way back (§FESUITE, 2026-10-13; journal 51's figures, V0606's kept answers). Every
 * request that moves value carries an Idempotency-Key, the console keeps the key when a send gets no answer (V0576), and
 * since V0606 the registry keeps every answer that may have been the payment under its key and gives it again. A member
 * sends 0.5 between two of its own agents from Pocket's sheet. The registry answers the first press, but the answer never
 * reaches the page: the suite sends the page's own request itself and then drops the page's side of it, which is what a
 * tunnel or a restarting proxy does to an answer. The sheet must say the outcome is not known yet (89-NE's words: the send may
 * have gone through) and never
 * that it failed; the second press must ask with the same key and get the same transaction back; the sender pays once,
 * the receiver is paid once.
 * From §REPATLANE-7 (fix/after-v0606) the second answer also carries Idempotent-Replayed and the sheet says the first
 * press had already gone through; on a registry before it, that step is NOT MEASURED. Sandbox dust: half a unit.
 */
import type { Request, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, seedSession } from '../support/accounts'
import { partyWith, seedVault } from '../support/commerce'
import { openRoute } from '../support/ui'

const AMOUNT = 0.5

function realSend(req: Request): boolean {
  if (req.method() !== 'POST') return false
  try { return JSON.parse(req.postData() || '{}').dry_run === false } catch { return false }
}

test('a_send_whose_answer_is_lost_is_answered_again_once @phone-only', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const party = await partyWith(api, 'lostanswer', 2)
  const [A, B] = party.agents
  let aBefore = 0
  let bBefore = 0
  let first: { key: string; status: number; tx: string } | null = null
  let second: { key: string; status: number; tx: string; replayed: boolean; said: string } | null = null

  await steps.run('the-sender-holds-its-grant', 'ui:agent', async () => {
    await expect.poll(() => agentBalance(api, A.token), { timeout: 45_000, message: 'the sender holds its grant' }).toBeGreaterThan(1)
    aBefore = await agentBalance(api, A.token)
    bBefore = await agentBalance(api, B.token)
    return `the sender holds ${aBefore}, the receiver ${bBefore}`
  })

  await steps.run('a-lost-answer-says-the-send-may-have-gone-through', 'ui:agent', async () => {
    await seedSession(context, party.dev.token)
    await seedVault(context, party, A.did)
    const lose = async (route: Route) => {
      const req = route.request()
      if (!realSend(req) || first) return route.continue()
      // the page's own request (its bearer, its key, its body) goes to the registry through the suite's API client: the
      // browser server runs in the run's network namespace, where route.fetch cannot resolve the console's host
      // (fes-20261013T011622Z-e832: getaddrinfo EAI_AGAIN)
      const h = req.headers()
      const key = h['idempotency-key'] || ''
      const r = await api.json('POST', '/api/v1/teg/send', {
        headers: { authorization: h['authorization'] || '', 'Idempotency-Key': key },
        body: JSON.parse(req.postData() || '{}'),
      })
      first = { key, status: r.status, tx: String(r.body?.transfer_id || '') }
      await route.abort('aborted')   // the registry answered; the page never hears it
    }
    await page.route('**/api/v1/teg/send', lose)
    await openRoute(page, `/pocket/pay?to=${encodeURIComponent(B.did)}`)
    await expect(page.locator('.ps-sheet input.ps-amt')).toBeVisible({ timeout: 30_000 })
    await page.locator('.ps-sheet input.ps-amt').fill(String(AMOUNT))
    await page.locator('.ps-sheet .ps-actions .ps-primary').click()
    await expect(page.locator('[data-testid="ps-assert"]'), 'the preview').toBeVisible({ timeout: 30_000 })
    await page.locator('.ps-sheet .ps-actions .ps-send').click()
    const unknown = page.locator('[data-testid="ps-unknown-outcome"]')
    await expect(unknown, 'the sheet says what it knows').toBeVisible({ timeout: 60_000 })
    // 89-NE: "Not known yet. Do not send it again another way." (pocket.send.unknownOutcome): the send may have gone through
    await expect(unknown).toContainText(/not known yet\. do not send it again another way/i)
    await expect(page.locator('.ps-sheet .ps-result.bad'), 'never "failed"').toHaveCount(0)
    await page.unroute('**/api/v1/teg/send', lose)
    expect(first, 'the registry was asked').not.toBeNull()
    expect(first!.status, `the registry answered the first press (${first!.tx || 'no transaction'})`).toBe(200)
    expect(first!.key, 'the first press carried a key').not.toBe('')
    expect(first!.tx, 'the first answer names its transaction').not.toBe('')
    return `the registry paid the first press (${first!.tx.slice(0, 8)}); the page never heard it and says the outcome is not known yet`
  })

  await steps.run('the-second-press-is-the-same-payment', 'ui:agent', async () => {
    if (!first) return new NotMeasuredHere('the first press never reached the registry (the step above)')
    const answered = page.waitForResponse((r) => r.url().includes('/api/v1/teg/send') && realSend(r.request()), { timeout: 90_000 })
    await page.locator('.ps-sheet .ps-actions .ps-send').click()
    const r = await answered
    const body = await r.json().catch(() => null)
    const ok = page.locator('.ps-sheet .ps-result.ok')
    await expect(ok, 'the sheet says it was sent').toBeVisible({ timeout: 30_000 })
    const said = (await ok.innerText().catch(() => '')).replace(/\s+/g, ' ')   // at once: the sheet closes 1.1 s after it
    second = { key: r.request().headers()['idempotency-key'] || '', status: r.status(), tx: String(body?.transfer_id || ''),
      replayed: (r.headers()['idempotent-replayed'] || '') === 'true', said }
    expect(second.key, 'the second press asks with the same key').toBe(first.key)
    expect(second.status).toBe(200)
    expect(second.tx, 'the same transaction, given again').toBe(first.tx)
    await expect.poll(async () => (await agentBalance(api, B.token)) - bBefore, { timeout: 30_000, message: 'the receiver is paid' })
      .toBeCloseTo(AMOUNT, 6)
    const paid = aBefore - (await agentBalance(api, A.token))
    expect(paid, 'the sender paid the amount and its fee').toBeGreaterThanOrEqual(AMOUNT)
    expect(paid, 'once, not twice').toBeLessThan(2 * AMOUNT)
    expect((await agentBalance(api, B.token)) - bBefore, 'the receiver was paid once').toBeCloseTo(AMOUNT, 6)
    return `the same key and the same transaction; the sender paid ${paid.toFixed(6)} once, the receiver got ${AMOUNT}; the sheet said "${said}"`
  })

  await steps.run('the-answer-says-it-was-given-again', 'ui:agent', async () => {
    if (!second) return new NotMeasuredHere('no second answer (the step above)')
    if (!second.replayed) return new NotMeasuredHere('this registry does not mark an answer it gives again (before §REPATLANE-7)')
    expect(second.said, 'the sheet says the first press had gone through').toMatch(/first press had already gone through/i)
    return `the second answer carries Idempotent-Replayed, and the sheet says: "${second.said}"`
  })
})
