/**
 * V0669 T17 (order gwo_7a9ef3e3): the organization's console shows the agent door. RED before: none of these was drawn.
 *  1. the Agents tab (AgentAuthorityPanel): which agents hold the guild.post_for_org grant, and each one's own procurement limit per order, owners editing it;
 *  2. the orders list (OrgWorkOrders): the commissioner and a payout held for an administrator;
 *  3. the Settings tab (OrgPolicySettings): the day budget beside what the last 24 hours committed.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({
  org: {
    getOrgAuthzCatalog: vi.fn(), getOrgAuthorityGrants: vi.fn(), getOrgSettings: vi.fn(), updateOrgSettings: vi.fn(), listOrgWorkOrders: vi.fn(),
    setProcurementLimit: vi.fn(), removeProcurementLimit: vi.fn(),
  } as Record<string, ReturnType<typeof vi.fn>>,
  guild: { detail: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: h.org }))
vi.mock('@/services/api/agentDelegation', () => ({ agentDelegationApi: {} }))
vi.mock('@/services/api/guild', () => ({ guildApi: h.guild }))

import AgentAuthorityPanel from './AgentAuthorityPanel.vue'
import OrgWorkOrders from './OrgWorkOrders.vue'
import OrgPolicySettings from './OrgPolicySettings.vue'

const A1 = 'did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-000000000001'
const A2 = 'did:theprotocol:eu.theprotocol.cloud:bbbbbbbb-0000-4000-8000-000000000002'
const agents = [{ did: A1, name: 'Release steward' }, { did: A2, name: 'Ledger clerk' }]
/**
 * V0670 70-C2: the server's map, as the per-entry routes change it (one entry per save, no other touched); `held` is what the server holds now.
 */
function entryServer(held: Record<string, string>) {
  const answer = () => ({ settings: { procurement_limit_default: '20', procurement_limits: { ...held } } })
  h.org.setProcurementLimit.mockImplementation(async (_id: string, key: string, amount: string) => { held[key] = amount; return answer() })
  h.org.removeProcurementLimit.mockImplementation(async (_id: string, key: string) => { delete held[key]; return answer() })
  return held
}

const grants = [
  { grant_id: 1, agent_did: A1, agent_name: 'Release steward', permissions: ['guild.post_for_org', 'teg.transfer_xreg'], expires_at: null, granted_by_dev_id: 1, org_linked: true },
  { grant_id: 2, agent_did: A2, agent_name: 'Ledger clerk', permissions: ['spend.small'], expires_at: null, granted_by_dev_id: 1, org_linked: true },
]

describe('the Agents tab: the commissioning grant and the per-agent limit', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.org.getOrgAuthzCatalog.mockResolvedValue({ roles: [], never_included: [] })
    h.org.getOrgAuthorityGrants.mockResolvedValue({ org_id: 'org-1', org_slug: 'acme', grants })
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_default: '20', procurement_limits: { '7': '3', [A1]: '5' } }, catalog: [] })
    h.org.updateOrgSettings.mockReset()
    entryServer({ '7': '3', [A1]: '5' })
  })

  it('marks the agent that holds the grant and not the one that does not', async () => {
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    expect(w.find(`[data-testid="ap-commission-${A1}"]`).exists()).toBe(true)
    expect(w.find(`[data-testid="ap-commission-${A2}"]`).exists()).toBe(false)
    expect(w.get(`[data-testid="ap-commission-${A1}"]`).text().toLowerCase()).toContain('commission')
  })

  it("shows each agent's own limit per order: its entry, else the default", async () => {
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    expect(w.get(`[data-testid="ap-limit-${A1}"]`).text()).toContain('5')
    expect(w.get(`[data-testid="ap-limit-${A2}"]`).text()).toContain('20')
  })

  it("an owner edits it: ONE entry is saved, never the whole map (V0670 70-C2), and an empty draft removes it", async () => {
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    await w.get(`[data-testid="ap-limit-edit-${A2}"]`).trigger('click')
    await w.get('[data-testid="ap-limit-input"]').setValue('8')
    await w.get('[data-testid="ap-limit-save"]').trigger('click')
    await flushPromises()
    expect(h.org.setProcurementLimit).toHaveBeenCalledWith('org-1', A2, '8')
    expect(w.get(`[data-testid="ap-limit-${A2}"]`).text()).toContain('8')
    await w.get(`[data-testid="ap-limit-edit-${A1}"]`).trigger('click')
    await w.get('[data-testid="ap-limit-input"]').setValue('')
    await w.get('[data-testid="ap-limit-save"]').trigger('click')
    await flushPromises()
    expect(h.org.removeProcurementLimit).toHaveBeenCalledWith('org-1', A1)
    expect(h.org.updateOrgSettings).not.toHaveBeenCalled()
    expect(w.get(`[data-testid="ap-limit-${A1}"]`).text()).toContain('20')          // the default binds it again
  })

  it('a viewer who cannot edit sees the limit and no editor', async () => {
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: false } })
    await flushPromises()
    expect(w.find(`[data-testid="ap-limit-${A1}"]`).exists()).toBe(true)
    expect(w.find(`[data-testid="ap-limit-edit-${A1}"]`).exists()).toBe(false)
  })

  it('a refused save says so and keeps the editor open', async () => {
    h.org.setProcurementLimit.mockRejectedValue(new Error('procurement_limits key is not one of this organization\'s agents'))
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    await w.get(`[data-testid="ap-limit-edit-${A2}"]`).trigger('click')
    await w.get('[data-testid="ap-limit-input"]').setValue('8')
    await w.get('[data-testid="ap-limit-save"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="ap-limit-error"]').text()).toContain('not one of this organization')
    expect(w.find('[data-testid="ap-limit-input"]').exists()).toBe(true)
  })
})

describe('the Agents tab after the review: one copy of the map, a failed read said, the chip worded for what it knows', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.org.getOrgAuthzCatalog.mockResolvedValue({ roles: [], never_included: [] })
    h.org.getOrgAuthorityGrants.mockResolvedValue({ org_id: 'org-1', grants })
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_default: '20', procurement_limits: { '7': '3', [A1]: '5' } }, catalog: [] })
    h.org.updateOrgSettings.mockReset()
    entryServer({ '7': '3', [A1]: '5' })
  })

  it("a save keeps a member's cap set in the Members tab after this panel mounted: it writes its own entry only", async () => {
    const server = entryServer({ '7': '3', [A1]: '5' })
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    server['9'] = '4'                                 // the Members tab saved member 9's cap after this panel read the settings
    await w.get(`[data-testid="ap-limit-edit-${A2}"]`).trigger('click')
    await w.get('[data-testid="ap-limit-input"]').setValue('8')
    await w.get('[data-testid="ap-limit-save"]').trigger('click')
    await flushPromises()
    expect(h.org.setProcurementLimit).toHaveBeenCalledWith('org-1', A2, '8')
    expect(h.org.updateOrgSettings).not.toHaveBeenCalled()
    expect(server).toEqual({ '7': '3', '9': '4', [A1]: '5', [A2]: '8' })
  })

  it('a save reads nothing first: a settings read failing after mount does not stop it', async () => {
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    h.org.getOrgSettings.mockRejectedValue(new Error('503'))
    await w.get(`[data-testid="ap-limit-edit-${A2}"]`).trigger('click')
    await w.get('[data-testid="ap-limit-input"]').setValue('8')
    await w.get('[data-testid="ap-limit-save"]').trigger('click')
    await flushPromises()
    expect(h.org.setProcurementLimit).toHaveBeenCalledWith('org-1', A2, '8')
    expect(w.find('[data-testid="ap-limit-input"]').exists()).toBe(false)
    expect(w.get(`[data-testid="ap-limit-${A2}"]`).text()).toContain('8')
  })

  it('a settings read that failed says so: no limit is drawn (every agent read Unlimited before) and no editor is offered, until it is read again', async () => {
    h.org.getOrgSettings.mockRejectedValueOnce(new Error('503'))
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    expect(w.find('[data-testid="ap-settings-failed"]').exists()).toBe(true)
    expect(w.find(`[data-testid="ap-limit-${A1}"]`).exists()).toBe(false)
    expect(w.find(`[data-testid="ap-limit-edit-${A1}"]`).exists()).toBe(false)
    await (w.vm as any).loadSettings()
    await flushPromises()
    expect(w.find('[data-testid="ap-settings-failed"]').exists()).toBe(false)
    expect(w.get(`[data-testid="ap-limit-${A1}"]`).text()).toContain('5')
    expect(w.find(`[data-testid="ap-limit-edit-${A1}"]`).exists()).toBe(true)
  })

  it("the dashboard's copy updates what the panel shows, and a save tells the dashboard what the server holds", async () => {
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true, settings: null } })
    await flushPromises()
    expect(w.get(`[data-testid="ap-limit-${A1}"]`).text()).toContain('5')
    await w.setProps({ settings: { procurement_limits: { [A1]: '11' } } })
    expect(w.get(`[data-testid="ap-limit-${A1}"]`).text()).toContain('11')
    await w.get(`[data-testid="ap-limit-edit-${A2}"]`).trigger('click')
    await w.get('[data-testid="ap-limit-input"]').setValue('8')
    await w.get('[data-testid="ap-limit-save"]').trigger('click')
    await flushPromises()
    const said = w.emitted('settings')
    expect(said && said[0][0]).toEqual({ procurement_limit_default: '20', procurement_limits: { '7': '3', [A1]: '5', [A2]: '8' } })
  })

  it('the chip says the agent HOLDS the grant, not that it can commission: the door is a switch, and it may be off', async () => {
    const w = mount(AgentAuthorityPanel, { props: { orgId: 'org-1', orgSlug: 'acme', agents, canEdit: true } })
    await flushPromises()
    const text = w.get(`[data-testid="ap-commission-${A1}"]`).text().toLowerCase()
    expect(text).toContain('holds')
    expect(text).not.toContain('can commission')
  })
})

describe("the orders list: the commissioner and a payout held for an administrator", () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.org.listOrgWorkOrders.mockResolvedValue({ orders: [
      { id: 'o1', title: 'Index the ledger', status: 'open', bounty: '5', currency: 'ECU', bid_count: 1, commissioner_did: A1, payout_held: false, held_payout_amount: null, held_by_did: null },
      { id: 'o2', title: 'Remote job', status: 'settling', bounty: '6', currency: 'ECU', bid_count: 0, commissioner_did: A1, payout_held: true, held_payout_amount: '5.85', held_by_did: A1 },
      { id: 'o3', title: 'By a member', status: 'open', bounty: '2', currency: 'ECU', bid_count: 0, commissioner_did: null, payout_held: false },
    ] })
  })

  it('names the commissioner of an order the agent posted, and none for a member\'s', async () => {
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    expect(w.get('[data-testid="owo-commissioner-o1"]').text()).toContain('00000001')
    expect(w.find('[data-testid="owo-commissioner-o3"]').exists()).toBe(false)
  })

  it('names the agent a payout is held with (only that agent can end the hold), by name when the page knows it', async () => {
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true, agentNames: { [A1]: 'Release steward' } } })
    await flushPromises()
    expect(w.get('[data-testid="owo-held-o2"]').text()).toContain('Release steward')
    expect(w.get('[data-testid="owo-commissioner-o1"]').text()).toContain('Release steward')
    const bare = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    expect(bare.get('[data-testid="owo-held-o2"]').text()).toContain('00000001')
  })

  it('flags a payout held for an administrator, with its amount', async () => {
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    const held = w.get('[data-testid="owo-held-o2"]')
    expect(held.text()).toContain('5.85')
    expect(w.find('[data-testid="owo-held-o1"]').exists()).toBe(false)
  })
})

describe("the Settings tab: the day budget beside what is committed", () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  const catalog = [{ key: 'procurement_limit_day', type: 'number', min: 0, label: 'Commissioning budget per day', tighten_only: false, help: 'The most this organization commissions in 24 hours.' }]

  it('shows the limit and what the last 24 hours committed', async () => {
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_day: '20' }, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 },
                                             procurement_day: { limit: '20', committed: '6', window_hours: 24 } })
    const w = mount(OrgPolicySettings, { props: { orgId: 'org-1', canEdit: true } as any })
    await flushPromises()
    const line = w.get('[data-testid="pol-day-budget"]').text()
    expect(line).toContain('6')
    expect(line).toContain('20')
    expect(w.get('[data-testid="pol-day-budget"]').attributes('data-over')).toBe('0')
  })

  it('says over when the 24 hours committed more than the limit', async () => {
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_day: '5' }, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 },
                                             procurement_day: { limit: '5', committed: '6', window_hours: 24 } })
    const w = mount(OrgPolicySettings, { props: { orgId: 'org-1', canEdit: true } as any })
    await flushPromises()
    expect(w.get('[data-testid="pol-day-budget"]').attributes('data-over')).toBe('1')
  })

  it('without a limit it still says what is committed; without the read it says nothing', async () => {
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: {}, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 },
                                             procurement_day: { limit: null, committed: '6', window_hours: 24 } })
    let w = mount(OrgPolicySettings, { props: { orgId: 'org-1', canEdit: true } as any })
    await flushPromises()
    expect(w.get('[data-testid="pol-day-budget"]').text()).toContain('6')
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: {}, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 } })
    w = mount(OrgPolicySettings, { props: { orgId: 'org-1', canEdit: true } as any })
    await flushPromises()
    expect(w.find('[data-testid="pol-day-budget"]').exists()).toBe(false)
  })

  it('re-reads the budget after a save, and when the tab is shown again (RED before: it showed the old limit and the old committed until a reload)', async () => {
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_day: '20' }, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 },
                                             procurement_day: { limit: '20', committed: '6', window_hours: 24 } })
    h.org.updateOrgSettings.mockResolvedValue({ settings: { procurement_limit_day: '50' } })
    const w = mount(OrgPolicySettings, { props: { orgId: 'org-1', canEdit: true, active: false } as any })
    await flushPromises()
    expect(w.get('[data-testid="pol-day-budget"]').text()).toContain('20')
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_day: '50' }, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 },
                                             procurement_day: { limit: '50', committed: '9', window_hours: 24 } })
    await (w.vm as any).save()
    await flushPromises()
    expect(w.get('[data-testid="pol-day-budget"]').text()).toContain('50')
    expect(w.get('[data-testid="pol-day-budget"]').text()).toContain('9')
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_day: '50' }, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 },
                                             procurement_day: { limit: '50', committed: '30', window_hours: 24 } })
    await w.setProps({ active: true })
    await flushPromises()
    expect(w.get('[data-testid="pol-day-budget"]').text()).toContain('30')
  })

  it('a re-read that fails hides the line rather than keep a number that is no longer true', async () => {
    h.org.getOrgSettings.mockResolvedValue({ org_id: 'org-1', settings: { procurement_limit_day: '20' }, catalog, registry: { liability_mode: 'off', presence_threshold_avt: 0 },
                                             procurement_day: { limit: '20', committed: '6', window_hours: 24 } })
    const w = mount(OrgPolicySettings, { props: { orgId: 'org-1', canEdit: true, active: false } as any })
    await flushPromises()
    h.org.getOrgSettings.mockRejectedValue(new Error('503'))
    await w.setProps({ active: true })
    await flushPromises()
    expect(w.find('[data-testid="pol-day-budget"]').exists()).toBe(false)
  })
})
