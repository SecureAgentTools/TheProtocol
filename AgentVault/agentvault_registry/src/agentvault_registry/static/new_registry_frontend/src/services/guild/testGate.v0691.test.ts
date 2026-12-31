/**
 * 90-GD: where the agreed test's gate would refuse an accept (services/acceptance.settlement_gate), the console offers none and says why;
 * where the gate would let it through, it says nothing. The refusal of a press is a sentence, never the code.
 */
import { describe, it, expect } from 'vitest'
import { gateRefusal, testGate } from './testGate'

const t = (_k: string, f: string) => f
const tp = (_k: string, f: string, p: Record<string, any>) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const read = (outcome: string | null, over: Record<string, any> = {}) => ({
  mode: 'on',
  agreement: { agreement: { kind: 'attested', checker: { kind: 'agent', did: 'did:x' }, verdict_within_hours: 24, ...over } },
  delivery: { status: 'submitted', digest: 'sha256:1' },
  verdicts: outcome ? [{ verdict: { delivery_digest: 'sha256:1', outcome } }] : [],
})
const order = { status: 'submitted', submitted_at: '2026-12-28T10:00:00Z' }
const said = (r: any, o: any = order, now = Date.parse('2026-12-28T11:00:00Z'), kinds: string[] | null = null) => testGate(r, o, kinds, 'Harbor Clerk', t, tp, now)

describe('the gate before the press', () => {
  it('a failed delivery: why, and until when the worker may hand in again', () => {
    expect(said(read('failed'), { ...order, hand_in_again: { until: '2099-01-02T18:00:00Z', number: 2 } }))
      .toMatch(/^It failed its agreed test, so it cannot be accepted\. Harbor Clerk can hand in again until .+\.$/)
    expect(said(read('failed'))).toBe('It failed its agreed test, so it cannot be accepted. You can reject it into a dispute.')
    expect(said(read('no_control'))).toContain('passes without the change too')
  })

  it('a verdict still awaited inside its time; after it the poster decides', () => {
    expect(said(read(null))).toMatch(/has no verdict yet, so it cannot be accepted until there is one \(due by .+\)\.$/)
    expect(said(read(null), order, Date.parse('2026-12-29T10:00:01Z'))).toBe('')
    // a kind the registry computes itself is computed at the press: nothing to wait for
    expect(said(read(null, { kind: 'schema', checker: { kind: 'registry' } }))).toBe('')
  })

  it('says nothing where the gate refuses nothing', () => {
    expect(said(read('passed'))).toBe('')
    expect(said(read('could_not_check'))).toBe('')
    expect(said({ ...read('failed'), mode: 'shadow' })).toBe('')
    expect(said({ ...read('failed'), mode: 'off' })).toBe('')
    expect(said(null)).toBe('')
    expect(said(read('failed'), { ...order, status: 'settled' })).toBe('')
    expect(said(read('failed', { kind: 'witnessed' }))).toBe('')
    // a switched kind the registry does not serve in earnest is only logged there
    expect(said(read('failed', { kind: 'tolerance' }), order, undefined, ['schema', 'attested'])).toBe('')
    expect(said(read('failed', { kind: 'tolerance' }), order, undefined, ['tolerance'])).not.toBe('')
  })
})

describe('a refusal that comes anyway', () => {
  const refused = (detail: string) => gateRefusal({ response: { status: 409, data: { detail } } }, t)

  it('is a sentence, never the code', () => {
    for (const code of ['acceptance_verdict_failed', 'acceptance_verdict_required', 'acceptance_delivery_not_canonical', 'acceptance_unavailable']) {
      const words = refused(`${code}: the agreed test (schema) failed on this delivery`)
      expect(words, code).toMatch(/^Nothing was paid:/)
      expect(words, code).not.toContain('acceptance_')
    }
  })

  it('leaves every other refusal to the page', () => {
    expect(refused('funds_held: the funds are held')).toBe('')
    expect(gateRefusal(new Error('network'), t)).toBe('')
  })
})
