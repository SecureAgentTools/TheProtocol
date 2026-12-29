/**
 * 90-HL: only a completed row moved anything. A failed or a waiting one is listed and says which it is, and counts nowhere:
 * not in the sum, the running balance or the chart.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ getTransactions: vi.fn(), getBalance: vi.fn() }))
vi.mock('@/services/api/teg', () => ({ tegApi: { getTransactions: h.getTransactions, getBalance: h.getBalance } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn() }) }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))

import StatementPanel from './StatementPanel.vue'
import en from '@/i18n/locales/en.json'

const DID = 'did:theprotocol:me'
const OTHER = 'did:theprotocol:other'
const tx = (id: string, over: Record<string, unknown>) => ({
  transaction_id: id, transaction_type: 'transfer', amount: '25', fee_amount: '0', sender_agent_id: OTHER, receiver_agent_id: DID,
  status: 'completed', timestamp: '2026-10-05T10:00:00Z', ...over,
})
// newest first, as the route lists them: a waiting one, a failed one, and the one that moved
const ROWS = [
  tx('t-waiting', { status: 'pending', amount: '7', timestamp: '2026-10-07T10:00:00Z' }),
  tx('t-failed', { status: 'failed', amount: '40', fee_amount: '1', sender_agent_id: DID, receiver_agent_id: OTHER, timestamp: '2026-10-06T10:00:00Z' }),
  tx('t-made', {}),
]

async function statement() {
  h.getTransactions.mockResolvedValue({ transactions: ROWS, total: ROWS.length })
  h.getBalance.mockResolvedValue({ balance: '25' })
  const w = mount(StatementPanel, { props: { agentDid: DID, hasAgentToken: true } })
  await w.find('.st-header').trigger('click')
  await flushPromises()
  return w
}

describe("My Agents' Statement with a row that moved nothing", () => {
  beforeEach(() => { h.getTransactions.mockReset(); h.getBalance.mockReset() })

  it('sums the completed rows only, so that it reconciles with the balance', async () => {
    const w = await statement()
    expect(w.find('.st-pill--ok').exists(), 'the sum took in a row that moved nothing').toBe(true)
    expect(w.text()).not.toContain('Mismatch')
  })

  it('lists them with what they are, and their amount without a sign', async () => {
    const w = await statement()
    expect(w.find('[data-testid="st-state-t-failed"]').text()).toBe(en.statement.stateFailed)
    expect(w.find('[data-testid="st-state-t-waiting"]').text()).toBe(en.statement.stateWaiting)
    expect(w.find('[data-testid="st-state-t-made"]').exists()).toBe(false)
    const amounts = w.findAll('.st-row .st-cell--amount').map(c => c.text())
    expect(amounts).toEqual(['7', '40', '+25'])
  })

  it('carries the running balance through them unchanged, in the list and in the chart', async () => {
    const w = await statement()
    expect(w.findAll('.st-row .st-cell--bal').map(c => c.text())).toEqual(['25', '25', '25'])
    const meta = w.findAll('.st-chart-meta-val').map(c => c.text())
    expect(meta.slice(1)).toEqual(['25', '25'])          // the chart's lowest and highest
  })
})
