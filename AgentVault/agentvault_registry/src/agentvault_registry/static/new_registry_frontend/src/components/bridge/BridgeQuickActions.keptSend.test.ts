/**
 * §REPATLANE-7 (after V0606): the quick send that the bridge and the desk's Quick actions pane both mount keeps one
 * Idempotency-Key per request. An answer that never came (a network error, a 5xx) may have been the payment: the outcome
 * says it is not known yet, and pressing send again asks with the SAME key; the registry's answer given again
 * under that key (Idempotent-Replayed) says the first press had already gone through, with the payment's reference (the
 * answer's transfer_id). A refusal frees the key, and so does a send that was answered: the next press is a new request.
 * Lifecycle 95 drives Pocket's sheet this way on a phone; no lifecycle reaches this desktop twin, so this pins it.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { markReplayed } from '@/services/money/sendOutcome'

const h = vi.hoisted(() => ({ smartSend: null as any, keys: 0 }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k) }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:payer', name: 'Payer' }, isAdmin: false }) }))
vi.mock('@/stores/staking', () => ({ useStakingStore: () => ({ fetchMyStakingStats: async () => {}, availableRewards: 0 }) }))
vi.mock('@/services/api/teg', () => ({ tegApi: { smartSend: (...a: unknown[]) => h.smartSend(...a) } }))
vi.mock('@/services/api/idempotencyKey', () => ({ newIdempotencyKey: () => `key-${++h.keys}` }))
vi.mock('@/services/api/command', () => ({ fundAgentLocal: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => ({ data: {} })), post: vi.fn() } }))

import BridgeQuickActions from './BridgeQuickActions.vue'

const TX = '4e56d624-b776-460f-9dbc-83b64efdacd7'
const PAYEE = 'did:theprotocol:6f1c2a9e-0b3d-4c55-9a7e-2f4d8c1b7e30'

/** no response at all: not an answer, so the value may have moved */
function lost(): Error {
  return Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })
}
function answered(status: number, detail: string): Error {
  return Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })
}
const first = () => markReplayed({ ok: true, method: 'local', status: 'completed', transfer_id: TX }, {})
const again = () => markReplayed({ ok: true, method: 'local', status: 'completed', transfer_id: TX }, { 'idempotent-replayed': 'true' })

async function bar(): Promise<VueWrapper> {
  const w = mount(BridgeQuickActions, {
    props: { targetDid: PAYEE, targetName: 'Payee', currency: 'SBXA' },
    global: { stubs: { AmountActionModal: true, ActingContextNotice: true } },
  })
  await flushPromises()
  await w.find('[data-testid="qa-send"]').trigger('click')
  expect(w.findComponent({ name: 'AmountActionModal' }).props('show'), 'SEND opens its amount dialog').toBe(true)
  return w
}

async function press(w: VueWrapper, amount = '0.5'): Promise<string> {
  w.findComponent({ name: 'AmountActionModal' }).vm.$emit('confirm', { amount, reason: '' })
  await flushPromises()
  return w.find('[data-testid="qa-outcome"]').text()
}

function keysAsked(): string[] {
  return h.smartSend.mock.calls.map((c: unknown[]) => (c[1] as { idempotencyKey: string }).idempotencyKey)
}

describe("the quick send's key when an answer is lost", () => {
  beforeEach(() => { h.keys = 0; window.sessionStorage.clear() })

  it('a lost answer may have been the payment; the next press asks with the same key and is told the first had gone through', async () => {
    h.smartSend = vi.fn().mockRejectedValueOnce(lost()).mockResolvedValueOnce(again())
    const w = await bar()
    const said = await press(w)
    expect(said).toContain('Not known yet')
    expect(said).not.toContain('Failed')
    expect(w.findComponent({ name: 'AmountActionModal' }).props('show'), 'the dialog stays open for the second press').toBe(true)
    const then = await press(w)
    expect(keysAsked(), 'the second press is the same request').toEqual(['key-1', 'key-1'])
    expect(then).toContain('Sent 0.5 SBXA')
    expect(then, "the payment's reference").toContain(TX.slice(0, 12))
    expect(then).toContain('your first press had already gone through')
  })

  it('a 4xx that says the payment may have moved keeps the key too', async () => {
    h.smartSend = vi.fn()
      .mockRejectedValueOnce(answered(409, 'route 5164295b (outcome not known): nothing refunded, held'))
      .mockResolvedValueOnce(again())
    const w = await bar()
    expect(await press(w)).toContain('Not known yet')
    await press(w)
    expect(keysAsked()).toEqual(['key-1', 'key-1'])
  })

  it("V0688 87-FU: an answer with the registry's own sentence shows it beside the outcome, and the key still stays", async () => {
    const SAID = 'The ledger of the receiving network could not be read: nothing was moved.'
    h.smartSend = vi.fn().mockRejectedValueOnce(answered(503, SAID)).mockResolvedValueOnce(again())
    const w = await bar()
    const said = await press(w)
    expect(said).toContain('Not known yet')
    expect(said, "the registry's sentence stands beside it").toContain(SAID)
    await press(w)
    expect(keysAsked(), 'the classification is the same: the key stays').toEqual(['key-1', 'key-1'])
  })

  it('V0688 87-FU: an answer with no sentence of its own adds nothing', async () => {
    h.smartSend = vi.fn().mockRejectedValueOnce(lost())
    const w = await bar()
    const said = await press(w)
    expect(said).toContain('Not known yet')
    expect(said.trim().endsWith('never pays twice.')).toBe(true)
  })

  it('control: a first answer names its reference and does not say it was given again', async () => {
    h.smartSend = vi.fn().mockResolvedValueOnce(first())
    const w = await bar()
    const said = await press(w)
    expect(said).toContain('Sent 0.5 SBXA')
    expect(said).toContain(TX.slice(0, 12))
    expect(said).not.toContain('already gone through')
  })

  it('a refusal frees the key: the next press is a new request', async () => {
    h.smartSend = vi.fn().mockRejectedValueOnce(answered(400, 'Insufficient balance')).mockResolvedValueOnce(first())
    const w = await bar()
    expect(await press(w)).toContain('Failed: Insufficient balance')
    await w.find('[data-testid="qa-send"]').trigger('click')
    await press(w)
    expect(keysAsked()).toEqual(['key-1', 'key-2'])
  })

  it('V0689 89-NT: once not known, a later refusal is about the later press only: it reads "Not known yet" and the key stays', async () => {
    h.smartSend = vi.fn()
      .mockRejectedValueOnce(lost())
      .mockRejectedValueOnce(answered(401, 'Could not validate credentials'))
      .mockRejectedValueOnce(answered(429, 'Rate limit exceeded'))
      .mockRejectedValueOnce(answered(422, 'Unprocessable'))
      .mockResolvedValueOnce(again())
    const w = await bar()
    await press(w)
    for (const reason of ['Could not validate credentials', 'Rate limit exceeded', 'Unprocessable']) {
      const said = await press(w)
      expect(said).toContain('Not known yet')
      expect(said, 'the reason stands beside it').toContain(reason)
      expect(said).not.toContain('Failed')
    }
    await press(w)
    expect(keysAsked()).toEqual(['key-1', 'key-1', 'key-1', 'key-1', 'key-1'])
  })

  it('V0689 89-NT: the key survives a reload of the tab, and what was not answered is still not known', async () => {
    h.smartSend = vi.fn().mockRejectedValueOnce(lost()).mockRejectedValueOnce(answered(409, 'the route changed')).mockResolvedValueOnce(again())
    await press(await bar())
    const reloaded = await bar()
    expect(await press(reloaded)).toContain('Not known yet')
    await press(reloaded)
    expect(keysAsked()).toEqual(['key-1', 'key-1', 'key-1'])
    expect(window.sessionStorage.getItem('tp.send.bridge'), 'answered: nothing is left').toBeNull()
  })

  it('V0689 89-NT: a 2xx that says "failed, nothing moved" reads Failed, never Sent, and frees the key', async () => {
    const failed = { ok: true, method: '2pc', status: 'failed', transfer_id: TX, detail: { status: 'failed', error_message: 'The earlier send did not go through (no funds moved).' } }
    h.smartSend = vi.fn().mockRejectedValueOnce(lost()).mockResolvedValueOnce(failed).mockResolvedValueOnce(first())
    const w = await bar()
    await press(w)
    const said = await press(w)
    expect(said).toContain('Failed: The earlier send did not go through')
    expect(said).not.toContain('Sent')
    await press(w)
    expect(keysAsked()).toEqual(['key-1', 'key-1', 'key-2'])
  })

  it('V0689 89-NT: a "failed" that does not say that nothing moved is not known, and keeps the key', async () => {
    h.smartSend = vi.fn().mockResolvedValueOnce({ ok: true, status: 'failed', transfer_id: TX, detail: { status: 'failed', error_message: 'a timeout' } }).mockResolvedValueOnce(again())
    const w = await bar()
    expect(await press(w)).toContain('Not known yet')
    await press(w)
    expect(keysAsked()).toEqual(['key-1', 'key-1'])
  })

  it('a send that was answered frees the key: the same amount to the same agent again is a second payment, on purpose', async () => {
    h.smartSend = vi.fn().mockResolvedValueOnce(first()).mockResolvedValueOnce(first())
    const w = await bar()
    await press(w)
    await w.find('[data-testid="qa-send"]').trigger('click')
    await press(w)
    expect(keysAsked()).toEqual(['key-1', 'key-2'])
  })
})
