/**
 * V0674 74-FL: #/firms draws a local firm's hosted logo. The registry's public list states the logo as an absolute address on its own
 * origin; the directory card showed the placeholder instead (V0673's console proof, the firms lifecycle's last step).
 * RED on the cut: the card holds the placeholder and no <img>.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({
  listListedOrganizations: vi.fn(), organizations: vi.fn(),
  config: { loaded: true, directoryUrl: '/api/v1/public/directory' },
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listListedOrganizations: h.listListedOrganizations } }))
vi.mock('@/services/api/directory', () => ({ directoryService: { organizations: h.organizations } }))
vi.mock('@/composables/useRegistryConfig', async () => {
  const { computed } = await import('vue')
  return { useRegistryConfig: () => ({ loaded: computed(() => h.config.loaded), directoryUrl: computed(() => h.config.directoryUrl) }) }
})

import OrgDirectory from './OrgDirectory.vue'

const home = { name: 'Sandbox Beta', origin: 'https://sandbox-b.example', console: 'https://sandbox-b.example/ui' }
const base = { description: null, website: null, page: null, member_count: 1, agent_count: 1, settled_work: 0 }

describe("#/firms: a local firm's hosted logo", () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.listListedOrganizations.mockReset(); h.organizations.mockReset()
    h.organizations.mockResolvedValue({ supported: true, total: 0, edges: [] })
  })

  it('is drawn when the registry states it as an absolute address on its own origin, and not when it names another origin', async () => {
    const own = 'https://sandbox-b.example/api/v1/organizations/org-1/logo?v=63ef318d96b5'
    h.listListedOrganizations.mockResolvedValue({ home, total: 2, organizations: [
      { ...base, id: 'org-1', slug: 'mine', name: 'Mine Ltd', logo: own },
      { ...base, id: 'org-2', slug: 'odd', name: 'Odd Ltd', logo: 'https://elsewhere.example/api/v1/organizations/org-2/logo' },
    ] })
    const w = mount(OrgDirectory)
    await flushPromises()
    const cards = w.findAll('[data-testid="org-directory-local"]')
    const mine = cards.find((c) => c.attributes('data-slug') === 'mine')!
    const odd = cards.find((c) => c.attributes('data-slug') === 'odd')!
    expect(mine.find('img').exists(), "the hosted logo is drawn").toBe(true)
    expect(mine.find('img').attributes('src')).toBe(own)
    expect(odd.find('img').exists(), 'an address on another origin is not drawn: the placeholder').toBe(false)
    expect(odd.find('.odir__logo').text()).not.toBe('')
  })
})
