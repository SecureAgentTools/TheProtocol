import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0691 91-CO (C3): one sender for everything the page posts. What the box says ("as Harbor Clerk") is who posts: typed lines,
 * files and cards did already; the receipt after a payment, a proposal, "ask back", a shared piece of work, /request and /ping
 * went out with the person's own token. A receipt goes out as whoever paid. The harness is PocketOurStateThread.enterWhileSending's.
 */
const AGENT = 'did:theprotocol:test:harbor-clerk'
const OTHER = 'did:theprotocol:test:tide-scout'
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  auth: { token: 'dev.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null as any },
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const no = () => vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } }))
  const c = { get: no(), post: no(), put: no(), delete: no() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: vi.fn().mockResolvedValue(false), dropThread: vi.fn().mockResolvedValue(undefined),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'dev.tok' }))
vi.mock('@/composables/useChatStream', async () => {
  const { ref } = await import('vue')
  return { useChatStream: () => ({ isConnected: ref(true), disconnect: () => {} }) }
})
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref('/pocket/ourchat') }) }
})
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([]), ensureAgentFor: vi.fn().mockResolvedValue(true),
    noAgentReason: ref(''), sealedLocked: ref(false) }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ params: { id: 'room-a' }, query: {}, path: '/pocket/ourchat/room-a' })
  return {
    useRoute: () => h.route,
    useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'
import OurStateCard from '@/components/ourstate/OurStateCard.vue'
import PocketSend from '@/views/pocket/PocketSend.vue'

const opts = {
  global: {
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true },
  },
}

const card = (id: string, seq: number, sender_ptype: string, sender_id: string | number) => ({
  id, seq, kind: 'card', card: { v: 1, type: 'pay.request', data: { amount: '12', currency: 'ECU' } }, sender_ptype, sender_id,
  sender_name: sender_ptype === 'agent' ? 'Tide Scout' : 'Mira', conversation_id: 'room-a', created_at: '2026-12-28T09:00:00Z',
})

/** the thread, with an agent chosen to speak in it (`as`), or with the person speaking (null) */
async function open(as: string | null = AGENT, messages: any[] = [card('c1', 1, 'developer', 2)]) {
  if (as) {
    h.auth.activeAgent = { did: as, name: 'Harbor Clerk' }
    localStorage.setItem('ourchat.speakAs.room-a', as)
  }
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages, last_seq: messages.length, page_bound: 40, kind: 'dm', my_state: 'active',
    my_last_read_seq: messages.length, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  let seq = 10
  const posted = async (_t: string, conv: string, p: any) => ({ message: {
    id: `m${++seq}`, seq, kind: p?.kind || 'system', body: p?.body || 'ping', card: p?.card, sender_ptype: 'developer', sender_id: 6,
    conversation_id: conv } })
  h.chat.postMessage = vi.fn().mockImplementation(posted)
  h.chat.ping = vi.fn().mockImplementation(async (t: string, conv: string) => posted(t, conv, null))
  const w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
async function settle(n = 6) { for (let i = 0; i < n; i++) await flushPromises() }
async function type(w: any, text: string) { await w.find('[data-testid="ost-input"]').setValue(text); await settle(2) }
async function command(w: any, text: string) { await type(w, text); await w.find('[data-testid="ost-send"]').trigger('click'); await settle() }
const tokens = () => h.chat.postMessage.mock.calls.map((c: any[]) => c[0])
const lastToken = () => tokens()[tokens().length - 1]
const lastCard = () => h.chat.postMessage.mock.calls[h.chat.postMessage.mock.calls.length - 1]![2].card

/** every way the page posts, as a person does it */
const DOORS: Record<string, (w: any) => Promise<void>> = {
  'a typed line': w => command(w, 'hello'),
  '/request': w => command(w, '/request 12'),
  '/ping': w => command(w, '/ping'),
  'a proposal': async w => {
    await command(w, '/propose Build the pier')
    await w.find('[data-testid="ost-propose-post"]').trigger('click'); await settle()
  },
  'ask back': async w => {
    w.findComponent(OurStateCard).vm.$emit('ask-back', { amount: '12', currency: 'ECU', txId: null }); await settle()
    await w.find('[data-testid="ost-askback-go"]').trigger('click'); await settle()
  },
  'a shared piece of work': async w => {
    await (w.vm as any).shareWork({ kind: 'guild.order', ref: 'gwo_1', title: 'Paint the pier', amount: '5', currency: 'ECU', status: 'open' })
    await settle()
  },
}
const posts = () => h.chat.postMessage.mock.calls.length + (h.chat.ping as any).mock.calls.length
const usedToken = () => (h.chat.ping as any).mock.calls.length ? (h.chat.ping as any).mock.calls[0][0] : lastToken()

async function paid(w: any, receipt: Record<string, string>) {
  await command(w, '/pay 5')
  w.findComponent(PocketSend).vm.$emit('sent', { ref: 'tx_1', amount: '5', currency: 'ECU', toDid: OTHER, ...receipt }); await settle()
}

beforeEach(() => {
  setActivePinia(createPinia())
  h.chat = {}
  h.route.params.id = 'room-a'
  h.auth.activeAgent = null
  localStorage.clear()
})
afterEach(() => { document.body.innerHTML = '' })

describe('91-CO one sender for everything the page posts', () => {
  for (const [name, act] of Object.entries(DOORS)) {
    it(`${name} goes out as the sender the box shows`, async () => {
      const w = await open()
      await act(w)
      expect(posts()).toBe(1)
      expect(usedToken()).toBe('agent.tok')
    })
    it(`${name} goes out as the person where the person speaks`, async () => {
      const w = await open(null)
      await act(w)
      expect(posts()).toBe(1)
      expect(usedToken()).toBe('dev.tok')
    })
  }

  it('a receipt goes out as the agent that paid, where that agent speaks here', async () => {
    const w = await open()
    await paid(w, { fromDid: AGENT })
    expect(lastCard().type).toBe('pay.receipt')
    expect(lastToken()).toBe('agent.tok')
  })

  it('a receipt never claims that somebody else paid', async () => {
    for (const [as, receipt] of [[AGENT, { fromDid: OTHER }], [AGENT, {}], [null, { fromDid: AGENT }]] as const) {
      const w = await open(as)
      await paid(w, receipt as Record<string, string>)
      expect(lastCard().type).toBe('pay.receipt')
      expect(lastToken()).toBe('dev.tok')
      w.unmount(); localStorage.clear(); h.auth.activeAgent = null
    }
  })

  it('the list of every posting call of the page, and whom each sends as', () => {
    const src = readFileSync(resolve(__dirname, 'PocketOurStateThread.vue'), 'utf8')
    const firstArguments = [...src.matchAll(/chatApi\.(?:postMessage|ping)\(\s*([A-Za-z_.]+)/g)].map(m => m[1]).sort()
    // what was made for a sender and goes again (a held line, a queued one, "Send again" on a line or a file, a file of a batch),
    // and what one send is made of (its files, a long text as a document, the words), goes as `as`, that sender's token;
    // every other call as the sender the box shows. A new call belongs here AND among the tests of this file; the person's
    // own token (`token.value`) posts nothing. The one exception (92-SP3): a button of the owner's sessions writes the
    // owner's order to the keeper, which obeys the owner's line only (`ownerToken`; PocketOurStateThread.sessions.test).
    expect(firstArguments).toEqual([
      ...Array(8).fill('as'),
      'ownerToken',
      'receiptToken',
      ...Array(7).fill('speakingToken.value'),
    ])
  })
})

describe('91-CO a payment request posted by an agent asks for units for that agent', () => {
  const payTo = async (w: any) => {
    w.findComponent(OurStateCard).vm.$emit('pay', { amount: '12', currency: 'ECU', memo: '' }); await settle()
    return w.findComponent(PocketSend).props('initialTo')
  }

  it('Pay on a request an agent posted fills that agent in', async () => {
    const w = await open(null, [card('c1', 1, 'agent', OTHER)])
    expect(await payTo(w)).toBe(OTHER)
  })

  it('Pay on a person\'s request fills what it filled before: the thread\'s other agent, or nothing', async () => {
    const w = await open(null, [card('c1', 1, 'developer', 2)])
    expect(await payTo(w)).toBeFalsy()
  })

  it('"ask back" says who asks before the press', async () => {
    const w = await open()
    w.findComponent(OurStateCard).vm.$emit('ask-back', { amount: '12', currency: 'ECU', txId: null }); await settle()
    expect(w.find('[data-testid="ost-askback-sheet"]').text()).toContain('Harbor Clerk asks for 12 ECU')
  })

  it('a typed /request says who asks while an agent writes, and nothing while the person writes', async () => {
    const w = await open()
    await type(w, '/request 12')
    expect(w.find('[data-testid="ost-asks"]').text()).toBe('Harbor Clerk asks for 12 ECU')
    await type(w, 'twelve')
    expect(w.find('[data-testid="ost-asks"]').exists()).toBe(false)
    w.unmount(); localStorage.clear(); h.auth.activeAgent = null
    const own = await open(null)
    await type(own, '/request 12')
    expect(own.find('[data-testid="ost-asks"]').exists()).toBe(false)
  })
})

describe('91-CO: what goes again goes as the sender it was made for', () => {
  const lostOnce = (w: any) => {
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(new Error('network')).mockImplementation(async (_t: string, conv: string, p: any) => ({
      message: { id: 'm50', seq: 50, kind: p.kind, body: p.body, card: p.card, client_ref: p.client_ref, sender_ptype: 'agent', sender_id: AGENT, conversation_id: conv } }))
    return w
  }
  /** the person turns the box back to themselves before pressing "Send again" */
  async function speakAsYou(w: any) {
    ;(w.vm as any).chooseSpeaker(null)
    await settle()
    expect(w.find('[data-testid="ost-speaker"]').attributes('data-speaker')).toBe('you')
  }

  it('a line', async () => {
    const w = lostOnce(await open(AGENT))
    await command(w, 'from the clerk')
    await speakAsYou(w)
    await w.find('.ost-pending .ost-pending-again').trigger('click')
    await settle()
    expect(tokens()).toEqual(['agent.tok', 'agent.tok'])
  })

  it('a file, by its button and by Send', async () => {
    for (const press of ['.ost-chip .ost-pending-again', '[data-testid="ost-send"]']) {
      const w = lostOnce(await open(AGENT))
      h.chat.uploadAttachment = vi.fn().mockResolvedValue({ card: { v: 1, type: 'media', data: { name: 'a.txt' } } })
      const input = w.find('[data-testid="ost-file"]').element as HTMLInputElement
      Object.defineProperty(input, 'files', { value: [new File(['x'], 'a.txt', { type: 'text/plain' })], configurable: true })
      await w.find('[data-testid="ost-file"]').trigger('change')
      await settle()
      await w.find('[data-testid="ost-send"]').trigger('click')
      await settle()
      await speakAsYou(w)
      await w.find(press).trigger('click')
      await settle()
      expect(tokens()).toEqual(['agent.tok', 'agent.tok'])
      w.unmount()
      localStorage.clear()
    }
  })
})
