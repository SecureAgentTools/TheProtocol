// V0692 92-SP4: the sessions opened wide. The day, the table and the graph say the same numbers for the same hours; every
// circle is a button with its name and state in words; the card carries the side's own buttons; the day can be played
// again without them; narrow has its own way back. BASE (4dabbfa2b): no such component.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import SessionsWide from './SessionsWide.vue'
import { buildSessions } from '@/services/chat/sessionsView'
import { HOUR_MS } from '@/services/chat/sessionsDay'
import { NOW, ago, agent, role } from '@/services/chat/sessionsFixtures'
import type { SessionAgent } from '@/services/api/agentSessions'

const hourAgo = (h: number) => new Date(Math.floor(NOW / HOUR_MS) * HOUR_MS - h * HOUR_MS).toISOString()
const hours = (used: number) => [{ hour: hourAgo(2), used: [0, 0, used, 0], weighed: [0, 0, used, 0] }]
const calls = (...by: Array<[number, string]>) => by.map(([seconds, who], n) => ({ n: n + 1, at: ago(seconds), by: who }))
const change = (seconds: number, state: string) => ({ at: ago(seconds), state, since: ago(seconds), held: null })

const wren = 'did:theprotocol:wren'
const scout = 'did:theprotocol:scout'
const three = (): SessionAgent[] => [
  agent('Wren', [role({ state: 'works', since: ago(4680), helpers: [2, 2] }, {}, {
    hours: hours(600), changes: [change(4680, 'works')], calls: calls([7000, 'owner'], [5000, 'owner'], [300, scout]),
  })]),
  agent('Harbor', [role({ state: 'waits', since: ago(540) }, {}, {
    hours: hours(300), changes: [change(8000, 'works'), change(540, 'waits')], calls: calls([8000, wren], [4000, wren]),
  })]),
  agent('Scout', [role({ state: 'idle', since: ago(1080) }, {}, {
    hours: hours(100), changes: [change(6000, 'works'), change(1080, 'idle')], calls: calls([6000, wren]),
  })]),
]

const wide = (agents: SessionAgent[], narrow = false) => mount(SessionsWide, {
  props: { agents, view: buildSessions(agents, NOW), names: new Map(agents.map((a) => [a.did, String(a.name)])), now: NOW, narrow },
  attachTo: document.body,
})
const node = (w: any, name: string) => w.get(`[data-testid="sg-node-did:theprotocol:${name.toLowerCase()}/main"]`)
const toGraph = async (w: any) => { await w.get('[data-testid="sw-graph"]').trigger('click') }

beforeEach(() => window.localStorage.clear())
afterEach(() => { document.body.innerHTML = '' })

describe('the head', () => {
  it('says who waits and shows the week; a press shows both windows', async () => {
    const w = wide(three())
    expect(w.get('[data-testid="sw-waits"]').text()).toContain('1 waits for you')
    expect(w.findAll('[data-testid="sw-bar"]')).toHaveLength(1)
    expect(w.get('[data-testid="sw-plan"]').text()).toContain('61 %')
    await w.get('[data-testid="sw-plan"]').trigger('click')
    const bars = w.findAll('[data-testid="sw-bar"]')
    expect(bars).toHaveLength(2)
    expect(bars[1].text()).toContain('20 %')
    expect(w.text()).not.toMatch(/€|\$|cost/i)
  })

  it('keeps the choice Day or Graph on this device, and leads back', async () => {
    const w = wide(three())
    expect(w.find('[data-testid="sd"]').exists()).toBe(true)
    await toGraph(w)
    expect(w.find('[data-testid="sg"]').exists()).toBe(true)
    w.unmount()
    const again = wide(three())
    expect(again.find('[data-testid="sg"]').exists()).toBe(true)
    await again.get('[data-testid="sw-back"]').trigger('click')
    expect(again.emitted('back')).toHaveLength(1)
    again.unmount()
    const phone = wide(three(), true)
    expect(phone.get('[data-testid="sw-back"]').text()).toContain('Sessions')
  })
})

describe('the same numbers in all three', () => {
  it('the day draws each call once, the table and the card say the same share and the same calls', async () => {
    const w = wide(three())
    expect(w.findAll('[data-testid="sd-call"]')).toHaveLength(6)
    expect(w.findAll('[data-testid="sd-calls-said"] li')).toHaveLength(6)
    const row = (name: string) => w.get(`[data-testid="su-row-did:theprotocol:${name}/main"]`)
    expect(row('wren').get('[data-testid="su-share"]').text()).toBe('60 %')
    expect(row('wren').get('[data-testid="su-called"]').text()).toBe('3')
    expect(row('harbor').get('[data-testid="su-called"]').text()).toBe('2')
    await w.get('[data-testid="su-tokens"]').trigger('click')
    expect(row('wren').get('[data-testid="su-total"]').text()).toBe('600')

    await toGraph(w)
    await node(w, 'Wren').trigger('click')
    expect(w.get('[data-testid="sg-used"] h3').text()).toContain('60 % of all 3')
    const lines = w.findAll('[data-testid="sg-calls"] li').map((l: any) => l.text())
    expect(lines).toContain('called by you2 times')
    expect(lines).toContain('called by Scoutonce')
    expect(lines).toContain('called Harbor2 times')
    expect(lines).toContain('called Scoutonce')
  })

  it('without weights the table counts tokens and offers no switch', () => {
    const plain = three()
    for (const a of plain) for (const h of a.roles[0].hours) h.weighed = null
    const w = wide(plain)
    expect(w.find('[data-testid="su-weighed"]').exists()).toBe(false)
    expect(w.find('[data-testid="su-total"]').exists()).toBe(true)
  })
})

describe('the graph', () => {
  it('every circle is a button with its name and state in words; the waiting one is open first', async () => {
    const w = wide(three())
    await toGraph(w)
    for (const [name, words] of [['Wren', 'works'], ['Harbor', 'waits for you'], ['Scout', 'idle']]) {
      expect(node(w, name).element.tagName).toBe('BUTTON')
      expect(node(w, name).attributes('aria-label')).toContain(name)
      expect(node(w, name).attributes('aria-label')).toContain(words)
    }
    expect(node(w, 'Harbor').attributes('aria-pressed')).toBe('true')
    expect(w.get('[data-testid="sg-card"]').attributes('data-row')).toBe('did:theprotocol:harbor/main')
    // you, Scout to Wren, Wren to Harbor, Wren to Scout
    expect(w.findAll('[data-testid="sg-line"]')).toHaveLength(4)
    expect(w.findAll('[data-testid="sg-line"]').filter((l: any) => l.attributes('data-kind') === 'bright')).toHaveLength(1)
  })

  it('the card carries the side\u2019s own buttons, and Close asks before it acts on one that works', async () => {
    const w = wide(three())
    await toGraph(w)
    await node(w, 'Wren').trigger('click')
    const card = w.get('[data-testid="sg-card"]')
    expect(card.findAll('[data-testid^="cs-row-"]')).toHaveLength(1)
    await card.get(`[data-testid="cs-close-${wren}/main"]`).trigger('click')
    expect(w.emitted('act')).toBeUndefined()
    await card.get('[data-testid="cs-ask-yes"]').trigger('click')
    const acted = w.emitted('act') as any[]
    expect([acted[0][0].agentName, acted[0][1]]).toEqual(['Wren', 'close'])
  })

  it('dragged back, it shows that moment without any button, and returns', async () => {
    const w = wide(three())
    await toGraph(w)
    await node(w, 'Harbor').trigger('click')
    const strip = w.get('[data-testid="sg-scrub"]')
    ;(strip.element as HTMLInputElement).value = String(NOW - 5000_000)
    await strip.trigger('input')
    expect(w.find('[data-testid="sg-card"] [data-testid^="cs-"]').exists()).toBe(false)
    expect(w.get('[data-testid="sg-then"]').text()).toContain('works at')
    expect(node(w, 'Harbor').attributes('data-state')).toBe('works')
    expect(w.findAll('[data-testid="sg-line"]')).toHaveLength(3)          // Scout had not called Wren yet
    await w.get('[data-testid="sg-now"]').trigger('click')
    expect(node(w, 'Harbor').attributes('data-state')).toBe('waits')
  })

  it('a call that comes in runs along its line', async () => {
    const agents = three()
    const w = wide(agents)
    await toGraph(w)
    expect(w.find('[data-testid="sg-pulse"]').exists()).toBe(false)
    const next = three()
    next[2].roles[0].calls.push({ n: 2, at: ago(1), by: wren })
    await w.setProps({ agents: next, view: buildSessions(next, NOW) })
    await nextTick()
    expect(w.findAll('[data-testid="sg-pulse"]')).toHaveLength(1)
    w.unmount()
  })

  for (const n of [1, 5, 12]) {
    it(`draws ${n} sessions, each in its place`, async () => {
      const names = Array.from({ length: n }, (_, i) => `S${i}`)
      const agents = names.map((name, i) => agent(name, [role(
        { state: i % 3 === 2 ? 'closed' : 'idle' }, {}, { calls: calls([100 + i, 'owner'], [50 + i, `did:theprotocol:s${(i + 1) % n}`]) })]))
      const w = wide(agents)
      expect(w.findAll('[data-testid^="sd-lane-"]')).toHaveLength(n)
      await toGraph(w)
      const closed = names.filter((_, i) => i % 3 === 2).length
      expect(w.findAll('[data-testid^="sg-node-"]')).toHaveLength(n > 8 ? n - closed : n)
      if (n > 8) expect(w.get('[data-testid="sg-left"]').text()).toContain(String(closed))
      else expect(w.find('[data-testid="sg-left"]').exists()).toBe(false)
    })
  }

  it('an old report says so and draws no plan', async () => {
    const old = [agent('Wren', [role({}, {}, { received: ago(1320) })])]
    const w = wide(old)
    expect(w.get('[data-testid="sw-old"]').text()).toContain('Last report')
    expect(w.find('[data-testid="sw-plan"]').exists()).toBe(false)
  })
})

describe('names that begin alike, and a second role', () => {
  const two = (): SessionAgent[] => {
    const planner = role({ state: 'closed', since: ago(9000) }, {}, { hours: hours(50) })
    const agents = [agent('session-planner', [planner, { ...role({ state: 'closed', since: ago(5000) }, {}, { hours: hours(20) }), role: 'test' }]),
      agent('session-code', [role({ state: 'works', since: ago(600) }, {}, { hours: hours(600) })])]
    return agents
  }

  it('a narrow ring gives a long name two lines and says the second role beside the state', async () => {
    const w = wide(two(), true)
    await toGraph(w)
    const names = w.findAll('.sg-name').map((n) => ({ lines: n.findAll('b').map((b) => b.text()), under: n.get('small').text() }))
    expect(names.filter((n) => n.lines.join('|') === 'session-|planner')).toHaveLength(2)
    expect(names.filter((n) => n.under.startsWith('test · '))).toHaveLength(1)
    expect(names.some((n) => n.lines.join('|') === 'session-|code')).toBe(true)
  })

  it('the day and the phone\u2019s list name the role too', () => {
    const narrowView = wide(two(), true)
    expect(narrowView.findAll('.su-role').map((e) => e.text()).filter(Boolean)).toEqual(['test'])
    narrowView.unmount()
    const w = wide(two())
    const lanes = w.findAll('.sd-names li').map((li) => li.text())
    expect(lanes.filter((l) => l.includes('test · '))).toHaveLength(1)
    expect(lanes.every((l) => !l.includes('planner · '))).toBe(true)
  })
})

describe('the hours under the day', () => {
  it('on a phone leaves room for the time of now: no hour label past 72 percent', () => {
    for (const minutes of [5, 25, 42, 55]) {
      const at = Math.floor(NOW / HOUR_MS) * HOUR_MS + minutes * 60_000
      const agents = three()
      const w = mount(SessionsWide, {
        props: { agents, view: buildSessions(agents, at), names: new Map(), now: at, narrow: true }, attachTo: document.body,
      })
      const xs = w.findAll('.sd-grid-lines g text').map((t) => parseFloat(t.attributes('x')!))
      expect(xs.length).toBeGreaterThan(1)
      expect(Math.max(...xs)).toBeLessThanOrEqual(72)
      w.unmount()
    }
  })
})
