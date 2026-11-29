/**
 * V0672 72-T3 (Guild gwo_c6cf6b2419d49e00f8a00841; the /forex finding, run fes-20261122T190153Z-bd85, session-tester work seq 869-870): the recovery sweep's return step
 * reads where the router ARRIVED, and does not read the quiet page as the recovered page.
 *
 * The record (fixtures/bd85-forex-return-stayed.json): after the 502 burst the console re-signs the saved agent by itself with a backoff (lifecycle 60, bounded 25 s); the
 * sweep went back to /forex after a fixed 2.5 s. /forex requires an agent; with the agent not acting yet, the router guard CANCELLED the navigation (next(false), the
 * warning "Your agent could not sign in just now ... tries again by itself") and the person stayed on the quiet page /api-keys. The sweep swallowed the 15 s arrival
 * wait that never completed and read /api-keys as the recovered /forex: kept "You haven't created any API keys yet.", missing "// AGENT FOREX": a false failure
 * (1 of 23 /forex rows since 11-20; 0 of 30 in isolation).
 *
 * Pinned: the router at neither the asked page nor where the fresh load landed is "stayed" (the old code never asked); arrival at either is "arrived"; the step's
 * decision waits for the agent and presses again only when the console stayed; a second press that arrives is judged as any page; one that does not, with the agent
 * still not acting after the bound, is NOT MEASURED naming the console's warning; one that does not with the agent acting is judged (a real kept failure, never masked).
 */
import { describe, expect, it } from 'vitest'
import fixture from '../../e2e/suite/fixtures/bd85-forex-return-stayed.json'
import { returnArrival, returnDecision, returnNotMeasuredReason } from '../../e2e/suite/support/returnStep'

const row = fixture.row as { page: string, kept: string[] }
const ASKED = row.page
const FRESH_AT = fixture.freshAt
const QUIET = fixture.quietPage

describe('where the router arrived', () => {
  it('bd85: at the quiet page after the press means the navigation was cancelled (RED today: the sweep never asked)', () => {
    expect(returnArrival(ASKED, FRESH_AT, QUIET)).toBe('stayed')
  })

  it('the asked page is an arrival, and so is where the fresh load landed (a page that replaces itself)', () => {
    expect(returnArrival('/forex', '/forex', '/forex')).toBe('arrived')
    expect(returnArrival('/pocket/pay', '/pocket/home', '/pocket/home')).toBe('arrived')
  })

  it('an empty position (the router unreadable) is "stayed", never an arrival', () => {
    expect(returnArrival('/forex', '/forex', '')).toBe('stayed')
  })

  it('the record is what the findings said: the quiet page\'s text kept, the page\'s own text missing', () => {
    expect(row.kept).toEqual(["You haven't created any API keys yet."])
    expect(fixture.quietPage).toBe('/api-keys')
  })
})

describe('the step\'s decision', () => {
  it('arrived the first time: nothing to wait for', () => {
    expect(returnDecision({ arrived: true, pressedAgain: false, agentActing: false })).toEqual({ action: 'judge' })
  })

  it('stayed the first time: wait for the agent and press again', () => {
    expect(returnDecision({ arrived: false, pressedAgain: false, agentActing: false })).toEqual({ action: 'wait-for-agent-and-press-again' })
  })

  it('stayed after the second press with the agent acting: judged, a console that cannot move after recovery is a failure kept (never masked)', () => {
    expect(returnDecision({ arrived: false, pressedAgain: true, agentActing: true })).toEqual({ action: 'judge' })
  })

  it('stayed after the second press with the agent never acting within the bound: NOT MEASURED', () => {
    expect(returnDecision({ arrived: false, pressedAgain: true, agentActing: false })).toEqual({ action: 'not-measured' })
  })

  it('arrived on the second press: judged', () => {
    expect(returnDecision({ arrived: true, pressedAgain: true, agentActing: true })).toEqual({ action: 'judge' })
  })
})

describe('the NOT MEASURED reason names what happened', () => {
  it('says where the router stayed, the bound and the console\'s warning when it was seen', () => {
    const why = returnNotMeasuredReason({ asked: '/forex', stayedAt: '/api-keys', waitedMs: 25_000, warning: 'Your agent could not sign in just now' })
    expect(why).toContain('/forex')
    expect(why).toContain('/api-keys')
    expect(why).toContain('25 s')
    expect(why).toContain('Your agent could not sign in just now')
  })

  it('does not invent a warning that was not seen', () => {
    const why = returnNotMeasuredReason({ asked: '/forex', stayedAt: '/api-keys', waitedMs: 25_000, warning: '' })
    expect(why).not.toContain('could not sign in')
    expect(why).toMatch(/no warning was read/)
  })
})
