/**
 * V0677 77-RW: a regulated act is shown in words, with its API id on hover; the ids stay as they are in every certificate and
 * call. Our venue is AGORA and a first sale there is a launch, so no screen reads the raw ids exchange.listing, exchange.ipo or
 * fiat.lane where a certificate's acts are listed.
 */
import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { REGULATED_ACT_WORDS, regulatedActWords } from './permissionLabel'
import { REG_ACTIONS } from './regulator/issueFlow'

vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn().mockResolvedValue({ conversations: [] }), requestApproval: vi.fn(), getApproval: vi.fn() } }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null, token: 't' }) }))

import IssueCertificate from '@/components/regulator/IssueCertificate.vue'

describe('regulated acts in words (77-RW)', () => {
  it('names each act of the registry\'s closed vocabulary, and no other', () => {
    expect(Object.keys(REGULATED_ACT_WORDS).sort()).toEqual([...REG_ACTIONS].sort())
    expect(regulatedActWords('exchange.listing')?.[1]).toBe('AGORA listing')
    expect(regulatedActWords('exchange.launch')?.[1]).toBe('AGORA launch')
    expect(regulatedActWords('exchange.ipo')?.[1]).toBe('AGORA launch')        // V0680 80-RC: a certificate signed before V0680 names it so
    expect(regulatedActWords('fiat.lane')?.[1]).toBe('the purchase lane')
    expect(regulatedActWords('registry.operation')?.[1]).toBe("the registry's own operation")
    expect(regulatedActWords('stock_exchange')).toBeUndefined()
    expect(regulatedActWords('constructor')).toBeUndefined()
  })

  it('the issue form offers every act in words, each with its id on hover and as the value the facts carry', async () => {
    const claim = { trustDomain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', authority: 'A', jurisdictions: ['DE'], domains: ['financial'],
      bindingDomain: 'a.example', bindingSha256: 'c'.repeat(64), licenceHash: 'd'.repeat(64), licenceState: 'licensed', licenceExpiresAt: '2027-06-01T00:00:00+00:00', key: null, demonstration: false }
    const w = mount(IssueCertificate, { props: { claim: claim as any, pollMs: 1 }, global: { stubs: { Icon: true, 'router-link': { template: '<a><slot /></a>' } } } })
    await flushPromises()
    const set = w.find('[data-testid="rg-in-actions"]')
    const labels = set.findAll('label')
    expect(labels.map((l) => l.text())).toEqual(['AGORA listing', 'AGORA launch', 'the purchase lane', "the registry's own operation", 'currency exchange',
      'transfers to another registry'])
    expect(labels.map((l) => l.attributes('title'))).toEqual(REG_ACTIONS.map((a) => `${a}: its name in the API`))
    expect(set.findAll('input').map((i) => (i.element as HTMLInputElement).value)).toEqual([...REG_ACTIONS])
    expect(set.text()).not.toMatch(/exchange\.listing|exchange\.launch|exchange\.ipo|fiat\.lane|registry\.operation|\bIPO\b/i)
  })
})
