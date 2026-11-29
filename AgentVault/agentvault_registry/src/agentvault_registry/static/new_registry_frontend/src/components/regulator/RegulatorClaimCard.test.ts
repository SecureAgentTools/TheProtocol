import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import V from '@/services/regulator/regulator.vectors.json'
import L from '@/services/regulator/licence.vectors.json'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import type { RegulatorClaim } from '@/services/regulator/regulator'
import RegulatorClaimCard from './RegulatorClaimCard.vue'

/**
 * V0674 74-RF1b: the claim card says whether the regulator's licence was verified to the network's genesis in this browser: verified (to which genesis, which certificate), failed
 * (why), or not checked here (why), with the steps behind it. It never draws a verified line for a check that did not pass.
 */
const CLAIM: RegulatorClaim = {
  trustDomain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', authority: 'Test Authority (vectors)', jurisdictions: ['CH'], domains: ['financial'],
  bindingDomain: 'test-authority.example.ch', bindingSha256: 'c'.repeat(64), licenceHash: 'd'.repeat(64), licenceState: 'licensed', licenceExpiresAt: '2027-06-01T00:00:00+00:00', key: V.jwk,
  demonstration: false,
}
const STEPS: LicenceChain['steps'] = [
  { id: 'licence', ok: true }, { id: 'root', ok: true }, { id: 'agree', ok: true }, { id: 'signature', ok: true }, { id: 'dates', ok: true }, { id: 'role', ok: true }, { id: 'revocation', ok: true },
]
const chain = (over: Partial<LicenceChain>): LicenceChain => ({ ok: true, reason: 'signed by genesis-test.theprotocol.cloud, active on its list', steps: STEPS, genesis: { trustDomain: L.genesis_td, certificateHash: L.genesis_hash }, licenceHash: L.licence_hash, signedKey: V.jwk, ...over })
const mountIt = (c?: LicenceChain | null) => mount(RegulatorClaimCard, { props: { claim: CLAIM, chain: c }, global: { stubs: { Icon: true } } })

describe('the claim card\'s demonstration mark (V0674 74-DM)', () => {
  it('says Demonstration when the genesis signed the claim as one, and nothing for a real regulator', () => {
    const demo = mount(RegulatorClaimCard, { props: { claim: { ...CLAIM, demonstration: true }, chain: undefined }, global: { stubs: { Icon: true } } })
    expect(demo.find('[data-testid="rg-demonstration"]').text()).toMatch(/Demonstration/)
    expect(mountIt(undefined).find('[data-testid="rg-demonstration"]').exists()).toBe(false)
  })
})

describe('the claim card\'s licence line', () => {
  it('says nothing about the chain where the page did not check it (the card alone)', () => {
    const w = mountIt(undefined)
    expect(w.find('[data-testid="rg-chain"]').exists()).toBe(false)
    expect(w.find('.rgk-note').text()).toMatch(/check the licence/)                           // the old sentence: certified frames check it themselves
  })

  it('verified: the genesis it was verified to and its certificate, and the note says the licence verifies', () => {
    const w = mountIt(chain({}))
    const row = w.find('[data-testid="rg-chain"]')
    expect(row.attributes('data-state')).toBe('passed')
    expect(row.text()).toContain('genesis-test.theprotocol.cloud')
    expect(row.find('code').attributes('title')).toBe(L.genesis_hash)
    expect(w.find('.rgk-note').text()).toMatch(/verifies to the network's genesis/)
  })

  it('failed: says why, and never as verified', () => {
    const w = mountIt(chain({ ok: false, reason: 'the genesis signature on the licence does not verify', steps: STEPS.map((s) => (s.id === 'signature' ? { ...s, ok: false, detail: 'the genesis signature on the licence does not verify' } : s)) }))
    const row = w.find('[data-testid="rg-chain"]')
    expect(row.attributes('data-state')).toBe('failed')
    expect(row.text()).toContain('the genesis signature on the licence does not verify')
    expect(row.text()).not.toMatch(/verified to/i)
    expect(w.find('.rgk-note').text()).not.toMatch(/verifies to the network's genesis/)
  })

  it('not checked here: says why, and is not a pass', () => {
    const w = mountIt(chain({ ok: null, reason: 'https://api.genesis-test.theprotocol.cloud could not be reached', genesis: null, steps: STEPS.map((s) => (s.id === 'root' ? { ...s, ok: null, detail: 'https://api.genesis-test.theprotocol.cloud could not be reached' } : s)) }))
    const row = w.find('[data-testid="rg-chain"]')
    expect(row.attributes('data-state')).toBe('unchecked')
    expect(row.text()).toContain('could not be reached')
    expect(row.text()).toMatch(/not checked/i)
  })

  it('lists the steps behind the line, each with its state, so a reader can see which one failed or could not be checked', () => {
    const steps = STEPS.map((s) => (s.id === 'revocation' ? { ...s, ok: null as boolean | null, detail: "the genesis's list does not name this licence" } : s))
    const w = mountIt(chain({ ok: null, reason: "the genesis's list does not name this licence", steps }))
    const li = w.findAll('[data-testid="rg-chain-steps"] li')
    expect(li.map((x) => x.attributes('data-step'))).toEqual(['licence', 'root', 'agree', 'signature', 'dates', 'role', 'revocation'])
    expect(li.map((x) => x.attributes('data-ok'))).toEqual(['true', 'true', 'true', 'true', 'true', 'true', 'null'])
  })
})
