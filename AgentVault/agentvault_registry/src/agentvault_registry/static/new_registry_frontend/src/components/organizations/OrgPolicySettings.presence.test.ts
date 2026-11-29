/**
 * V0674 74-CP: presence for approval cards (`chat_approvals.presence`) on the organization's policy form. The registry's floor
 * (CHAT_APPROVAL_PRESENCE, reported as `registry.approval_presence`) greys out the values below it, because an organization asks for more
 * presence than the registry, never less; and the form never writes the key unless someone set it: it is the owner's, so an admin saving
 * another field must not send it (the server refuses a change of it by anyone but the owner).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ getOrgSettings: vi.fn(), updateOrgSettings: vi.fn() }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: { getOrgSettings: h.getOrgSettings, updateOrgSettings: h.updateOrgSettings },
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))

import OrgPolicySettings from './OrgPolicySettings.vue'

const catalog = [
  { key: 'chat_approvals.presence', type: 'enum', values: ['', 'off', 'production', 'all'], label: 'Presence for approval cards', tighten_only: true },
  { key: 'contract_offer_ttl_days', type: 'number', label: 'Contract offer expiry (days)', min: 1, max: 366 },
]

async function form(settings: Record<string, unknown>, floor = 'production') {
  h.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings, catalog,
                                       registry: { liability_mode: 'off', presence_threshold_avt: 0, approval_presence: floor } })
  const w = mount(OrgPolicySettings, { props: { orgId: 'org-1', canEdit: true }, global: { stubs: { Icon: true } } })
  await flushPromises()
  return w
}

beforeEach(() => {
  h.getOrgSettings.mockReset()
  h.updateOrgSettings.mockReset()
  h.updateOrgSettings.mockImplementation(async (_id: string, patch: Record<string, unknown>) => ({ org_id: 'org-1', settings: patch }))
})

describe('presence for approval cards on the policy form', () => {
  it('greys out a value below the registry floor and offers the stricter ones', async () => {
    const w = await form({})
    const opt = (v: string) => w.find(`#pol-chat_approvals\\.presence option[value="${v}"]`)
    expect(opt('off').attributes('disabled')).toBeDefined()                       // red before: offered
    expect(opt('production').attributes('disabled')).toBeUndefined()
    expect(opt('all').attributes('disabled')).toBeUndefined()
  })

  it('saving another field never writes presence the organization did not set', async () => {
    const w = await form({ contract_offer_ttl_days: 30 })
    await w.find('#pol-contract_offer_ttl_days').setValue('45')
    await w.find('.pol-btn').trigger('click')
    await flushPromises()
    const [, patch] = h.updateOrgSettings.mock.calls[0]
    expect(patch.contract_offer_ttl_days).toBe(45)
    expect('chat_approvals' in patch, 'the registry floor is not seeded into the patch').toBe(false)
  })
})
