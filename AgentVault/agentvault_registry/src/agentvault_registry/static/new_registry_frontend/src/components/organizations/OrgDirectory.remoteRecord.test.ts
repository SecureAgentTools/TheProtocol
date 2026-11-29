/**
 * V0674 74-X5: a firm of another registry in the directory beside the open books shows the record the index carries of it as its HOME states it: the
 * work its agents did and posted as themselves, on its own line apart from the firm's count, and, where its home does not state it, "not stated", never
 * a zero. (The firm's own work, "As the firm", is the one count the index always carried.)
 * RED on 8cd852d30 (origin/v0673/cut): a remote card shows no line about its agents, whatever its home states.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({
  listListedOrganizations: vi.fn(), organizations: vi.fn(),
  config: { loaded: true, directoryUrl: '/api/v1/public/directory' },
}))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: { listListedOrganizations: h.listListedOrganizations },
}))
vi.mock('@/services/api/directory', () => ({ directoryService: { organizations: h.organizations } }))
vi.mock('@/composables/useRegistryConfig', async () => {
  const { computed } = await import('vue')
  return { useRegistryConfig: () => ({ loaded: computed(() => h.config.loaded), directoryUrl: computed(() => h.config.directoryUrl) }) }
})

import OrgDirectory from './OrgDirectory.vue'

const home = { name: 'EU', origin: 'https://eu.example', console: 'https://eu.example/ui' }
const asia = { name: 'ASIA', origin: 'https://asia.example', console: 'https://asia.example/ui' }
const remote = (over: Record<string, unknown>) => ({ id: 'org-9', slug: 'tokyo-labs', name: 'Tokyo Labs', description: null, website: null, page: null, logo: null,
  memberCount: 1, agentCount: 2, settledWork: 4, source: 'ASIA', home: asia, ...over })

async function directory(edges: any[]) {
  h.listListedOrganizations.mockResolvedValue({ home, total: 0, organizations: [] })
  h.organizations.mockResolvedValue({ supported: true, total: edges.length, edges })
  const w = mount(OrgDirectory)
  await flushPromises()
  return w.find('[data-testid="org-directory-fed"]')
}

describe("the directory: a remote firm's record by its agents, as its home states it", () => {
  beforeEach(() => { setActivePinia(createPinia()); h.listListedOrganizations.mockReset(); h.organizations.mockReset() })

  it('shows its agents\' work on a line of its own, apart from the firm\'s count', async () => {
    const fed = await directory([remote({ memberWork: { jobs: 9, commissioned: 4 }, openBooks: true })])
    const line = fed.find('[data-testid="org-directory-member-work"]')
    expect(line.exists()).toBe(true)
    expect(line.text()).toMatch(/By its agents\s*9\s*4/)
    expect(fed.find('[data-testid="org-directory-settled"]').text()).toMatch(/As the firm\s*4/)
    expect(fed.find('[data-testid="org-directory-member-unstated"]').exists()).toBe(false)
  })

  it('a home that does not state it reads "not stated", on its own testid, and never a zero', async () => {
    const fed = await directory([remote({})])
    expect(fed.find('[data-testid="org-directory-member-work"]').exists()).toBe(false)
    expect(fed.find('[data-testid="org-directory-member-unstated"]').text()).toMatch(/By its agents\s*not stated/i)
  })

  it('an honest zero is the card\'s existing rule: no row (it says nothing where there is nothing), and it is not "not stated"', async () => {
    const fed = await directory([remote({ memberWork: { jobs: 0, commissioned: 0 } })])
    expect(fed.find('[data-testid="org-directory-member-work"]').exists()).toBe(false)
    expect(fed.find('[data-testid="org-directory-member-unstated"]').exists()).toBe(false)
  })
})
