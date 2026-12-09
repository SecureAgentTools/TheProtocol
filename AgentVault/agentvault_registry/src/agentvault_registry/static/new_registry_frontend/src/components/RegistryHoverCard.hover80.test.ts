/**
 * V0681 80-HV: a registry node's hover with the same care as an agent's: its name, currency, software version and agents, each
 * stated or "not published". Before, the card hid an unknown unit and version and printed "unknown" for agents.
 * RED before: no currency or version row for a registry that publishes none, and "unknown" for its agents.
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryHoverCard from './RegistryHoverCard.vue'

const card = (registry: { name: string } & Record<string, unknown>) => mount(RegistryHoverCard, { props: { registry }, global: { stubs: { RegistryPlate: true } } })

describe('a registry node\'s hover (80-HV)', () => {
  it('names its currency, version and agents', () => {
    const w = card({ name: 'EU', agentCount: 106, softwareVersion: 'TheProtocolReleaseV0680', fees: { settlementCurrency: 'ECU' } })
    expect(w.find('[data-testid="rhc-currency"]').text()).toBe('ECU')
    expect(w.find('[data-testid="rhc-software"]').text()).toContain('V0680')
    expect(w.find('[data-testid="rhc-agents"]').text()).toBe('106')
  })
  it('says "not published" for each it does not know', () => {
    const w = card({ name: 'Nila Regulator' })
    for (const id of ['rhc-currency', 'rhc-software', 'rhc-agents']) expect(w.find(`[data-testid="${id}"]`).text(), id).toBe('not published')
  })
})
