/**
 * 90-KL: the other places that print a permission's name as a text of its own: the decision queue (the announced action, the card
 * a person approves with, the lines behind it), the STOP pane's scope and the agent's Access panel. Each says translate="no", and
 * the console suite's check for raw translation keys skips what is so marked, in attributes as in texts.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref } from 'vue'

const later = () => new Date(Date.now() + 600_000).toISOString()
const h = vi.hoisted(() => ({
  liability: {} as Record<string, ReturnType<typeof vi.fn>>,
  authz: { catalog: vi.fn(), get: vi.fn(), denials: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
  deleg: { listGrants: vi.fn(), listCapabilities: vi.fn(), listXreg: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
}))
vi.mock('@/services/api/liability', () => ({ liabilityApi: new Proxy({}, { get: (_t, k: string) => (h.liability[k] ??= vi.fn(async () => ({}))) }) }))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: h.authz }))
vi.mock('@/services/api/agentDelegation', () => ({ agentDelegationApi: h.deleg }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => ({ data: [] })), delete: vi.fn() } }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useActingContext', () => ({ useActingContext: () => ({ actingAgent: ref(null) }) }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({
    posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => false),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}),
  }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: false, platformAvailable: ref(false), register: vi.fn(), sign: vi.fn() }),
}))
vi.mock('../../../e2e/suite/support/ui', () => ({ pinia: () => undefined }))

import DecisionQueue from './DecisionQueue.vue'
import PaneStop from './PaneStop.vue'
import AgentAccessPanel from '@/components/agent/AgentAccessPanel.vue'
import { useAuthStore } from '@/stores/auth'
import { rawKeys } from '../../../e2e/suite/support/pages'

const NAMES = ['contracts.engage', 'a2a.pay', 'teg.transfer']

/** Every text that is one of the names (or names joined by commas), and whether it sits under translate="no". */
function namesShown(root: Element): [string, boolean][] {
  const out: [string, boolean][] = []
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = (n.textContent || '').trim()
    if (t && t.split(/, | · /).every((part) => NAMES.includes(part))) out.push([t, !!n.parentElement?.closest('[translate="no"]')])
  }
  return out
}

describe('the names of permissions outside the Cockpit Card', () => {
  beforeEach(() => { setActivePinia(createPinia()) })

  it('the decision queue marks the announced action, the card and the line behind it', async () => {
    const ask = (id: string, action_type: string) => ({ id, mandate_id: 'm-1', action_type, action_ref: id, facts: {}, challenge_hash: 'ab',
      created_at: new Date().toISOString(), expires_at: later(), facts_digest: 'd', posture: 'standard' })
    h.liability.pendingChallenges = vi.fn(async () => ({ challenges: [ask('ch-1', 'contracts.engage'), ask('ch-2', 'a2a.pay')] }))
    h.liability.pendingIntents = vi.fn(async () => ({ available: true,
      items: [{ id: 'i-1', agent_did: 'did:theprotocol:a9', action_type: 'teg.transfer', action_ref: 'r-9', expires_at: later() }] }))
    h.liability.receipts = vi.fn(async () => ({ receipts: [], count: 0 }))
    const w = mount(DecisionQueue, { global: { stubs: { Icon: true, AgentLink: true } } })
    await flushPromises()
    const shown = namesShown(w.element as Element)
    expect(shown.map(([t]) => t).sort(), 'the announced action, the card and the line behind it').toEqual(['a2a.pay', 'contracts.engage', 'teg.transfer'])
    expect(shown.filter(([, marked]) => !marked)).toEqual([])
    w.unmount()
  })

  it('the STOP pane marks a mandate\'s scope, its text and its title', async () => {
    h.liability.myMandates = vi.fn(async () => ({
      mandates: [{ id: 'mandate-0001', agent_did: 'did:theprotocol:a1', status: 'signed', scope: ['contracts.engage', 'a2a.pay'], tier: 'standard' }] }))
    h.liability.getCeiling = vi.fn(async () => ({ ceiling: null }))
    const w = mount(PaneStop, { global: { stubs: { AgentLink: true } } })
    await flushPromises()
    const span = w.find('[data-testid="ckd-stop-scope"]')
    expect(span.text()).toBe('contracts.engage · a2a.pay')
    expect(!!span.element.closest('[translate="no"]')).toBe(true)
    w.unmount()
  })

  it('the Access panel marks what a grant, a permit and a delegation to another registry carry', async () => {
    h.authz.catalog.mockResolvedValue({ assignable_roles: [], mode: 'enforce', all_permissions: [] })
    h.authz.get.mockResolvedValue({ mode: 'enforce', roles: [], effective_permissions: [], role_grants: [], delegate_enabled: true,
      spend_policy: null })
    h.authz.denials.mockResolvedValue({ denials: [], summary: [] })
    h.deleg.listGrants.mockResolvedValue({ grants: [{ id: 1, principal: 'dev:12', permissions: ['contracts.engage'], may_redelegate: false,
      revoked: false }] })
    h.deleg.listCapabilities.mockResolvedValue({ mode: 'enforce', tokens: [{ id: 7, role: 'holder', depth: 0, status: 'active',
      permissions: ['a2a.pay', 'teg.transfer'], budget_remaining: null }] })
    h.deleg.listXreg.mockResolvedValue({ issuer_did: 'did:theprotocol:a1', delegations: [{ credential_id: 'c1',
      delegate_did: 'did:theprotocol:farfaraway0000beef', delegate_registry: 'https://sandbox-a.theprotocol.cloud',
      permissions: ['teg.transfer'], state: 'active', expires_at: null }] })
    const auth = useAuthStore() as any
    auth.activeAgent = { did: 'did:theprotocol:a1' }
    auth.agentToken = 'agent-token'
    const w = mount(AgentAccessPanel, { props: { agentDid: 'did:theprotocol:a1', mode: 'owner' }, global: { stubs: { AgentLineageTree: true } } })
    await flushPromises()
    const shown = namesShown(w.element as Element)
    expect(shown.map(([t]) => t).sort(), 'one line each').toEqual(['a2a.pay, teg.transfer', 'contracts.engage', 'teg.transfer'])
    expect(shown.filter(([, marked]) => !marked)).toEqual([])
    w.unmount()
  })

  it('the suite\'s check for raw keys skips a marked title as it skips a marked text', async () => {
    // three values that look like keys of the bundle: one marked on the element, one marked around it, one not marked
    document.body.innerHTML = '<span translate="no" title="contracts.engage">x</span><div translate="no"><span aria-label="cockpit.decide">y</span></div>'
      + '<span title="agentAccess.perms">z</span>'
    const page = { evaluate: async (fn: (arg: unknown) => unknown, arg: unknown) => fn(arg) }
    expect(await rawKeys(page as never)).toEqual(['title=agentAccess.perms'])
    document.body.innerHTML = ''
  })
})
