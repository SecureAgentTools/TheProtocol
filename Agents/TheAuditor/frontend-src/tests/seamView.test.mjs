// V0677 77-S5: the "Between frames" panel's rules (src/composables/seamView.ts). Node 22.18+ runs the module as it is (its types
// are stripped); the dashboard has no test runner of its own.  Run, from frontend-src: node --test tests/seamView.test.mjs
// The panel's types against the route's real answer: Agents/TheAuditor/tests/test_seam_panel_contract.py.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  SEAM_CLASSES, aggregateVerdict, asSeamAnswer, findingsShown, invariantWord, isStale, modeNote, notMeasured, pairsForTier,
  payloadOf, sumRows, unpairedForTier, verdictLabel,
} from '../src/composables/seamView.ts'

const cell = (sent = '0', refunded = '0', credited = '0', open = '0') => ({ sent, refunded, credited, open })

function payload(a, b, verdict = 'ok', extra = {}) {
  return {
    standard: 'TPSA-SEAM-1.0', kind: 'tp.seam.verdict.v1', pair: [a, b].sort().join('~'), computed_at: '2026-11-27T10:00:00.000000Z',
    chain_index: 3, prev_digest: 'p', mode: 'shadow', deadlines_s: { fx: 900, saga: 900 },
    frames: [{ frame: a, position: 10 }, { frame: b, position: 20 }],
    counts: { matched: 1 }, not_measured_by_reason: {}, sums: { fx: { AAA: cell('1'), BBB: cell() } },
    invariants: { every_credit_has_a_send: true, one_unit_balances: null, fx_reserves_agree: true, reserves_match_their_moves: {} },
    findings: [], verdict, ...extra,
  }
}
const row = (p, id = 1) => ({ id, pair: p.pair, ts: p.computed_at, payload: JSON.stringify(p), digest: 'd', prev_digest: null,
                              signature: 's', kid: 'k' })
const answer = (rows, unpaired = []) => ({ mode: 'shadow', standard: 'TPSA-SEAM-1.0', kid: 'k', pairs: rows, unpaired })

const PROD = [{ id: 'eu', name: 'EU', trust_domain: 'eu.theprotocol.cloud' }, { id: 'asia', name: 'ASIA', trust_domain: 'ASIA.theprotocol.cloud' }]

test('an answer that is not the route (the page, an error body) reads null, so the panel hides', () => {
  assert.equal(asSeamAnswer('<!doctype html><html>'), null)
  assert.equal(asSeamAnswer({ error: 'x' }), null)
  assert.equal(asSeamAnswer(null), null)
  const a = asSeamAnswer({ mode: 'off', standard: 'TPSA-SEAM-1.0', kid: null, pairs: [] })
  assert.deepEqual(a, { mode: 'off', standard: 'TPSA-SEAM-1.0', kid: null, pairs: [], unpaired: [] })
})

test('a row whose payload does not parse is left out, never shown half', () => {
  assert.equal(payloadOf({ payload: '{not json' }), null)
  assert.equal(payloadOf({ payload: '{"frames": []}' }), null)
  assert.equal(payloadOf(row(payload('a', 'b'))).verdict, 'ok')
})

test('only pairs whose two frames are both this tier\'s are shown, named by the page and sorted', () => {
  const prod = payload('eu.theprotocol.cloud', 'asia.theprotocol.cloud', 'breach')
  const sbx = payload('sandbox-a.theprotocol.cloud', 'sandbox-b.theprotocol.cloud')
  const mixed = payload('eu.theprotocol.cloud', 'sandbox-a.theprotocol.cloud')
  const views = pairsForTier(answer([row(sbx, 2), row(mixed, 3), row(prod, 1)]), PROD)
  assert.equal(views.length, 1)
  assert.equal(views[0].row.pair, 'asia.theprotocol.cloud~eu.theprotocol.cloud')
  assert.deepEqual(views[0].names, ['EU', 'ASIA'])
  assert.deepEqual(pairsForTier(answer([row(prod)]), PROD.map(({ trust_domain, ...f }) => f)), [], 'no trust domain: no pair')
  assert.deepEqual(pairsForTier(null, PROD), [])
})

test('unpaired frames are this tier\'s only', () => {
  const u = [{ id: 'sandbox-r', tier: 'sandbox', reason: 'no_trust_domain' }, { id: 'x', tier: 'prod', reason: 'alone_in_tier' }]
  assert.deepEqual(unpairedForTier(answer([], u), 'sandbox').map((x) => x.id), ['sandbox-r'])
  assert.deepEqual(unpairedForTier(null, 'prod'), [])
})

test('the page\'s word is its worst pair\'s: breach over late over not measured over ok', () => {
  const v = (verdict) => ({ payload: { verdict } })
  assert.equal(aggregateVerdict([]), 'none')
  assert.equal(aggregateVerdict([v('ok'), v('ok')]), 'ok')
  assert.equal(aggregateVerdict([v('ok'), v('not_measured')]), 'not_measured')
  assert.equal(aggregateVerdict([v('not_measured'), v('warning'), v('ok')]), 'warning')
  assert.equal(aggregateVerdict([v('warning'), v('breach'), v('ok')]), 'breach')
  assert.equal(aggregateVerdict([v('breach'), v('warning')]), 'breach')
  assert.equal(verdictLabel('warning'), 'LATE MOVE')
  assert.equal(verdictLabel('none'), 'NO VERDICT YET')
  assert.match(modeNote('shadow'), /raises nothing/)
})

test('an invariant reads holds, fails, or nothing to check (null is never shown as holds)', () => {
  assert.equal(invariantWord(true), 'holds')
  assert.equal(invariantWord(false), 'fails')
  assert.equal(invariantWord(null), 'nothing to check')
  assert.equal(invariantWord(undefined), 'nothing to check')
})

test('sums keep the published strings exactly and drop the rows where nothing moved', () => {
  const p = payload('a', 'b', 'ok', { sums: { saga: { AAA: cell() }, fx: { BBB: cell('0', '0', '1.000000000000000001'), AAA: cell('12345678901234567890.5') } } })
  assert.deepEqual(sumRows(p), [
    { path: 'fx', unit: 'AAA', sent: '12345678901234567890.5', refunded: '0', credited: '0', open: '0' },
    { path: 'fx', unit: 'BBB', sent: '0', refunded: '0', credited: '1.000000000000000001', open: '0' },
  ])
})

test('findings: the first eight in the payload\'s order, and how many more', () => {
  const findings = Array.from({ length: 11 }, (_, i) => ({ class: 'orphan', path: 'fx', id: `id${i}`, from: null, to: 'b', reason: 'no_send', seq: i }))
  const f = findingsShown(payload('a', 'b', 'breach', { findings }))
  assert.deepEqual(f.shown.map((x) => x.id), findings.slice(0, 8).map((x) => x.id))
  assert.equal(f.more, 3)
  assert.equal(findingsShown(payload('a', 'b')).more, 0)
})

test('the reasons not measured, largest first, in words', () => {
  const p = payload('a', 'b', 'not_measured', { not_measured_by_reason: { no_ties: 1, too_young: 4, two_fx_tegs: 4 } })
  assert.deepEqual(notMeasured(p), [{ reason: 'too young', n: 4 }, { reason: 'two fx tegs', n: 4 }, { reason: 'no ties', n: 1 }])
})

test('a verdict reads stale only when it is over the alert\'s fifteen minutes old', () => {
  const p = payload('a', 'b')
  const t = Date.parse(p.computed_at)
  assert.equal(isStale(p, t + 15 * 60 * 1000), false)
  assert.equal(isStale(p, t + 15 * 60 * 1000 + 1), true)
})

test('the class list is the standard\'s seven, in its order', () => {
  assert.deepEqual(SEAM_CLASSES.map((c) => c.key), ['matched', 'in_flight', 'refunded', 'late', 'unequal', 'orphan', 'not_measured'])
})
