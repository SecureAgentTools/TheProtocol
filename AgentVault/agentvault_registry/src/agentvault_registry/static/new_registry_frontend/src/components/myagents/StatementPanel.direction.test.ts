/**
 * 91-AR: a payment from another registry stands in the ledger with the receiver as its sender too, and a payment to another
 * registry also leaves a `lock` row from the payer to itself. The statement shows which way units really moved, so that its
 * running balance ends at the balance. The rows are shaped as the ledger answers them.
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
import { movedBy, otherParty, RETURNED_FROM } from '@/utils/ledgerDirection'

const ME = 'did:theprotocol:me'
const PAYER = 'did:theprotocol:far.example:payer'
const WORKER = 'did:theprotocol:worker'
const FAR = 'did:theprotocol:far.example:payee'
const tx = (id: string, type: string, from: string, to: string, amount: string, over: Record<string, unknown> = {}) => ({
  transaction_id: id, transaction_type: type, sender_agent_id: from, receiver_agent_id: to, amount, fee_amount: '0',
  status: 'completed', timestamp: `2026-10-${id.slice(1).padStart(2, '0')}T10:00:00Z`, ...over,
})
// newest first, as the list comes: oldest is 1
const ROWS = [
  tx('t8', 'cross_teg_receive', RETURNED_FROM, ME, '10'),                                   // came back
  tx('t7', 'cross_teg_send', ME, FAR, '10'),                                                 // to another registry
  tx('t6', 'lock', ME, ME, '10'),                                                            // its lock row
  tx('t5', 'cross_teg_receive', ME, ME, '30', { fee_amount: '0.15' }),                       // an arrival, payer not named
  tx('t4', 'cross_teg_receive', ME, ME, '5', { arrival: { payer: PAYER, note: null } }),     // an arrival that names it
  tx('t3', 'unlock', ME, ME, '0'),
  tx('t2', 'transfer', ME, WORKER, '20', { fee_amount: '0.1' }),
  tx('t1', 'transfer', WORKER, ME, '100'),
]
const BALANCE = 100 - 20.1 + 5 + 30 - 10 + 10

async function statement() {
  h.getTransactions.mockResolvedValue({ transactions: ROWS, total: ROWS.length })
  h.getBalance.mockResolvedValue({ balance: String(BALANCE) })
  const w = mount(StatementPanel, { props: { agentDid: ME, hasAgentToken: true } })
  await w.find('.st-header').trigger('click')
  await flushPromises()
  return w
}
const col = (w: Awaited<ReturnType<typeof statement>>, c: string) => w.findAll(`.st-row .st-cell--${c}`).map(x => x.text())

describe("the statement with payments between registries", () => {
  beforeEach(() => { h.getTransactions.mockReset(); h.getBalance.mockReset() })

  it('ends its running balance at the balance', async () => {
    const w = await statement()
    expect(w.text()).not.toContain('Mismatch')
    expect(Number(col(w, 'bal')[0])).toBeCloseTo(BALANCE, 4)
  })

  it('shows each row the way its units moved, and a row that moved none without a sign', async () => {
    const w = await statement()
    expect(col(w, 'amount')).toEqual(['+10', '−10', '10', '+30', '+5', '0', '−20.1', '+100'])
  })

  it('names the other side, never the agent itself', async () => {
    const w = await statement()
    const party = col(w, 'party')
    expect(party[0]).toBe(en.statement.cameBack)
    expect(party[2]).toBe(col(w, 'fee')[2])          // nobody: the same mark as a cell with no fee
    expect(party[3]).toBe(en.statement.fromElsewhere)
    expect(party[4]).toContain('did:theprotocol:')
    expect(party.join(' ')).not.toContain('…:me')
  })

  it('filters in and out by the way the units moved', async () => {
    const w = await statement()
    const chip = (label: string) => w.findAll('.st-chip').find(c => c.text() === label)!
    await chip('In').trigger('click')
    expect(col(w, 'amount')).toEqual(['+10', '+30', '+5', '+100'])
    await chip('Out').trigger('click')
    expect(col(w, 'amount')).toEqual(['−10', '−20.1'])
  })

  it("saves an arrival under its payer, empty where the answer names none", async () => {
    const saved: Blob[] = []
    URL.createObjectURL = vi.fn((b: Blob) => { saved.push(b); return 'blob:statement' }) as typeof URL.createObjectURL
    URL.revokeObjectURL = vi.fn()
    const w = await statement()
    await w.find('[aria-label="Export statement as CSV"]').trigger('click')
    const text = await new Promise<string>((done) => { const r = new FileReader(); r.onload = () => done(String(r.result)); r.readAsText(saved[0]) })
    const senders = text.trim().split(/\r?\n/).slice(1).map(line => line.split(',')[2])
    expect(senders).toEqual([RETURNED_FROM, ME, ME, '', PAYER, ME, ME, WORKER])
  })
})

describe('the one rule', () => {
  it('counts an arrival once, as money in, without its fee', () => {
    expect(movedBy(ROWS[3] as never, ME)).toBe(30)
  })

  it('counts a payment to another registry once', () => {
    expect([ROWS[1], ROWS[2]].reduce((s, r) => s + movedBy(r as never, ME), 0)).toBe(-10)
  })

  it('says of a row from an account to itself that nothing moved', () => {
    expect(movedBy(tx('t9', 'transfer', ME, ME, '3') as never, ME)).toBe(0)
    expect(otherParty(tx('t9', 'transfer', ME, ME, '3') as never, ME)).toEqual({ kind: 'none' })
  })
})
