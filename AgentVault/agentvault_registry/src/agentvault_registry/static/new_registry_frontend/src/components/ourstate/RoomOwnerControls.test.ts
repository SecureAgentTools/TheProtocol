import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0690 90-RM (C11, C12): the owner's controls of a room: name, topic, who may invite, shown in the search, a new owner. */
const m = vi.hoisted(() => ({ act: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { roomAct: m.act } }))

import RoomOwnerControls from './RoomOwnerControls.vue'

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const members = [
  { key: 'dev:1', name: 'ana', remote: false, role: 'owner', state: 'active', can_post: true },
  { key: 'dev:3', name: 'max', remote: false, role: 'member', state: 'active', can_post: true },
  { key: 'agt:did:x', name: 'helper', remote: false, role: 'moderator', state: 'active', can_post: true },
  { key: 'dev:4', name: 'eve', remote: false, role: 'member', state: 'pending', can_post: true },
  { key: 'lena@https://b.example', name: 'lena', remote: true, role: 'member', state: 'active', can_post: true },
]
const info = (over: Record<string, any> = {}) => ({ title: 'Work room', topic: null, join_rule: 'request', who_may_invite: 'operators',
  listed: false, offer: null, members, ...over })
const shown = (over: Record<string, any> = {}) => mount(RoomOwnerControls, { props: { token: 't', conversationId: 'r1', info: info(over) } })

describe('the owner\'s controls of a room', () => {
  beforeEach(() => { m.act.mockReset(); m.act.mockResolvedValue({ ok: true }) })

  it('saves a changed name and a changed topic, and nothing unchanged', async () => {
    const w = shown()
    expect((tid(w, 'room-name-save').element as HTMLButtonElement).disabled).toBe(true)
    await tid(w, 'room-name').setValue('  Night shift ')
    await tid(w, 'room-name-form').trigger('submit')
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'title', member: undefined, value: 'Night shift' })
    await tid(w, 'room-topic').setValue('who does what')
    await tid(w, 'room-topic-form').trigger('submit')
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'topic', member: undefined, value: 'who does what' })
    expect(w.emitted('changed')).toHaveLength(2)
  })

  it('sets who may invite and whether the search shows the room', async () => {
    const w = shown()
    await tid(w, 'room-invite-rule').setValue('members')
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'invite_rule', member: undefined, value: 'members' })
    await tid(w, 'room-listed').setValue(true)
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'listed', member: undefined, value: 'on' })
    const closed = shown({ join_rule: 'invited' })
    expect(tid(closed, 'room-listed').exists()).toBe(false)
    expect(tid(closed, 'room-listed-never').exists()).toBe(true)
  })

  it('offers the room to a member of this registry who is in it', async () => {
    const w = shown()
    const choices = tid(w, 'room-offer-to').findAll('option').map((o: any) => (o.element as HTMLOptionElement).value).filter(Boolean)
    expect(choices).toEqual(['dev:3', 'agt:did:x'])                 // not the owner, a waiting seat, or another registry's member
    await tid(w, 'room-offer-to').setValue('dev:3')
    await tid(w, 'room-offer-go').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'offer_owner', member: 'dev:3', value: undefined })
  })

  it('an open offer is named and can be taken back', async () => {
    const w = shown({ offer: { key: 'dev:3', name: 'max', mine: false, until: '2027-01-08T10:00:00+00:00' } })
    expect(tid(w, 'room-offer-open').text()).toContain('max')
    expect(tid(w, 'room-offer-to').exists()).toBe(false)
    await tid(w, 'room-offer-withdraw').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenLastCalledWith('t', 'r1', { action: 'withdraw_offer', member: undefined, value: undefined })
  })

  it('a refusal is said in the registry\'s words and the choice is put back', async () => {
    m.act.mockRejectedValue(Object.assign(new Error('x'), { detail: 'the search shows a room that is joined by asking or by anyone' }))
    const w = shown()
    await tid(w, 'room-listed').setValue(true)
    await flushPromises()
    expect(tid(w, 'room-owner-error').text()).toContain('joined by asking')
    expect((tid(w, 'room-listed').element as HTMLInputElement).checked).toBe(false)
  })
})
