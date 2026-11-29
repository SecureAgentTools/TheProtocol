import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0675 (backlog order gwo_97290162c6b5e8a368ac946a; the report at work seq 580: "our chat settings needs mtls setting for the room in the fe too"): the room's settings
 * say the agent mTLS rule's state in words, to every member; the owner turns it on only after reading what it would do (which agents here it would hold, how many agents
 * of other registries are asked, what an agent reads when refused, that people are not asked), and nothing is sent until the owner confirms; stopping says the held come back.
 * The registry sends the sentence (`mtls_rule.refusal`, one source) and, for the owner while the rule is off, who would be held (`would_hold`) and `remote_agents`.
 * Before: one press on "Ask every agent" sent the act at once and no sentence was shown anywhere.
 */
const m = vi.hoisted(() => ({ info: vi.fn(), act: vi.fn(), upload: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { roomInfo: m.info, roomAct: m.act, uploadRoomLogo: m.upload } }))

import RoomPanel from './RoomPanel.vue'

const REFUSAL = 'this room needs an active mTLS identity: yours is not enrolled; enroll with POST /api/v1/agent/enable-mtls'
const members = [
  { key: 'dev:1', name: 'owner', remote: false, role: 'owner', state: 'active', can_post: true },
  { key: 'agt:did:a1', name: 'Scout', remote: false, role: 'member', state: 'active', can_post: true },
  { key: 'agt:did:a2', name: 'Courier', remote: false, role: 'member', state: 'active', can_post: true },
]
const base = { address: 'room:r1@https://a.example', join_rule: 'request', hosted_here: true, host_registry: null, i_moderate: true,
               my_role: 'owner', member_count: 3, members, agent_mtls_allowed: true }
const OFF = { ...base, agent_mtls_required: false, mtls_rule: { refusal: REFUSAL, would_hold: ['Courier', 'Far Agent 2'], remote_agents: 2 } }
const ON = { ...base, agent_mtls_required: true, mtls_rule: { refusal: REFUSAL } }
const props = { token: 'dev-tok', conversationId: 'r1' }
async function open(info: unknown) {
  m.info.mockResolvedValue(info)
  const w = mount(RoomPanel, { props })
  await flushPromises()
  await w.get('[data-testid="room-panel-toggle"]').trigger('click')
  return w
}

describe('the room\'s settings and the agent mTLS rule', () => {
  beforeEach(() => { m.info.mockReset(); m.act.mockReset(); m.act.mockResolvedValue({ ok: true }) })

  it('says the rule\'s state in words to the owner, off and on', async () => {
    let w = await open(OFF)
    expect(w.get('[data-testid="room-mtls-state"]').text()).toMatch(/not asked|do not need/i)
    w = await open(ON)
    expect(w.get('[data-testid="room-mtls-state"]').text()).toMatch(/needs an active mTLS identity|need an active mTLS identity/i)
  })

  it('turning it on says what it does first, and sends nothing until the owner confirms', async () => {
    const w = await open(OFF)
    await w.get('[data-testid="room-mtls-on"]').trigger('click')
    const box = w.get('[data-testid="room-mtls-confirm"]')
    expect(m.act).not.toHaveBeenCalled()
    expect(box.text()).toContain('Courier')
    expect(box.text()).toContain('Far Agent 2')
    expect(box.text()).toMatch(/2 agents? of other registries/i)
    expect(box.text()).toContain(REFUSAL)                         // the sentence an agent reads, from the registry, word for word
    expect(box.text()).toMatch(/people are not asked/i)
    await w.get('[data-testid="room-mtls-cancel"]').trigger('click')
    expect(w.find('[data-testid="room-mtls-confirm"]').exists()).toBe(false)
    expect(m.act).not.toHaveBeenCalled()
    await w.get('[data-testid="room-mtls-on"]').trigger('click')
    await w.get('[data-testid="room-mtls-confirm-on"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledTimes(1)
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'mtls', member: undefined, value: 'on' })
  })

  it('says one agent of another registry in the singular', async () => {
    const w = await open({ ...OFF, mtls_rule: { refusal: REFUSAL, would_hold: [], remote_agents: 1 } })
    await w.get('[data-testid="room-mtls-on"]').trigger('click')
    expect(w.get('[data-testid="room-mtls-remote"]').text()).toMatch(/^1 agent of another registry is in this room/)
  })

  it('says so when no agent here would be held, and still asks for the confirmation', async () => {
    const w = await open({ ...OFF, mtls_rule: { refusal: REFUSAL, would_hold: [], remote_agents: 0 } })
    await w.get('[data-testid="room-mtls-on"]').trigger('click')
    expect(w.get('[data-testid="room-mtls-confirm"]').text()).toMatch(/no agent here would be held/i)
    expect(m.act).not.toHaveBeenCalled()
  })

  it('a registry that sends no preview still gets the confirmation, with the general consequence', async () => {
    const w = await open({ ...base, agent_mtls_required: false })           // older registry: no mtls_rule at all
    await w.get('[data-testid="room-mtls-on"]').trigger('click')
    const box = w.get('[data-testid="room-mtls-confirm"]')
    expect(box.text()).toMatch(/without an active mTLS identity/i)
    expect(box.text()).toMatch(/people are not asked/i)
    await w.get('[data-testid="room-mtls-confirm-on"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'mtls', member: undefined, value: 'on' })
  })

  it('stopping is one press and says the held agents come back', async () => {
    const w = await open(ON)
    expect(w.get('[data-testid="room-mtls-stop-note"]').text()).toMatch(/come back/i)
    await w.get('[data-testid="room-mtls-off"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'mtls', member: undefined, value: 'off' })
  })

  it('a member reads the state and the sentence, and has no control', async () => {
    const w = await open({ ...ON, my_role: 'member', i_moderate: false })
    expect(w.get('[data-testid="room-mtls-state"]').text()).toMatch(/need an active mTLS identity|needs an active mTLS identity/i)
    expect(w.get('[data-testid="room-mtls-refusal"]').text()).toContain(REFUSAL)
    expect(w.find('[data-testid="room-mtls-on"]').exists() || w.find('[data-testid="room-mtls-off"]').exists()).toBe(false)
  })

  it('a copy on another registry reads the state and offers no control', async () => {
    const w = await open({ ...ON, hosted_here: false, host_registry: 'https://a.example', my_role: 'member', i_moderate: false, mtls_rule: undefined })
    expect(w.get('[data-testid="room-mtls-state"]').text()).toMatch(/need an active mTLS identity|needs an active mTLS identity/i)
    expect(w.find('[data-testid="room-mtls-on"]').exists() || w.find('[data-testid="room-mtls-off"]').exists()).toBe(false)
  })

  it('no state line in a room that never asked, for a member (the control: nothing is invented)', async () => {
    const w = await open({ ...base, agent_mtls_required: false, my_role: 'member', i_moderate: false, mtls_rule: { refusal: REFUSAL } })
    expect(w.find('[data-testid="room-mtls-state"]').exists()).toBe(false)
  })
})
