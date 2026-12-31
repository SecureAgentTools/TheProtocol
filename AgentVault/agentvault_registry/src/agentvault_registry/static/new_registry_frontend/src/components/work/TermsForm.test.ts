// 91-CP: old beside new, a removed part that can be kept, later dates that are no proposal, and what the signer reads.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import TermsForm from './TermsForm.vue'
import TermsCompare from './TermsCompare.vue'
import WorkWays from './WorkWays.vue'
import { workAct } from '@/services/api/workWays'
import { contractsV2Api } from '@/services/api/contractsV2'

vi.mock('@/services/api/workWays', () => ({ workAct: vi.fn(async () => ({ ok: true })) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { moreTime: vi.fn(async () => ({})) }, agentAuth: vi.fn(async () => ({})) }))

const parts = [{ seq: 3, title: 'Glossary', amount: '10.000000', due_at: '2027-01-09T12:00:00+00:00' },
  { seq: 4, title: 'Cover', amount: '5', due_at: null }]
const form = (side: 'payer' | 'worker' = 'payer') => mount(TermsForm, {
  props: { parts, deadline: '2027-01-31T12:00:00+00:00', currency: 'SBXA', side, payerName: 'Harbor House', workerName: 'Scout' },
})

describe('TermsForm', () => {
  it('says what a changed field was, keeps a removed part as a struck line and names what the units do', async () => {
    const w = form()
    expect(w.find('[data-testid="tf-send"]').attributes('disabled')).toBeDefined()
    await w.get('[data-testid="tf-amount-0"]').setValue('15')
    expect(w.text()).toContain('was 10 SBXA')
    await w.get('[data-testid="tf-remove-1"]').trigger('click')
    expect(w.get('s').text()).toBe('Cover · 5 SBXA')
    expect(w.find('[data-testid="tf-difference"]').exists()).toBe(false)   // 15 is what 10 and 5 were
    await w.get('[data-testid="tf-keep-1"]').trigger('click')
    expect(w.get('[data-testid="tf-difference"]').text()).toBe('5 SBXA more. They are set aside from your wallet when Scout signs.')
    await w.get('[data-testid="terms-form"]').trigger('submit')
    const [terms] = w.emitted('propose')![0] as any[]
    expect(terms.parts[0]).toEqual({ seq: 3, title: 'Glossary', amount: '15', due_at: '2027-01-09T12:00:00+00:00' })
    expect(terms.deadline).toBe('2027-01-31T12:00:00+00:00')
  })

  it('takes a new part and sends the whole list', async () => {
    const w = form('worker')
    await w.get('[data-testid="tf-add"]').trigger('click')
    await w.get('[data-testid="tf-title-2"]').setValue('Figure list')
    expect(w.get('[data-testid="tf-send"]').attributes('disabled')).toBeDefined()
    await w.get('[data-testid="tf-amount-2"]').setValue('5')
    await w.get('[data-testid="terms-form"]').trigger('submit')
    const [terms] = w.emitted('propose')![0] as any[]
    expect(terms.parts.map((p: any) => [p.seq, p.title, p.amount])).toEqual([[3, 'Glossary', '10'], [4, 'Cover', '5'], [undefined, 'Figure list', '5']])
  })

  it('gives a later date of the payer at once, and proposes it when anything else changes or the worker asks', async () => {
    const w = form()
    await w.get('[data-testid="tf-due-0"]').setValue('2027-01-20')
    expect(w.get('[data-testid="tf-send"]').text()).toBe('Give this date')
    await w.get('[data-testid="terms-form"]').trigger('submit')
    expect(w.emitted('give')![0]).toEqual([[{ seq: 3, until: new Date('2027-01-20T23:59:00').toISOString() }]])
    await w.get('[data-testid="tf-due-0"]').setValue('2027-01-02')
    expect(w.get('[data-testid="tf-send"]').text()).toBe('Propose these terms')
    const worker = form('worker')
    await worker.get('[data-testid="tf-due-0"]').setValue('2027-01-20')
    expect(worker.get('[data-testid="tf-send"]').text()).toBe('Propose these terms')
  })

  it('is opened from the block when the read allows it, and the given date goes by the route that gives time', async () => {
    const read = { status: 'in_progress', proposals: [], ways: { payer: { propose: { kinds: ['terms'], held: '15' } } } }
    const w = mount(WorkWays, { props: { workRef: { rail: 'contract', id: 'ctr_1' }, read, side: 'payer', currency: 'SBXA', payerName: 'H', workerName: 'S',
      parts, deadline: null } })
    await w.get('[data-testid="ww-terms"]').trigger('click')
    await w.get('[data-testid="tf-due-0"]').setValue('2027-01-20')
    await w.get('[data-testid="terms-form"]').trigger('submit')
    await flushPromises()
    expect(contractsV2Api.moreTime).toHaveBeenCalledWith('ctr_1', 3, new Date('2027-01-20T23:59:00').toISOString())
    expect(workAct).not.toHaveBeenCalled()
    expect(w.emitted('changed')).toHaveLength(1)
  })

  it('shows the signer each part before and after and what is set aside', () => {
    const w = mount(TermsCompare, { props: { parts, currency: 'SBXA', side: 'worker', payerName: 'Harbor House', deadline: null,
      terms: { parts: [{ seq: 3, title: 'Glossary', amount: '20', due_at: '2027-01-09T12:00:00+00:00' }, { title: 'Index', amount: '5' }] } } })
    const rows = w.findAll('[data-testid="tc-row"]').map(r => r.findAll('td').map(c => c.text()))
    expect(rows.map(r => r[0])).toEqual(['Glossary', 'Cover', 'Index'])
    expect(rows[1]![2]).toBe('removed')
    expect(w.get('[data-testid="tc-units"]').text()).toBe('10 SBXA more are set aside from Harbor House’s wallet when you sign.')
  })
})
