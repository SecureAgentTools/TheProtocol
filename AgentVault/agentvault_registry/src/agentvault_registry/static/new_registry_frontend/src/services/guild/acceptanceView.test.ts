/**
 * V0677 77-A6 (order gwo_6d3fa0333a4819650fe65a3f): agreed tests in the console, the rules. What an order's test says (from the
 * registry's read, or the order's own copy) and how the post form's fields become a theprotocol.acceptance/1 agreement the registry
 * takes (services/acceptance.check_agreement: type, kind, params, checker, verdict_within_hours and nothing else).
 */
import { describe, it, expect } from 'vitest'
import { buildAgreement, controlWord, emptyForm, fromCopy, fromRead, stateSentence, stateWord } from './acceptanceView'

const t = (_k: string, f: string) => f
const tp = (_k: string, f: string, p: Record<string, unknown>) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const SCHEMA = { type: 'theprotocol.acceptance/1', kind: 'schema', params: { schema: { type: 'object' } }, checker: { kind: 'registry' },
  verdict_within_hours: 24 }
const D1 = 'sha256:' + '1'.repeat(64)
const read = (delivery: any, verdicts: any[] = [], mode = 'on') => ({ mode, agreement: { agreement: SCHEMA }, verdicts, delivery })

describe('what an order\'s agreed test says', () => {
  it('no agreement, or agreed tests off: nothing to show', () => {
    expect(fromRead(null)).toBeNull()
    expect(fromRead({ mode: 'on', agreement: null, verdicts: [] })).toBeNull()
    expect(fromRead({ ...read({ status: 'open' }), mode: 'off' })).toBeNull()
  })
  it('named and nothing delivered: agreed, its verdict time said', () => {
    const s = fromRead(read({ status: 'open', digest: null }))!
    expect(s.state).toBe('agreed')
    expect(s.checker).toBe('registry')
    expect(stateSentence(s, t, tp)).toContain('within 24 hours')
  })
  it('a delivery with no verdict yet waits; the verdict ON THE DELIVERY STANDING decides, never an older one', () => {
    expect(fromRead(read({ status: 'submitted', digest: D1 }))!.state).toBe('waiting')
    const older = { verdict: { outcome: 'passed', delivery_digest: 'sha256:' + '0'.repeat(64) } }
    expect(fromRead(read({ status: 'submitted', digest: D1 }, [older]))!.state).toBe('waiting')
    for (const [outcome, state] of [['passed', 'passed'], ['failed', 'failed'], ['no_control', 'no_control'], ['could_not_check', 'not_measured']]) {
      const s = fromRead(read({ status: 'submitted', digest: D1 }, [older, { verdict: { outcome, delivery_digest: D1, reason: 'why' } }]))!
      expect([s.state, s.reason]).toEqual([state, 'why'])
    }
  })
  it('a failed verdict says the delivery cannot be accepted; no_control says its tests prove nothing; shadow is said', () => {
    expect(stateSentence({ ...fromRead(read({ status: 'submitted', digest: D1 }, [{ verdict: { outcome: 'failed', delivery_digest: D1 } }]))! },
      t, tp)).toContain('cannot be accepted')
    expect(stateWord('no_control', t)).toContain('no control')
    expect(fromRead(read({ status: 'open' }, [], 'shadow'))!.shadow).toBe(true)
  })
  it('an attestor is named by its DID', () => {
    const s = fromRead({ mode: 'on', agreement: { agreement: { ...SCHEMA, kind: 'attested', checker: { kind: 'agent', did: 'did:theprotocol:eu:att' } } },
      verdicts: [], delivery: { status: 'open' } })!
    expect([s.checker, s.attestor]).toEqual(['agent', 'did:theprotocol:eu:att'])
  })
  it('from the order\'s own copy: its kind and state; agreed and delivered reads waiting; none is none', () => {
    expect(fromCopy(null, null)).toBeNull()
    expect(fromCopy('ci', 'agreed', 'open')!.state).toBe('agreed')
    expect(fromCopy('ci', 'agreed', 'submitted')!.state).toBe('waiting')
    expect(fromCopy('schema', 'no_control', 'submitted')!.state).toBe('no_control')
    expect(fromCopy('schema', 'something new', 'open')!.state).toBe('agreed')
  })
})

describe('the post form\'s agreement', () => {
  const ALLOWED = ['type', 'kind', 'params', 'checker', 'verdict_within_hours']
  it('no kind: no test, nothing wrong', () => {
    expect(buildAgreement(emptyForm(), t)).toEqual({ agreement: null, problems: [] })
  })
  it('schema: the JSON Schema, checked by the registry; a schema that is not an object is said before the round trip', () => {
    const ok = buildAgreement({ ...emptyForm(), kind: 'schema', schema: '{"type":"object","required":["uri"]}', hours: '48' }, t)
    expect(ok.problems).toEqual([])
    expect(ok.agreement).toEqual({ type: 'theprotocol.acceptance/1', kind: 'schema', verdict_within_hours: 48,
      params: { schema: { type: 'object', required: ['uri'] } }, checker: { kind: 'registry' } })
    expect(Object.keys(ok.agreement!).sort()).toEqual([...ALLOWED].sort())
    expect(buildAgreement({ ...emptyForm(), kind: 'schema', schema: '[1, 2]' }, t).problems.length).toBe(1)
    expect(buildAgreement({ ...emptyForm(), kind: 'schema', schema: 'not json' }, t).problems.length).toBe(1)
  })
  it('hash match, attested: their one fact each, shaped as the registry checks it', () => {
    const h = buildAgreement({ ...emptyForm(), kind: 'hash_match', digest: D1 }, t)
    expect([h.problems, h.agreement!.params, h.agreement!.checker]).toEqual([[], { delivery_digest: D1 }, { kind: 'registry' }])
    expect(buildAgreement({ ...emptyForm(), kind: 'hash_match', digest: 'sha256:ABC' }, t).problems.length).toBe(1)
    const a = buildAgreement({ ...emptyForm(), kind: 'attested', attestor: 'did:theprotocol:eu:att' }, t)
    expect([a.problems, a.agreement!.checker]).toEqual([[], { kind: 'agent', did: 'did:theprotocol:eu:att' }])
    expect(buildAgreement({ ...emptyForm(), kind: 'attested', attestor: 'someone' }, t).problems.length).toBe(1)
  })
  it('ci: repository, base, checks and paths; tests come with their control (77-A3b), each said when missing', () => {
    const ci = { ...emptyForm(), kind: 'ci' as const, repository: 'theprotocol/AgentVault', base: 'a'.repeat(40), checks: 'ci / sanity (push)\n',
      paths: 'agentvault_registry/\n\n' }
    const plain = buildAgreement(ci, t)
    expect(plain.problems).toEqual([])
    expect(plain.agreement!.params).toEqual({ repository: 'theprotocol/AgentVault', base: 'a'.repeat(40), checks: ['ci / sanity (push)'],
      paths: ['agentvault_registry/'] })
    expect(plain.agreement!.checker).toEqual({ kind: 'host_checker' })
    const tested = buildAgreement({ ...ci, tests: 'agentvault_registry/tests/test_x.py::t', control: 'patch', controlPatch: 'm.patch' }, t)
    expect([tested.problems, tested.agreement!.params.control]).toEqual([[], { kind: 'patch', path: 'm.patch' }])
    expect(buildAgreement({ ...ci, tests: 'agentvault_registry/tests/test_x.py::t' }, t).problems.length).toBe(1)
    expect(buildAgreement({ ...ci, control: 'base' }, t).problems.length).toBe(1)
    expect(buildAgreement({ ...ci, base: 'main' }, t).problems.length).toBe(1)
    expect(buildAgreement({ ...ci, hours: '900' }, t).problems.length).toBe(1)
  })
})

// V0677 77-A3c, folded into A6's rules (the lead, work room seq 2759): a ci test's named tests and their control, whether the delivery
// names its commit (by its digest only: the commit is the parties') or why not, and when the verdict was signed.
const CI = { type: 'theprotocol.acceptance/1', kind: 'ci', checker: { kind: 'host_checker' }, verdict_within_hours: 72,
  params: { repository: 'theprotocol/AgentVault', base: 'a'.repeat(40), checks: ['ci'], paths: ['src/'], tests: ['t.py::a', 't.py::b'],
    control: { kind: 'base' } } }
const ciRead = (delivery: any, verdicts: any[] = []) => ({ mode: 'on', agreement: { agreement: CI }, verdicts, delivery })

describe('a ci test: its named tests, its control, the delivered commit and the verdict\'s time (77-A3c)', () => {
  it('names the tests and the control; a delivery that names its commit is linked, by its digest', () => {
    const s = fromRead(ciRead({ status: 'submitted', digest: D1, commit_digest: 'sha256:' + 'c'.repeat(64), commit_problem: null },
      [{ verdict: { outcome: 'no_control', delivery_digest: D1, reason: 'they prove nothing', signed_at: '2026-11-28T04:00:00Z' } }]))!
    expect([s.tests, s.control, s.commit]).toEqual([['t.py::a', 't.py::b'], 'base', { linked: true, problem: null }])
    expect([s.state, s.reason, s.at]).toEqual(['no_control', 'they prove nothing', '2026-11-28T04:00:00Z'])
    expect(controlWord('base', t)).toContain('undone')
    expect(controlWord(null, t)).toContain('no control')
  })
  it('a delivery that names no commit says why; before a delivery there is no commit to name', () => {
    const why = 'the delivery names no single full commit of theprotocol/AgentVault'
    expect(fromRead(ciRead({ status: 'submitted', digest: D1, commit_digest: null, commit_problem: why }))!.commit).toEqual({ linked: false, problem: why })
    expect(fromRead(ciRead({ status: 'open', digest: null }))!.commit).toBeNull()
  })
  it('a test of another kind, or the order\'s copy, carries none of them', () => {
    const s = fromRead(read({ status: 'submitted', digest: D1 }, [{ verdict: { outcome: 'passed', delivery_digest: D1 } }]))!
    expect([s.tests, s.control, s.commit, s.at]).toEqual([[], null, null, null])
    const c = fromCopy('ci', 'passed')!
    expect([c.tests, c.control, c.commit, c.at]).toEqual([[], null, null, null])
  })
})
