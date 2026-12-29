import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0690 90-RM (C1): a room's panel invites by name, by an address on another registry, or by a link that works once. */
const m = vi.hoisted(() => ({ discover: vi.fn(), handle: vi.fn(), act: vi.fn(), links: vi.fn(), make: vi.fn(), back: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { handleProfile: m.handle, roomAct: m.act, roomLinks: m.links,
  makeRoomLink: m.make, takeBackRoomLink: m.back } }))
vi.mock('@/services/api/discovery', () => ({ discoveryService: { discover: m.discover } }))

import RoomInvite from './RoomInvite.vue'

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const members = [{ key: 'dev:1', name: 'ana' }]
const agent = (did: string, name: string, over: Record<string, any> = {}) => ({ did, name, ...over })
async function shown() {
  const w = mount(RoomInvite, { props: { token: 't', conversationId: 'r1', members }, attachTo: document.body })
  await flushPromises()
  return w
}
async function search(w: any, text: string) {
  await tid(w, 'room-invite-q').setValue(text)
  vi.advanceTimersByTime(400)
  await flushPromises()
}

describe('inviting into a room', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    for (const f of Object.values(m)) f.mockReset()
    m.links.mockResolvedValue({ links: [] })
    m.discover.mockResolvedValue({ results: [] })
    m.handle.mockRejectedValue(Object.assign(new Error('x'), { status: 404 }))
    m.act.mockResolvedValue({ ok: true })
  })
  afterEach(() => { vi.useRealTimers(); document.body.innerHTML = '' })

  it('finds a person by handle and agents by name, and invites each by its key', async () => {
    m.handle.mockResolvedValue({ developer_id: 7, handle: 'kim', display_name: 'Kim' })
    m.discover.mockResolvedValue({ results: [agent('did:theprotocol:a:1', 'kim-helper'),
      agent('did:theprotocol:b:2', 'far-kim', { federation_metadata: { source_registry: 'registry-b' } })] })
    const w = await shown()
    await search(w, '@kim')
    expect(m.handle).toHaveBeenCalledWith('kim')
    expect(tid(w, 'room-invite-row-dev:7').text()).toContain('Kim')
    expect(tid(w, 'room-invite-row-agt:did:theprotocol:a:1').exists()).toBe(true)
    expect(tid(w, 'room-invite-row-agt:did:theprotocol:b:2').exists()).toBe(false)     // another registry: by its address
    await tid(w, 'room-invite-go-dev:7').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('t', 'r1', { action: 'invite', member: 'dev:7' })
    expect(tid(w, 'room-invite-done').text()).toContain('Kim')
    expect(w.emitted('invited')).toHaveLength(1)
  })

  it('somebody in the room already has no button, and nobody found is said', async () => {
    m.handle.mockResolvedValue({ developer_id: 1, handle: 'ana', display_name: 'ana' })
    const w = await shown()
    await search(w, 'ana')
    expect(tid(w, 'room-invite-go-dev:1').exists()).toBe(false)
    expect(tid(w, 'room-invite-row-dev:1').text()).toContain('in the room')
    m.handle.mockRejectedValue(Object.assign(new Error('x'), { status: 404 }))
    await search(w, 'zzz')
    expect(tid(w, 'room-invite-nobody').exists()).toBe(true)
  })

  it('invites an address on another registry, and shows a refusal in the registry\'s words', async () => {
    const w = await shown()
    await tid(w, 'room-invite-address').setValue('lena@other.example')
    await tid(w, 'room-invite-address-form').trigger('submit')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('t', 'r1', { action: 'invite', member: 'lena@https://other.example' })
    m.act.mockRejectedValue(Object.assign(new Error('x'), { detail: 'this person takes new threads only from contacts' }))
    await tid(w, 'room-invite-address').setValue('did:theprotocol:x:9@https://other.example')
    await tid(w, 'room-invite-address-form').trigger('submit')
    await flushPromises()
    expect(tid(w, 'room-invite-error').text()).toContain('only from contacts')
  })

  it('makes a link that is shown once, with the secret behind the #', async () => {
    m.make.mockResolvedValue({ link_id: 'l1', secret: 'abcdefghijklmnopqrstuvwxyz012345', host_registry: 'https://a.example',
      ends_at: '2027-01-05T10:00:00+00:00' })
    const w = await shown()
    expect(tid(w, 'room-link-made').exists()).toBe(false)
    await tid(w, 'room-link-make').trigger('click')
    await flushPromises()
    const shownUrl = tid(w, 'room-link-url').text()
    expect(shownUrl).toContain('#/ourchat?roomlink=abcdefghijklmnopqrstuvwxyz012345&host=https%3A%2F%2Fa.example')
    expect(shownUrl.split('#')[0]).not.toContain('abcdefgh')
    expect(tid(w, 'room-link-made').text()).toContain('once')
    await w.setProps({ conversationId: 'r2' })
    await flushPromises()
    expect(tid(w, 'room-link-made').exists()).toBe(false)                          // another room never shows this one's
  })

  it('lists the open links and takes one back', async () => {
    m.links.mockResolvedValue({ links: [{ link_id: 'l7', made_by_name: 'max', mine: false, made_at: '2027-01-01T10:00:00+00:00',
      ends_at: '2027-01-08T10:00:00+00:00' }] })
    m.back.mockResolvedValue({ ok: true })
    const w = await shown()
    expect(tid(w, 'room-link-l7').text()).toContain('max')
    await tid(w, 'room-link-back-l7').trigger('click')
    await flushPromises()
    expect(m.back).toHaveBeenCalledWith('t', 'r1', 'l7')
    expect(m.links).toHaveBeenCalledTimes(2)
  })
})
