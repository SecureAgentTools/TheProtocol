import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'

/**
 * 79-RZ2 (gwo_7930a8eada5386064656f00c), the review's mutation: IssueCertificate.test.ts mounts with the bundles loaded, so the component's OWN English
 * fallback, t('regulator.problem.subject', '...'), never renders there and could name a sandbox host again unseen. Here the translate function answers
 * every key with its fallback (a bundle that lacks the key), so what renders is the component's own English.
 */
const h = vi.hoisted(() => ({ auth: null as any }))
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({
    t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k),
    tp: (k: string, fb?: unknown, p?: Record<string, unknown>) =>
      (typeof fb === 'string' ? fb.replace(/\{(\w+)\}/g, (_m, n) => String(p?.[n] ?? `{${n}}`)) : k),
  }),
}))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn().mockResolvedValue({ conversations: [] }), requestApproval: vi.fn(), getApproval: vi.fn() } }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))

import type { RegulatorClaim } from '@/services/regulator/regulator'
import IssueCertificate from './IssueCertificate.vue'

const CLAIM: RegulatorClaim = {
  trustDomain: 'rosa.theprotocol.cloud', name: 'Rosa Regulator', authority: 'Rosa Regulator (demonstration, Basel)', jurisdictions: ['CH'], domains: ['financial'],
  bindingDomain: 'rosa.theprotocol.cloud', bindingSha256: 'c'.repeat(64), licenceHash: 'd'.repeat(64), licenceState: 'licensed', licenceExpiresAt: '2027-06-01T00:00:00+00:00', key: null,
  demonstration: true,
}

beforeEach(() => {
  localStorage.clear()
  h.auth = reactive({ activeAgent: { did: 'did:r:1', name: 'Regulator Agent' }, agentToken: 'agent.jwt', token: 'dev.jwt', ensureFreshAgentToken: async () => {} })
})

describe('the component\'s own English names no sandbox frame (79-RZ2)', () => {
  it('a subject that is not a trust domain is answered in the fallback sentence, which names no sandbox host', async () => {
    const w = mount(IssueCertificate, { props: { claim: CLAIM, pollMs: 1 }, global: { stubs: { Icon: true, 'router-link': { template: '<a><slot /></a>' } } } })
    await flushPromises()
    expect(w.find('[data-testid="rg-in-subject"]').attributes('placeholder') ?? '').not.toMatch(/sandbox/i)
    await w.find('[data-testid="rg-in-subject"]').setValue('not a host')
    await w.find('[data-testid="rg-form"]').trigger('submit')
    await flushPromises()
    const li = w.find('[data-testid="rg-problems"] [data-problem="subject"]')
    expect(li.exists()).toBe(true)
    // the fallback itself rendered (not the key), and it names no sandbox host
    expect(li.text()).toContain('trust domain')
    expect(li.text()).not.toMatch(/sandbox/i)
  })
})
