/**
 * V0685 85-PM2 (design 84-PM section 5, Home): Pocket's Home keeps only the REQUEST flow of the quick actions (Request is the second option
 * inside Receive), so the component runs `padless`: no buttons, no ACTING AS line, no hand line; the amount dialog and the outcome line
 * stay, an administrator can open REQUEST by key, and the confirmed request goes to the funding queue exactly as before. The default
 * (the bridge, the desk's pane) is the same bar it was. BASE (85-PM tip): no such mode; Home mounted the whole pad.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

const h = vi.hoisted(() => ({ admin: false, post: vi.fn() }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k) }) }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:me', name: 'Me' }, get isAdmin() { return h.admin } }),
}))
vi.mock('@/stores/staking', () => ({ useStakingStore: () => ({ fetchMyStakingStats: async () => {}, availableRewards: 0 }) }))
vi.mock('@/services/api/teg', () => ({ tegApi: { smartSend: vi.fn() } }))
vi.mock('@/services/api/command', () => ({ fundAgentLocal: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => ({ data: {} })), post: (...a: unknown[]) => h.post(...a) } }))

import BridgeQuickActions from './BridgeQuickActions.vue'

const stubs = { AmountActionModal: true, ActingContextNotice: true }
async function bar(props: Record<string, unknown>): Promise<VueWrapper> {
  const w = mount(BridgeQuickActions, { props: { targetDid: null, currency: 'ECU', ownedDids: ['did:theprotocol:me'], sendMode: 'emit', ...props }, global: { stubs } })
  await flushPromises()
  return w
}
const modal = (w: VueWrapper) => w.findComponent({ name: 'AmountActionModal' })
const open = (w: VueWrapper, key: string) => (w.vm as unknown as { open: (k: string) => void }).open(key)

beforeEach(() => { h.admin = false; h.post.mockReset().mockResolvedValue({ data: { id: 41 } }) })

describe('padless: only the request flow', () => {
  it('draws no pad, no ACTING AS line and no hand line, and no notice until a dialog is open', async () => {
    const w = await bar({ padless: true })
    expect(w.find('.brg-qa-row').exists()).toBe(false)
    for (const k of ['request', 'send', 'vote', 'bid', 'postwork', 'fund']) expect(w.find(`[data-testid="qa-${k}"]`).exists(), k).toBe(false)
    expect(w.find('[data-testid="qa-actor"]').exists()).toBe(false)
    expect(w.find('[data-testid="qa-hand"]').exists()).toBe(false)
    expect(w.findComponent({ name: 'ActingContextNotice' }).exists()).toBe(false)
    expect(modal(w).props('show')).toBe(false)
  })

  it('the host opens REQUEST by key: the dialog names the funding queue, the notice appears, and a confirmed request goes to the queue', async () => {
    const w = await bar({ padless: true })
    open(w, 'request')
    await flushPromises()
    expect(modal(w).props('show')).toBe(true)
    expect(modal(w).props('title')).toBe('Request funding')
    expect(modal(w).props('executorLabel')).toContain('funding queue')
    expect(w.findComponent({ name: 'ActingContextNotice' }).exists()).toBe(true)
    modal(w).vm.$emit('confirm', { amount: '25', reason: '' })
    await flushPromises()
    expect(h.post).toHaveBeenCalledWith('/funding/request', { amount: '25', reason: 'requested from the bridge' })
    expect(w.find('[data-testid="qa-outcome"]').text()).toContain('Funding requested 25 ECU')
    expect(modal(w).props('show')).toBe(false)
  })

  it('an administrator can open REQUEST too (the pad would have shown FUND instead)', async () => {
    h.admin = true
    const w = await bar({ padless: true })
    open(w, 'request')
    await flushPromises()
    expect(modal(w).props('show')).toBe(true)
    expect(modal(w).props('title')).toBe('Request funding')
  })

  it('a send is still the host\'s door: nothing here opens a send dialog', async () => {
    const w = await bar({ padless: true })
    open(w, 'send')
    await flushPromises()
    expect(modal(w).props('show')).toBe(false)
    expect(w.emitted('open-send')).toHaveLength(1)
  })
})

describe('the default bar is the one it was', () => {
  it('a developer gets REQUEST, SEND, VOTE, BID and POST WORK, the acting line and the notice', async () => {
    const w = await bar({})
    expect(w.findAll('.brg-qa-row button').map((b) => b.attributes('data-testid'))).toEqual(['qa-request', 'qa-send', 'qa-vote', 'qa-bid', 'qa-postwork'])
    expect(w.find('[data-testid="qa-actor"]').exists()).toBe(true)
    expect(w.findComponent({ name: 'ActingContextNotice' }).exists()).toBe(true)
  })

  it('an administrator gets FUND, not REQUEST, on the pad', async () => {
    h.admin = true
    const w = await bar({})
    const keys = w.findAll('.brg-qa-row button').map((b) => b.attributes('data-testid'))
    expect(keys[0]).toBe('qa-fund')
    expect(keys).not.toContain('qa-request')
  })
})
