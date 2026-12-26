/**
 * V0688 87-FU: the Send sheet says "outcome unknown" when a send got a 5xx, and shows the registry's own sentence beside it where the
 * registry gave one. The classification is the same (the key stays, so a second press cannot pay twice).
 * BASE (f7c4f65a0): the sheet showed its own sentence only, also when the registry had said that nothing was moved.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const h = vi.hoisted(() => ({ smartSend: null as any, keys: 0 }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null }) }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({
    credAgents: computed(() => [{ did: 'did:theprotocol:mine', name: 'Mine' }]), noAgentReason: ref(''), ensureAgentFor: vi.fn(async () => true),
  }),
}))
vi.mock('@/composables/usePocketLock', () => ({ usePocketLock: () => ({ enabled: ref(false) }) }))
vi.mock('@/composables/usePocketNfc', () => ({
  usePocketNfc: () => ({ supported: ref(false), writing: ref(false) }), buildPayUri: () => 'https://example.test/pay', payRef: () => undefined,
}))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ amount: (v: unknown) => String(v) }) }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/composables/useFrameManifest', () => ({ currentOwnCurrency: () => 'ECU' }))
vi.mock('@/services/api/teg', () => ({ tegApi: { smartSend: (...a: unknown[]) => h.smartSend(...a) } }))
vi.mock('@/services/api/idempotencyKey', () => ({ newIdempotencyKey: () => `key-${++h.keys}` }))

import PocketSend from './PocketSend.vue'

const stubs = { Icon: true, ActingContextNotice: true, PayMachineNotice: true, teleport: true, transition: false }
const PAYEE = 'did:theprotocol:6f1c2a9e-0b3d-4c55-9a7e-2f4d8c1b7e30'
const answered = (status: number, detail: string) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })

async function readyToConfirm() {
  const w = mount(PocketSend, { props: { open: true, mode: 'send', ccy: 'ECU' }, global: { stubs } })
  for (let i = 0; i < 3; i++) await flushPromises()
  await w.find('input.ps-mono').setValue(PAYEE)
  await w.find('input.ps-amt').setValue('0.5')
  await w.find('button.ps-primary').trigger('click')
  for (let i = 0; i < 3; i++) await flushPromises()
  return w
}
async function pressSend(w: any): Promise<string> {
  await w.find('button.ps-send').trigger('click')
  for (let i = 0; i < 3; i++) await flushPromises()
  return w.find('[data-testid="ps-unknown-outcome"]').text()
}
const keysOfSends = () => h.smartSend.mock.calls.filter((c: any[]) => c[0].dry_run === false).map((c: any[]) => c[1].idempotencyKey)

describe("the Send sheet's outcome unknown, with the registry's own sentence", () => {
  it('a 5xx with a sentence: the sheet says it may have gone through, and the registry\'s sentence stands beside it; the key stays', async () => {
    const SAID = 'The ledger of the receiving network could not be read: nothing was moved.'
    h.smartSend = vi.fn(async (body: any) => { if (body.dry_run) return { method: 'local', ok: true }; throw answered(503, SAID) })
    const w = await readyToConfirm()
    const said = await pressSend(w)
    expect(said).toContain('may have gone through')
    expect(said).toContain(SAID)
    await pressSend(w)
    expect(keysOfSends(), 'the second press is the same request').toEqual(['key-1', 'key-1'])
  })

  it('no answer at all: the sheet\'s own sentence alone', async () => {
    h.smartSend = vi.fn(async (body: any) => { if (body.dry_run) return { method: 'local', ok: true }; throw Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' }) })
    const w = await readyToConfirm()
    const said = await pressSend(w)
    expect(said).toContain('may have gone through')
    expect(said.trim().endsWith('never pays twice.')).toBe(true)
  })
})
