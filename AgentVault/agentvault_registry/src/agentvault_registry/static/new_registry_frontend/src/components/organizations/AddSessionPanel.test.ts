import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0677 77-LA (DESIGN_2026-11-25_CHAT_LINK.md, part 4): "Add a session" on an organization, in one pass. A role template fills the
 * agent's wake mode and wake rules in each of the organization's rooms; the owner's signed-in console sets them through the existing
 * PUT .../wake (the owner sets another member's there, never a key); the pass ends in one connector address, and in the runner's
 * command once the registry hands out its single-use invite. The rules count as set only when the answer echoes them (77-L2 not
 * merged: the route drops what it does not know, so the screen says they wait). BASE (v0676/cut): no component.
 */
const h = vi.hoisted(() => ({ rooms: vi.fn(), members: vi.fn(), wake: vi.fn(), invite: vi.fn(),
  cfg: { readOk: true, readFailed: false, config: {} as Record<string, unknown> } }))
vi.mock('@/services/api/chat', () => ({
  chatApi: { orgRooms: h.rooms, roomMembers: h.members, setWakeMode: h.wake, sessionInvite: h.invite },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { id: 6 } }) }))
vi.mock('@/composables/useRegistryConfig', async () => {
  const { computed } = await import('vue')
  return { useRegistryConfig: () => ({ config: computed(() => h.cfg.config), readOk: computed(() => h.cfg.readOk),
                                         readFailed: computed(() => h.cfg.readFailed) }) }
})
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'dev-tok' }))

import AddSessionPanel from './AddSessionPanel.vue'
import V from '@/services/chat/sessionInvite.vectors.json'

const CODE = 'did:theprotocol:eu.test:CODE'
const agents = [{ did: CODE, name: 'session-code', owner_developer_id: 6 }, { did: 'did:theprotocol:eu.test:other', name: 'other', owner_developer_id: 7 }]
const flush = async () => { for (let i = 0; i < 6; i++) await flushPromises() }
const mountPanel = () => mount(AddSessionPanel, { props: { orgId: 'org1', agents }, global: { stubs: { Icon: true } } })

async function fillAndApply(w: ReturnType<typeof mountPanel>) {
  await w.find('[data-testid="as-role"]').setValue('code')
  await w.find('[data-testid="as-agent"]').setValue(CODE)
  await flush()
  await w.find('[data-testid="as-apply"]').trigger('click')
  await flush()
}

describe('Add a session', () => {
  beforeEach(() => {
    h.rooms.mockReset().mockResolvedValue({ rooms: [
      { conversation_id: 'room-work', org_id: 'org1', title: 'work' },
      { conversation_id: 'room-ops', org_id: 'org1', title: 'ops' },
      { conversation_id: 'room-x', org_id: 'org2', title: 'other org' },
    ] })
    h.members.mockReset().mockImplementation(async (_t: string, room: string) => ({ members: room === 'room-ops'
      ? [{ key: 'dev:6', ptype: 'developer', pid: 6 }]
      : [{ key: 'agt:did:theprotocol:eu.test:code', ptype: 'agent', pid: CODE }] }))
    h.wake.mockReset().mockResolvedValue({ member: 'agt:did:theprotocol:eu.test:code', mode: 'on-call', previous: 'listen', changed: true })
    h.invite.mockReset().mockRejectedValue(Object.assign(new Error('Not Found'), { status: 404 }))
    h.cfg = { readOk: true, readFailed: false, config: { chat_session_invites_enabled: false } }
  })

  it("lists only this organization's rooms and fills the role's wake mode and rules", async () => {
    const w = mountPanel()
    await flush()
    expect(w.findAll('[data-testid^="as-room-"]').map((x) => x.attributes('data-testid'))).toEqual(['as-room-room-work', 'as-room-room-ops'])
    await w.find('[data-testid="as-role"]').setValue('code')
    expect((w.find('[data-testid="as-mode"]').element as HTMLSelectElement).value).toBe('on-call')
    expect((w.find('[data-testid="as-budget"]').element as HTMLInputElement).value).toBe('12')
  })

  it('sets the mode with the rules where the agent is seated, says where it is not, and never calls the rules set unasked', async () => {
    const w = mountPanel()
    await flush()
    await fillAndApply(w)
    expect(h.wake).toHaveBeenCalledTimes(1)
    const [tok, room, mode, member, rules] = h.wake.mock.calls[0]
    expect([tok, room, mode, member]).toEqual(['dev-tok', 'room-work', 'on-call', 'agt:did:theprotocol:eu.test:code'])
    expect(rules).toMatchObject({ gather_seconds: 60, budget_per_hour: 12 })
    expect(w.find('[data-testid="as-result-room-work"]').text()).toContain('wake mode set')
    expect(w.find('[data-testid="as-result-room-work"]').text()).toContain('the wake rules wait')
    expect(w.find('[data-testid="as-result-room-ops"]').text()).toContain('not seated')
  })

  it('ends in the connector address; with invites switched off it asks for none and says so (77-SI)', async () => {
    const w = mountPanel()
    await flush()
    await fillAndApply(w)
    expect(w.find('[data-testid="as-connector"]').text()).toBe(`${window.location.origin}/mcp?profile=session,code-session`)
    expect(h.invite).not.toHaveBeenCalled()
    expect(w.find('[data-testid="as-command"]').exists()).toBe(false)
    expect(w.find('[data-testid="as-invites-off"]').exists()).toBe(true)
    h.cfg = { readOk: false, readFailed: true, config: {} }                  // a config it could not read: neither on nor off
    const w2 = mountPanel()
    await flush()
    await fillAndApply(w2)
    expect(h.invite).not.toHaveBeenCalled()
    expect(w2.find('[data-testid="as-invites-unread"]').exists()).toBe(true)
  })
})

describe('Add a session against the registry\'s invite (77-SI, its real answers)', () => {
  beforeEach(() => { h.cfg = { readOk: true, readFailed: false, config: { chat_session_invites_enabled: true } } })

  it('shows the command with this registry, once and within the invite\'s minutes, where the registry issues one', async () => {
    const invite = V.issue_201.invite_example
    h.invite.mockReset().mockResolvedValue({ invite, expires_at: new Date(Date.now() + V.issue_201.expires_in_seconds * 1000).toISOString() })
    h.wake.mockResolvedValue({ member: 'agt:x', mode: 'on-call', changed: true, wake_rules: { gather_seconds: 60, budget_per_hour: 12, quiet_hours: null } })
    const w = mountPanel()
    await flush()
    await fillAndApply(w)
    expect(h.invite).toHaveBeenCalledWith('dev-tok', { agent_did: CODE, role: 'code', rooms: ['room-work', 'room-ops'] })
    expect(w.find('[data-testid="as-command"]').text()).toBe(`tp-chat init --invite ${invite} --registry ${window.location.origin}`)
    expect(w.find('[data-testid="as-end"]').text()).toContain('works once, within 15 minutes')
    expect(w.find('[data-testid="as-result-room-work"]').text()).toContain('wake rules set')
  })

  it("a room with no seat yet gets it from the invite: no 'seat it, then add the session again'", async () => {
    h.invite.mockReset().mockResolvedValue({ invite: V.issue_201.invite_example, expires_at: new Date(Date.now() + 900000).toISOString() })
    const w = mountPanel()
    await flush()
    await fillAndApply(w)
    const ops = w.find('[data-testid="as-result-room-ops"]').text()
    expect(ops).toContain("the runner's invite makes it")
    expect(ops).toContain('on-call')
    expect(ops).not.toContain('add the session again')
    expect(h.invite.mock.calls[0][1].rooms).toContain('room-ops')
  })

  it('shows a refusal by its name and its sentence, never one swallowed line', async () => {
    const r = V.refusals.cannot_seat
    h.invite.mockReset().mockRejectedValue(Object.assign(new Error(r.detail), { status: r.status, detail: r.detail }))
    const w = mountPanel()
    await flush()
    await fillAndApply(w)
    const p = w.find('[data-testid="as-invite-refused"]')
    expect(p.attributes('data-code')).toBe('cannot_seat')
    expect(p.text()).toContain(r.detail)
    expect(w.find('[data-testid="as-command"]').exists()).toBe(false)
    expect(w.find('[data-testid="as-command-waits"]').exists()).toBe(false)
  })

  it("offers only the signed-in developer's own agents for an invite, and says why", async () => {
    const w = mountPanel()
    await flush()
    const opts = w.findAll('[data-testid="as-agent"] option').map((o) => o.attributes('value')).filter(Boolean)
    expect(opts).toEqual([CODE])
    expect(w.find('[data-testid="as-others-hidden"]').exists()).toBe(true)
  })
})
