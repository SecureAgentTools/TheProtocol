import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'

/**
 * V0672 72-OP3 (order gwo_638e07c16d3571d6d28518e6): the public header names the registry by its signed card's display name. On every
 * production cloud operator (2026-11-22) it read the container label, `cloud-op-shenzhen`, while the card says "Shenzhen".
 * Control: EU reads "EU" as before. BASE (V0672's cut): the operator's header reads cloud-op-shenzhen.
 */
const h = vi.hoisted(() => ({ config: null as any }))
vi.mock('@/composables/useRegistryConfig', () => ({ useRegistryConfig: () => ({ config: ref(h.config), load: async () => h.config }) }))
vi.mock('@/views/Discovery.vue', () => ({ default: { name: 'Discovery', render: () => null } }))

import PublicExplore from './PublicExplore.vue'

const nameIn = async (config: any) => {
  h.config = config
  const w = mount(PublicExplore, { global: { stubs: { Icon: true, RouterLink: true } } })
  await flushPromises()
  const text = w.find('.pub-name').text()
  w.unmount()
  return text
}

describe('the public header', () => {
  it("names an operator by its card's display name, never its container label", async () => {
    expect(await nameIn({ registry_name: 'cloud-op-shenzhen', self: { key: 'shenzhen', name: 'shenzhen', display_name: 'Shenzhen' } })).toBe('Shenzhen')
  })
  it('control: EU, and a registry without a manifest, read as before', async () => {
    expect(await nameIn({ registry_name: 'EU', self: { key: 'eu', name: 'EU', display_name: 'EU' } })).toBe('EU')
    expect(await nameIn({ registry_name: 'Old Frame' })).toBe('Old Frame')
  })
})
