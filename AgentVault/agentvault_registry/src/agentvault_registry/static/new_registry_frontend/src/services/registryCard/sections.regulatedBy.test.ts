/**
 * V0681 80-RF (order gwo_9aa05a2bfc5019124e721202): the card's plain field list under its compliance heading never contradicts the
 * certificates beside it. Found by 80-SC (screenshot, work room seq 4394): the list printed a declared act's three fields bare,
 * "Authority: None held", "Scope: registry", "Mode: enforce", just above "Regulatory certificates: 1", whose certificate names that act.
 * The list now gives each declared act one row: the act in words, the operator's declaration in the sentences the jurisdiction section
 * uses, and the certificates on the card that name the act. Its heading says it is the card's fields as published.
 * RED before: the three bare rows, the old heading, no locale carrying the new words.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { cardLeaves, cardSections, PLAIN_FORMATTERS, type Formatters } from './sections'
import { regulatedActWords } from '@/services/permissionLabel'

const NOW = Date.parse('2026-11-30T12:00:00Z')
const b64 = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const certificate = (acts: string[], expires = '2026-12-29T09:19:18+00:00') =>
  `${b64({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64({
    kind: 'tp.regulatory.certificate.v1', regulator: { trust_domain: 'sandbox-r.theprotocol.cloud' }, jurisdiction: 'EU',
    permitted_actions: acts, expires_at: expires, demonstration: true })}.c2ln`

/** EU's published card on 2026-11-30, its compliance block as served (the certificate rebuilt with the acts EU's names; no signature) */
const EU = {
  registry_card_version: '0.8',
  compliance: {
    jurisdiction_profile: {
      name: 'eu-provider-no-fiat', version: 3, features_denied: ['fiat'], declared_at: '2026-10-01T09:53:46.937031+00:00',
      profile_hash: 'sha256:cb7f2334cf0f19dc33eab216aac15f17b2bb9f037ae63937434dccdcf0484b16', declared_by: 'operator',
      regulated_actions: { 'fiat.lane': { authority: 'None held', scope: 'registry', mode: 'enforce' } },
    },
    regulatory_certificates: [certificate(['exchange.listing', 'exchange.ipo', 'fiat.lane', 'registry.operation'])],
    digest: 'sha256:a4a04418a7cf9fa126b166a9f6e700a3d62df780725ae744c038eb82b0982f2a',
  },
}

/** the console's formatters: an act in its English words */
const FMT: Formatters = { ...PLAIN_FORMATTERS, act: (id: string) => regulatedActWords(id)?.[1] ?? null }
const list = (card: unknown, fmt: Formatters = FMT) =>
  cardSections(card, undefined, fmt, NOW).sections.find((s) => s.key === 'regulatedBy')!

describe('EU\'s published card (80-RF)', () => {
  it('renders no bare "Authority: None held", nor a bare Scope or Mode', () => {
    const rows = list(EU).fields
    expect(rows.filter((f) => ['Authority', 'Scope', 'Mode'].includes(f.label))).toEqual([])
    expect(rows.filter((f) => f.value === 'None held')).toEqual([])
  })
  it('gives the purchase lane one row: the act in words, the operator\'s declaration as its own statement, and the certificate that names it', () => {
    const row = list(EU).fields.find((f) => f.path === 'compliance.jurisdiction_profile.regulated_actions.fiat.lane')!
    expect(row.label).toBe('The purchase lane')
    expect(row.value).toContain('Declared regulated by the operator, in enforce mode. It is declared for the whole registry.')
    expect(row.value).toContain('The operator names the authority as: None held. That is the operator\'s own statement.')
    expect(row.value).toContain('1 certificate published on this card names this act')
    expect(row.full).toContain('fiat.lane')
  })
  it('says what the list is: the card\'s fields as published, not who regulates', () => {
    expect(list(EU).title).toBe('Compliance fields, as the card publishes them')
  })
})

describe('each declared entry names its act (80-RF)', () => {
  const card = {
    compliance: {
      jurisdiction_profile: {
        regulated_actions: {
          'fiat.lane': { authority: 'None held', scope: 'registry', mode: 'enforce' },
          'exchange.ipo': { authority: null, mode: 'shadow', scope: 'per_subject', authority_frame: 'sandbox-r.theprotocol.cloud' },
          'transfer.cross_registry': { authority: 'BaFin' },
          'quantum.run': { mode: 'enforce', note: 'a field this console does not know' },
        },
      },
      regulatory_certificates: [certificate(['fiat.lane']), certificate(['fiat.lane'], '2026-01-01T00:00:00Z')],
    },
  }
  const rows = () => list(card).fields.filter((f) => f.path.startsWith('compliance.jurisdiction_profile.regulated_actions.'))

  it('one row per act, labelled with the act in words, an act this console does not know by its id', () => {
    expect(rows().map((f) => f.label)).toEqual(['The purchase lane', 'AGORA launch', 'Transfers to another registry', 'quantum.run'])
  })
  it('the earlier id of the launch reads in the launch\'s words: no raw "ipo" in any row\'s label or value', () => {
    for (const f of rows()) expect(`${f.label} ${f.value}`).not.toMatch(/ipo/i)
  })
  it('every declaration says whose statement it is, and only live certificates count', () => {
    const [lane, launch, transfer, quantum] = rows()
    expect(lane.value).toContain('1 certificate published on this card names this act')   // the expired one does not count
    expect(launch.value).toContain('Declared regulated by the operator, in shadow mode.')
    expect(launch.value).toContain('It is declared for each subject.')
    expect(launch.value).toContain('The operator names no authority.')
    expect(launch.value).toContain('The declaration names the regulator frame whose certificate may cover it: sandbox-r.theprotocol.cloud.')
    expect(transfer.value).toContain('Declared regulated by the operator; no mode is stated.')
    expect(transfer.value).toContain('The operator names the authority as: BaFin. That is the operator\'s own statement.')
    expect(quantum.value).toContain('note: a field this console does not know')
  })
  it('every leaf of the card is still shown exactly once, an act\'s fields inside its row', () => {
    const s = cardSections(card, undefined, FMT, NOW)
    const shown = [...s.sections, { fields: s.other }].flatMap((x) => x.fields.flatMap((f) => f.covers ?? [f.path])).sort()
    expect(shown).toEqual(cardLeaves(card).map(([p]) => p).sort())
  })
})

describe('the regulators block names the regulator\'s frame, never an authority (80-RF)', () => {
  it('its four fields read as the frame\'s: "Regulator 1: sandbox-r" beside a certificate from DEMO Financial Authority read as two authorities', () => {
    const card = { compliance: { regulators: [{ trust_domain: 'sandbox-r.theprotocol.cloud', regulator: 'sandbox-r', demonstration: true,
      console_url: 'https://sandbox-r.theprotocol.cloud' }] } }
    expect(list(card).fields.map((f) => [f.label, f.value])).toEqual([
      ['Regulator frame\'s trust domain 1', 'sandbox-r.theprotocol.cloud'], ['Regulator frame 1', 'sandbox-r'],
      ['Demonstration regulator 1', 'Yes'], ['Regulator frame\'s console 1', 'https://sandbox-r.theprotocol.cloud']])
  })
})

describe('a card with no profile renders as before (80-RF)', () => {
  it('its compliance rows are the certificates\' count and the digest, unchanged', () => {
    const card = { compliance: { regulatory_certificates: [certificate(['fiat.lane'])], digest: 'sha256:00' } }
    expect(list(card, PLAIN_FORMATTERS).fields.map((f) => [f.label, f.value])).toEqual([['Regulatory certificates', '1'], ['Digest', 'sha256:00']])
  })
})

describe('every locale carries the list\'s new words, none with a raw "ipo" (80-RF)', () => {
  const dir = join(__dirname, '../../i18n/locales')
  const KEYS = ['sections.regulatedBy', 'act.declared', 'act.declaredNoMode', 'act.wholeRegistry', 'act.perSubject', 'act.scope',
    'act.authority', 'act.noAuthority', 'act.frame',
    'act.certificateOne', 'act.certificateMany', 'declaredBy.operator', 'fields.compliance_jurisdiction_profile_name',
    'fields.compliance_jurisdiction_profile_version', 'fields.compliance_jurisdiction_profile_features_denied',
    'fields.compliance_jurisdiction_profile_declared_at', 'fields.compliance_jurisdiction_profile_declared_by',
    'fields.compliance_jurisdiction_profile_profile_hash', 'fields.compliance_regulatory_certificates',
    'fields.compliance_regulators_trust_domain', 'fields.compliance_regulators_regulator', 'fields.compliance_regulators_demonstration',
    'fields.compliance_regulators_console_url']
  const files = readdirSync(dir).filter((f) => f.endsWith('.json'))
  it('nine locales', () => expect(files.length).toBe(9))
  for (const f of files) {
    it(f, () => {
      const rcv = JSON.parse(readFileSync(join(dir, f), 'utf8')).registryCardView || {}
      for (const k of KEYS) {
        const v = k.split('.').reduce((o: any, p) => (o ? o[p] : undefined), rcv)
        expect(typeof v === 'string' && v.trim().length > 0, `${f} registryCardView.${k}`).toBe(true)
        expect(v, `${f} registryCardView.${k}`).not.toMatch(/\bipo\b/i)
      }
    })
  }
})
