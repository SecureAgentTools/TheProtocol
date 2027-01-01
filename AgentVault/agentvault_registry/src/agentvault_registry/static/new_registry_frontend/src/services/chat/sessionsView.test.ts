import { describe, expect, it } from 'vitest'
import { buildSessions, STOP_AFTER_MS, urgentState } from './sessionsView'
import { agent, ago, ahead, NOW, role } from './sessionsFixtures'

/** V0692 92-SP3: the rows, their order, their buttons, the one bar of the plan and what counts as true now. */
const one = (over = {}, keeper = {}, more = {}) => buildSessions([agent('Wren', [role(over, keeper, more)])], NOW)

describe('no report', () => {
  it('is nothing: no section, no line', () => {
    expect(buildSessions([], NOW).present).toBe(false)
    expect(buildSessions([agent('Wren', [])], NOW).present).toBe(false)
  })
})

describe('the rows', () => {
  it('put the one that waits for a person on top, then the called, opening, closing, working, idle and closed', () => {
    const states = [['A', 'closed'], ['B', 'idle'], ['C', 'works'], ['D', 'closing'], ['E', 'opening'], ['F', 'closed'], ['G', 'waits']]
    const agents = states.map(([n, s]) => agent(n, [role({ state: s as any, held: n === 'F' ? 'places' : null })]))
    const view = buildSessions(agents, NOW)
    expect(view.rows.map((r) => r.agentName)).toEqual(['G', 'F', 'E', 'D', 'C', 'B', 'A'])
    expect(view.rows.map((r) => r.state)).toEqual(['waits', 'held', 'opening', 'closing', 'works', 'idle', 'closed'])
    expect(view.openCount).toBe(5)
    expect(view.held?.agentName).toBe('F')
    expect(urgentState(view)).toBe('waits')
  })
  it('keep the registry’s order inside one state', () => {
    const view = buildSessions([agent('Zed'), agent('Amy')], NOW)
    expect(view.rows.map((r) => r.agentName)).toEqual(['Zed', 'Amy'])
  })
  it('name the role beside the agent only for an agent with several roles', () => {
    expect(one().rows[0].title).toBe('Wren')
    const view = buildSessions([agent('Atlas', [role({}, {}, { role: 'main' }), role({}, {}, { role: 'writer' })])], NOW)
    expect(view.rows.map((r) => r.title)).toEqual(['Atlas', 'Atlas · writer'])
  })
  it('count the tokens of the hours the registry gives, all four parts', () => {
    const view = buildSessions([agent('Wren', [role({}, {}, { hours: [{ hour: ago(3600), used: [1, 2, 3, 4] }, { hour: ago(0), used: [10, 0, 0, 0] }] })])], NOW)
    expect(view.rows[0].tokens24).toBe(20)
    expect(view.total24).toBe(20)
  })
  it('show a status line until it ends', () => {
    const line = (expires: string | null) => buildSessions([agent('Wren', [role()], { status: { text: 'Chapter 5', expires_at: expires } })], NOW).rows[0].statusText
    expect(line(ahead(60))).toBe('Chapter 5')
    expect(line(null)).toBe('Chapter 5')
    expect(line(ago(60))).toBe('')
  })
})

describe('the buttons', () => {
  const actions = (over = {}, keeper = {}) => one(over, keeper).rows[0].actions
  it('closed: Call', () => expect(actions({ state: 'closed' })).toEqual(['call']))
  it('called and held: Cancel call', () => expect(actions({ state: 'closed', held: 'places' })).toEqual(['cancel']))
  it('idle: Close, at once', () => {
    expect(actions({ state: 'idle' })).toEqual(['close'])
    expect(one({ state: 'idle' }).rows[0].closeAsks).toBe(false)
  })
  it('works: Close, after a question', () => {
    expect(actions({ state: 'works' })).toEqual(['close'])
    expect(one({ state: 'works' }).rows[0].closeAsks).toBe(true)
  })
  it('waits: Look and Stop now', () => expect(actions({ state: 'waits' })).toEqual(['look', 'stop']))
  it('opening: none', () => expect(actions({ state: 'opening' })).toEqual([]))
  it('closing: Stop now only after five minutes', () => {
    expect(actions({ state: 'closing', since: ago(STOP_AFTER_MS / 1000 - 1) })).toEqual([])
    expect(actions({ state: 'closing', since: ago(STOP_AFTER_MS / 1000) })).toEqual(['stop'])
  })
  it('a session a person opened in a window has none', () => {
    for (const state of ['works', 'idle', 'waits', 'closed'] as const) expect(actions({ state, hand: true })).toEqual([])
  })
})

describe('what is true now', () => {
  it('a report older than twice its next is old: the buttons rest', () => {
    const live = one({}, { next: 60 }, { received: ago(120) })
    expect(live.keeper).toBe('live')
    const old = one({}, { next: 60 }, { received: ago(121) })
    expect(old.keeper).toBe('old')
    expect(old.rows[0].disabled).toBe(true)
    expect(urgentState(old)).toBe('old')
  })
  it('a program somebody ended is stopped, whatever its age, and only Call stays (disabled)', () => {
    const view = buildSessions([agent('Wren', [role({ state: 'idle' }, { ended: true })]), agent('Linnet', [role({ state: 'closed' }, { ended: true })])], NOW)
    expect(view.keeper).toBe('stopped')
    expect(view.rows.find((r) => r.agentName === 'Wren')!.actions).toEqual([])
    expect(view.rows.find((r) => r.agentName === 'Linnet')!.actions).toEqual(['call'])
    expect(view.rows.every((r) => r.disabled)).toBe(true)
    expect(view.allClosed).toBe(false)
  })
  it('the newest report speaks for the program', () => {
    const view = buildSessions([agent('A', [role({}, { ended: true }, { received: ago(500) })]), agent('B', [role({}, {}, { received: ago(5) })])], NOW)
    expect(view.keeper).toBe('live')
  })
  it('all closed and nothing held says so', () => {
    expect(one({ state: 'closed' }).allClosed).toBe(true)
    expect(one({ state: 'closed', held: 'usage' }).allClosed).toBe(false)
    expect(one({ state: 'idle' }).allClosed).toBe(false)
  })
})

describe('the plan', () => {
  const plan = (week: number, five: number, stop: number | null = 94, exact = true) => one({}, { stop, exact, windows: {
    week: { percent: week, resets: ahead(86_400) }, five_hours: { percent: five, resets: ahead(3600) } } }).plan!

  it('shows the week', () => expect(plan(61, 40)).toMatchObject({ window: 'week', percent: 61, stop: 94, full: false, estimate: false }))
  it('shows the five hours only when higher than the week and above 75 %', () => {
    expect(plan(61, 75).window).toBe('week')
    expect(plan(61, 76).window).toBe('five_hours')
    expect(plan(80, 78).window).toBe('week')
  })
  it('is full at the mark', () => {
    expect(plan(61, 95)).toMatchObject({ window: 'five_hours', full: true })
    expect(plan(95, 20)).toMatchObject({ window: 'week', full: true })
  })
  it('with both at the mark, shows the one that holds longest', () => expect(plan(95, 96).window).toBe('week'))
  it('says when it is only an estimate', () => expect(plan(61, 40, 94, false).estimate).toBe(true))
  it('says nothing of a window whose time has passed, and nothing without a report of one', () => {
    const past = one({}, { windows: { week: { percent: 90, resets: ago(1) }, five_hours: null } })
    expect(past.plan).toBeNull()
    expect(one({}, { windows: {} }).plan).toBeNull()
  })
  it('takes the newest report that names a window', () => {
    const view = buildSessions([
      agent('A', [role({}, { windows: { week: { percent: 10, resets: ahead(9999) } } }, { received: ago(50) })]),
      agent('B', [role({}, { windows: undefined }, { received: ago(5) })])], NOW)
    expect(view.plan?.percent).toBe(10)
  })
})
