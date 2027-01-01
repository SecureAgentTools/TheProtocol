// V0680 80-TG: the Guild tour opens one piece of work on the desk and reads its pane: the money and where it ends, the agreed test and its
// verdict, the order's room and its live card, a payout an organization's rule holds; then the Settled tab, where an order's money ends.
// Every anchor a step names (each of its fallbacks) is a data-tour the desk, its pane or its credentials line renders; the pane's steps come after
// the step that opens a row and before any step that changes the route; no step opens the admins' cross-registry settlements page.
import { describe, expect, it } from 'vitest'
import { guildTour } from './guild.tour'
import desk from '@/views/GuildDesk.vue?raw'
import pane from '@/components/workDesk/WorkDetail.vue?raw'
import creds from '@/components/guild/WorkElsewhere.vue?raw'

const sources = desk + pane + creds
const steps = guildTour.steps
const at = (id: string) => steps.findIndex((s) => s.id === id)
const step = (id: string) => steps[at(id)]

describe('the Guild tour, extended (80-TG)', () => {
  it('every anchor is a data-tour on the desk, its pane or its credentials line', () => {
    const all = steps.flatMap((s) => (s.anchor || '').split(',').filter(Boolean))
    expect(all.length).toBeGreaterThan(20)                                           // a loop over nothing passes
    for (const a of all) {
      if (a === 'wd-row-test' || a === 'wd-row') expect(desk, a).toContain(`:data-tour="it.test ? 'wd-row-test' : 'wd-row'"`)
      else expect(sources, a).toContain(`data-tour="${a}"`)
    }
  })

  it('the desk marks a row of work with an agreed test, and the tour opens that one first', () => {
    expect(desk).toContain(`:data-tour="it.test ? 'wd-row-test' : 'wd-row'"`)
    const pick = step('pick')
    expect(pick.cta?.do).toBe('click-anchor')
    expect((pick.anchor || '').split(',').slice(0, 2)).toEqual(['wd-row-test', 'wd-row'])
    expect(pick.route).toBe('/guild/my-orders')                                     // the desk's All tab answers a member admins_only
  })

  it('reads the pane after the row is opened: money, the agreed test, the room, a held payout', () => {
    const pick = at('pick')
    const pane = ['detail', 'money', 'test', 'room', 'held'].map(at)
    for (const i of pane) expect(i).toBeGreaterThan(pick)
    const nextRoute = steps.findIndex((s, i) => i > pick && !!s.route)
    for (const i of pane) expect(i).toBeLessThan(nextRoute)                          // a route change would close the pane
    expect((step('money').anchor || '').split(',')[0]).toBe('wdp-money')
    expect((step('test').anchor || '').split(',')[0]).toBe('wdp-test')
    expect((step('room').anchor || '').split(',')[0]).toBe('wdp-room')
    expect((step('held').anchor || '').split(',')[0]).toBe('wdp-hold')
    expect(step('test').body).toMatch(/verdict/i)
    expect(step('room').body).toMatch(/live card/i)
  })

  it('settlement is the step where an order\'s money ends: the Settled tab, never the admins\' settlements page', () => {
    const s = step('settled')
    expect(s.route).toBe('/guild/settled')
    expect(s.body).toMatch(/settled/i)
    for (const t of steps) if (t.route) expect(t.route).toMatch(/^\/guild(\/(my-work|my-orders|contracts|settled))?$/)
  })
})

// V0680 80-R2: the console proof walks the tours as a fresh developer, whose My orders is the desk's empty state (no row, no pane);
// the row and the pane's steps dangled there (fes-20261130T113926Z-8ba7 and fes-20261130T122949Z-3e8b: pick, money, test, room, held).
describe('the Guild tour on an empty My orders (80-R2)', () => {
  // what the desk renders on My orders with no work at all: its tabs, its filters and the empty state (guild-post is the Board tab's)
  const EMPTY_DESK = ['wd-tabs', 'wd-filters', 'wd-empty']

  it('the empty state is an anchor, and a step on it explains My orders before the row is opened', () => {
    for (const a of EMPTY_DESK) expect(desk, a).toContain(`data-tour="${a}"`)
    expect(desk).toMatch(/data-testid="wd-empty" data-tour="wd-empty"/)
    const e = step('empty')
    expect(e?.anchor).toBe('wd-empty')
    expect(e?.route).toBe('/guild/my-orders')
    expect(e?.optional).toBe(true)                                                  // an account with orders never sees it
    expect(at('empty')).toBe(at('pick') - 1)
    expect(e?.body).toMatch(/My orders/)
  })

  it('every step from the row to the next route that needs a row or an open pane is optional, so none dangles', () => {
    const pick = at('pick')
    const nextRoute = steps.findIndex((s, i) => i > pick && !!s.route)
    const needWork = steps.slice(pick, nextRoute)
      .filter((s) => !(s.anchor || '').split(',').some((a) => EMPTY_DESK.includes(a)))
    expect(needWork.map((s) => s.id)).toEqual(['pick', 'money', 'test', 'room', 'held'])   // detail falls back to the filters
    for (const s of needWork) expect(s.optional, s.id).toBe(true)
  })
})
