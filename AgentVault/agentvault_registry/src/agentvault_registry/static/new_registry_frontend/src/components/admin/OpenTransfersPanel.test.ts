/**
 * 90-HS: the administrator's list of the two-phase sends whose end nobody knows for more than an hour (GET /teg/open-transfers).
 * It is drawn when there is one, or when the list cannot be read; with none it draws nothing. A failed read is never an empty list.
 * One act: have a send's units given back (POST /teg/open-transfers/{id}/return), with a reason, and each answer said in words.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a), post: (...a: unknown[]) => h.post(...a) } }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))

import OpenTransfersPanel from './OpenTransfersPanel.vue'
import en from '@/i18n/locales/en.json'

const row = (over: Record<string, unknown> = {}) => ({
  transfer_id: 't-1', payer_did: 'did:theprotocol:eu:payer', receiver_did: 'did:theprotocol:asia:receiver', amount: '12.5',
  target_registry_id: 'r', sent_at: '2026-12-27T01:00:00+00:00', asked_at: '2026-12-27T02:00:00+00:00', said: 'not_known', ...over,
})

let w: VueWrapper | null = null
async function panel() {
  w = mount(OpenTransfersPanel)
  for (let i = 0; i < 3; i++) await flushPromises()
  return w
}

beforeEach(() => { h.get.mockReset(); h.post.mockReset() })
afterEach(() => { w?.unmount(); w = null })

describe('OpenTransfersPanel', () => {
  it('asks its own route once and draws nothing when no send waits', async () => {
    h.get.mockResolvedValue({ data: { count: 0, rows: [] } })
    const p = await panel()
    expect(h.get.mock.calls).toEqual([['/teg/open-transfers']])
    expect(p.find('[data-testid="otp-root"]').exists()).toBe(false)
  })

  it('draws each send that waits, with what is known, and offers the act only where it has not arrived', async () => {
    h.get.mockResolvedValue({ data: { count: 2, rows: [row(), row({ transfer_id: 't-2', receiver_did: null, amount: null, said: 'arrived_unrecorded' })] } })
    const p = await panel()
    const first = p.find('[data-testid="otp-row-t-1"]').text()
    expect(first).toContain('12.5 ECU')
    expect(first).toContain('did:theprotocol:eu:payer')
    expect(first).toContain('did:theprotocol:asia:receiver')
    expect(first).toContain(en.openTransfers.saidNotKnown)
    expect(p.find('[data-testid="otp-row-t-2"]').text()).toContain(en.openTransfers.saidUnrecorded)
    expect(p.find('[data-testid="otp-row-t-2"]').text()).toContain('?')
    expect(p.findAll('button').map(b => b.attributes('data-testid'))).toEqual(['otp-return-t-1'])
  })

  it('offers no return for a payment inside this network, and says when another one stands under its number', async () => {
    h.get.mockResolvedValue({ data: { count: 2, rows: [row({ rail: 'local', target_registry_id: null }),
      row({ transfer_id: 't-2', rail: 'local', said: 'other_move' })] } })
    const p = await panel()
    expect(p.find('[data-testid="otp-row-t-1"]').text()).toContain(en.openTransfers.saidNotKnown)
    expect(p.find('[data-testid="otp-row-t-2"]').text()).toContain(en.openTransfers.saidOtherMove)
    expect(p.findAll('button')).toHaveLength(0)
  })

  it('offers no return for an exchange between two units, which the registry ends by itself', async () => {
    h.get.mockResolvedValue({ data: { count: 2, rows: [row({ rail: 'fx', said: 'unknown' }), row({ transfer_id: 't-2', rail: 'fx', said: 'disagree' })] } })
    const p = await panel()
    expect(p.find('[data-testid="otp-row-t-1"]').text()).toContain(en.openTransfers.saidNotKnown)
    expect(p.findAll('button')).toHaveLength(0)
  })

  it('says that the list could not be read, and reads it again on a press', async () => {
    h.get.mockRejectedValueOnce(new Error('503')).mockResolvedValue({ data: { count: 1, rows: [row()] } })
    const p = await panel()
    expect(p.find('[data-testid="otp-error"]').text()).toContain(en.openTransfers.failed)
    await p.find('[data-testid="otp-retry"]').trigger('click')
    for (let i = 0; i < 3; i++) await flushPromises()
    expect(p.find('[data-testid="otp-error"]').exists()).toBe(false)
    expect(p.find('[data-testid="otp-row-t-1"]').exists()).toBe(true)
  })

  it('takes an answer without rows for a failed read, not for an empty list', async () => {
    h.get.mockResolvedValue({ data: { count: 0 } })
    const p = await panel()
    expect(p.find('[data-testid="otp-error"]').exists()).toBe(true)
  })

  const one = { data: { count: 1, rows: [row()] } }
  const none = { data: { count: 0, rows: [] } }
  const settle = async () => { for (let i = 0; i < 4; i++) await flushPromises() }
  async function formWith(reason: string) {
    const p = await panel()
    await p.find('[data-testid="otp-return-t-1"]').trigger('click')
    await p.find('[data-testid="otp-reason"]').setValue(reason)
    await p.find('[data-testid="otp-form-t-1"]').trigger('submit')
    await settle()
    return p
  }

  it('sends nothing before the form is sent, and nothing without a reason', async () => {
    h.get.mockResolvedValue(one)
    const p = await panel()
    await p.find('[data-testid="otp-return-t-1"]').trigger('click')
    expect(p.find('[data-testid="otp-form-t-1"]').text()).toContain(en.openTransfers.returnExplain)
    await p.find('[data-testid="otp-reason"]').setValue('  x ')
    await p.find('[data-testid="otp-form-t-1"]').trigger('submit')
    await settle()
    expect(p.find('[data-testid="otp-refusal"]').text()).toBe(en.openTransfers.returnReasonShort)
    await p.find('[data-testid="otp-cancel"]').trigger('click')
    expect(p.find('[data-testid="otp-form-t-1"]').exists()).toBe(false)
    expect(h.post).not.toHaveBeenCalled()
  })

  it.each([
    ['returned', en.openTransfers.returnedDone],
    ['arrived', en.openTransfers.arrivedDone],
  ])('says what was done (%s), also when its row has left the list', async (outcome, words) => {
    h.get.mockResolvedValueOnce(one).mockResolvedValue(none)
    h.post.mockResolvedValue({ data: { transfer_id: 't-1', outcome } })
    const p = await formWith('  the other network   removed us ')
    expect(h.post.mock.calls).toEqual([['/teg/open-transfers/t-1/return', { reason: 'the other network removed us' }]])
    expect(h.get).toHaveBeenCalledTimes(2)
    expect(p.find('[data-testid="otp-done"]').text()).toBe(words)
    expect(p.find('[data-testid="otp-row-t-1"]').exists()).toBe(false)
  })

  it.each([
    [{ response: { status: 409, data: { detail: 'not_open: not such a send' } } }, en.openTransfers.notOpen],
    [{ response: { status: 503, data: { detail: 'no_word: it did not say' } } }, en.openTransfers.noWord],
    [{ response: { status: 503, data: { detail: 'not_known: no answer' } } }, en.openTransfers.notKnown],
    [{ response: { status: 403, data: { detail: 'treasury admin required' } } }, en.openTransfers.refused],
    [{ message: 'Network Error' }, en.openTransfers.notKnown],
  ])('says in words why it was not done, and keeps the row (%o)', async (failure, words) => {
    h.get.mockResolvedValue(one)
    h.post.mockRejectedValue(failure)
    const p = await formWith('the other network removed us')
    expect(p.find('[data-testid="otp-refusal"]').text()).toBe(words)
    expect(p.find('[data-testid="otp-done"]').exists()).toBe(false)
    expect(p.find('[data-testid="otp-row-t-1"]').exists()).toBe(true)
  })

  it('takes a 200 without an outcome for no answer', async () => {
    h.get.mockResolvedValue(one)
    h.post.mockResolvedValue({ data: {} })
    const p = await formWith('the other network removed us')
    expect(p.find('[data-testid="otp-refusal"]').text()).toBe(en.openTransfers.notKnown)
    expect(p.find('[data-testid="otp-done"]').exists()).toBe(false)
  })
})
