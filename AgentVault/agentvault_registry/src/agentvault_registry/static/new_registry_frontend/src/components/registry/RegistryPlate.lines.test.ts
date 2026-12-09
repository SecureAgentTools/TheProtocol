/**
 * V0680 80-MP (the Commander's modal screenshots, work room 2026-11-29 09:02Z): the header's "Regulated by" drew one line per verified
 * certificate, so ASIA, which holds two certificates from Rosa, read "Regulated by Rosa Regulator" twice. Now one line per regulator:
 * its scopes once each, DEMONSTRATION when any of its certificates is one, the end as the last of its certificates' ends, and how many
 * certificates the line stands for in its title. The per-certificate detail stays in the modal's Regulated by section.
 * RED on 8f69472ed (v0679/cut): two lines for one regulator, and no regulatorLines.
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryPlate from './RegistryPlate.vue'
import { regulatorLines, type RegulatedPlate } from '@/services/registryCard/plate'

const ROSA: RegulatedPlate = { kind: 'regulated', authority: 'Rosa Regulator (demonstration, Basel)', regulator: 'Rosa Regulator', regulatorTrustDomain: 'rosa.theprotocol.cloud',
  jurisdiction: 'CH', domain: 'financial', expiresAt: '2099-12-28T21:19:23+00:00', demonstration: true }
// ASIA's second certificate from Rosa (registry.operation), ending earlier the same day
const ROSA_2: RegulatedPlate = { ...ROSA, regulatorTrustDomain: 'Rosa.TheProtocol.Cloud', expiresAt: '2099-12-28T20:54:39+00:00' }
const FINMA: RegulatedPlate = { kind: 'regulated', authority: 'Sample Authority', regulator: 'S', regulatorTrustDomain: 'finma.example',
  jurisdiction: 'CH', domain: 'payments', expiresAt: '2099-02-01T00:00:00+00:00', demonstration: false }

describe('one header line per regulator', () => {
  it('two certificates from one regulator are one line: its scope once, DEMONSTRATION once, the later end, two certificates', () => {
    const lines = regulatorLines([ROSA, ROSA_2])
    expect(lines).toHaveLength(1)
    expect(lines[0]).toMatchObject({ authority: ROSA.authority, regulatorTrustDomain: 'rosa.theprotocol.cloud', scopes: ['CH · financial'],
                                     expiresAt: ROSA.expiresAt, demonstration: true, certificates: 2 })
    const w = mount(RegistryPlate, { props: { plates: [ROSA, ROSA_2] } })
    const drawn = w.findAll('[data-testid="rpl-regulated"]')
    expect(drawn).toHaveLength(1)
    expect(drawn[0].text().match(/Rosa Regulator/g)).toHaveLength(1)
    expect(drawn[0].findAll('[data-testid="rpl-demo"]')).toHaveLength(1)
    expect(drawn[0].attributes('data-certificates')).toBe('2')
    expect(drawn[0].attributes('title')).toMatch(/2 certificates/)
  })

  it('two regulators are two lines, in the order their certificates came; their scopes are listed once each', () => {
    const lines = regulatorLines([FINMA, ROSA, { ...FINMA, domain: 'financial' }, ROSA_2])
    expect(lines.map((l) => [l.regulatorTrustDomain, l.scopes, l.certificates, l.demonstration])).toEqual([
      ['finma.example', ['CH · payments', 'CH · financial'], 2, false],
      ['rosa.theprotocol.cloud', ['CH · financial'], 2, true],
    ])
    const w = mount(RegistryPlate, { props: { plates: [FINMA, ROSA, { ...FINMA, domain: 'financial' }, ROSA_2] } })
    const drawn = w.findAll('[data-testid="rpl-regulated"]')
    expect(drawn).toHaveLength(2)
    expect(drawn[0].text()).toContain('CH · payments, CH · financial')
    expect(drawn[1].find('[data-testid="rpl-demo"]').exists()).toBe(true)
    expect(drawn[0].find('[data-testid="rpl-demo"]').exists(), 'a real authority is never marked').toBe(false)
  })

  it('a single certificate reads as before, and a line without an end says no end', () => {
    const w = mount(RegistryPlate, { props: { plates: [FINMA] } })
    const drawn = w.find('[data-testid="rpl-regulated"]')
    expect(drawn.attributes('data-certificates')).toBe('1')
    expect(drawn.attributes('title')).toBeUndefined()
    expect(regulatorLines([{ ...FINMA, expiresAt: null }])[0].expiresAt).toBeNull()
    expect(regulatorLines([]).length).toBe(0)
  })
})
