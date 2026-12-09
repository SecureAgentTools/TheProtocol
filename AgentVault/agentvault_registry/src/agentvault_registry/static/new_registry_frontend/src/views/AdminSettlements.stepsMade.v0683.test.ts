/**
 * V0683 83-FF: a settlement shows the steps its slash already made (`steps_made`), and a pending one whose approval
 * stopped says what follows; one decision the registry refuses is shown in its words (`message`).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({ list: vi.fn(), reject: vi.fn(), showWarning: vi.fn(), showSuccess: vi.fn() }))
vi.mock('@/services/api/settlementsAdmin', () => ({
  settlementsAdminService: { list: (...a: unknown[]) => h.list(...a), approve: vi.fn(),
    reject: (...a: unknown[]) => h.reject(...a), close: vi.fn() },
}))
vi.mock('@/composables/usePolledData', () => ({
  usePolledData: (fn: () => unknown) => { fn(); return { pause() {}, resume() {} } },
}))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('SBXB') }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showWarning: h.showWarning, showSuccess: h.showSuccess }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import AdminSettlements from './AdminSettlements.vue'

const DEF = 'did:theprotocol:d'
const BOND = { source: 'bond', agent_did: DEF, amount: '40', unlocked: '0', penalty: '0', penalty_moved: '0', done: true,
  tx_id: null, at: '2026-12-07T23:00:00+00:00' }
const row = (id: string, status: string, steps: unknown) => ({
  id, dispute_id: 9, status, complainant_did: 'did:theprotocol:c', defendant_did: DEF, requested_amount: 80,
  slashed_amount: 0, minted_amount: 0, shortfall: 80, is_partial: false, ruling: 'IN_FAVOR_OF_COMPLAINANT',
  origin_registry_url: 'https://origin.test', defendant_registry_url: 'https://here.test', requested_at: '2026-12-07T22:00:00Z',
  slashed_at: null, settled_at: null, error_message: null, steps_made: steps,
})
const stats = { total: 3, pending: 0, settled: 0, slashed: 0, failed: 0, expired: 0, not_delivered: 0, refused: 0, closed: 0,
  total_requested_avt: 240, total_slashed_avt: 0, total_minted_avt: 0 }

let w: VueWrapper | null = null
let rows: ReturnType<typeof row>[] = []
async function desk(...list: ReturnType<typeof row>[]) {
  rows = list
  h.list.mockResolvedValue({ count: rows.length, stats, settlements: rows })
  w = mount(AdminSettlements, { global: { stubs: { Icon: true, SlashOrderPanel: true, PeerAutoSlashPanel: true,
    ConfirmActionModal: true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const feedRow = (id: string) => w!.findAll('.as-feed-row')[rows.findIndex(r => r.id === id)]
async function expand(id: string) {
  await feedRow(id).trigger('click')
  await flushPromises()
  return feedRow(id).find('[data-testid="as-steps-made"]')
}

describe('the steps a settlement\'s slash already made', () => {
  beforeEach(() => { h.list.mockReset(); h.reject.mockReset(); h.showWarning.mockReset(); h.showSuccess.mockReset() })
  afterEach(() => { w?.unmount(); w = null })

  it('shows them, and on a pending settlement what follows', async () => {
    await desk(row('s-pending', 'PENDING_ADMIN_APPROVAL', [BOND]), row('s-done', 'SLASHED', [BOND]))
    const pending = await expand('s-pending')
    expect(pending.text()).toContain('40 of the reputation bond, forfeited')
    expect(pending.text()).toContain('a rejection is refused')
    const done = await expand('s-done')
    expect(done.text()).toContain('40 of the reputation bond, forfeited')
    expect(done.text()).not.toContain('a rejection is refused')
  })

  it('says when they could not be read, and shows nothing when none took something', async () => {
    await desk(row('s-unread', 'PENDING_ADMIN_APPROVAL', null), row('s-none', 'PENDING_ADMIN_APPROVAL', []))
    expect((await expand('s-unread')).text()).toContain('could not be read')
    expect((await expand('s-none')).exists()).toBe(false)
  })

  it("shows one refused rejection in the registry's words", async () => {
    await desk(row('s-pending', 'PENDING_ADMIN_APPROVAL', [BOND]))
    const message = 'This slash already took 40 in a decision that stopped before it ended.'
    h.reject.mockRejectedValueOnce(new AxiosError('Request failed with status code 409', 'ERR_BAD_REQUEST', undefined,
      undefined, { status: 409, statusText: '', headers: {}, config: {},
        data: { error: 'slash_steps_made', message } } as any))
    await feedRow('s-pending').findAll('button').find(b => b.text() === 'Reject')!.trigger('click')
    await flushPromises()
    w!.findComponent({ name: 'ConfirmActionModal' }).vm.$emit('confirm', 'no')
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(h.reject).toHaveBeenCalledWith('s-pending', 'no')
    expect(h.showWarning).toHaveBeenCalledWith('Not rejected', message)
  })
})
