/**
 * V0680 80-AT: every API track rerun on the sandbox (sbx-alpha, 2026-11-29), and each step that failed there pinned
 * against the rule that refused it, read from the code that holds the rule. Held without a sandbox: these read the
 * tracks' own definitions and the registry source they call.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { allTracks } from './trackDefinitions'
import { SANDBOX_B_BASE } from './sandboxLogin'
import type { TutorialStep, TutorialTrack } from '../types/tutorial.types'

const steps = allTracks.flatMap((t) => t.steps.map((s) => ({ track: t.id, ...s })))
const body = (s: TutorialStep) => (s.apiCall.body || {}) as Record<string, any>
const earlier = (t: TutorialTrack, id: string) => t.steps.slice(0, t.steps.findIndex((s) => s.id === id))

// The registry's own sandbox proxy (routers/sandbox_proxy.py): the paths it forwards to Registry B.
const proxySrc = fs.readFileSync(path.resolve(__dirname, '../../../../../../routers/sandbox_proxy.py'), 'utf8')
const allowedBlock = /_ALLOWED_PATTERNS = \[([\s\S]*?)\n\]/.exec(proxySrc)![1]
const ALLOWED = [...allowedBlock.matchAll(/r"([^"]+)"/g)].map((m) => new RegExp(m[1]))

describe('the API tracks run on the sandbox as it is today (V0680 80-AT)', () => {
  it('reads every track (a check over nothing passes)', () => {
    expect(allTracks.length).toBeGreaterThanOrEqual(16)
    expect(steps.length).toBeGreaterThan(180)
    expect(ALLOWED.length).toBeGreaterThan(10)
  })

  it("a call to the sandbox's second registry goes through the registry's own sandbox proxy", () => {
    const b = steps.filter((s) => s.apiCall.targetBase)
    expect(b.length).toBeGreaterThan(5)
    expect(b.filter((s) => s.apiCall.targetBase !== SANDBOX_B_BASE).map((s) => `${s.track}/${s.id}`)).toEqual([])
    expect(SANDBOX_B_BASE).toBe('/api/v1/sandbox/b')
    expect(proxySrc).toContain('@router.post("/b/{path:path}"')
  })

  it('every call to the second registry is one its proxy forwards (it forwards no admin route)', () => {
    const refused = steps.filter((s) => s.apiCall.targetBase)
      .filter((s) => !ALLOWED.some((re) => re.test('api/v1' + s.apiCall.path.replace(/\$\w+/g, 'x1'))))
    expect(refused.map((s) => `${s.track}/${s.id} ${s.apiCall.method} ${s.apiCall.path}`)).toEqual([])
  })

  it('a track proposes only after granting its agent the governor role (gov.propose)', () => {
    const proposals = allTracks.flatMap((t) => t.steps.filter((s) => s.apiCall.method === 'POST' && s.apiCall.path === '/governance/proposals')
      .map((s) => ({ t, s })))
    expect(proposals.length).toBeGreaterThanOrEqual(2)
    for (const { t, s } of proposals) {
      const grant = earlier(t, s.id).find((x) => x.apiCall.path.endsWith('/authz/roles') && body(x).role === 'governor')
      expect(grant, `${t.id}/${s.id}`).toBeTruthy()
      expect(s.requiresStepId, `${t.id}/${s.id}`).toBe(grant!.id)
      // GOVERNANCE_WEIGHT_MODE=member: only a member proposes, a developer with an agent holding the bond here
      const bond = earlier(t, s.id).find((x) => x.apiCall.path === '/agents/reputation-bond/deposit' && x.apiCall.authTokenRef === s.apiCall.authTokenRef)
      expect(bond, `${t.id}/${s.id} deposits no bond before it proposes`).toBeTruthy()
    }
  })

  it("the AGORA track lists under the run's own ticker, never a fixed symbol", () => {
    const listings = steps.filter((s) => s.apiCall.method === 'POST' && s.apiCall.path === '/agora/listings')
    expect(listings.length).toBeGreaterThanOrEqual(1)
    for (const s of listings) expect(body(s).symbol, `${s.track}/${s.id}`).toBe('$runTicker')
  })

  it('an agent accepts a contract only after depositing its reputation bond, from the same token', () => {
    const accepts = allTracks.flatMap((t) => t.steps.filter((s) => /\/contracts\/\$\w+\/accept$/.test(s.apiCall.path)).map((s) => ({ t, s })))
    expect(accepts.length).toBeGreaterThanOrEqual(1)
    for (const { t, s } of accepts) {
      const bond = earlier(t, s.id).find((x) => x.apiCall.path === '/agents/reputation-bond/deposit' && x.apiCall.authTokenRef === s.apiCall.authTokenRef)
      expect(bond, `${t.id}/${s.id}`).toBeTruthy()
    }
  })

  it("a bond deposit asks for the registry's own bond, never a smaller amount", () => {
    const deposits = steps.filter((s) => s.apiCall.path === '/agents/reputation-bond/deposit')
    expect(deposits.length).toBeGreaterThanOrEqual(2)
    expect(deposits.filter((s) => 'amount' in body(s)).map((s) => `${s.track}/${s.id}`)).toEqual([])
  })

  it('the federation steps name a peer the list returned, never a registry address of their own', () => {
    const t = allTracks.find((x) => x.id === 'federation')!
    const reg = t.steps.find((s) => s.id === 'register-peer')!
    expect(body(reg).base_url).toBe('$peerBaseUrl')
    expect(body(reg).name).toBe('$peerName')
    const list = t.steps.findIndex((s) => s.id === 'list-active-peers')
    expect(list).toBeLessThan(t.steps.indexOf(reg))
    expect(JSON.stringify(t)).not.toMatch(/nginx-test|registry-test/)
  })

  it("a track that writes a peer's slash setting writes back the values it read", () => {
    const puts = steps.filter((s) => s.apiCall.method === 'PUT' && s.apiCall.path.includes('/peer-slash-config/'))
    expect(puts.length).toBeGreaterThanOrEqual(1)
    for (const s of puts) {
      expect(Object.values(body(s)).every((v) => typeof v === 'string' && v.startsWith('$')), `${s.track}/${s.id}`).toBe(true)
    }
  })

  it('a track that declares a jurisdiction profile withdraws it before it ends', () => {
    for (const t of allTracks) {
      const declares = t.steps.some((s) => s.apiCall.method === 'PUT' && s.apiCall.path === '/admin/jurisdiction-profile')
      if (!declares) continue
      const last = t.steps[t.steps.length - 1]
      expect(`${last.apiCall.method} ${last.apiCall.path}`, t.id).toBe('DELETE /admin/jurisdiction-profile')
    }
  })

  it('an admin-only read is asked with a token (the settlements list needs admin_enforcement)', () => {
    const reads = steps.filter((s) => s.apiCall.path === '/federation/disputes/settlements')
    expect(reads.length).toBeGreaterThanOrEqual(1)
    expect(reads.filter((s) => s.apiCall.authType === 'none').map((s) => `${s.track}/${s.id}`)).toEqual([])
  })

  it("a dispute is filed and evidenced with the complainant agent's own token", () => {
    const acts = steps.filter((s) => s.apiCall.method === 'POST' && /^\/disputes\/(\$\w+\/evidence)?$/.test(s.apiCall.path))
    expect(acts.length).toBeGreaterThanOrEqual(4)
    expect(acts.filter((s) => s.apiCall.authType !== 'agent' || !s.apiCall.authTokenRef).map((s) => `${s.track}/${s.id}`)).toEqual([])
  })

  it("a cross-registry transfer first asks the sender's registry for its receiver (the card must have arrived)", () => {
    const xfers = allTracks.flatMap((t) => t.steps.filter((s) => s.apiCall.path === '/teg/cross-registry-transfer').map((s) => ({ t, s })))
    expect(xfers.length).toBeGreaterThanOrEqual(1)
    for (const { t, s } of xfers) {
      const ask = t.steps.find((x) => x.id === s.requiresStepId)!
      expect(`${ask.apiCall.method} ${ask.apiCall.path}`, `${t.id}/${s.id}`).toBe('GET /agents/by-did/$receiverDid')
      expect(ask.apiCall.targetBase, `${t.id}/${ask.id} asks the sender's registry`).toBeUndefined()
    }
  })

  it('a dispute against an agent made on Registry B first asks Registry A for that defendant', () => {
    const t = allTracks.find((x) => x.id === 'federated-settlements')!
    const file = t.steps.find((s) => s.id === 'file-dispute')!
    const ask = t.steps.find((x) => x.id === file.requiresStepId)!
    expect(`${ask.apiCall.method} ${ask.apiCall.path}`).toBe('GET /agents/by-did/$agentDidB')
    expect(ask.apiCall.targetBase).toBeUndefined()
  })

  it('every track numbers its steps 1..n and each step waits only on an earlier one', () => {
    for (const t of allTracks) {
      expect(t.steps.map((s) => s.stepNumber), t.id).toEqual(t.steps.map((_, i) => i + 1))
      t.steps.forEach((s, i) => {
        if (s.requiresStepId) expect(t.steps.slice(0, i).map((x) => x.id), `${t.id}/${s.id}`).toContain(s.requiresStepId)
      })
    }
  })
})
