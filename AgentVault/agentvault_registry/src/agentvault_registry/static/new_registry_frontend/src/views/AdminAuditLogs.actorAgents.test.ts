/**
 * V0670 70-C15: the admin audit page names an agent actor instead of asking for it as a developer. An organization's agent door (V0669,
 * org_commission) writes admin rows whose actor_id is the agent's DID; the page sent every admin actor_id to /admin/developers/{id}, so a DID
 * answered 422 (V0670's console proof, sbx-alpha). Now only a developer id (a whole number) is looked up; a DID actor shows the agent's name
 * where the page already has it (its target lookups), else the DID's tail, with no request of its own and no developer link; any other
 * actor says it is unknown.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const AGENT = 'did:theprotocol:eu.theprotocol.cloud:8db7b75e-6d87-4a1e-b530-42effe5787ab'
const OTHER_AGENT = 'did:theprotocol:eu.theprotocol.cloud:11112222-3333-4444-5555-666677778888'
const h = vi.hoisted(() => ({ list: vi.fn() }))

vi.mock('@/services/api/cicdAdmin', () => ({ cicdAdminService: { listAuditLogs: h.list } }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'test-token' }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k) }) }))
vi.mock('vue-router', async () => {
  const { defineComponent, h: el } = await import('vue')
  return {
    RouterLink: defineComponent({
      props: { to: { type: [String, Object], required: true } },
      setup(p, { slots }) { return () => el('a', { 'data-to': String(p.to) }, slots.default?.()) },
    }),
  }
})

import AdminAuditLogs from './AdminAuditLogs.vue'

function row(id: string, actor_id: string | null, extra: Record<string, unknown> = {}) {
  return { id, timestamp: new Date().toISOString(), event_type: 'admin', correlation_id: null, actor_type: 'admin', actor_id, actor_ip: null,
           target_type: 'organization', target_id: 'org-1', action: 'admin.org.work_order_posted', outcome: 'success', severity: 'info',
           details: null, error_message: null, ...extra }
}

describe('the audit page and its actors', () => {
  let fetchMock: ReturnType<typeof vi.fn>
  beforeEach(() => {
    h.list.mockReset()
    fetchMock = vi.fn(async (url: string) => {
      if (url.includes('/admin/developers/did:')) return { ok: false, status: 422, json: async () => ({}) }
      if (url.endsWith('/admin/developers/42')) return { ok: true, status: 200, json: async () => ({ email: 'ops@example.test' }) }
      if (url.includes('/agents/by-did/')) return { ok: true, status: 200, json: async () => ({ name: 'Shenzhen Agent' }) }
      return { ok: false, status: 404, json: async () => ({}) }
    })
    vi.stubGlobal('fetch', fetchMock)
  })

  it('asks for developers only, names the agent actor, and says when an actor is unknown', async () => {
    h.list.mockResolvedValue({ items: [
      row('1', AGENT),                                                            // the agent door's row
      row('2', '42', { action: 'admin.developer.flags_changed' }),                // a developer
      row('3', 'svc-maintenance', { action: 'admin.sweep' }),                     // neither shape
      row('4', OTHER_AGENT),                                                      // an agent the page has no name for
      row('5', '42', { target_type: 'agent', target_id: AGENT }),                 // the page looks AGENT up as a target
    ], total: 5 })
    const w = mount(AdminAuditLogs)
    await flushPromises(); await flushPromises()

    const urls = fetchMock.mock.calls.map((c) => String(c[0]))
    expect(urls.filter((u) => u.includes('/admin/developers/did:'))).toEqual([])
    expect(urls).toContain('/api/v1/admin/developers/42')

    const actor = (i: number) => w.findAll('tbody tr')[i].findAll('td')[2]
    expect(actor(0).text()).toContain('Shenzhen Agent')
    expect(actor(0).find('a').exists()).toBe(false)                              // no link to a developer profile for an agent
    expect(actor(1).text()).toContain('ops@example.test')
    expect(actor(1).get('a').attributes('data-to')).toBe('/admin/developers/42')
    expect(actor(2).text()).toContain('unknown actor')
    expect(actor(3).text()).toContain('agent')
    expect(actor(3).text()).toContain('77778888')                                // the DID's tail, not its common prefix
    expect(actor(3).find('a').exists()).toBe(false)

    const developerLinks = () => w.findAll('a').map((a) => a.attributes('data-to')).filter((to) => String(to).startsWith('/admin/developers/'))
    await w.findAll('tbody tr')[0].trigger('click')                              // the agent's row in the detail drawer
    expect(developerLinks()).toEqual(['/admin/developers/42', '/admin/developers/42'])   // the two developer rows' cells only
    await w.findAll('tbody tr')[1].trigger('click')                              // the developer's row: its profile button is back
    expect(developerLinks()).toContain('/admin/developers/42')
    expect(developerLinks().filter((to) => String(to).includes('did:'))).toEqual([])
    w.unmount()
  })
})
