import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0690 90-RM (C1): what a room's link opens: its name, topic, owner and how many are in it, and one press to join. A link
 * that is used, run out, taken back or unknown says the registry's words and offers nothing.
 */
const m = vi.hoisted(() => ({ look: vi.fn(), join: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { lookRoomLink: m.look, joinByRoomLink: m.join } }))

import RoomLinkCard from './RoomLinkCard.vue'

const link = { secret: 'S'.repeat(32), host: null }
const room = (over: Record<string, any> = {}) => ({ title: 'Night shift', topic: 'who does what', owner: 'ana', members: 3, in_room: false, ...over })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
async function shown(l: { secret: string; host: string | null } = link) {
  const w = mount(RoomLinkCard, { props: { token: 't', link: l } })
  await flushPromises()
  return w
}

describe('the card a room link opens', () => {
  beforeEach(() => { m.look.mockReset(); m.join.mockReset(); m.look.mockResolvedValue(room()) })

  it('says what the room is, and one press joins it', async () => {
    m.join.mockResolvedValue({ conversation_id: 'r9' })
    const w = await shown()
    expect(m.look).toHaveBeenCalledWith('t', link.secret, undefined)
    for (const word of ['Night shift', 'who does what', 'ana', '3']) expect(w.text(), word).toContain(word)
    expect(m.join).not.toHaveBeenCalled()                                   // a look joins nothing
    await tid(w, 'room-link-join').trigger('click')
    await flushPromises()
    expect(m.join).toHaveBeenCalledWith('t', link.secret, undefined)
    expect(w.emitted('opened')?.[0]).toEqual(['r9'])
  })

  it('a link from another registry of the network names its host', async () => {
    m.join.mockResolvedValue({ conversation_id: 'copy1' })
    const w = await shown({ secret: link.secret, host: 'https://b.example' })
    await tid(w, 'room-link-join').trigger('click')
    await flushPromises()
    expect(m.look).toHaveBeenCalledWith('t', link.secret, 'https://b.example')
    expect(m.join).toHaveBeenCalledWith('t', link.secret, 'https://b.example')
  })

  it('a dead link says the registry\'s words and offers no press', async () => {
    m.look.mockRejectedValue(Object.assign(new Error('This link does not work any more.'), { detail: 'This link does not work any more.' }))
    const w = await shown()
    expect(tid(w, 'room-link-dead').text()).toContain('This link does not work any more.')
    expect(tid(w, 'room-link-join').exists()).toBe(false)
    await tid(w, 'room-link-close').trigger('click')
    expect(w.emitted('close')).toHaveLength(1)
  })

  it('somebody in the room already is told so', async () => {
    m.look.mockResolvedValue(room({ in_room: true }))
    const w = await shown()
    expect(tid(w, 'room-link-in').exists()).toBe(true)
    expect(tid(w, 'room-link-join').exists()).toBe(false)
  })

  it('a refused press is said and the card stays', async () => {
    m.join.mockRejectedValue(Object.assign(new Error('x'), { detail: 'this room is full (200 members)' }))
    const w = await shown()
    await tid(w, 'room-link-join').trigger('click')
    await flushPromises()
    expect(tid(w, 'room-link-error').text()).toContain('this room is full')
    expect(tid(w, 'room-link-join').exists()).toBe(true)
    expect(w.emitted('opened')).toBeUndefined()
  })
})
