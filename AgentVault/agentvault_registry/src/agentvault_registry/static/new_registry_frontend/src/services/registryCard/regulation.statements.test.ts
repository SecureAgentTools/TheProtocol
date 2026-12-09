// V0680 80-RC (order gwo_79b8ac4ff2b4ad9e987ce6c4, point 3): every sentence the card's jurisdiction section says about an act is true of what the
// card states. One test per state: a certificate names the act or not, the operator declares it or not (and in which mode), its feature is
// denied, and each mode of the two gates a card 0.9 states (and a card that states none: the card says it cannot tell, and never guesses).
// Also point 2's alias: a card, a record or a certificate made before V0680 names the launch act exchange.ipo, and it is read as exchange.launch.
import { describe, expect, it } from 'vitest'
import type { CardCertificate } from '@/services/regulatory'
import {
  actCanonical, cardModes, certificateEntries, coverReason, demonstrationCertifies, lineStatements, regulationLines, regulatedActions,
  type CardModes, type RegulationLine,
} from './regulation'

const ROSA = 'rosa.theprotocol.cloud'
const cert = (acts: string[], o: Partial<CardCertificate> = {}): CardCertificate => ({
  regulator: ROSA, regulatorTrustDomain: ROSA, jurisdiction: 'CH', domain: 'financial', permittedActions: acts, issuedAt: '2026-11-29T09:19:18+00:00',
  expiresAt: '2099-12-29T09:19:18+00:00', coHosted: true, demonstration: true, state: 'live', jws: `jws-${acts.join('-')}`, ...o,
})
const ALL_FOUR = ['exchange.listing', 'exchange.ipo', 'fiat.lane', 'registry.operation']           // EU's certificate from Rosa, signed before V0680
const MODES = (j: CardModes['jurisdiction'], c: CardModes['certificates'], environment: CardModes['environment'] = 'production'): CardModes =>
  ({ jurisdiction: j, certificates: c, environment })
const ids = (s: ReturnType<typeof lineStatements>) => s.map((x) => x.id)
function lineOf(card: Record<string, unknown>, certs: CardCertificate[], action: string): RegulationLine {
  return regulationLines(card, certs, [], Date.parse('2026-12-01T00:00:00Z')).find((l) => l.action === action) as RegulationLine
}
const profile = (acts: Record<string, unknown>, denied: string[] = []) =>
  ({ compliance: { jurisdiction_profile: { name: 'p', features_denied: denied, regulated_actions: acts } } })

describe('the launch act under its earlier id (point 2)', () => {
  it('a profile, a record and a certificate that say exchange.ipo all land on exchange.launch, with no line of the earlier id', () => {
    const card = { compliance: { jurisdiction_profile: { regulated_actions: { 'exchange.ipo': { authority: 'A', mode: 'enforce' } } },
      regulatory_authorizations: [{ action: 'exchange.ipo', subject_ref: 'ACME' }] } }
    const lines = regulationLines(card, [cert(ALL_FOUR)], [])
    expect(lines.map((l) => l.action)).toEqual(['exchange.listing', 'exchange.launch', 'fiat.lane', 'fx.conversion', 'transfer.cross_registry', 'registry.operation'])
    const launch = lines.find((l) => l.action === 'exchange.launch') as RegulationLine
    expect(launch.declared?.mode).toBe('enforce')
    expect(launch.recorded).toHaveLength(1)
    expect(launch.holdings[0].certificateActs).toEqual(['exchange.listing', 'exchange.launch', 'fiat.lane', 'registry.operation'])
  })
  it('the alias comes from the registry\'s catalogue, and the console\'s own list knows it for a registry that publishes none', () => {
    const catalogue = { actions: [{ action: 'exchange.launch', display_only: false, aliases: ['exchange.ipo'] }], domains: [] }
    expect(regulatedActions(catalogue)[0].aliases).toEqual(['exchange.ipo'])
    expect(actCanonical(regulatedActions(catalogue))('exchange.ipo')).toBe('exchange.launch')
    expect(actCanonical()('exchange.ipo')).toBe('exchange.launch')
    expect(actCanonical()('fiat.lane')).toBe('fiat.lane')
  })
})

describe('the gates\' modes (session-lead\'s ruling 02:04Z: from the registry\'s own configuration, never from the card)', () => {
  it('this registry\'s own card reads its configuration\'s modes; a peer\'s card has none; the card\'s environment counts', () => {
    const cfg = { jurisdiction_mode: 'shadow', regulatory_certificates_mode: 'enforce' }
    expect(cardModes({ posture: { environment: 'sandbox' } }, cfg)).toEqual({ jurisdiction: 'shadow', certificates: 'enforce', environment: 'sandbox' })
    expect(cardModes({ posture: { environment: 'production' } })).toEqual({ jurisdiction: null, certificates: null, environment: 'production' })
    expect(cardModes({ identity: { environment: 'sandbox' } }).environment).toBe('sandbox')
    expect(cardModes({}, { jurisdiction_mode: 'bogus' }).jurisdiction).toBeNull()
    // a mode on the card itself is never read (no card shape states one)
    expect(cardModes({ posture: { jurisdiction_mode: 'enforce', regulatory_certificates_mode: 'enforce' } }).jurisdiction).toBeNull()
  })
})

describe('one sentence list per state (point 3)', () => {
  it('not declared, no certificate: says both, and that the rail does not gate it', () => {
    const l = lineOf({}, [], 'exchange.listing')
    expect(ids(lineStatements(l, MODES('shadow', 'shadow')))).toEqual(['undeclared', 'no-certificate', 'rail-undeclared'])
  })
  it('not declared, a certificate names it (EU\'s listing act today): the certificate changes nothing here', () => {
    const l = lineOf({}, [cert(ALL_FOUR)], 'exchange.listing')
    const s = lineStatements(l, MODES('shadow', 'shadow'), { 'jws-exchange.listing-exchange.ipo-fiat.lane-registry.operation': 'e94d17cdf1dc'.padEnd(64, '0') })
    expect(ids(s)).toEqual(['undeclared', 'certificate', 'rail-undeclared'])
    expect(s[1].key).toMatch(/certificateDemoMore$/)
    expect(s[1].params).toMatchObject({ certificate: 'e94d17cdf1dc…', others: '3', authority: ROSA })
    expect(s[2].text).toMatch(/certificate changes nothing/)
  })
  it('declared in shadow: recorded only', () => {
    const l = lineOf(profile({ 'fiat.lane': { authority: 'A', mode: 'shadow', scope: 'registry' } }), [], 'fiat.lane')
    expect(ids(lineStatements(l, MODES('shadow', 'shadow')))).toEqual(['declared', 'declared-authority', 'no-certificate', 'rail-shadow'])
  })
  it('declared in enforce, no certificate (EU\'s fiat lane on an older card): enforced, and the operator\'s authority is its own statement', () => {
    const l = lineOf(profile({ 'fiat.lane': { authority: 'None held', mode: 'enforce', scope: 'registry' } }), [], 'fiat.lane')
    const s = lineStatements(l, MODES('shadow', 'shadow'))
    expect(ids(s)).toEqual(['declared', 'declared-authority', 'no-certificate', 'rail-enforce'])
    expect(s[1].params?.authority).toBe('None held')
  })
  it('a certificate names the authority: "authority named: None held" is dropped (EU\'s fiat lane today)', () => {
    const l = lineOf(profile({ 'fiat.lane': { authority: 'None held', mode: 'enforce', scope: 'registry' } }, ['fiat']), [cert(ALL_FOUR)], 'fiat.lane')
    const s = lineStatements(l, MODES('shadow', 'shadow'))
    expect(ids(s)).toEqual(['declared', 'certificate', 'denied', 'rail-enforce', 'cover-no-frame'])   // the denial before the rail
    expect(JSON.stringify(s)).not.toMatch(/None held/)
  })
  it('the gate\'s cover checks, in its order: no frame named, another frame, per subject, demonstration outside a sandbox, shadow, cover', () => {
    const decl = (o: Record<string, unknown>) => profile({ 'fiat.lane': { authority: 'A', mode: 'enforce', scope: 'registry', ...o } })
    const at = (o: Record<string, unknown>, c: CardCertificate, m: CardModes) => {
      const l = lineOf(decl(o), [c], 'fiat.lane')
      return coverReason(l, l.holdings[0], m).id
    }
    const demo = cert(['fiat.lane'])
    const real = cert(['fiat.lane'], { demonstration: false })
    expect(at({}, demo, MODES('shadow', 'enforce', 'sandbox'))).toBe('cover-no-frame')
    expect(at({ authority_frame: 'other.example' }, demo, MODES('shadow', 'enforce', 'sandbox'))).toBe('cover-other-frame')
    expect(at({ authority_frame: ROSA, scope: 'per_subject' }, demo, MODES('shadow', 'enforce', 'sandbox'))).toBe('cover-per-subject')
    expect(at({ authority_frame: ROSA }, demo, MODES('shadow', 'enforce', 'production'))).toBe('cover-demo-production')
    expect(at({ authority_frame: ROSA }, real, MODES('shadow', 'shadow', 'production'))).toBe('cover-shadow')
    expect(at({ authority_frame: ROSA }, real, MODES('shadow', 'enforce', 'production'))).toBe('cover-yes')
    expect(at({ authority_frame: ROSA }, demo, MODES('shadow', 'enforce', 'sandbox'))).toBe('cover-yes')
    expect(at({ authority_frame: ROSA }, real, MODES('shadow', 'off', 'production'))).toBe('cover-off')
    expect(at({ authority_frame: ROSA }, real, MODES(null, null, 'production'))).toBe('cover-unstated')
  })
  it('the jurisdiction gate off: not gated, and no cover is weighed', () => {
    const l = lineOf(profile({ 'fiat.lane': { authority: 'A', mode: 'enforce', scope: 'registry', authority_frame: ROSA } }), [cert(['fiat.lane'])], 'fiat.lane')
    expect(ids(lineStatements(l, MODES('off', 'enforce')))).toEqual(['declared', 'declared-frame', 'certificate', 'rail-off'])
  })
  it('a card that states no mode: what the rail does is not told, and nothing is guessed', () => {
    const l = lineOf(profile({ 'fiat.lane': { authority: 'A', mode: 'enforce', scope: 'registry' } }), [cert(['fiat.lane'])], 'fiat.lane')
    const s = lineStatements(l, MODES(null, null))
    expect(ids(s)).toEqual(['declared', 'certificate', 'rail-unstated', 'cover-unstated'])
    expect(s.find((x) => x.id === 'rail-unstated')?.text).toMatch(/cannot be told from this card/)
  })
  it('the denial, under each jurisdiction mode, and on a card that states none', () => {
    const l = lineOf(profile({}, ['fiat']), [], 'fiat.lane')
    const denied = (m: CardModes['jurisdiction']) => lineStatements(l, MODES(m, 'shadow')).find((x) => x.id === 'denied')
    expect(denied('enforce')?.key).toMatch(/deniedEnforce$/)
    expect(denied('shadow')?.key).toMatch(/deniedShadow$/)
    expect(denied('shadow')?.text).toMatch(/the denial is only logged: it refuses nothing by itself/)
    expect(denied('off')?.key).toMatch(/deniedOff$/)
    expect(denied(null)?.key).toMatch(/deniedUnstated$/)
    expect(l.feature).toBe('fiat')
    expect(lineOf(profile({}, ['fiat']), [], 'exchange.launch').denied).toBe(false)
    expect(lineOf(profile({}, ['exchange']), [], 'exchange.launch').denied).toBe(true)
  })
  it('the registry\'s own operation: never gated, declared or not, and no rail sentence', () => {
    const undeclared = lineOf({}, [cert(ALL_FOUR)], 'registry.operation')
    expect(ids(lineStatements(undeclared, MODES('shadow', 'shadow')))).toEqual(['undeclared-display', 'certificate'])
    const declared = lineOf(profile({ 'registry.operation': { authority: 'A', mode: 'shadow' } }), [], 'registry.operation')
    expect(ids(lineStatements(declared, MODES('shadow', 'shadow')))).toEqual(['declared-display', 'declared-authority', 'no-certificate'])
  })
  it('a recorded authorization is the operator\'s own statement', () => {
    const card = { ...profile({ 'fiat.lane': { authority: 'A', mode: 'enforce', scope: 'registry' } }),
      compliance: { ...profile({ 'fiat.lane': { authority: 'A', mode: 'enforce', scope: 'registry' } }).compliance,
        regulatory_authorizations: [{ action: 'fiat.lane', subject_ref: null }] } }
    const s = lineStatements(lineOf(card, [], 'fiat.lane'), MODES('shadow', 'shadow'))
    expect(s.find((x) => x.id === 'recorded')?.text).toMatch(/no one verifies/)
    expect(s.find((x) => x.id === 'recorded-no-subject')).toBeUndefined()                // registry scope: a record without a subject is its kind
  })
  it('a record without a subject is no cover for an act declared per subject (Gallery\'s listing and launch today)', () => {
    const decl = { 'exchange.launch': { authority: 'A', mode: 'shadow', scope: 'per_subject' } }
    const card = { compliance: { jurisdiction_profile: { regulated_actions: decl }, regulatory_authorizations: [{ action: 'exchange.ipo', subject_ref: null }] } }
    const s = lineStatements(lineOf(card, [], 'exchange.launch'), MODES('shadow', 'enforce', 'sandbox'))
    expect(ids(s)).toEqual(['declared', 'declared-authority', 'no-certificate', 'rail-shadow', 'recorded', 'recorded-no-subject'])
    expect(s.find((x) => x.id === 'rail-shadow')?.text).toMatch(/when no authorization covers it, that is logged/)
    const withSubject = { ...card, compliance: { ...card.compliance, regulatory_authorizations: [{ action: 'exchange.launch', subject_ref: 'ACME' }] } }
    expect(ids(lineStatements(lineOf(withSubject, [], 'exchange.launch'), MODES('shadow', 'enforce')))).not.toContain('recorded-no-subject')
  })
})

describe('each certificate once (point 1)', () => {
  it('one entry per certificate with every act it names, each by its current id', () => {
    const e = certificateEntries([cert(ALL_FOUR), cert(['fiat.lane'], { jws: 'other' })])
    expect(e.map((x) => x.acts)).toEqual([['exchange.listing', 'exchange.launch', 'fiat.lane', 'registry.operation'], ['fiat.lane']])
  })
  it('the section is framed when a demonstration authority certifies an act here, and not otherwise', () => {
    expect(demonstrationCertifies(regulationLines({}, [cert(['fiat.lane'])], []))).toBe(true)
    expect(demonstrationCertifies(regulationLines({}, [cert(['fiat.lane'], { demonstration: false })], []))).toBe(false)
    expect(demonstrationCertifies(regulationLines({}, [], []))).toBe(false)
  })
})
