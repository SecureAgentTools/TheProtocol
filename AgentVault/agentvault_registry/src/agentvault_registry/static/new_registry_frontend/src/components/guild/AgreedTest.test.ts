/** V0677 77-A6: the agreed test as a card or Pocket's sheet shows it (the order's own copy), compact. */
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import AgreedTest from './AgreedTest.vue'

describe('the compact agreed test', () => {
  it('kind and state from the order\'s copy; agreed and delivered reads waiting; none renders nothing', () => {
    const w = mount(AgreedTest, { props: { kind: 'ci', state: 'agreed', status: 'submitted', compact: true } })
    expect(w.get('[data-testid="agreed-test"]').attributes('data-state')).toBe('waiting')
    expect(w.get('[data-testid="agreed-test-kind"]').text()).toBe('CI')
    expect(w.find('[data-testid="agreed-test-sentence"]').exists()).toBe(false)
    expect(mount(AgreedTest, { props: { kind: null, state: null, compact: true } }).find('[data-testid="agreed-test"]').exists()).toBe(false)
    expect(mount(AgreedTest, { props: { kind: 'schema', state: 'no_control', compact: true } }).get('[data-testid="agreed-test-state"]').text())
      .toContain('no control')
  })
})

// V0677 77-A3c, folded in: in full, a ci test lists its named tests and their control, says whether the delivery names its commit,
// and when the verdict was signed; in shadow it says the payout does not wait on the verdict.
describe('the full agreed test of a ci order (77-A3c)', () => {
  const D1 = 'sha256:' + '1'.repeat(64)
  const CI = { type: 'theprotocol.acceptance/1', kind: 'ci', checker: { kind: 'host_checker' }, verdict_within_hours: 72,
    params: { repository: 'theprotocol/AgentVault', base: 'a'.repeat(40), checks: ['ci'], paths: ['src/'], tests: ['t.py::a', 't.py::b'],
      control: { kind: 'base' } } }
  it('names the tests, the control, the commit and the verdict\'s time; in shadow the payout does not wait', () => {
    const read = { mode: 'shadow', agreement: { agreement: CI }, delivery: { status: 'submitted', digest: D1, commit_digest: 'sha256:' + 'c'.repeat(64) },
      verdicts: [{ verdict: { outcome: 'passed', delivery_digest: D1, reason: 'all pass, and fail under the control', signed_at: '2026-11-28T04:00:00Z' } }] }
    const w = mount(AgreedTest, { props: { read } })
    expect(w.findAll('[data-testid="agreed-test-tests"] li')).toHaveLength(2)
    expect(w.get('[data-testid="agreed-test-control"]').text()).toContain('undone')
    expect(w.get('[data-testid="agreed-test-commit"]').attributes('data-linked')).toBe('1')
    expect(w.find('[data-testid="agreed-test-at"]').exists()).toBe(true)
    expect(w.get('[data-testid="agreed-test-shadow"]').text()).toContain('payout does not wait')
    const why = 'the delivery names no single full commit of theprotocol/AgentVault'
    const w2 = mount(AgreedTest, { props: { read: { ...read, mode: 'on', delivery: { status: 'submitted', digest: D1, commit_problem: why } } } })
    expect(w2.get('[data-testid="agreed-test-commit"]').attributes('data-linked')).toBe('0')
    expect(w2.get('[data-testid="agreed-test-commit"]').text()).toContain(why)
  })
})
