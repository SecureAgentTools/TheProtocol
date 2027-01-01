// V0692 92-SP4: the day, what was used and the graph, pure: the states from the kept changes, the calls with their lines,
// shares that add up, fixed places, and a graph where no number stands on a line that is not its own.
import { describe, it, expect } from 'vitest'
import {
  BADGE_R, DAY_MS, HOUR_MS, YOU, badgePlaces, bezier, callsFor, clearOfNames, callsOf, curveOf, edgesOf, hasWeights, levels, placeOrder,
  nameAbove, nameBoxes, nameLines, ringPlaces, rolesById, segments, stateAt, sumHours, usage, type Edge,
} from '@/services/chat/sessionsDay'
import { NOW, ago, agent, role } from '@/services/chat/sessionsFixtures'

const FROM = NOW - DAY_MS
const hourAgo = (h: number) => new Date(Math.floor(NOW / HOUR_MS) * HOUR_MS - h * HOUR_MS).toISOString()
const change = (seconds: number, state: string, held: string | null = null) => ({ at: ago(seconds), state, since: ago(seconds), held })

describe('the states of the day', () => {
  it('reads the state from the kept changes, and knows nothing before the first one', () => {
    const r = role({ state: 'idle', since: ago(600) }, {}, { changes: [change(7200, 'works'), change(600, 'idle')] })
    expect(stateAt(r, NOW - 8000_000)).toBeNull()
    expect(stateAt(r, NOW - 3600_000)).toBe('works')
    expect(stateAt(r, NOW)).toBe('idle')
  })

  it('takes the form when nothing changed in the day, and a called one that does not open is held', () => {
    expect(stateAt(role({ state: 'closed', since: ago(2 * 86_400) }), FROM)).toBe('closed')
    expect(stateAt(role({ state: 'works', since: ago(100) }), NOW - 200_000)).toBeNull()
    expect(stateAt(role({ state: 'closed', held: 'places', since: ago(100) }), NOW)).toBe('held')
  })

  it('cuts working at the hours for its height, joins idle, draws nothing for closed', () => {
    const r = role({ state: 'closed' }, {}, {
      changes: [change(3 * 3600, 'opening'), change(3 * 3600 - 60, 'works'), change(3600, 'idle'), change(1800, 'closed')],
      hours: [{ hour: hourAgo(3), used: [0, 0, 100, 0] }, { hour: hourAgo(2), used: [0, 0, 400, 0] }],
    })
    const roles = new Map([['d/main', r]])
    const out = segments('d/main', r, FROM, NOW, levels(roles, 'tokens'))
    expect(out.map((s) => s.kind)).not.toContain('waits')
    expect(out[out.length - 1]).toMatchObject({ kind: 'idle', from: NOW - 3600_000, to: NOW - 1800_000 })
    const works = out.filter((s) => s.kind === 'works')
    expect(works.length).toBeGreaterThanOrEqual(3)
    expect(Math.max(...works.map((s) => s.level))).toBe(1)
    expect(works.every((s) => s.to > s.from && s.to - s.from <= HOUR_MS)).toBe(true)
    expect(works[works.length - 1].to).toBe(NOW - 3600_000)
  })
})

describe('what was used', () => {
  const two = [
    agent('Wren', [role({ used: [0, 0, 800, 200], helpers_used: [0, 0, 100, 0], helpers: [2, 3] }, {}, {
      hours: [{ hour: hourAgo(1), used: [10, 90, 600, 100], weighed: [1, 2, 3, 4] }, { hour: hourAgo(0), used: [0, 10, 100, 0], weighed: [0, 1, 1, 0] }],
    })]),
    agent('Scout', [role({}, {}, { hours: [{ hour: hourAgo(2), used: [0, 0, 90, 0], weighed: [0, 0, 8, 0] }] })]),
  ]
  const roles = rolesById(two)
  const ids = [...roles.keys()]

  it('adds the hours, sorts the most on top, and the shares make one', () => {
    const rows = usage(ids, roles, 'tokens', [])
    expect(rows.map((r) => r.id)).toEqual(['did:theprotocol:wren/main', 'did:theprotocol:scout/main'])
    expect(rows[0].total).toBe(910)
    expect(rows[0].share + rows[1].share).toBeCloseTo(1)
    expect(rows[0].helpersShare).toBeCloseTo(0.1)
    expect(rows[0].helpers).toBe(3)
    expect(rows[1].helpersShare).toBeNull()
    expect(sumHours(roles.get(ids[0]), 'weighed')).toEqual([1, 3, 4, 4])
    expect(usage(ids, roles, 'weighed', [])[0].total).toBe(12)
  })

  it('offers weights only when every hour that used anything was weighed', () => {
    expect(hasWeights(roles.values())).toBe(true)
    const unknown = agent('Tern', [role({}, {}, { hours: [{ hour: hourAgo(1), used: [1, 0, 0, 0] }] })])
    expect(hasWeights(rolesById([...two, unknown]).values())).toBe(false)
    expect(hasWeights(rolesById([agent('Linnet')]).values())).toBe(false)
  })
})

describe('the calls', () => {
  const agents = [
    agent('Wren', [role({}, {}, { calls: [{ n: 1, at: ago(5000), by: 'owner' }, { n: 2, at: ago(100), by: 'did:theprotocol:scout' }, { n: 3, at: ago(50), by: 'order' }] })]),
    agent('Scout', [role({}, {}, { calls: [{ n: 1, at: ago(4000), by: 'did:theprotocol:wren' }, { n: 2, at: ago(3000), by: 'did:theprotocol:wren' }, { n: 3, at: ago(10), by: 'did:theprotocol:stranger' }, { n: 4, at: ago(2 * 86_400), by: 'owner' }] })]),
  ]
  const roles = rolesById(agents)
  const [wren, scout] = [...roles.keys()]
  const calls = callsOf([wren, scout], roles, FROM, NOW)

  it('draws each call from its caller, keeps those without a line here apart, and drops what is older than a day', () => {
    expect(calls).toHaveLength(6)
    expect(calls.filter((c) => c.from === YOU)).toHaveLength(1)
    expect(calls.find((c) => c.by === 'order')?.from).toBeNull()
    expect(calls.filter((c) => c.from === wren && c.to === scout)).toHaveLength(2)
  })

  it('counts them for one session: who called it, and whom it called', () => {
    const w = callsFor(wren, calls)
    expect(w).toMatchObject({ byYou: 1, byOrder: 1, byOther: 0 })
    expect(w.bySessions).toEqual({ ids: [scout], unknown: false, n: 1 })
    expect(w.called).toEqual([{ n: 2, ids: [scout] }])
    expect(callsFor(scout, calls).bySessions).toEqual({ ids: [wren], unknown: true, n: 3 })
    expect(usage([wren, scout], roles, 'tokens', calls).map((u) => u.called)).toEqual([3, 3])
  })

  it('makes one line for each pair, bright when its last call is young, and only up to the shown moment', () => {
    const edges = edgesOf(calls, NOW)
    expect(edges.map((e) => `${e.from}>${e.to}:${e.count}`).sort()).toEqual([`${wren}>${scout}:2`, `${scout}>${wren}:1`, `you>${wren}:1`].sort())
    expect(edges.find((e) => e.from === wren)?.bright).toBe(false)
    expect(edges.find((e) => e.from === scout)?.bright).toBe(true)
    expect(edgesOf(calls, NOW - 3500_000).map((e) => e.count).sort()).toEqual([1, 1])
  })
})

describe('the graph', () => {
  it('keeps each session in its place and puts a new one at the end', () => {
    expect(placeOrder(['a', 'b', 'c'], [])).toEqual(['a', 'b', 'c'])
    expect(placeOrder(['x', 'a', 'c'], ['c', 'a', 'b'])).toEqual(['c', 'a', 'x'])
  })

  const everyPair = (ids: string[]): Edge[] => [
    ...ids.map((to) => ({ from: YOU, to, count: 3, lastAt: NOW, bright: true })),
    ...ids.flatMap((from) => ids.filter((to) => to !== from).map((to) => ({ from, to, count: 2, lastAt: NOW, bright: false }))),
  ]

  for (const n of [1, 5, 12]) {
    it(`no number stands on a line that is not its own, with ${n} sessions calling each other`, () => {
      const ids = Array.from({ length: n }, (_, i) => `s${i}`)
      const places = ringPlaces(ids)
      const edges = everyPair(ids)
      const badges = badgePlaces(edges, ids, places)
      expect(badges.size).toBeGreaterThan(0)
      for (const [edge, p] of badges) {
        for (const other of edges) {
          if (other === edge) continue
          const c = curveOf(other, ids, places)!
          let nearest = Infinity                       // one expect a line, not one a point: there are many
          for (let k = 0; k <= 320; k++) {
            const q = bezier(c, k / 320)
            nearest = Math.min(nearest, Math.hypot(p.x - q.x, p.y - q.y))
          }
          if (nearest <= BADGE_R * 0.9) throw new Error(`a number of ${edge.from}>${edge.to} stands on ${other.from}>${other.to}`)
        }
      }
    })
  }

  it('shows every number of a small round of five', () => {
    const ids = ['w', 'h', 't', 's', 'l']
    const edges: Edge[] = [
      { from: YOU, to: 'w', count: 3, lastAt: NOW, bright: false }, { from: 'w', to: 'h', count: 2, lastAt: NOW, bright: false },
      { from: 'w', to: 's', count: 3, lastAt: NOW, bright: false }, { from: 'h', to: 'w', count: 1, lastAt: NOW, bright: false },
    ]
    expect(badgePlaces(edges, ids, ringPlaces(ids)).size).toBe(3)
  })

  it('a number keeps clear of the names too', () => {
    const ids = Array.from({ length: 9 }, (_, i) => `s${i}`)
    const places = ringPlaces(ids)
    const names = nameBoxes(ids, places, () => 0.72, 0.23)
    const badges = badgePlaces(everyPair(ids), ids, places, names)
    for (const p of badges.values()) {
      for (const b of names) {
        const far = Math.hypot(p.x - Math.max(b.x0, Math.min(b.x1, p.x)), p.y - Math.max(b.y0, Math.min(b.y1, p.y)))
        expect(far).toBeGreaterThanOrEqual(BADGE_R * 0.8)
      }
    }
    const top = ringPlaces(['a']).get('a')!
    expect(nameAbove(top)).toBe(true)
    expect(nameBoxes(['a'], ringPlaces(['a']), () => 0.5, 0.2)[0].y1).toBeLessThan(top.y)
  })

  it('your lines start at the middle, others keep out of it', () => {
    const ids = ['a', 'b', 'c', 'd', 'e', 'f']
    const places = ringPlaces(ids)
    const own = curveOf({ from: YOU, to: 'c' }, ids, places)!
    expect(Math.hypot(own.p0.x, own.p0.y)).toBeCloseTo(0.3)
    for (const [from, to] of [['a', 'd'], ['d', 'a'], ['a', 'c'], ['b', 'f'], ['a', 'b']]) {
      const c = curveOf({ from, to }, ids, places)!
      for (let k = 0; k <= 100; k++) {
        const q = bezier(c, k / 100)
        expect(Math.hypot(q.x, q.y)).toBeGreaterThan(0.34)
      }
    }
  })
})

describe('a long name in the graph', () => {
  it('takes a second line, so that names which begin alike stay told apart', () => {
    expect(nameLines('Harbor', 11)).toEqual(['Harbor'])
    expect(nameLines('session-code', 11)).toEqual(['session-', 'code'])
    expect(nameLines('session-planner', 11)).toEqual(['session-', 'planner'])
    expect(nameLines('session-planner', 18)).toEqual(['session-planner'])
    expect(nameLines('the harbour office', 11)).toEqual(['the harbour', 'office'])
  })

  it('leaves a name with no break to be cut by the page', () => {
    expect(nameLines('abcdefghijklmnop', 11)).toEqual(['abcdefghijklmnop'])
  })

  it('gives a two-line name its height', () => {
    const boxes = nameBoxes(['a', 'b'], ringPlaces(['a', 'b']), () => 0.5, (id) => (id === 'a' ? 0.2 : 0.3))
    expect(boxes[0].y1 - boxes[0].y0).toBeCloseTo(0.2)
    expect(boxes[1].y1 - boxes[1].y0).toBeCloseTo(0.3)
  })
})

describe('no line runs through a session\u2019s own name', () => {
  const ids = ['a', 'b', 'c', 'd', 'e', 'f', 'g']
  const places = ringPlaces(ids)
  const box = new Map(nameBoxes(ids, places, () => 0.62, 0.32).map((b, i) => [ids[i], b]))
  const pairs = [YOU, ...ids].flatMap((from) => ids.filter((to) => to !== from).map((to) => [from, to]))
  const within = (c: ReturnType<typeof curveOf>, id: string) => {
    const b = box.get(id)
    return !!b && Array.from({ length: 401 }, (_, k) => bezier(c!, k / 400)).some((p) => p.x > b.x0 && p.x < b.x1 && p.y > b.y0 && p.y < b.y1)
  }

  it('every line between two sessions is cut back to outside both names, and is still a line', () => {
    let crossed = 0
    for (const [from, to] of pairs) {
      const c = curveOf({ from, to }, ids, places)!
      if (within(c, from) || within(c, to)) crossed++
      const cut = clearOfNames(c, box.get(from), box.get(to))
      expect([from, to, within(cut, from), within(cut, to)]).toEqual([from, to, false, false])
      expect(Math.hypot(cut.p2.x - cut.p0.x, cut.p2.y - cut.p0.y)).toBeGreaterThan(0.1)
    }
    expect(crossed).toBeGreaterThan(10)      // the lines as drawn before do cross the names
  })

  it('a line that stands clear is left as it is', () => {
    const c = { p0: { x: 0, y: 0 }, p1: { x: 0.1, y: 0 }, p2: { x: 0.2, y: 0 } }
    const moved = clearOfNames(c, { x0: 5, x1: 6, y0: 5, y1: 6 })
    expect(moved.p0).toEqual(c.p0)
    expect(moved.p2.x).toBeCloseTo(c.p2.x)
  })
})
