/**
 * V0688 87-TC: the provider's door onto a contract held by a registry of another network names that network, once, and only then.
 */
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:partner.example.net:provider', name: 'Provider' } }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { accept: vi.fn(), submitMilestone: vi.fn(), cancel: vi.fn() } }))

import ReplicaContractDoor from './ReplicaContractDoor.vue'

const contract = (extra: Record<string, unknown> = {}) => ({
  id: 'ctr_0123456789abcdef01234567', status: 'offered', replica: true, home_registry: 'https://client.example.org', released_milestones: [], ...extra,
})
const door = (c: Record<string, unknown>) => mount(ReplicaContractDoor, { props: { contract: c }, global: { stubs: { Icon: true } } })

describe('the provider\'s door on a contract held by another network', () => {
  it('names the network that holds it and says how it is paid and ended', () => {
    const w = door(contract({ home_network: 'client.example.org' }))
    const line = w.get('[data-testid="replica-other-network"]')
    expect(line.get('b').text()).toBe('client.example.org')
    expect(line.text()).toContain('The registry that holds it is on another network:')
    expect(line.text()).toContain('Payment comes from that registry\'s escrow against room kept on this registry\'s ledger.')
    expect(line.text()).toContain('The treaty between the two networks decides how the contract ends.')
    expect(w.findAll('[data-testid="replica-other-network"]')).toHaveLength(1)
  })

  it('draws nothing of it for a contract of this network, or when the registry could not name the network', () => {
    expect(door(contract()).find('[data-testid="replica-other-network"]').exists()).toBe(false)
    expect(door(contract({ home_network: null })).find('[data-testid="replica-other-network"]').exists()).toBe(false)
    expect(door(contract({ home_network: '' })).find('[data-testid="replica-other-network"]').exists()).toBe(false)
  })

  it('has the sentence in every language', async () => {
    const fs = await import('node:fs')
    const path = await import('node:path')
    for (const l of ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']) {
      const d = JSON.parse(fs.readFileSync(path.resolve(__dirname, `../../i18n/locales/${l}.json`), 'utf8'))
      expect(d.bridge.replica.otherNetwork, l).toBeTruthy()
      expect(d.bridge.replica.otherNetwork2, l).toBeTruthy()
      expect(d.bridge.work.providerNetwork, l).toBeTruthy()
    }
  })
})
