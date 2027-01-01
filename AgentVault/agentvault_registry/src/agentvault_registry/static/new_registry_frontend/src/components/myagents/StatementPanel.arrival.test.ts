/**
 * 91-WP (DESIGN_91AR sections 4 and 6): a payment from another registry says who paid, from where, and the payer's note.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ getTransactions: vi.fn(), getBalance: vi.fn(), saved: vi.fn() }))
vi.mock('@/services/api/teg', () => ({ tegApi: { getTransactions: h.getTransactions, getBalance: h.getBalance } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn() }) }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))
vi.mock('@/components/common/csvExport', () => ({ downloadCsv: h.saved }))

import StatementPanel from './StatementPanel.vue'
import en from '@/i18n/locales/en.json'

const ME = 'did:theprotocol:me'
const PAYER = 'did:theprotocol:far.example:payer'
const ORDER = 'gwo_0123456789abcdef01234567'
const CONTRACT = 'ctr_0123456789abcdef01234567'
const arrived = (id: string, arrival: unknown) => ({
  transaction_id: id, transaction_type: 'cross_teg_receive', sender_agent_id: ME, receiver_agent_id: ME, amount: '40',
  fee_amount: '0.2', status: 'completed', timestamp: '2027-01-02T10:00:00Z', attached_message: null, arrival,
})
const order = (id: string, here: boolean) => ({ payer: PAYER, registry: 'Sandbox Beta', note: `guildref:${id}:xf`,
  work: { kind: 'order', id, seq: null, here } })
const ROWS = [
  arrived('a1', order(ORDER, true)),
  arrived('a2', order('gwo_ffffffffffffffffffffffff', false)),
  arrived('a3', { payer: null, registry: null, note: 'thank you', work: null }),
  arrived('a4', { payer: PAYER, registry: 'Sandbox Beta', note: `ctrref:${CONTRACT}:m2:xf:1`,
    work: { kind: 'contract', id: CONTRACT, seq: 2, here: true } }),
  arrived('a5', null),                                          // an older ledger
]

async function statement(rows: unknown[] = ROWS) {
  h.getTransactions.mockResolvedValue({ transactions: rows, total: rows.length })
  h.getBalance.mockResolvedValue({ balance: '200' })
  const w = mount(StatementPanel, { props: { agentDid: ME, hasAgentToken: true }, global: { stubs: { RouterLink: RouterLinkStub } } })
  await w.find('.st-header').trigger('click')
  await flushPromises()
  return w
}
const party = async () => {
  const w = await statement()
  return { w, cells: w.findAll('.st-row .st-cell--party') }
}
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k) => p[k])
const noted = (note: string) => fill(en.arrival.payerNote, { note })

describe('the statement says who paid', () => {
  beforeEach(() => { h.getTransactions.mockReset(); h.getBalance.mockReset(); h.saved.mockReset() })

  it('names the payer, the registry and the order, so two payments of one price are two different lines', async () => {
    const { cells } = await party()
    expect(cells[0].text()).toContain('did:theprotocol:')
    expect(cells[0].text()).toContain(fill(en.arrival.from, { registry: 'Sandbox Beta' }))
    expect(cells[0].text()).toContain(noted(fill(en.arrival.order, { id: ORDER })))
    expect(cells[1].text()).not.toBe(cells[0].text())
  })

  it('links only to what this registry has', async () => {
    const { cells } = await party()
    expect(cells[0].findComponent(RouterLinkStub).props('to')).toBe(`/guild/orders/${ORDER}`)
    expect(cells[1].findComponent(RouterLinkStub).exists()).toBe(false)
    expect(cells[1].text()).toContain('gwo_ffffffffffffffffffffffff')
    expect(cells[3].findComponent(RouterLinkStub).props('to')).toBe(`/guild/contracts/${CONTRACT}`)
    expect(cells[3].text()).toContain(noted(fill(en.arrival.part, { id: CONTRACT, seq: '2' })))
  })

  it('says what it does not know, and shows any other note as the payer wrote it', async () => {
    const { cells } = await party()
    expect(cells[2].text()).toContain(en.arrival.payerUnnamed)
    expect(cells[2].text()).toContain(en.statement.fromElsewhere)
    expect(cells[2].text()).toContain(noted('thank you'))
    expect(cells[4].text()).toBe(en.statement.fromElsewhere)
  })

  it('finds a payment by its order and by the registry it came from', async () => {
    const { w } = await party()
    await w.find('.st-search').setValue(ORDER)
    expect(w.findAll('.st-row')).toHaveLength(1)
    await w.find('.st-search').setValue('sandbox beta')
    expect(w.findAll('.st-row')).toHaveLength(3)
  })

  it('saves the payer as sender, the note as message and the registry in the last column', async () => {
    const { w } = await party()
    await w.find('[aria-label="Export statement as CSV"]').trigger('click')
    const [rows, columns] = h.saved.mock.calls[0]
    expect(columns.slice(-4).map((c: any) => c.label)).toEqual(['sender_registry', 'sent_amount', 'sent_currency', 'rate'])
    const cell = (row: number, label: string) => columns.find((c: any) => c.label === label).value(rows[row])
    expect([cell(0, 'sender'), cell(0, 'sender_registry'), cell(0, 'message')]).toEqual([PAYER, 'Sandbox Beta', `guildref:${ORDER}:xf`])
    expect([cell(2, 'sender'), cell(2, 'sender_registry'), cell(2, 'message')]).toEqual(['', '', 'thank you'])
    expect([cell(4, 'sender'), cell(4, 'sender_registry')]).toEqual(['', ''])
  })
})

// 92-FX: the ledger's sender of an exchange's rows is the exchange's own account, and its note is no one's words
describe('a payment that arrived through the currency exchange', () => {
  beforeEach(() => { h.getTransactions.mockReset(); h.getBalance.mockReset(); h.saved.mockReset() })
  const fx = (id: string, type: string, arrival: unknown) => ({
    ...arrived(id, arrival), transaction_type: type, sender_agent_id: 'did:theprotocol:teg_system_fx_reserve', amount: '0.4975',
    attached_message: 'fxref:0a1b2c3d',
  })
  const EXCHANGED = [
    fx('x1', 'fx_fx_swap_credit', { payer: PAYER, registry: 'Sandbox Beta', note: null, work: null, via: 'exchange',
      sent_amount: '1', sent_currency: 'AVTA', rate: '0.5' }),
    fx('x2', 'fx_fx_swap_credit', { payer: null, registry: null, note: null, work: null, via: 'exchange' }),
    fx('x3', 'fx_fx_swap_refund', null),
  ]
  const sent = fill(en.arrival.sentThrough, { amount: '1', currency: 'AVTA', rate: '0.5' })

  it('says who paid and what was sent, or only that it came through the exchange, and never names the exchange as payer', async () => {
    const w = await statement(EXCHANGED)
    const cells = w.findAll('.st-row .st-cell--party')
    expect(cells[0].text()).toContain('did:theprotocol:')
    expect(cells[0].text()).not.toContain('teg_system')
    expect(cells[0].text()).toContain(fill(en.arrival.from, { registry: 'Sandbox Beta' }))
    expect(cells[0].text()).toContain(sent)
    expect(cells[1].text()).toBe(en.arrival.throughExchange)
    expect(cells[2].text()).toBe(en.statement.cameBack)
  })

  it('saves the payer as sender and what was sent, and not the exchange\'s own note', async () => {
    const w = await statement(EXCHANGED)
    await w.find('[aria-label="Export statement as CSV"]').trigger('click')
    const [rows, columns] = h.saved.mock.calls[0]
    const cell = (row: number, label: string) => columns.find((c: any) => c.label === label).value(rows[row])
    expect(['sender', 'sent_amount', 'sent_currency', 'rate', 'message'].map(l => cell(0, l))).toEqual([PAYER, '1', 'AVTA', '0.5', ''])
    expect(['sender', 'sent_amount', 'message'].map(l => cell(1, l))).toEqual(['', '', ''])
    expect(['sender', 'message'].map(l => cell(2, l))).toEqual(['', ''])
  })
})
