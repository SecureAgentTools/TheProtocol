import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0690 90-RM (C11): the panel reads the room again after every act; what a person is typing stays unless the registry's own
 *  value of that field changed. */
const m = vi.hoisted(() => ({ info: vi.fn(), act: vi.fn(), links: vi.fn(), roles: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { roomInfo: m.info, roomAct: m.act, roomLinks: m.links, roomRoles: m.roles, handleProfile: vi.fn() } }))
vi.mock('@/services/api/discovery', () => ({ discoveryService: { discover: vi.fn().mockResolvedValue({ results: [] }) } }))

import RoomPanel from './RoomPanel.vue'

const members = [{ key: 'dev:1', name: 'ana', remote: false, role: 'owner', state: 'active', can_post: true },
  { key: 'dev:3', name: 'max', remote: false, role: 'member', state: 'active', can_post: true }]
let room: any
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const value = (w: any, id: string) => (tid(w, id).element as HTMLInputElement).value
async function shown() {
  m.info.mockImplementation(async () => JSON.parse(JSON.stringify(room)))
  const w = mount(RoomPanel, { props: { token: 't', conversationId: 'r1', viewerKey: 'dev:1' } })
  await flushPromises()
  await tid(w, 'room-panel-toggle').trigger('click')
  await flushPromises()
  return w
}
beforeEach(() => {
  for (const f of Object.values(m)) f.mockReset()
  room = { address: 'room:r1@https://a.example', join_rule: 'request', hosted_here: true, host_registry: null, i_moderate: true, my_role: 'owner',
    member_count: 2, members, archived: false, title: 'Work room', topic: null, can_invite: true, who_may_invite: 'operators', listed: false,
    offer: null, no_secrets: false }
  m.links.mockResolvedValue({ links: [] })
  m.roles.mockResolvedValue({ roles: [], may_set: true })
  m.act.mockImplementation(async (_t: string, _c: string, b: any) => {
    if (b.action === 'title') room.title = b.value
    if (b.action === 'listed') room.listed = b.value === 'on'
    return { ok: true }
  })
})

describe('what is typed in the panel', () => {
  it('a typed topic is still there after the name beside it was saved', async () => {
    const w = await shown()
    await tid(w, 'room-name').setValue('Night shift')
    await tid(w, 'room-topic').setValue('who does what')
    await tid(w, 'room-name-form').trigger('submit')
    await flushPromises()
    expect(room.title).toBe('Night shift')
    expect(value(w, 'room-topic')).toBe('who does what')
  })

  it('a typed name is still there after another control of the panel was used', async () => {
    const w = await shown()
    await tid(w, 'room-name').setValue('Night shift')
    await tid(w, 'room-listed').setValue(true)
    await flushPromises()
    expect(room.listed).toBe(true)
    expect(value(w, 'room-name')).toBe('Night shift')
  })

  it('a name the registry changed is shown', async () => {
    const w = await shown()
    room.title = 'Renamed elsewhere'
    await tid(w, 'room-listed').setValue(true)
    await flushPromises()
    expect(value(w, 'room-name')).toBe('Renamed elsewhere')
  })
})
