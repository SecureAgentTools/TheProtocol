// The number on a reaction opens who said it.
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import PocketOurStateThread from './PocketOurStateThread.vue'
import { cleanReactions } from '@/services/chat/reactions'

const h = vi.hoisted(() => ({
  auth: { token: 'dev.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null as any },
  chat: {} as any, stream: {} as any,
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/services/api/chat', () => ({ chatApi: new Proxy({}, { get: (_t, k: string) => h.chat[k] || (h.chat[k] = vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: (o: any) => { h.stream = o; return { connected: { value: true } } } }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: 'room-a' }, query: {}, path: '/pocket/ourstate/room-a' }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
}))

const line = (reactions: any[]) => ({ id: 'm1', seq: 1, kind: 'text', body: 'Berth 4 is free.', sender_ptype: 'developer', sender_id: 2,
  sender_name: 'Mira', conversation_id: 'room-a', created_at: '2026-12-28T09:00:00Z', reactions })
let w: any
async function settle(n = 6) { for (let i = 0; i < n; i++) await flushPromises() }
async function open(reactions: any[]) {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [line(reactions)], last_seq: 1, page_bound: 40, kind: 'dm', my_state: 'active',
    my_last_read_seq: 1, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  w = mount(PocketOurStateThread, { global: { stubs: { teleport: true, RouterLink: true } } })
  await settle()
}
const n = (key: string) => w.find(`[data-testid="ost-reactn-1-${key}"]`)
const said = () => w.find('.ost-react-who').text()

beforeEach(() => { setActivePinia(createPinia()); localStorage.clear(); h.chat = {}; h.auth.activeAgent = null })

describe('91-CO: who reacted', () => {
  const rows = [{ key: 'agree', count: 2, mine: false, who: ['ruFFa', 'Tom Vale'], more: 0 },
    { key: 'look', count: 23, mine: false, who: ['Ines'], more: 22 }]

  it('pressing the number shows the names, and again puts them away; pressing it never changes a reaction', async () => {
    await open(rows)
    expect(n('agree').element.tagName).toBe('BUTTON')
    expect(n('agree').attributes('aria-label')).toBe('Agree: 2. Show who.')
    expect(n('agree').attributes('aria-expanded')).toBe('false')
    expect(said()).toBe('')
    await n('agree').trigger('click')
    expect(said()).toBe('Agree: ruFFa, Tom Vale')
    expect(n('agree').attributes('aria-expanded')).toBe('true')
    await n('look').trigger('click')
    expect(said()).toBe('Looking: Ines and 22 more')
    expect(n('agree').attributes('aria-expanded')).toBe('false')
    await n('look').trigger('click')
    expect(said()).toBe('')
    expect(h.chat.addReaction).toBeUndefined()
    expect(h.chat.removeReaction).toBeUndefined()
  })

  it('the names are read out: they stand in a live region that is there before they are', async () => {
    await open(rows)
    expect(w.find('.ost-react-who').attributes('role')).toBe('status')
  })

  it('follows what the thread hears from another device', async () => {
    await open(rows)
    await n('agree').trigger('click')
    h.stream.onReaction({ conversation_id: 'room-a', kind: 'dm', message: { id: 'm1', word: 'agree',
      reactions: [{ key: 'agree', count: 3, who: ['ruFFa', 'Tom Vale', 'Bea Stern'], more: 0 }], by: { ptype: 'developer', id: 2 } } })
    await settle()
    expect(said()).toBe('Agree: ruFFa, Tom Vale, Bea Stern')
  })

  it('a registry that names nobody shows the number alone', async () => {
    await open([{ key: 'agree', count: 2, mine: false }])
    expect(n('agree').element.tagName).toBe('SPAN')
    expect(n('agree').text()).toBe('2')
  })

  it('keeps only names that are words, and never a negative rest', () => {
    expect(cleanReactions([{ key: 'ack', count: 1, who: ['Mira', 7, ''], more: -3 }]))
      .toEqual([{ key: 'ack', count: 1, mine: false, who: ['Mira'], more: 0 }])
  })
})
