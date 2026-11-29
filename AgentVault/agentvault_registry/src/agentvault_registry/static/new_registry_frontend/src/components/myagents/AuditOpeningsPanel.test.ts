// V0674 74-RF2 (the audited agent's side of audit openings, on its page in My Agents): the openings auditors asked of the selected agent, with what was asked and by
// which grant, and the key to seal each to. Delivering stays the agent's act through the API (the SDK seals it): the panel lists, it does not deliver, and says so.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ list: vi.fn() }))
vi.mock('@/services/api/auditGrants', async (orig) => ({ ...(await orig<any>()), auditGrantsApi: { openingsForAgent: h.list } }))

import AuditOpeningsPanel from './AuditOpeningsPanel.vue'

const ATT = '3f2b8c1e-2d4a-4c9e-9a63-0e1f6b7a8c90'
const opening = (over: Record<string, unknown> = {}) => ({
  id: 'aop_1', grant_id: 'ag_7', attestation_id: ATT, agent_did: 'did:theprotocol:x:1', state: 'requested', requested_at: '2026-11-23T10:00:00+00:00',
  delivered_at: null, alg: 'HPKE-X25519-HKDF-SHA256-AES256GCM', seal_to: 'S0V5S0V5S0V5S0V5S0V5S0V5S0V5S0V5S0Y=', info: 'tp.audit.opening|ag_7|' + ATT, ...over,
})
async function panel(props: Record<string, unknown> = {}, answer?: any) {
  h.list.mockReset()
  if (answer instanceof Error) h.list.mockRejectedValue(answer)
  else h.list.mockResolvedValue(answer ?? { available: true, openings: [opening()] })
  const w = mount(AuditOpeningsPanel, { props: { agentDid: 'did:theprotocol:x:1', hasAgentToken: true, ...props }, global: { stubs: { Icon: true } } })
  await flushPromises()
  return w
}
const open = async (w: any) => { await w.find('[data-testid="aop-header"]').trigger('click'); await flushPromises() }

describe('reading the openings asked of the agent', () => {
  it('reads nothing until the panel is opened, and shows no count over a list that was not read', async () => {
    const w = await panel()
    expect(h.list).not.toHaveBeenCalled()
    expect(w.find('[data-testid="aop-count"]').exists()).toBe(false)
  })
  it('lists each opening: its id, the grant that asked, the attestation, when, the suite and the key to seal to', async () => {
    const w = await panel()
    await open(w)
    expect(h.list).toHaveBeenCalledTimes(1)
    const row = w.find('[data-testid="aop-row"]')
    const t = row.text()
    expect(t).toContain('aop_1')
    expect(t).toContain('ag_7')
    expect(t).toContain(ATT)
    expect(t).toContain('HPKE-X25519-HKDF-SHA256-AES256GCM')
    expect(t).toContain('S0V5S0V5S0V5S0V5S0V5S0V5S0V5S0V5S0Y=')
    expect(w.find('[data-testid="aop-count"]').text()).toBe('1')
  })
  it('an agent nobody asked says so (the read worked and found none)', async () => {
    const w = await panel({}, { available: true, openings: [] })
    await open(w)
    expect(w.find('[data-testid="aop-empty"]').exists()).toBe(true)
  })
  it('a registry that does not serve audit grants says it is not switched on here, not "none asked"', async () => {
    const w = await panel({}, { available: false, openings: [] })
    await open(w)
    expect(w.find('[data-testid="aop-off"]').exists()).toBe(true)
    expect(w.find('[data-testid="aop-empty"]').exists()).toBe(false)
  })
  it('a failed read says so, with Try again, and does not say none were asked', async () => {
    const w = await panel({}, new Error('boom'))
    await open(w)
    expect(w.find('[data-read-failed]').exists()).toBe(true)
    expect(w.find('[data-testid="aop-empty"]').exists()).toBe(false)
    h.list.mockResolvedValue({ available: true, openings: [opening()] })
    await w.find('[data-testid="read-failed-retry"]').trigger('click')
    await flushPromises()
    expect(w.findAll('[data-testid="aop-row"]')).toHaveLength(1)
  })
})

describe('what the panel needs', () => {
  it('no agent selected: says to select one, asks nothing', async () => {
    const w = await panel({ agentDid: null })
    await open(w)
    expect(w.find('[data-testid="aop-no-agent"]').exists()).toBe(true)
    expect(h.list).not.toHaveBeenCalled()
  })
  it('an agent without its token in this session: says the agent must be unlocked, asks nothing', async () => {
    const w = await panel({ hasAgentToken: false })
    await open(w)
    expect(w.find('[data-testid="aop-no-token"]').exists()).toBe(true)
    expect(h.list).not.toHaveBeenCalled()
  })
  it('a different agent is read again, and the first agent\'s rows are not shown under the second', async () => {
    const w = await panel()
    await open(w)
    h.list.mockResolvedValue({ available: true, openings: [] })
    await w.setProps({ agentDid: 'did:theprotocol:x:2' })
    await flushPromises()
    expect(w.findAll('[data-testid="aop-row"]')).toHaveLength(0)
    expect(h.list).toHaveBeenCalledTimes(2)
  })
})

describe('delivery is not here', () => {
  it('says the agent delivers through the API and the SDK seals it, and offers no deliver button', async () => {
    const w = await panel()
    await open(w)
    expect(w.find('[data-testid="aop-deliver-note"]').text()).toMatch(/API/)
    expect(w.text().toLowerCase()).not.toMatch(/deliver (it|now)\b/)
    expect(w.findAll('button').filter((b) => /deliver/i.test(b.text())).length).toBe(0)
  })
})
