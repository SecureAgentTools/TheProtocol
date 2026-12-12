/**
 * A refusal a page earns whatever drives it (support/capture.ts PageRefusal, everyTest: the capture fixture holds it in
 * every test, lifecycles included; oncePerCall: it covers the first answer to each call). Pinned on a stand-in entry: that
 * one answer per call on its pages is the page's own; a second ask for the same call, another address, the same call on
 * another page or with another status stay findings; a sweep's allow of the same entry does not widen it; a test that
 * never meets it lists nothing unused.
 * 84-NT: the send sheet's question whether a payee is a machine is answered 200 now, so no entry names it any more: a 404
 * there is a finding.
 */
import { describe, expect, it, vi } from 'vitest'

vi.mock('../../e2e/suite/support/ui', () => ({ pinia: () => undefined }))

import { Capture, type NetRow, type PageRefusal } from '../../e2e/suite/support/capture'
import { EXPECTED_REFUSALS } from '../../e2e/suite/support/pages'

const PAYEE = 'did%3Atheprotocol%3Asandbox-b.theprotocol.cloud%3A5a4f8353-8399-4ba4-81d7-9681d5837cea'
const OTHER = 'did%3Atheprotocol%3Asandbox-a.theprotocol.cloud%3A69fed445-175f-475a-8b84-e439177165bb'
const ask = (did: string, route: string, status = 404): NetRow => ({ method: 'GET', path: `/api/v1/physical/agents/${did}`, status, ms: 12, route })

const entry: PageRefusal = {
  route: /^\/(pocket\/(home|pay)|(pocket\/)?ourchat(\/[^/]+)?)$/,
  call: /^GET \/api\/v1\/physical\/agents\/did%3Atheprotocol%3A([a-z0-9.-]+%3A)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
  status: 404, everyTest: true, oncePerCall: true, reason: 'a stand-in: once per call on its pages',
}

/** A capture as the fixture opens it (every entry it holds for a whole test, and the stand-in), with these answers recorded. */
function held(...rows: NetRow[]): Capture {
  const cap = new Capture(['https://console.test'])
  for (const e of [...EXPECTED_REFUSALS, entry]) if (e.everyTest) cap.holdPageRefusal(e)
  cap.refused.push(...rows)
  return cap
}

describe('a refusal held in every test, once per call', () => {
  it('84-NT: no entry names the send sheet\'s machine question: its 404 is a finding', () => {
    expect(EXPECTED_REFUSALS.filter((e) => e.call.test(`GET /api/v1/physical/agents/${PAYEE}`))).toEqual([])
    const cap = new Capture(['https://console.test'])
    for (const e of EXPECTED_REFUSALS) if (e.everyTest) cap.holdPageRefusal(e)
    cap.refused.push(ask(PAYEE, '/pocket/pay'))
    expect(cap.verdict().unexpected).toHaveLength(1)
  })

  it('one 404 per call is the page\'s own answer, on each of its pages', () => {
    const v = held(ask(PAYEE, '/pocket/pay'), ask(OTHER, '/pocket/home')).verdict()
    expect(v.unexpected).toEqual([])
    expect(v.allowedRefusals).toBe(2)
    for (const route of ['/pocket/home', '/pocket/pay', '/pocket/ourchat', '/pocket/ourchat/c1', '/ourchat/c1']) {
      expect(held(ask(PAYEE, route)).verdict().unexpected, route).toEqual([])
    }
    expect(held(ask('did%3Atheprotocol%3A5a4f8353-8399-4ba4-81d7-9681d5837cea', '/pocket/pay')).verdict().unexpected).toEqual([])
  })

  it('a second ask for the same call is a finding', () => {
    const v = held(ask(PAYEE, '/pocket/pay'), ask(OTHER, '/pocket/pay'), ask(PAYEE, '/pocket/home')).verdict()
    expect(v.allowedRefusals).toBe(2)
    expect(v.unexpected).toEqual([`GET /api/v1/physical/agents/${PAYEE} answered 404 (on /pocket/home, no bearer)`])
  })

  it('an ask for a partly typed address, the call on another page, another status: each a finding', () => {
    expect(held(ask(PAYEE.slice(0, 60), '/pocket/pay')).verdict().unexpected).toHaveLength(1)
    expect(held(ask(`${PAYEE}x`, '/pocket/pay')).verdict().unexpected).toHaveLength(1)
    expect(held(ask(PAYEE, '/discover')).verdict().unexpected).toHaveLength(1)
    expect(held(ask(PAYEE, '/pocket/stake')).verdict().unexpected).toHaveLength(1)
    expect(held(ask(PAYEE, '/pocket/pay', 403)).verdict().unexpected).toHaveLength(1)
  })

  it('a sweep\'s own allow of the entry does not widen it, and since() reads the same way', () => {
    const cap = held(ask(PAYEE, '/pocket/home'), ask(PAYEE, '/pocket/home'))
    cap.allow(entry.call, entry.status, entry.reason)
    expect(cap.verdict().unexpected).toHaveLength(1)
    const swept = held()
    const cp = swept.checkpoint()
    swept.refused.push(ask(PAYEE, '/pocket/pay'), ask(PAYEE, '/pocket/pay'), ask(OTHER, '/discover'))
    expect(swept.since(cp)).toHaveLength(2)
  })

  it('a test that never meets it lists nothing unused; a lifecycle\'s own unused allowance is still listed', () => {
    expect(held().verdict().unusedAllowances).toEqual([])
    const cap = held()
    cap.allow(/GET \/api\/v1\/nothing$/, 404, 'a control')
    expect(cap.verdict().unusedAllowances).toEqual(['/GET \\/api\\/v1\\/nothing$/ (a control)'])
  })
})
