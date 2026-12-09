import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0680 80-RC: a profile stored before V0680 declares the launch act under its earlier id, exchange.ipo. The registry names the alias
 * (`action_aliases` beside the authorizations), and the page shows and saves the act under its current id, exchange.launch, with the act's
 * default scope; an operator never reads the earlier id here. A registry that sends no aliases (older) is shown as it stores it.
 */
const svc = vi.hoisted(() => ({ getProfile: vi.fn(), listAuthorizations: vi.fn(), listAttestationCandidates: vi.fn() }))
vi.mock('@/services/api/jurisdictionAdmin', () => ({ jurisdictionAdminService: svc }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: {} }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { getCredentials: () => null, getAllCredentials: () => ({}) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ agentToken: null, activeAgent: null, availableAgents: [] }) }))

import AdminJurisdiction from './AdminJurisdiction.vue'

const opts = { global: { stubs: { Icon: true } } }
const STORED = { declared: true, mode: 'shadow', features_denied: [], profile_hash: 'sha256:' + '0'.repeat(64),
  profile: { name: 'p', version: 3, features: {}, requires_authorization: { 'exchange.ipo': { authority: 'Example Authority', mode: 'enforce' } } } }
const ACTIONS = ['exchange.listing', 'exchange.launch', 'fiat.lane', 'registry.operation']

describe('a profile stored under the launch act\'s earlier id', () => {
  beforeEach(() => {
    for (const f of Object.values(svc)) f.mockReset()
    svc.listAttestationCandidates.mockResolvedValue([])
    svc.getProfile.mockResolvedValue(STORED)
  })

  it('is shown under exchange.launch, with the act\'s default scope', async () => {
    svc.listAuthorizations.mockResolvedValue({ authorizations: [], actions: ACTIONS, display_only_actions: ['registry.operation'],
      action_aliases: { 'exchange.ipo': 'exchange.launch' } })
    const w = mount(AdminJurisdiction, opts)
    await flushPromises()
    const row = w.find('[data-testid="juri-entry-exchange.launch"]')
    expect(row.exists()).toBe(true)
    expect(w.find('[data-testid="juri-entry-exchange.ipo"]').exists()).toBe(false)
    expect((row.find('select').element as HTMLSelectElement).value).toBe('per_subject')
    expect(w.text()).not.toMatch(/exchange\.ipo/)
    w.unmount()
  })

  it('a registry that names no alias is shown as it stores the profile', async () => {
    svc.listAuthorizations.mockResolvedValue({ authorizations: [], actions: ACTIONS, display_only_actions: [] })
    const w = mount(AdminJurisdiction, opts)
    await flushPromises()
    expect(w.find('[data-testid="juri-entry-exchange.ipo"]').exists()).toBe(true)
    w.unmount()
  })
})
