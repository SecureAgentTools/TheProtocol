/**
 * Cross-registry delegation from the agent's Access panel (§FESUITE V0595, the request 2026-10-11 "also close console
 * gaps": the rail was API and MCP only). A member's agent on this frame, an agent on the peer frame:
 *   - the owner lets the agent delegate on the panel ("May issue capability tokens"), and the registry holds
 *     authz.delegate for it;
 *   - with the console acting as the agent, the panel issues one permission to the peer's agent for a day: the issuer's
 *     list shows it active, and delivered (the peer's registry took the signed credential), read back over the API with
 *     the agent's own token;
 *   - revoked from the panel, the list shows it revoked and the revoke delivered.
 * Permission bookkeeping and a signature only; no money moves. NOT MEASURED without a peer frame (FESUITE_PEER_URL),
 * where the rail is off (AGENT_XREG_DELEGATION_ENABLED) and on a console before V0595 (no such section).
 */
import { request as pwRequest } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { seedSession } from '../support/accounts'
import { partyWith, seedVault } from '../support/commerce'
import { PEER_API_URL, PEER_URL, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'

const enc = encodeURIComponent

test('xreg_delegation_issued_listed_and_revoked', async ({ page, context, steps, api }) => {
  test.setTimeout(8 * 60_000)
  if (!PEER_URL || !PEER_API_URL) {
    steps.notMeasured('xreg-delegation', 'ui:agent', 'no peer frame configured (FESUITE_PEER_URL): the delegate must live on another registry')
    return
  }
  const peerCtx = await pwRequest.newContext({ baseURL: PEER_API_URL })
  const peer = new Api(peerCtx)
  const issuer = await partyWith(api, 'xregissuer', 1)
  const delegate = await partyWith(peer, 'xregdelegate', 1)
  const [A] = issuer.agents
  const [D] = delegate.agents
  const panel = page.locator('[data-testid="ad-access-panel"]')
  const section = panel.locator('[data-testid="aap-xreg"]')
  const list = async () => {
    const r = await api.json('GET', '/api/v1/agents/delegate-cross-registry', { token: A.token })
    return r
  }
  let credential = ''
  let revoked = false

  try {
    const first = await list()
    const said = JSON.stringify(first.body?.detail ?? first.body ?? '')
    // the list asks for authz.delegate before it reads the switch, so a fresh agent's 403 names the permission (the
    // owner grants it in the first step); only the switch's own sentence means the rail is off here
    // (fes-20261011T110213Z-3f70 read the permission's 403 as "the rail is off" on sbx-beta, where it is on)
    if (first.status === 403 && /AGENT_XREG_DELEGATION_ENABLED|delegation is disabled/i.test(said)) {
      steps.notMeasured('xreg-delegation', 'ui:agent', `the rail is off here: ${said.slice(0, 120)}`)
      return
    }
    if (first.status === 403 && !/authz\.delegate/i.test(said)) {
      throw new Error(`the issuer's list refused for a reason that is neither the switch nor the permission: ${said.slice(0, 160)}`)
    }
    if (first.status === 404 || first.status === 405) {
      steps.notMeasured('xreg-delegation', 'ui:agent', `this registry has no issuer's list (${first.status}): a registry before V0595`)
      return
    }

    await steps.run('the-owner-lets-the-agent-delegate', 'ui:developer', async () => {
      await seedSession(context, issuer.dev.token)
      await seedVault(context, issuer, A.did)
      await openRoute(page, `/agent/${enc(A.did)}`)
      await page.locator('.agd-tab').filter({ hasText: /^access$/i }).click()
      await expect(panel.locator('.aap-mode'), 'the Access panel read the agent').toBeVisible({ timeout: 30_000 })
      // the switch's own label: "permits" since V0633 (§VOCAB, the console names no tokens), "tokens" before
      const toggle = panel.locator('label').filter({ hasText: /may issue capability (permits|tokens)/i }).locator('input[type="checkbox"]')
      if (!(await toggle.isChecked())) await toggle.check()
      await expect.poll(async () => {
        const z = await api.json('GET', `/api/v1/agents/${enc(A.did)}/authz`, { token: issuer.dev.token })
        return (z.body?.effective_permissions || []).includes('authz.delegate')
      }, { timeout: 20_000, message: 'the registry holds authz.delegate for the agent' }).toBe(true)
      return 'the panel\'s switch gave the agent authz.delegate, as the registry holds it'
    })

    await steps.run('issued-to-the-peers-agent-and-delivered', 'ui:agent', async () => {
      // with the permission held, a refusal now names the switch when the rail is off here
      const probe = await list()
      const probeSaid = JSON.stringify(probe.body?.detail ?? probe.body ?? '')
      if (probe.status === 403 && /AGENT_XREG_DELEGATION_ENABLED|delegation is disabled/i.test(probeSaid)) {
        return new NotMeasuredHere(`the rail is off here: ${probeSaid.slice(0, 120)}`)
      }
      if (!(await section.count())) {
        if (deployedConsoleAtLeast(595)) throw new Error('this console (V0595 or later, as deployed) has no cross-registry section on the Access panel')
        return new NotMeasuredHere('this console has no cross-registry section on the Access panel (a console before V0595)')
      }
      await expect(section.locator('[data-testid="aap-xreg-needs-agent"]'), 'the console acts as the agent').toHaveCount(0, { timeout: 30_000 })
      await expect(section.locator('[data-testid="aap-xreg-did"]'), 'the issue form').toBeVisible({ timeout: 30_000 })
      await section.locator('[data-testid="aap-xreg-did"]').fill(D.did)
      // the address a person types: the peer's own console. The registry matches it to its ACTIVE peer row by host
      // (the row names https://<host>:8443); the setup address (loopback) is no peer of anyone's
      // (fes-20261011T115358Z-1a50: "target_registry_url is not an ACTIVE peer of this registry", 502)
      await section.locator('[data-testid="aap-xreg-registry"]').fill(PEER_URL)
      const opt = section.locator('.aap-permopt').first()
      await expect(opt, 'a permission this agent holds is offered').toBeVisible()
      const perm = (await opt.innerText()).trim()
      await opt.click()
      await section.locator('[data-testid="aap-xreg-issue"]').click()
      // the panel answers either way: a note when it signed, its refusal line when the registry said no
      await expect(section.locator('[data-testid="aap-xreg-note"], [data-testid="aap-refused"]').first(),
        'the panel says what became of it').toBeVisible({ timeout: 30_000 })
      const refused = section.locator('[data-testid="aap-refused"]')
      if (await refused.count()) throw new Error(`the panel refused the delegation: ${(await refused.first().innerText()).trim()}`)
      const note = (await section.locator('[data-testid="aap-xreg-note"]').innerText()).trim()
      const r = await list()
      expect(r.status, `the issuer's list: ${JSON.stringify(r.body).slice(0, 200)}`).toBe(200)
      const mine = (r.body?.delegations || []).find((d: any) => d.delegate_did === D.did)
      expect(mine, `the list names the credential issued to ${D.did}`).toBeTruthy()
      credential = String(mine.credential_id)
      expect(mine.delivered, `the peer's registry took it (the panel said: ${note})`).toBe(true)
      expect(mine.state).toBe('active')
      await expect(section.locator(`[data-testid="aap-xreg-state-${credential}"]`), 'the row on the panel').toBeVisible({ timeout: 20_000 })
      return `issued ${perm} to the peer's agent for a day: active and delivered (${note})`
    })

    await steps.run('revoked-at-their-registry', 'ui:agent', async () => {
      if (!credential) return new NotMeasuredHere('nothing was issued (the step before)')
      await section.locator(`[data-testid="aap-xreg-row-${credential}"] .aap-row-x`).click()
      await expect(section.locator('[data-testid="aap-xreg-note"]'), 'the panel says the revoke went').toContainText(/revoked/i, { timeout: 30_000 })
      const r = await list()
      const mine = (r.body?.delegations || []).find((d: any) => d.credential_id === credential)
      expect(mine?.state, 'the list shows it revoked').toBe('revoked')
      expect(mine?.revoke_delivered, 'the peer\'s registry took the revoke').toBe(true)
      revoked = true
      return 'revoked from the panel: revoked, and the revoke delivered'
    })
  } finally {
    // a credential the steps left standing is revoked at the peer over the API (it would otherwise live a day there)
    if (credential && !revoked) {
      await api.json('DELETE', `/api/v1/agents/delegate-cross-registry/${enc(credential)}?delegate_registry_url=${enc(PEER_URL)}`, { token: A.token })
        .catch(() => undefined)
    }
    await peerCtx.dispose()
  }
  await settle(page)
})
