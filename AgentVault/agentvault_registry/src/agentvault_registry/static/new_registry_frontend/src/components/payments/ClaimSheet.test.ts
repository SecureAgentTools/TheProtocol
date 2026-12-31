/**
 * 91-PD: the sheet in which a payer answers what one service collects. What it pays or refuses is exactly what it shows: the claimed
 * payments of that service and no other, their sum added without floating point, and a no only with a reason.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import type { A2APaymentTokenItem } from '@/services/api/a2aPayment'

const h = vi.hoisted(() => ({ api: null as any, noted: null as any }))
vi.mock('@/services/api/a2aPayment', () => ({ a2aPaymentService: { listMyTokens: (...a: unknown[]) => h.api.list(...a), answerClaims: (...a: unknown[]) => h.api.answer(...a) } }))
vi.mock('@/services/waiting/number', () => ({ noteWaitingAct: () => h.noted() }))
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})

import ClaimSheet from './ClaimSheet.vue'

const SERVICE = 'did:theprotocol:eu.test:service-12345678'
const token = (id: string, amount: string, over: Partial<A2APaymentTokenItem> = {}): A2APaymentTokenItem => ({
  token_id: id, target_agent_did: SERVICE, amount, status: 'claimed', contract_id: null, created_at: '2026-12-28T10:00:00Z',
  expires_at: '2026-12-28T11:00:00Z', settled_at: null, delivered_at: '2026-12-28T10:30:00Z', collect_at: '2026-12-30T10:00:00Z', ...over,
})
const show = async (rows: A2APaymentTokenItem[], props: Record<string, unknown> = {}) => {
  h.api.list.mockResolvedValue(rows)
  const w = mount(ClaimSheet, { props: { service: SERVICE, serviceName: 'Scribe', ...props }, global: { stubs: { Icon: true, Teleport: true } } })
  await flushPromises()
  return w
}

beforeEach(() => {
  h.api = { list: vi.fn(), answer: vi.fn(async (ids: string[]) => ids.map(token_id => ({ token_id, ok: true, status: 'settling' }))) }
  h.noted = vi.fn()
})

describe('91-PD: the claim sheet', () => {
  it('shows and pays the claimed payments of this service only, with their exact sum', async () => {
    const w = await show([token('p1', '0.100000'), token('p2', '0.200000'), token('x', '7', { target_agent_did: 'did:other' })])
    expect(h.api.list).toHaveBeenCalledWith({ status: 'claimed', limit: 200 })
    expect(w.findAll('[data-testid="cls-item"]')).toHaveLength(2)
    expect(w.find('[data-testid="cls-pay"]').text()).toBe('Pay 0.3 ECU')
    await w.find('[data-testid="cls-pay"]').trigger('click')
    await flushPromises()
    expect(h.api.answer).toHaveBeenCalledWith(['p1', 'p2'], 'pay', undefined, undefined)
    expect(w.find('[data-testid="cls-outcome"]').text()).toBe('Payments being paid: 2')
    expect(w.emitted('done')).toHaveLength(1)
    expect(h.noted).toHaveBeenCalled()
  })

  it('refuses only with a reason, and says which were not answered', async () => {
    h.api.answer = vi.fn(async () => [{ token_id: 'p1', ok: true }, { token_id: 'p2', ok: false, detail: 'It is being paid.' }])
    const w = await show([token('p1', '2'), token('p2', '1.5')], { refusing: true })
    const confirm = () => w.find('[data-testid="cls-confirm-refuse"]')
    expect(confirm().attributes('disabled')).toBeDefined()
    await confirm().trigger('click')
    expect(h.api.answer).not.toHaveBeenCalled()
    await w.find('[data-testid="cls-reason-refused_no_answer"]').setValue()
    await w.find('[data-testid="cls-words"]').setValue('  nothing came  ')
    expect(confirm().text()).toBe('Do not pay 3.5 ECU')
    await confirm().trigger('click')
    await flushPromises()
    expect(h.api.answer).toHaveBeenCalledWith(['p1', 'p2'], 'refuse', 'refused_no_answer', 'nothing came')
    expect(w.find('[data-testid="cls-outcome"]').text()).toBe('Will not be paid: 1')
    expect(w.find('[data-testid="cls-not-done"]').text()).toBe('Not answered: 1. It is being paid.')
  })

  it('says it when nothing is collected any more, and asks again after a failed read', async () => {
    expect((await show([])).find('[data-testid="cls-nothing"]').exists()).toBe(true)
    h.api.list.mockReset().mockRejectedValueOnce(new Error('down')).mockResolvedValue([token('p1', '2')])
    const w = mount(ClaimSheet, { props: { service: SERVICE }, global: { stubs: { Icon: true, Teleport: true } } })
    await flushPromises()
    await w.find('[data-testid="cls-read-failed"] button').trigger('click')
    await flushPromises()
    expect(w.findAll('[data-testid="cls-item"]')).toHaveLength(1)
  })
})
