// 91-CP: the block shows what the registry's rule says and nothing else; the cases are the ones the routes are tested against.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import WorkWays from './WorkWays.vue'
import cases from '@/services/work/ways.cases.json'
import { workAct } from '@/services/api/workWays'
import { openProposal, type Side, type WorkRead } from '@/services/work/ways'

vi.mock('@/services/api/workWays', () => ({ workAct: vi.fn(async () => ({ ok: true })) }))

const NOW = Date.parse('2026-12-31T00:00:00Z')
const all = (cases as any).cases as Array<{ name: string; rail: 'contract' | 'order'; read: WorkRead }>
const named = (name: string) => all.find(c => c.name === name)!
const block = (read: WorkRead, side: Side | null, extra: Record<string, any> = {}) => mount(WorkWays, {
  props: { workRef: { rail: 'contract', id: 'ctr_1' }, read, side, currency: 'SBXA', payerName: 'Harbor House', workerName: 'Scout', now: NOW, ...extra },
})
const ids = (w: ReturnType<typeof block>) => ['pay', 'let_go', 'give_back', 'split'].filter(k => w.find(`[data-testid="ww-${k}"]`).exists())

beforeEach(() => vi.mocked(workAct).mockClear())

describe('WorkWays against the shared cases', () => {
  for (const one of all) {
    for (const side of ['payer', 'worker'] as Side[]) {
      it(`${one.name}: the ${side}`, () => {
        const w = block(one.read, side)
        const ways = one.read.ways?.[side] || {}
        expect(ids(w)).toEqual([ways.pay && 'pay', ways.let_go && 'let_go', ways.give_back && 'give_back', ways.propose?.kinds.includes('split') && 'split'].filter(Boolean))
        const open = openProposal(one.read, NOW)
        expect(w.find('[data-testid="ww-open"]').exists()).toBe(!!open)
        expect(w.find('[data-testid="ww-sign"]').exists()).toBe(!!open && open.waits_for === side && !open.stopped)
        expect(w.find('[data-testid="ww-take-back"]').exists()).toBe(!!open && open.by === side)
      })
    }
    it(`${one.name}: who is neither side is offered nothing`, () => {
      const w = block(one.read, null)
      expect(w.findAll('button')).toHaveLength(0)
    })
  }
})

describe('WorkWays acts', () => {
  it('asks once more before it pays, and names the delivery and the part', async () => {
    const w = block(named('contract disputed by a rejection').read, 'payer', { partTitle: 'Index' })
    await w.get('[data-testid="ww-pay"]').trigger('click')
    expect(workAct).not.toHaveBeenCalled()
    expect(w.get('[data-testid="ww-question"]').text()).toContain('for “Index”')
    await w.get('[data-testid="ww-stars"]').setValue('4')
    await w.get('form').trigger('submit')
    await flushPromises()
    const pay = named('contract disputed by a rejection').read.ways!.payer!.pay!
    expect(workAct).toHaveBeenCalledWith({ rail: 'contract', id: 'ctr_1' }, 'pay', { ...(pay.seq == null ? {} : { seq: pay.seq }), delivery: pay.delivery, stars: 4 }, undefined)
    expect(w.emitted('changed')).toHaveLength(1)
  })

  it('asks for a new date when the old one has passed, and sends the end of that day', async () => {
    const w = block(named('contract disputed by the clock, nothing handed in').read, 'payer')
    await w.get('[data-testid="ww-let_go"]').trigger('click')
    expect(w.get('[data-testid="ww-send"]').attributes('disabled')).toBeDefined()
    await w.get('[data-testid="ww-until"]').setValue('2027-01-20')
    await w.get('form').trigger('submit')
    expect(vi.mocked(workAct).mock.calls[0]![2]).toEqual({ until: new Date('2027-01-20T23:59:00').toISOString() })
  })

  it('fills the other side of a split, refuses a sum that is not what is held, and sends both', async () => {
    const w = block(named('contract handed in').read, 'worker')
    await w.get('[data-testid="ww-split"]').trigger('click')
    const held = named('contract handed in').read.ways!.worker!.propose!.held
    await w.get('[data-testid="ww-split-worker"]').setValue('25')
    expect((w.get('[data-testid="ww-split-payer"]').element as HTMLInputElement).value).toBe(String(Number(held) - 25))
    await w.get('[data-testid="ww-split-payer"]').setValue('999')
    expect(w.get('[data-testid="ww-split-send"]').attributes('disabled')).toBeDefined()
    await w.get('[data-testid="ww-split-payer"]').setValue('10')
    await w.get('[data-testid="ww-words"]').setValue('half done')
    await w.get('form').trigger('submit')
    expect(workAct).toHaveBeenCalledWith(expect.anything(), 'propose', { kind: 'split', terms: { to_worker: '25', to_payer: '10' }, words: 'half done' }, undefined)
  })

  it('signs the number and the digest after it has said what the signature does', async () => {
    const read = named('contract disputed, the worker proposes a split').read
    const open = openProposal(read, NOW)!
    const w = block(read, 'payer')
    await w.get('[data-testid="ww-sign"]').trigger('click')
    expect(w.get('[data-testid="ww-sign-question"]').text()).toContain('25 SBXA to Scout, 10 SBXA back to you. The contract ends.')
    expect(workAct).not.toHaveBeenCalled()
    await w.get('[data-testid="ww-sign-send"]').trigger('click')
    expect(workAct).toHaveBeenCalledWith(expect.anything(), 'sign', { digest: open.digest }, open.number)
  })

  it('tells the other side only that the payer cannot commit, and the payer that they are stopped', () => {
    const read = named('order handed in, a split that waits while the payer is stopped').read
    expect(block(read, 'worker').get('[data-testid="ww-stopped"]').text()).toBe('Harbor House cannot commit units at the moment. Your signature counts again when it can.')
    expect(block(read, 'payer').get('[data-testid="ww-stopped"]').text()).toContain('You are stopped')
  })

  it('says why the payment is missing after a failed test', () => {
    expect(block(named('order disputed, the test failed').read, 'payer').get('[data-testid="ww-pay-refused"]').text()).toContain('You can still end it together')
  })

  it('keeps the sentence of a refusal and reads again when the thing has moved', async () => {
    vi.mocked(workAct).mockRejectedValueOnce({ response: { status: 409, data: { detail: 'less is held now' } } })
    const w = block(named('order in work').read, 'worker')
    await w.get('[data-testid="ww-give_back"]').trigger('click')
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(w.get('[data-testid="ww-error"]').text()).toBe('less is held now')
    expect(w.emitted('changed')).toHaveLength(1)
  })
})

// V0691 91-CH3: a later date and new terms split nothing, so their `held` is null
describe('WorkWays with a later date and new terms', () => {
  const proposal = (over: Record<string, any>) => ({ number: 3, kind: 'date', by: 'worker', waits_for: 'payer', terms: { part: 1, until: '2027-01-20T23:59:00+00:00' },
    held: null, words: null, digest: 'd3', made_at: '2026-12-30T00:00:00+00:00', until: '2027-01-06T00:00:00+00:00', answer: null, answered_at: null, ...over })
  const read = (...proposals: any[]) => ({ status: 'active', proposals, ways: {} }) as unknown as WorkRead

  it('names no sum for them, and says what the signature of a date does', async () => {
    const w = block(read(proposal({})), 'payer')
    expect(w.get('[data-testid="ww-open-until"]').text()).toMatch(/^Stands until .+\.$/)
    expect(w.text()).not.toContain('held')
    await w.get('[data-testid="ww-sign"]').trigger('click')
    expect(w.get('[data-testid="ww-sign-question"]').text()).toMatch(/^With your signature the new date holds: .+\.$/)
  })

  it('tells a signed change that did not take hold from a proposal that only no longer stands', () => {
    const past = { kind: 'terms', terms: {}, until: '2027-01-06T00:00:00+00:00', answer: 'ended' }
    const lines = block(read(proposal({ ...past, number: 1 }), proposal({ ...past, number: 2, answered_at: '2026-12-30T01:00:00+00:00' })), 'payer')
      .findAll('[data-testid="ww-past"] p').map(p => p.text())
    expect(lines[0]).toContain('signed, but it could not take hold')
    expect(lines[1]).toContain('no longer stands')
  })

  it('has its own words for a change that is too long or whose date has passed, and reads again after a refused signature', async () => {
    for (const [detail, said] of [
      ['The new terms are too long: at most 32 KB with their words. Shorten the words of the new parts.', 'The new terms are too long'],
      ['A date of this proposal has passed: propose again.', 'A date of this proposal has passed'],
      ['parts[2].due_at lies ahead, at most a year.', 'A date has to be in the future'],
      ['deadline lies ahead, at most a year.', 'A date has to be in the future'],
      ['The units were not set aside, so the old terms hold: the balance is too low', 'The units were not set aside, so the old terms hold: the balance is too low'],
    ] as Array<[string, string]>) {
      vi.mocked(workAct).mockRejectedValueOnce({ response: { status: 402, data: { detail } } })
      const w = block(read(proposal({ kind: 'terms', by: 'worker', terms: { parts: [] } })), 'payer')
      await w.get('[data-testid="ww-sign"]').trigger('click')
      await w.get('[data-testid="ww-sign-send"]').trigger('click')
      await flushPromises()
      expect(w.get('[data-testid="ww-error"]').text()).toContain(said)
      expect(w.emitted('changed')).toHaveLength(1)
    }
  })
})
