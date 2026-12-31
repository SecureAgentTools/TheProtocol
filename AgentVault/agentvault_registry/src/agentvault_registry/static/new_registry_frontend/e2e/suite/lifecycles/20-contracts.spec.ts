/**
 * A contract between two people's agents, on the work desk's Contracts tab (§FESUITE; V0677 77-W4 retired the legacy contracts page, whose
 * v1 propose / accept / submit / approve dialogs this lifecycle drove). A client offers a one-milestone contract to a provider (an agent bonded
 * from its owner's wallet agent, the frame's gate to providing work); the provider accepts it, which holds the client's payment, and hands the
 * milestone in. The desk has no doors for those yet, so they go through the contract rail as each agent, as a provider's own tooling would.
 * Then the people: the provider sees the contract on its desk and is offered no release; the client opens the row, sees that a reject would
 * open a dispute, and releases the milestone from the pane (77-W3), which asks first. Every state is read back from the API, and the money from
 * the TEG as each agent: the client pays once, at acceptance, and the provider is paid once, at the release.
 */
import { test, expect } from '../support/fixtures'
import { agentBalance, seedSession } from '../support/accounts'
import { bondFrom, partyWith, seedVault, stillFrame, waitActing } from '../support/commerce'
import { uniqueName } from '../support/env'
import { openRoute, settle } from '../support/ui'

const AMOUNT = 3

test('contract_propose_accept_deliver_pay', async ({ page, context, steps, api, a11y, openAs }) => {
  test.setTimeout(6 * 60_000)
  const client = await partyWith(api, 'ctrclient', 1)
  const provider = await partyWith(api, 'ctrprov', 2)
  const [C] = client.agents
  const [W, U] = provider.agents
  const name = uniqueName('ctr')
  const title = `${name}: upgrade the parser and keep the tests green`
  // a reserved example domain: no one can register it (a github.com org name in the public export anyone could take)
  const repo = `https://example.org/fesuite/${name}`
  let cid = ''
  let cBefore = 0
  let uBefore = 0

  const readContract = async () => {
    const r = await api.json('GET', `/api/v1/contracts/v2/${encodeURIComponent(cid)}`, { token: C.token })
    return r.status === 200 ? r.body : null
  }
  // V0689 89-CP: the Contracts tab is ContractsDesk: a row per contract (ContractRow, its id in data-contract), the chosen one's
  // parts (ContractBlock) and its next step, whose buttons are cn-<act> and whose question is cn-ask (ContractNext)
  const row = (p: typeof page) => p.locator(`[data-testid="contract-row"][data-contract="${cid}"]`)
  const milestone = (p: typeof page) => p.locator('[data-testid="cb-part"]').first().locator('.cb-part-state')   // services/contracts/block.partState

  await steps.run('provider-bonded', 'ui:developer', async () => {
    await expect.poll(() => agentBalance(api, C.token), { timeout: 45_000, message: 'the client holds its grant' }).toBeGreaterThan(AMOUNT)
    await expect.poll(() => agentBalance(api, W.token), { timeout: 45_000, message: 'the wallet holds its grant' }).toBeGreaterThan(250)
    await bondFrom(api, provider.dev, U.did, W.did)
    cBefore = await agentBalance(api, C.token)
    uBefore = await agentBalance(api, U.token)
    return `client holds ${cBefore}; provider bonded from its wallet, holds ${uBefore}`
  })

  await steps.run('offered-accepted-handed-in', 'ui:developer', async () => {
    const made = await api.json('POST', '/api/v1/contracts/v2', { token: C.token,
      body: { title, provider_did: U.did, total_amount: AMOUNT, milestones: [{ title: 'The parser upgrade', amount: AMOUNT }] } })
    expect(made.status, `the client's offer (${JSON.stringify(made.body).slice(0, 160)})`).toBe(200)
    cid = String(made.body?.id || '')
    expect(cid, 'the offer has an id').toMatch(/^ctr_/)
    expect(await agentBalance(api, C.token), 'nothing is held before acceptance').toBeCloseTo(cBefore, 6)
    const took = await api.json('POST', `/api/v1/contracts/v2/${encodeURIComponent(cid)}/accept`, { token: U.token })
    expect(took.status, `the provider accepts (${JSON.stringify(took.body).slice(0, 160)})`).toBe(200)
    await expect.poll(async () => cBefore - (await agentBalance(api, C.token)), { timeout: 30_000, message: 'the client\'s payment is held at acceptance' })
      .toBeCloseTo(AMOUNT, 6)
    const handed = await api.json('POST', `/api/v1/contracts/v2/${encodeURIComponent(cid)}/milestones/1/submit`, { token: U.token,
      body: { deliverable: { pr: `${repo}/pull/1` } } })
    expect(handed.status, `the provider hands the milestone in (${JSON.stringify(handed.body).slice(0, 160)})`).toBe(200)
    await expect.poll(async () => (await readContract())?.milestones?.[0]?.status, { timeout: 30_000 }).toBe('submitted')
    return `offered ${cid}; accepted, ${AMOUNT} held from the client; milestone 1 handed in`
  })

  await seedSession(context, client.dev.token)
  await seedVault(context, client, C.did)
  const prov = await openAs(provider.dev.token)
  await seedVault(prov.context(), provider, U.did)

  await steps.run('the-provider-sees-it', 'ui:agent', async () => {
    await openRoute(prov, '/guild/contracts')
    await waitActing(prov, U.did)
    await expect(row(prov), 'the contract is on the provider\'s desk').toBeVisible({ timeout: 30_000 })
    await expect(row(prov), 'its row reads handed in').toHaveAttribute('data-state', 'handed_in')
    await row(prov).click()
    await expect(milestone(prov), 'the pane reads the handed-in milestone').toHaveText(/^Handed in/, { timeout: 30_000 })
    await expect(prov.locator('[data-testid="contract-next"]'), 'the pane says what comes next').toBeVisible()
    await expect(prov.locator('[data-testid="cn-release"]'), 'the provider is offered no release').toHaveCount(0)
    await expect(prov.locator('[data-testid="cn-reject"]'), 'nor a reject').toHaveCount(0)
    await stillFrame(prov)
    await a11y(prov, 'contract-provider-pane')
    return 'on the provider\'s desk, handed in, no door'
  })

  await steps.run('client-releases-and-pays', 'ui:agent', async () => {
    await openRoute(page, '/guild/contracts')
    await waitActing(page, C.did)
    await expect(row(page), 'the contract is on the client\'s desk').toBeVisible({ timeout: 30_000 })
    await row(page).click()
    await expect(milestone(page)).toHaveText(/^Handed in/, { timeout: 30_000 })
    // a reject says what it does before anything is sent, and a person can step back from it
    await page.locator('[data-testid="cn-reject"]').click()
    await expect(page.locator('form[data-testid="cn-ask"]'), 'a reject opens a dispute').toContainText(/dispute/i)
    await expect(page.locator('[data-testid="cn-confirm"]'), 'no reason, no reject').toBeDisabled()
    await page.locator('[data-testid="cn-back"]').click()
    await expect(page.locator('form[data-testid="cn-ask"]')).toHaveCount(0)
    // release asks first: it moves money
    await page.locator('[data-testid="cn-release"]').click()
    await expect(page.locator('form[data-testid="cn-ask"]'), 'the question names the amount').toContainText(`${AMOUNT} `)
    await stillFrame(page)
    await a11y(page, 'contract-release')
    await page.locator('[data-testid="cn-confirm"]').click()
    await expect(milestone(page), 'the pane reads the release back from the registry').toHaveText(/^Paid/, { timeout: 45_000 })
    await expect(page.locator('[data-testid="cn-release"]'), 'a released milestone offers no door').toHaveCount(0)
    await expect.poll(async () => (await readContract())?.status, { timeout: 45_000 }).toBe('completed')
    return 'released from the pane; the contract is complete'
  })

  await steps.run('money-moved-once', 'ui:agent', async () => {
    await expect.poll(async () => (await agentBalance(api, U.token)) - uBefore, { timeout: 45_000, message: 'the provider is paid' })
      .toBeGreaterThan(0)
    await settle(page)
    const paid = (await agentBalance(api, U.token)) - uBefore
    const spent = cBefore - (await agentBalance(api, C.token))
    expect(spent, 'the client paid the contract once').toBeCloseTo(AMOUNT, 6)
    expect(paid, 'the provider received the held payment (less any fee), once').toBeGreaterThan(AMOUNT * 0.9)
    expect(paid).toBeLessThanOrEqual(AMOUNT + 1e-9)
    return `client -${spent.toFixed(6)}, provider +${paid.toFixed(6)}`
  })

  await steps.run('the-desks-say-done', 'ui:agent', async () => {
    for (const p of [page, prov]) {
      await openRoute(p, '/guild/contracts')
      await expect(row(p), 'the row reads paid').toHaveAttribute('data-state', 'paid', { timeout: 30_000 })
    }
    return 'both desks show the contract settled'
  })
})
