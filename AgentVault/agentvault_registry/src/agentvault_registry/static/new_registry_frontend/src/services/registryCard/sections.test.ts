// V0677 77-KC: the card as sections is complete by construction (DESIGN_2026-11-25_REGISTRY_CARD.md, What proves each part done).
import { describe, it, expect } from 'vitest'
import { cardLeaves, cardSections, fieldOrigin, SECTION_DEFS } from './sections'
import card06 from './__fixtures__/card_v06.json'
import card07 from './__fixtures__/card_v07_double.json'

function rendered(card: unknown): string[] {
  const s = cardSections(card)
  // V0681 80-RF: a declared act's row shows its fields (covers)
  return [...s.sections.flatMap(x => x.fields.flatMap(f => f.covers ?? [f.path])), ...s.other.map(f => f.path)]
}

const withUnknown = {
  ...card06,
  a_block_from_a_newer_release: { first: 1, nested: { deeper: 'x' } },
  identity: { ...(card06 as any).identity, a_new_identity_field: 'y' },
  empty_list: [],
  empty_object: {},
  list_of_objects: [{ a: 1 }, { b: 2 }, {}],
}

describe('every leaf of any card is rendered exactly once', () => {
  for (const [name, card] of [['0.6', card06], ['0.7 double', card07], ['unknown fields', withUnknown]] as const) {
    it(name, () => {
      const leaves = cardLeaves(card).map(([p]) => p).sort()
      const shown = rendered(card).sort()
      expect(shown).toEqual(leaves)
      expect(new Set(shown).size).toBe(shown.length)
      expect(cardSections(card).leafCount).toBe(leaves.length)
    })
  }
})

describe('what no section knows lands under Other fields, a field of a known block in its section', () => {
  it('a new top-level block and odd shapes go to Other fields', () => {
    const other = cardSections(withUnknown).other.map(f => f.path)
    expect(other).toEqual(expect.arrayContaining([
      'a_block_from_a_newer_release.first', 'a_block_from_a_newer_release.nested.deeper',
      'empty_list', 'empty_object', 'list_of_objects[0].a', 'list_of_objects[1].b', 'list_of_objects[2]']))
  })
  it('a new field inside identity stays in Identity', () => {
    const id = cardSections(withUnknown).sections.find(s => s.key === 'identity')!
    expect(id.fields.map(f => f.path)).toContain('identity.a_new_identity_field')
  })
  it('a known card has nothing under Other fields', () => {
    expect(cardSections(card06).other).toEqual([])
    expect(cardSections(card07).other).toEqual([])
  })
})

describe('the sections, their order and fold state follow the design', () => {
  it('identity, operator, regulated by, money and federation open; the rest folded', () => {
    const open = SECTION_DEFS.filter(d => d.open).map(d => d.key)
    expect(open).toEqual(['identity', 'operator', 'regulatedBy', 'money', 'federation'])
  })
  // K1 and K5 as built (services/registry_card_posture.POSTURE_KEYS at v0677/teg-states-gates eb089336f), in their order
  const POSTURE_KEYS = ['environment', 'is_federated_operator', 'governance_weight_mode', 'governance_presence_mode', 'commons_enabled',
    'federation_ballot_mode', 'liability_mode', 'code_distributions_enabled', 'regulator_role_enabled', 'audit_grants_enabled',
    'compliance_packs_mode', 'ledger_gate_mode', 'ledger_gate_inert', 'partner_rule_mode']
  it('the 0.7 card shows its posture (K1\'s and K5\'s keys, each with a label of its own) and its environment', () => {
    expect(Object.keys((card07 as any).posture)).toEqual(POSTURE_KEYS)
    const s = cardSections(card07)
    const posture = s.sections.find(x => x.key === 'posture')!
    expect(posture.open).toBe(false)
    expect(posture.fields.map(f => f.path)).toEqual(POSTURE_KEYS.map(k => `posture.${k}`))
    for (const f of posture.fields) expect(f.label).not.toBe(f.path.split('.').pop())
    expect(s.sections.find(x => x.key === 'identity')!.fields.map(f => f.path)).toContain('identity.environment')
  })
  it('the 0.7 card\'s auditor block sits with the supply check; its licence leftovers are gone; its agent count shows', () => {
    const s = cardSections(card07)
    const money = s.sections.find(x => x.key === 'money')!.fields.map(f => f.path)
    expect(money).toEqual(expect.arrayContaining(['auditor.url', 'auditor.frame', 'auditor.last_status', 'auditor.last_verdict_at']))
    const all = s.sections.flatMap(x => x.fields.map(f => f.path))
    expect(all).not.toContain('federation.license_id')
    expect(all).toContain('stats.agent_count')
    expect(all).toEqual(expect.arrayContaining(['links.terms_of_service', 'links.privacy_policy', 'commitments.data_residency']))
  })
  it('a posture key a later registry adds still shows, under Other fields', () => {
    const s = cardSections({ ...card07, posture: { ...(card07 as any).posture, some_later_mode: 'on' } })
    expect(s.sections.find(x => x.key === 'posture')!.fields.map(f => f.path)).toContain('posture.some_later_mode')
    expect(cardSections({ ...card07, some_later_block: { x: 1 } }).other.map(f => f.path)).toEqual(['some_later_block.x'])
  })
  it('the versions are the card\'s own', () => {
    expect(cardSections(card06).cardVersion).toBe('0.6')
    expect(cardSections(card07).cardVersion).toBe('0.7')
    expect(cardSections({}).cardVersion).toBeNull()
  })
})

describe('each field names its origin', () => {
  it('typed by the operator, derived, or signature', () => {
    expect(fieldOrigin('identity.display_name')).toBe('operator')
    expect(fieldOrigin('operator.bio')).toBe('operator')
    expect(fieldOrigin('links.docs')).toBe('operator')
    expect(fieldOrigin('identity.software_version')).toBe('derived')
    expect(fieldOrigin('fees.intra_registry.base_rate_percent')).toBe('derived')
    expect(fieldOrigin('signature.value')).toBe('signature')
  })
})

describe('values are formatted, never invented', () => {
  it('a missing value reads as a dash, a boolean as yes or no, a long value is shortened with its full text kept', () => {
    const s = cardSections({ identity: { a: null, b: true, c: 'x'.repeat(200) } })
    const f = Object.fromEntries(s.sections[0].fields.map(x => [x.path, x]))
    expect(f['identity.a'].value).toBe('—')
    expect(f['identity.b'].value).toBe('Yes')
    expect(f['identity.c'].value.length).toBeLessThan(80)
    expect(f['identity.c'].full).toBe('x'.repeat(200))
  })
})
