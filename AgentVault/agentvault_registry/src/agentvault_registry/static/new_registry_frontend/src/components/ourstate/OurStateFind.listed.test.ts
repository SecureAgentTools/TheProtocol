import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0690 90-RM (C15): "Find someone" also finds rooms whose owner lists them and organizations that agreed to be listed. A
 * room is joined (or asked for) from its row; an organization's row leads to its page. The harness is
 * OurStateFind.handleLookup.test.ts's.
 */
const h = vi.hoisted(() => ({ rooms: vi.fn(), join: vi.fn(), orgs: vi.fn(), discover: vi.fn(), push: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listedRooms: h.rooms, joinRoomHere: h.join } }))
vi.mock('@/services/api/discovery', () => ({ discoveryService: { discover: h.discover } }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listListedOrganizations: h.orgs } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok' }) }))
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref('/pocket/ourstate') }) }
})
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, path: '/pocket/ourstate' }),
  useRouter: () => ({ push: h.push, replace: vi.fn().mockResolvedValue(undefined) }),
}))

import OurStateFind from './OurStateFind.vue'

const Link = { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' }
const opts = { global: { stubs: { Icon: true, UserAvatar: true, OurStateIdentity: true, Teleport: true, teleport: true, RouterLink: Link, 'router-link': Link } } }
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const room = (id: string, over: Record<string, any> = {}) => ({ conversation_id: id, address: `room:${id}@https://a.example`, title: `Room ${id}`,
  topic: null, owner: 'ana', members: 3, join_rule: 'anyone', ...over })
async function lane(name: 'rooms' | 'orgs') {
  const w = mount(OurStateFind, opts)
  await flushPromises()
  await tid(w, `os-find-lane-${name}`).trigger('click')
  await flushPromises()
  return w
}

describe('rooms and organizations in "Find someone"', () => {
  beforeEach(() => {
    for (const f of Object.values(h)) f.mockReset()
    h.discover.mockResolvedValue({ results: [], total: 0 })
    h.push.mockResolvedValue(undefined)
  })

  it('lists the rooms with their topic, owner and count, and searches them by a word', async () => {
    h.rooms.mockResolvedValue({ rooms: [room('a', { topic: 'night work' }), room('b', { join_rule: 'request' })] })
    const w = await lane('rooms')
    expect(h.rooms).toHaveBeenCalledWith('tok', '')
    for (const word of ['Room a', 'night work', 'ana', '3']) expect(tid(w, 'os-find-room-a').text(), word).toContain(word)
    expect(tid(w, 'os-find-room-go-a').text()).toBe('Join')
    expect(tid(w, 'os-find-room-go-b').text()).toBe('Ask to join')
    await tid(w, 'os-find-room-q').setValue('night')
    await new Promise((r) => setTimeout(r, 400)); await flushPromises()
    expect(h.rooms).toHaveBeenLastCalledWith('tok', 'night')
  })

  it('a join that seats opens the room; a request says it waits and opens nothing', async () => {
    h.rooms.mockResolvedValue({ rooms: [room('a'), room('b', { join_rule: 'request' })] })
    h.join.mockResolvedValueOnce({ conversation_id: 'a', state: 'active' }).mockResolvedValueOnce({ conversation_id: 'b', state: 'pending' })
    const w = await lane('rooms')
    await tid(w, 'os-find-room-go-a').trigger('click')
    await flushPromises()
    expect(h.join).toHaveBeenCalledWith('tok', 'a')
    expect(h.push).toHaveBeenCalledWith('/pocket/ourstate/a')
    expect(w.emitted('close')).toHaveLength(1)
    const o = await lane('rooms')
    h.push.mockClear()
    await tid(o, 'os-find-room-go-b').trigger('click')
    await flushPromises()
    expect(tid(o, 'os-find-room-note').text()).toContain('moderators decide')
    expect(h.push).not.toHaveBeenCalled()
  })

  it('a refused join says the registry\'s words, and no rooms says so', async () => {
    h.rooms.mockResolvedValue({ rooms: [room('a')] })
    h.join.mockRejectedValue(Object.assign(new Error('x'), { detail: 'this room is full (200 members)' }))
    const w = await lane('rooms')
    await tid(w, 'os-find-room-go-a').trigger('click')
    await flushPromises()
    expect(tid(w, 'os-find-rooms-err').text()).toContain('this room is full')
    h.rooms.mockResolvedValue({ rooms: [] })
    const e = await lane('rooms')
    expect(tid(e, 'os-find-rooms-none').exists()).toBe(true)
  })

  it('lists the listed organizations, narrows them by a word, and each leads to its page', async () => {
    h.orgs.mockResolvedValue({ total: 2, organizations: [
      { id: 'o1', slug: 'night-works', name: 'Night Works', description: 'we fix things' },
      { id: 'o2', slug: 'day-co', name: 'Day Co', description: null }] })
    const w = await lane('orgs')
    expect(JSON.parse(tid(w, 'os-find-org-o1').attributes('data-to')!)).toEqual({ path: '/firms', query: { org: 'night-works' } })
    expect(tid(w, 'os-find-org-o2').exists()).toBe(true)
    await tid(w, 'os-find-org-q').setValue('fix')
    expect(tid(w, 'os-find-org-o1').exists()).toBe(true)
    expect(tid(w, 'os-find-org-o2').exists()).toBe(false)
    await tid(w, 'os-find-org-q').setValue('zzz')
    expect(tid(w, 'os-find-orgs-none').exists()).toBe(true)
  })

  it('a list that cannot be read says so and can be tried again', async () => {
    h.orgs.mockRejectedValueOnce(new Error('down'))
    h.orgs.mockResolvedValue({ total: 0, organizations: [] })
    const w = await lane('orgs')
    const notice = tid(w, 'os-find-orgs-unread')
    expect(notice.exists()).toBe(true)
    await notice.find('button').trigger('click')
    await flushPromises()
    expect(tid(w, 'os-find-orgs-unread').exists()).toBe(false)
  })
})
