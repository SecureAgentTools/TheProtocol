import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0690 90-RM (C1, C11, C12): the room's panel carries the controls of the order, each for whom the registry says: inviting
 * (can_invite), the owner's controls, roles and "no secrets", and the offer of the room to the member it is made to, which
 * stands in sight without opening the panel.
 */
const m = vi.hoisted(() => ({ info: vi.fn(), act: vi.fn(), links: vi.fn(), roles: vi.fn(), rule: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { roomInfo: m.info, roomAct: m.act, roomLinks: m.links, roomRoles: m.roles,
  setSecretsRule: m.rule, handleProfile: vi.fn() } }))
vi.mock('@/services/api/discovery', () => ({ discoveryService: { discover: vi.fn().mockResolvedValue({ results: [] }) } }))

import RoomPanel from './RoomPanel.vue'

const members = [{ key: 'dev:1', name: 'ana', remote: false, role: 'owner', state: 'active', can_post: true },
  { key: 'dev:3', name: 'max', remote: false, role: 'member', state: 'active', can_post: true }]
const info = (over: Record<string, any> = {}) => ({ address: 'room:r1@https://a.example', join_rule: 'request', hosted_here: true,
  host_registry: null, i_moderate: true, my_role: 'owner', member_count: 2, members, archived: false, title: 'Work room', topic: null,
  can_invite: true, who_may_invite: 'operators', listed: false, offer: null, no_secrets: false, ...over })
const props = { token: 't', conversationId: 'r1', viewerKey: 'dev:1' }
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
async function shown(over: Record<string, any> = {}, open = true) {
  m.info.mockResolvedValue(info(over))
  const w = mount(RoomPanel, { props, attachTo: document.body })
  await flushPromises()
  if (open) { await tid(w, 'room-panel-toggle').trigger('click'); await flushPromises() }
  return w
}
const BLOCKS = ['room-invite', 'room-owner-controls', 'room-roles', 'room-secrets']

describe('a room panel: the controls of 90-RM', () => {
  beforeEach(() => {
    for (const f of Object.values(m)) f.mockReset()
    m.links.mockResolvedValue({ links: [] })
    m.roles.mockResolvedValue({ roles: [], may_set: true })
    m.act.mockResolvedValue({ ok: true })
    m.rule.mockResolvedValue({ changed: true })
    document.body.innerHTML = ''
  })

  it('an owner on the host has them all', async () => {
    const w = await shown()
    for (const b of BLOCKS) expect(tid(w, b).exists(), b).toBe(true)
    expect(tid(w, 'room-secrets-on').exists()).toBe(true)
  })

  it('a member invites only where the owner lets every member, and has no control of the owner\'s', async () => {
    m.roles.mockResolvedValue({ roles: [], may_set: false })
    const w = await shown({ my_role: 'member', i_moderate: false, can_invite: false })
    expect(tid(w, 'room-invite').exists()).toBe(false)
    expect(tid(w, 'room-owner-controls').exists()).toBe(false)
    expect(tid(w, 'room-roles').exists()).toBe(true)
    expect(tid(w, 'room-secrets-on').exists()).toBe(false)
    const o = await shown({ my_role: 'member', i_moderate: false, can_invite: true })
    expect(tid(o, 'room-invite').exists()).toBe(true)
  })

  it('a copy on another registry and an archived room offer none of the acts', async () => {
    const copy = await shown({ hosted_here: false, host_registry: 'https://b.example', my_role: 'member', i_moderate: false,
      can_invite: false, who_may_invite: null })
    for (const b of BLOCKS) expect(tid(copy, b).exists(), b).toBe(false)
    const old = await shown({ archived: true })
    for (const b of ['room-invite', 'room-owner-controls']) expect(tid(old, b).exists(), b).toBe(false)
  })

  it('switching "no secrets" reads the room again', async () => {
    const w = await shown()
    await tid(w, 'room-secrets-on').trigger('click')
    await flushPromises()
    expect(m.rule).toHaveBeenCalledWith('t', 'r1', true)
    expect(m.info).toHaveBeenCalledTimes(2)
  })

  it('the offer of the room stands in sight for the member it is made to, and is answered there', async () => {
    const offered = { my_role: 'member', i_moderate: false, can_invite: false,
      offer: { key: 'dev:3', name: 'max', mine: true, until: '2027-01-08T10:00:00+00:00' } }
    const w = await shown(offered, false)
    expect(tid(w, 'room-offer').text()).toContain('ana')
    await tid(w, 'room-offer-yes').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'take_offer', member: undefined, value: undefined })
    const o = await shown(offered, false)
    m.act.mockRejectedValueOnce(Object.assign(new Error('x'), { detail: 'this room is not offered to anybody' }))
    await tid(o, 'room-offer-no').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'refuse_offer', member: undefined, value: undefined })
    expect(tid(o, 'room-offer-error').text()).toContain('not offered')
    const owner = await shown({ offer: { key: 'dev:3', name: 'max', mine: false, until: '2027-01-08T10:00:00+00:00' } }, false)
    expect(tid(owner, 'room-offer').exists()).toBe(false)
  })

  it('opens itself at the invite block when the composer asks for it', async () => {
    const w = await shown({}, false)
    expect(tid(w, 'room-invite').exists()).toBe(false)
    const took = await (w.vm as any).openInvite()
    await flushPromises()
    expect(took).toBe(true)
    expect(document.activeElement?.getAttribute('data-testid')).toBe('room-invite-q')
    const no = await shown({ can_invite: false, my_role: 'member', i_moderate: false }, false)
    expect(await (no.vm as any).openInvite()).toBe(false)
  })
})
