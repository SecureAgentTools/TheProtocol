import { describe, it, expect } from 'vitest'
import { licenceModel, type LicenceInputs } from './useLicenceModel'
import type { FrameEntry } from '@/services/frameManifest'

/**
 * V0685 85-OP: who licenses whom on this deployment comes from its own reads. The network's root is the frame whose
 * licence document says `genesis` (or whose trust domain the config names as the genesis); an operator's issuer is its
 * parent frame; a frame's operator plan is its licence document's `operator_policy`; nothing is guessed when a read is out.
 */
const entry = (key: string, role: 'frame' | 'operator', extra: Partial<FrameEntry> = {}): FrameEntry => ({
  key, name: key, display_name: key.toUpperCase(), trust_domain: `${key}.example.test`, role, parent: null, public_url: null,
  console_url: `https://${key}.example.test`, currency: null, currency_name: null, theme: null, icon_url: null,
  ledger_ws: null, tier: null, verified: true, ...extra,
})
const base = (over: Partial<LicenceInputs>): LicenceInputs => ({
  self: null, parent: null, root: null, rootTrustDomain: '', trustDomain: '', isMainframe: null, licence: null, contact: null, ...over,
})

describe('licenceModel', () => {
  it('a frame whose licence document says genesis is the network\'s root, and states its operator plan', () => {
    const m = licenceModel(base({
      self: entry('eu', 'frame'), trustDomain: 'eu.example.test', rootTrustDomain: 'eu.example.test', isMainframe: true,
      licence: { state: 'genesis', operator_policy: { plan: 'operator-free', days: null } }, contact: 'legal@example.test',
    }))
    expect(m).toMatchObject({
      role: 'frame', isRoot: true, selfName: 'EU', frameName: 'EU', frameUrl: null, rootName: 'EU', takesApplications: true,
      operatorPlan: { plan: 'operator-free', days: null }, contact: 'legal@example.test',
    })
  })

  it('a licensed frame names its root from the manifest, and a term in days', () => {
    const m = licenceModel(base({
      self: entry('asia', 'frame'), root: entry('eu', 'frame'), trustDomain: 'asia.example.test', rootTrustDomain: 'eu.example.test',
      isMainframe: false, licence: { state: 'licensed', operator_policy: { plan: 'operator-annual', days: 365 } },
    }))
    expect(m).toMatchObject({ isRoot: false, rootName: 'EU', takesApplications: false, operatorPlan: { plan: 'operator-annual', days: 365 } })
  })

  it('the root unnamed by the manifest is named by its trust domain; no network stated names none', () => {
    expect(licenceModel(base({ self: entry('asia', 'frame'), rootTrustDomain: 'Root.Example.Test' })).rootName).toBe('root.example.test')
    expect(licenceModel(base({ self: entry('solo', 'frame') })).rootName).toBe('')
  })

  it('an operator: its frame issues its licence and the plan is not this registry\'s to state', () => {
    const m = licenceModel(base({
      self: entry('lisbon', 'operator', { parent: 'eu' }), parent: entry('eu', 'frame', { console_url: 'https://eu.example.test/' }), trustDomain: 'eu.example.test',
      rootTrustDomain: 'eu.example.test', licence: { state: 'genesis', operator_policy: { plan: 'operator-free', days: null } },
    }))
    expect(m).toMatchObject({ role: 'operator', isRoot: false, frameName: 'EU', frameUrl: 'https://eu.example.test', operatorPlan: null })
  })

  it('reads that are out leave every fact unknown', () => {
    expect(licenceModel(base({}))).toMatchObject({
      role: null, isRoot: false, selfName: '', frameName: '', rootName: '', takesApplications: null, operatorPlan: null, contact: null,
    })
  })

  it('a policy without a plan, or a term of zero days, states no plan and no end date', () => {
    expect(licenceModel(base({ self: entry('eu', 'frame'), licence: { operator_policy: { plan: '', days: 30 } } })).operatorPlan).toBeNull()
    expect(licenceModel(base({ self: entry('eu', 'frame'), licence: { operator_policy: { plan: 'p', days: 0 } } })).operatorPlan)
      .toEqual({ plan: 'p', days: null })
  })
})
