import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0690 90-RM (C11): a room's roles have their controls, in a cross-frame room and in an organization's room. */
const m = vi.hoisted(() => ({ read: vi.fn(), set: vi.fn(), remove: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { roomRoles: m.read, setRoomRole: m.set, removeRoomRole: m.remove } }))

import RoomRoles from './RoomRoles.vue'

const members = [{ key: 'dev:1', name: 'ana' }, { key: 'agt:did:x', name: 'helper' }, { key: 'dev:3', name: 'max' }]
const answer = (over: Record<string, any> = {}) => ({ conversation_id: 'r1', may_set: true,
  roles: [{ role: 'reviewer', holders: [{ key: 'dev:3', name: 'max' }, { key: 'agt:did:x', name: 'helper' }], reaches: ['dev:3'] }], ...over })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
async function shown(over: Record<string, any> = {}) {
  m.read.mockResolvedValue(answer(over))
  const w = mount(RoomRoles, { props: { token: 't', conversationId: 'r1', members } })
  await flushPromises()
  return w
}

describe('a room\'s roles', () => {
  beforeEach(() => { m.read.mockReset(); m.set.mockReset(); m.remove.mockReset() })

  it('names each role and its holders, and says who may set them', async () => {
    const w = await shown()
    expect(m.read).toHaveBeenCalledWith('t', 'r1')
    expect(tid(w, 'room-role-reviewer').text()).toContain('@reviewer')
    expect(tid(w, 'room-role-reviewer').text()).toContain('max, helper')
    expect(w.emitted('may-set')![0]).toEqual([true])
  })

  it('a role is set with its holders in the order they were ticked', async () => {
    const w = await shown({ roles: [] })
    expect(tid(w, 'room-roles-none').exists()).toBe(true)
    await tid(w, 'room-role-word').setValue('  @Night-Shift ')
    await tid(w, 'room-role-holder-dev:3').setValue(true)
    await tid(w, 'room-role-holder-dev:1').setValue(true)
    m.set.mockResolvedValue({ changed: true })
    await tid(w, 'room-role-form').trigger('submit')
    await flushPromises()
    expect(m.set).toHaveBeenCalledWith('t', 'r1', 'night-shift', ['dev:3', 'dev:1'])
    expect(m.read).toHaveBeenCalledTimes(2)
  })

  it('"change" fills the form with the role, and "remove" takes it away', async () => {
    const w = await shown()
    await tid(w, 'room-role-change-reviewer').trigger('click')
    expect((tid(w, 'room-role-word').element as HTMLInputElement).value).toBe('reviewer')
    expect((tid(w, 'room-role-holder-dev:3').element as HTMLInputElement).checked).toBe(true)
    expect((tid(w, 'room-role-holder-dev:1').element as HTMLInputElement).checked).toBe(false)
    m.remove.mockResolvedValue({ changed: true })
    await tid(w, 'room-role-remove-reviewer').trigger('click')
    await flushPromises()
    expect(m.remove).toHaveBeenCalledWith('t', 'r1', 'reviewer')
  })

  it('"change" takes over only the holders that have a box: a seat that waits is not sent back', async () => {
    const w = await shown({ roles: [{ role: 'reviewer', holders: [{ key: 'dev:9', name: 'waiting' }, { key: 'dev:3', name: 'max' }], reaches: ['dev:3'] }] })
    await tid(w, 'room-role-change-reviewer').trigger('click')
    m.set.mockResolvedValue({ changed: true })
    await tid(w, 'room-role-form').trigger('submit')
    await flushPromises()
    expect(m.set).toHaveBeenCalledWith('t', 'r1', 'reviewer', ['dev:3'])
  })

  it('a member reads them and sets nothing; a refusal is said in the registry\'s words', async () => {
    const w = await shown({ may_set: false })
    expect(tid(w, 'room-role-form').exists()).toBe(false)
    expect(tid(w, 'room-role-change-reviewer').exists()).toBe(false)
    const o = await shown({ roles: [] })
    await tid(o, 'room-role-word').setValue('ana')
    await tid(o, 'room-role-holder-dev:1').setValue(true)
    m.set.mockRejectedValue(Object.assign(new Error('x'), { detail: '@ana already names a member of this room: a role never shadows a person' }))
    await tid(o, 'room-role-form').trigger('submit')
    await flushPromises()
    expect(tid(o, 'room-roles-error').text()).toContain('never shadows a person')
  })

  it('a read that failed says so and offers the read again', async () => {
    m.read.mockRejectedValueOnce(new Error('down'))
    const w = mount(RoomRoles, { props: { token: 't', conversationId: 'r1', members } })
    await flushPromises()
    expect(tid(w, 'room-roles-none').exists()).toBe(false)
    expect(tid(w, 'room-role-form').exists()).toBe(false)
    expect(w.findComponent({ name: 'ReadFailedNotice' }).exists()).toBe(true)
  })
})
