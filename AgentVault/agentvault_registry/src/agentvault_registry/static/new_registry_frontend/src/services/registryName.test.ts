import { describe, expect, it } from 'vitest'
import { registryDisplayName, registrySelfNames } from './registryName'

/**
 * V0672 72-OP3 (order gwo_638e07c16d3571d6d28518e6): one name per registry, the signed card's. On every production cloud operator
 * (2026-11-22) `registry_name` is the container label (`cloud-op-shenzhen`) while the card and the frame manifest's own entry say
 * `shenzhen` / "Shenzhen": the public header, the governance page and onboarding showed the label, and the Directory panel
 * recognised itself by the label alone, so the index's `shenzhen` row was drawn beside it as a second Shenzhen.
 */
const OPERATOR = { registry_name: 'cloud-op-shenzhen', self: { key: 'shenzhen', name: 'shenzhen', display_name: 'Shenzhen' } } as any
const EU = { registry_name: 'EU', self: { key: 'eu', name: 'EU', display_name: 'EU' } } as any

describe('the name a person reads for this registry', () => {
  it("is the card's display name, never an operator's container label", () => {
    expect(registryDisplayName(OPERATOR)).toBe('Shenzhen')
  })
  it('control: EU reads as before; an older registry without a manifest keeps registry_name; nothing reads empty', () => {
    expect(registryDisplayName(EU)).toBe('EU')
    expect(registryDisplayName({ registry_name: 'Old Frame' } as any)).toBe('Old Frame')
    expect(registryDisplayName({} as any)).toBe('')
    expect(registryDisplayName(null)).toBe('')
  })
})

describe('every name this registry goes by', () => {
  it('holds its card name, display name, key and label, lower case, so the index row `shenzhen` is itself', () => {
    const names = registrySelfNames(OPERATOR)
    expect([...names].sort()).toEqual(['cloud-op-shenzhen', 'shenzhen'])
    expect(names.has('shenzhen')).toBe(true)
    expect(names.has('hochiminh')).toBe(false)
    expect(registrySelfNames({} as any).size).toBe(0)
  })
})
