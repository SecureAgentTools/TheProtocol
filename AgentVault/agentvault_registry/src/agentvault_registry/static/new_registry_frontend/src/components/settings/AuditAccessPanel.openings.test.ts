// V0674 74-RF2 (the auditor's side of audit openings, Settings, Audit access): a grant you hold, live, under an account or an organization, lets you name the key an
// opening is sealed to (PUT .../opening-key) and ask an opening of one attestation (POST .../openings). Each answer is shown as the registry gives it; a refusal
// is shown as the registry words it; nothing here delivers an opening (that stays the audited agent's act through the API, and the panel says so).
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ list: vi.fn(), key: vi.fn(), ask: vi.fn() }))
vi.mock('@/services/api/auditGrants', async (orig) => ({
  ...(await orig<any>()),
  auditGrantsApi: { list: h.list, setOpeningKey: h.key, askOpening: h.ask, detail: vi.fn(), issue: vi.fn(), revoke: vi.fn(), read: vi.fn() },
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockResolvedValue({ data: [] }) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { is_admin: false } }) }))

import AuditAccessPanel from './AuditAccessPanel.vue'

const KEY = btoa(String.fromCharCode(...Array.from({ length: 32 }, (_, i) => i + 7)))
const ATT = '3f2b8c1e-2d4a-4c9e-9a63-0e1f6b7a8c90'
const grant = (over: Record<string, unknown> = {}) => ({
  id: 'ag_1', scope_kind: 'developer', scope_ref: '5', grantee_developer_id: 9, purpose: 'the annual review', reference: null, granted_by_developer_id: 5,
  created_at: '2026-11-20T10:00:00+00:00', expires_at: '2027-12-01T10:00:00+00:00', revoked_at: null, revoke_reason: null, read_count: 0, last_read_at: null,
  state: 'live', reads_available: [], ...over,
})
async function panel(held: any[]) {
  h.list.mockReset(); h.key.mockReset(); h.ask.mockReset()
  h.list.mockResolvedValue({ about_me: [], held })
  const w = mount(AuditAccessPanel, { global: { stubs: { Icon: true, JsonViewer: true } } })
  await flushPromises()
  return w
}
const box = (w: any, id = 'ag_1') => w.find(`[data-testid="aap-openings-${id}"]`)

describe('where the openings area appears', () => {
  it('on a live grant you hold under an account or an organization', async () => {
    const w = await panel([grant(), grant({ id: 'ag_2', scope_kind: 'organization', scope_ref: 'org-1' })])
    expect(box(w, 'ag_1').exists()).toBe(true)
    expect(box(w, 'ag_2').exists()).toBe(true)
  })
  it('not on a revoked or expired grant, nor on a frame-wide one (openings are asked under an account or an organization)', async () => {
    const w = await panel([grant({ id: 'r', state: 'revoked' }), grant({ id: 'e', state: 'expired' }), grant({ id: 'f', scope_kind: 'frame_money' }), grant({ id: 'c', scope_kind: 'frame_compliance' })])
    for (const id of ['r', 'e', 'f', 'c']) expect(box(w, id).exists(), id).toBe(false)
  })
})

describe('naming the key', () => {
  it('sends a 32-byte base64 key exactly as typed and says what it is sealed to', async () => {
    const w = await panel([grant()])
    h.key.mockResolvedValue({ grant_id: 'ag_1', opening_key: KEY })
    await box(w).find('[data-testid="aap-key-input"]').setValue(KEY)
    await box(w).find('[data-testid="aap-key-set"]').trigger('click')
    await flushPromises()
    expect(h.key).toHaveBeenCalledWith('ag_1', KEY)
    expect(box(w).find('[data-testid="aap-key-named"]').text()).toContain(KEY)
  })
  it('does not send what cannot be a key, and says so', async () => {
    const w = await panel([grant()])
    await box(w).find('[data-testid="aap-key-input"]').setValue('not a key')
    await box(w).find('[data-testid="aap-key-set"]').trigger('click')
    await flushPromises()
    expect(h.key).not.toHaveBeenCalled()
    expect(box(w).find('[data-testid="aap-opening-problem"]').text()).toMatch(/32 bytes/)
  })
  it('shows the registry\'s refusal as it words it, and does not call the key named', async () => {
    const w = await panel([grant()])
    h.key.mockRejectedValue({ response: { data: { detail: 'the opening key is an X25519 public key the HPKE suite accepts: 32 bytes, base64' } } })
    await box(w).find('[data-testid="aap-key-input"]').setValue(KEY)
    await box(w).find('[data-testid="aap-key-set"]').trigger('click')
    await flushPromises()
    expect(box(w).find('[data-testid="aap-opening-msg"]').text()).toContain('the opening key is an X25519 public key the HPKE suite accepts')
    expect(box(w).find('[data-testid="aap-key-named"]').exists()).toBe(false)
  })
})

describe('asking an opening', () => {
  it('asks by the attestation\'s id and shows the answer: its state, the agent it was asked of, when', async () => {
    const w = await panel([grant()])
    h.ask.mockResolvedValue({ id: 'aop_1', grant_id: 'ag_1', attestation_id: ATT, agent_did: 'did:theprotocol:x:1', state: 'requested', requested_at: '2026-11-23T10:00:00+00:00', delivered_at: null })
    await box(w).find('[data-testid="aap-ask-input"]').setValue(ATT)
    await box(w).find('[data-testid="aap-ask"]').trigger('click')
    await flushPromises()
    expect(h.ask).toHaveBeenCalledWith('ag_1', ATT)
    const row = box(w).find('[data-testid="aap-opening-row"]')
    expect(row.text()).toContain('aop_1')
    expect(row.text()).toContain('did:theprotocol:x:1')
    expect(row.text().toLowerCase()).toContain('requested')
  })
  it('the same opening asked again is one row (the registry returns the one it has)', async () => {
    const w = await panel([grant()])
    const o = { id: 'aop_1', grant_id: 'ag_1', attestation_id: ATT, agent_did: 'did:x:1', state: 'requested', requested_at: '2026-11-23T10:00:00+00:00', delivered_at: null }
    h.ask.mockResolvedValue(o)
    for (let i = 0; i < 2; i++) {
      await box(w).find('[data-testid="aap-ask-input"]').setValue(ATT)
      await box(w).find('[data-testid="aap-ask"]').trigger('click')
      await flushPromises()
    }
    expect(box(w).findAll('[data-testid="aap-opening-row"]')).toHaveLength(1)
  })
  it('does not send an id that is not a UUID', async () => {
    const w = await panel([grant()])
    await box(w).find('[data-testid="aap-ask-input"]').setValue('abc')
    await box(w).find('[data-testid="aap-ask"]').trigger('click')
    expect(h.ask).not.toHaveBeenCalled()
    expect(box(w).find('[data-testid="aap-opening-problem"]').text()).toMatch(/id/i)
  })
  it('shows each refusal as the registry words it (no key named, no such attestation)', async () => {
    const w = await panel([grant()])
    h.ask.mockRejectedValue({ response: { data: { detail: 'name the key the opening is sealed to first (PUT .../opening-key)' } } })
    await box(w).find('[data-testid="aap-ask-input"]').setValue(ATT)
    await box(w).find('[data-testid="aap-ask"]').trigger('click')
    await flushPromises()
    expect(box(w).find('[data-testid="aap-opening-msg"]').text()).toContain('name the key the opening is sealed to first')
    expect(box(w).findAll('[data-testid="aap-opening-row"]')).toHaveLength(0)
  })
  it('says plainly that delivering is the audited agent\'s act, not this page\'s', async () => {
    const w = await panel([grant()])
    expect(box(w).text()).toMatch(/agent/i)
    expect(box(w).find('[data-testid="aap-deliver-note"]').text()).toMatch(/delivers it|deliver/i)
  })
})
