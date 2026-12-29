/**
 * V0689 89-LI: a question asked into an empty room waits unopened. Drawing it on a screen says nothing about a person; its time
 * starts on a touch, a key or a pointer while the page is visible, or on coming in through the push notification.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, ref } from 'vue'

const h = vi.hoisted(() => ({ pending: vi.fn(), ack: vi.fn() }))

vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending,
    pendingIntents: vi.fn(async () => ({ items: [], available: true })),
    receipts: vi.fn(async () => ({ receipts: [], count: 0 })),
    ackChallenge: h.ack,
  },
}))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({
    posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => false),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}),
  }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: false, platformAvailable: ref(false), register: vi.fn(), sign: vi.fn() }),
}))

import DecisionQueue from './DecisionQueue.vue'

enableAutoUnmount(afterEach)

const iso = (ms: number) => new Date(Date.now() + ms).toISOString()
// each case asks under its own number: an opening still on its way from the case before is never counted here
let n = 0
let ID = 'ch-0'
const question = (over: Record<string, unknown> = {}) => ({
  id: ID, mandate_id: 'm-1', action_type: 'a2a.pay', action_ref: 'ref-1', challenge_hash: 'ab',
  facts: { verb: 'a2a.pay', amount: '40', currency: 'ECU', agent_did: 'did:theprotocol:a', mandate_id: 'm-1' },
  created_at: iso(-10_000), expires_at: iso(86_000_000), waits_unopened: true, ...over,
})
const openings = () => h.ack.mock.calls.filter((c: any[]) => c[0] === ID && c[1].opened === true)
const drawn = () => h.ack.mock.calls.some((c: any[]) => c[0] === ID)
let visibility: DocumentVisibilityState = 'visible'

async function queue(rows: unknown[], props: Record<string, unknown> = {}): Promise<VueWrapper> {
  h.pending.mockResolvedValue({ challenges: rows })
  const w = mount(DecisionQueue, { props: { variant: 'phone', ...props } })
  await vi.waitFor(() => expect(drawn()).toBe(true), { timeout: 5000 })     // the drawing is acknowledged: the hash is ready work
  await new Promise(r => setTimeout(r, 60))                                 // and so is an opening an arrival would send
  await settle()
  return w
}
async function settle() { for (let i = 0; i < 6; i++) await flushPromises(); await new Promise(r => setTimeout(r, 0)); await flushPromises() }
// long enough for an opening that would be sent to be sent: "nothing was opened" is only worth saying after it
async function touch(type = 'pointerdown') { window.dispatchEvent(new Event(type)); await new Promise(r => setTimeout(r, 60)); await settle() }
const opened = () => vi.waitFor(() => expect(openings()).toHaveLength(1), { timeout: 5000 })

beforeEach(() => {
  ID = `ch-${++n}`
  visibility = 'visible'
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility })
  h.pending.mockReset()
  h.ack.mockReset()
  h.ack.mockImplementation(async (_id: string, body: any) => (body.opened ? { waits_unopened: false, expires_at: iso(300_000) } : { waits_unopened: true }))
})

describe('a question that waits unopened', () => {
  it('drawn and not touched it is acknowledged, not opened, and says its time has not started', async () => {
    const w = await queue([question()])
    expect(h.ack).toHaveBeenCalledTimes(1)
    expect(openings()).toEqual([])
    expect(w.find('[data-testid="dq-waits"]').text()).toBe('Time starts when you open it')
    expect(w.find('[data-testid="dq-expiry"]').exists()).toBe(false)
  })

  it.each(['pointerdown', 'pointermove', 'keydown', 'touchstart'])('is opened by %s on the visible page, once, with what was shown', async (type) => {
    await queue([question()])
    h.pending.mockResolvedValue({ challenges: [question({ waits_unopened: false, expires_at: iso(300_000) })] })
    await touch(type)
    await opened()
    await touch(type)
    expect(openings()).toHaveLength(1)
    const [id, body] = openings()[0]
    expect(id).toBe(ID)
    expect(body).toMatchObject({ surface: 'device', opened: true, locale: 'en' })
    expect(body.presentation_hash).toMatch(/^[0-9a-f]{64}$/)
  })

  it('then shows its own time', async () => {
    const w = await queue([question()])
    h.pending.mockResolvedValue({ challenges: [question({ waits_unopened: false, expires_at: iso(300_000) })] })
    await touch()
    await vi.waitFor(() => expect(w.find('[data-testid="dq-waits"]').exists()).toBe(false), { timeout: 5000 })
    expect(w.find('[data-testid="dq-expiry"]').text()).toMatch(/^(2[5-9]\d|300)s$/)      // its own five minutes, not the day; a loaded box counts a few off
  })

  it('is not opened while the page is hidden', async () => {
    visibility = 'hidden'
    await queue([question()])
    await touch()
    expect(openings()).toEqual([])
  })

  it('is opened by coming in through the notification, without a further touch', async () => {
    await queue([question()], { arrived: Date.now() })
    await opened()
  })

  it('is opened by a notification tapped while the page was already open', async () => {
    const w = await queue([question()])
    expect(openings()).toEqual([])
    await w.setProps({ arrived: Date.now() })
    await opened()
  })

  it('that was asked later is not opened by an arrival long ago', async () => {
    await queue([question()], { arrived: Date.now() - 60_000 })
    expect(openings()).toEqual([])
  })

  it('that runs its time already is never opened', async () => {
    const w = await queue([question({ waits_unopened: false, expires_at: iso(300_000) })], { arrived: Date.now() })
    await touch()
    expect(openings()).toEqual([])
    expect(w.find('[data-testid="dq-expiry"]').exists()).toBe(true)
  })

  it('is tried again later when the registry did not take the opening, not at every move of the pointer', async () => {
    await queue([question()])
    h.ack.mockImplementation(async (_id: string, body: any) => { if (body.opened) throw new Error('no answer'); return {} })
    await touch('pointermove')
    await opened()
    await touch('pointermove')
    expect(openings()).toHaveLength(1)
  })
})
