import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ChatSessions from './ChatSessions.vue'
import ChatSessionsLine from './ChatSessionsLine.vue'
import { buildSessions, type SessionsView } from '@/services/chat/sessionsView'
import { agent, ago, ahead, NOW, role } from '@/services/chat/sessionsFixtures'
import type { SessionAgent } from '@/services/api/agentSessions'

/**
 * V0692 92-SP3: the section and the one line. The ten states of the drawing's page 6, each with its own words, and every
 * button: what it emits, what it asks first. BASE (b251d09e9): neither component exists.
 */
const section = (agents: SessionAgent[], extra: Record<string, any> = {}) => mount(ChatSessions, {
  props: { view: buildSessions(agents, NOW) as SessionsView, names: new Map(agents.map((a) => [a.did, String(a.name)])), now: NOW, ...extra },
  attachTo: document.body,
})
const line = (agents: SessionAgent[]) => mount(ChatSessionsLine, { props: { view: buildSessions(agents, NOW) as SessionsView, now: NOW } })
const row = (w: any, name: string, r = 'main') => w.get(`[data-testid="cs-row-did:theprotocol:${name.toLowerCase()}/${r}"]`)
const btn = (w: any, action: string, name: string, r = 'main') => w.find(`[data-testid="cs-${action}-did:theprotocol:${name.toLowerCase()}/${r}"]`)
const acted = (w: any) => (w.emitted('act') || []).map((e: any) => [e[0].agentName, e[1]])

describe('the ten states, each with its own words', () => {
  it('the program is stopped, and never looks like a missing report', () => {
    const stopped = section([agent('Wren', [role({ state: 'idle' }, { ended: true })]), agent('Linnet', [role({ state: 'closed' }, { ended: true })])])
    expect(stopped.get('[data-testid="cs-stopped"]').text()).toContain('The keeper is stopped')
    expect(stopped.text()).toContain('somebody ended it')
    expect(stopped.find('[data-testid="cs-old"]').exists()).toBe(false)
    expect(row(stopped, 'Wren').text()).toContain('open at')
    expect(btn(stopped, 'close', 'Wren').exists()).toBe(false)
    expect(btn(stopped, 'call', 'Linnet').attributes('disabled')).toBeDefined()
    expect(stopped.find('[data-testid="cs-plan"]').exists()).toBe(false)
    expect(line([agent('Wren', [role({}, { ended: true })])]).text()).toContain('the keeper is stopped')
  })
  it('a report too old: the states in the past, the buttons resting', () => {
    const old = section([agent('Wren', [role({ state: 'works' }, {}, { received: ago(1320) })])])
    expect(old.get('[data-testid="cs-old"]').text()).toContain('No report since')
    expect(old.text()).toContain('What stands below was true then')
    expect(old.find('[data-testid="cs-stopped"]').exists()).toBe(false)
    expect(row(old, 'Wren').text()).toContain('worked at')
    expect(btn(old, 'close', 'Wren').attributes('disabled')).toBeDefined()
    expect(line([agent('Wren', [role({}, {}, { received: ago(1320) })])]).text()).toContain('no report since')
  })
  it('a session waits for a person', () => {
    const w = section([agent('Harbor', [role({ state: 'waits', since: ago(540), by: 'did:theprotocol:wren' })]), agent('Wren')])
    const r = row(w, 'Harbor')
    expect(r.text()).toContain('waits for you')
    expect(r.text()).toContain('9 min · called by Wren')
    expect(r.classes()).toContain('need')
    expect(line([agent('Harbor', [role({ state: 'waits' })])]).text()).toContain('Harbor waits for you')
  })
  it('nothing is open, and all is well', () => {
    const w = section([agent('Wren', [role({ state: 'closed', since: ago(3600) })], {})])
    expect(w.get('[data-testid="cs-allclosed"]').text()).toContain('All are closed')
    expect(row(w, 'Wren').text()).toContain('since')
    expect(line([agent('Wren', [role({ state: 'closed' })])]).text()).toContain('none open · week 61 %')
  })
  it('called and held back, with the reason', () => {
    const agents = [agent('Linnet', [role({ state: 'closed', held: 'places' }, {}, { calls: [{ n: 1, at: ago(240) }] })]), agent('Wren')]
    const w = section(agents)
    expect(w.get('[data-testid="cs-held"]').text()).toContain('Linnet is called and does not open yet')
    expect(w.text()).toContain('It opens when a place is free')
    expect(row(w, 'Linnet').text()).toContain('called 4 min')
    expect(row(w, 'Linnet').text()).toContain('waits for a place')
    expect(line(agents).text()).toContain('Linnet is called and does not open yet')
  })
  it('each reason a call is held has its own words', () => {
    const reasons = ['places', 'agent', 'folder', 'window', 'hours', 'starts', 'rings', 'usage', 'unread'] as const
    const says = reasons.map((held) => section([agent('Linnet', [role({ state: 'closed', held })])]).get('[data-testid="cs-held"]').text())
    const rows = reasons.map((held) => row(section([agent('Linnet', [role({ state: 'closed', held })])]), 'Linnet').find('.cs-d').text())
    expect(new Set(says).size).toBe(reasons.length)
    expect(new Set(rows).size).toBe(reasons.length)
  })
  it('the five hours would stop first', () => {
    const agents = [agent('Wren', [role({}, { windows: { week: { percent: 61, resets: ahead(86_400) }, five_hours: { percent: 88, resets: ahead(3600) } } })])]
    const w = section(agents)
    expect(w.get('[data-testid="cs-plan"]').attributes('data-window')).toBe('five_hours')
    expect(w.get('[data-testid="cs-plan"]').text()).toContain('of the five hours')
    expect(w.get('[data-testid="cs-plan-under"]').text()).toBe('opens until 94 %')
    expect(line(agents).text()).toContain('five hours 88 %')
  })
  it('the five hours did stop it', () => {
    const agents = [agent('Wren', [role({}, { windows: { week: { percent: 61, resets: ahead(86_400) }, five_hours: { percent: 95, resets: ahead(3600) } } })])]
    expect(section(agents).get('[data-testid="cs-plan-under"]').text()).toContain('opens nothing until')
    expect(line(agents).text()).toContain('opens nothing until')
  })
  it('only an estimate', () => {
    const agents = [agent('Wren', [role({}, { exact: false })])]
    const w = section(agents)
    expect(w.get('[data-testid="cs-plan"]').text()).toContain('about 61 %')
    expect(w.get('[data-testid="cs-plan-estimate"]').text()).toBe('an estimate')
    expect(line(agents).text()).toContain('about week 61 %')
  })
  it('asked to close and still at work: Stop now after five minutes', () => {
    const w = section([agent('Wren', [role({ state: 'closing', since: ago(360) })])])
    expect(row(w, 'Wren').text()).toContain('closing 6 min')
    expect(row(w, 'Wren').text()).toContain('Closes after this turn')
    expect(btn(w, 'stop', 'Wren').exists()).toBe(true)
  })
  it('more than eight: the closed ones stand as one, and open', async () => {
    const agents = [agent('Harbor'), ...Array.from({ length: 9 }, (_, i) => agent(`C${i}`, [role({ state: 'closed' })]))]
    const w = section(agents)
    expect(w.findAll('.cs-row:not(.cs-fold)')).toHaveLength(1)
    const fold = w.get('[data-testid="cs-closed-fold"]')
    expect(fold.text()).toContain('9 closed')
    expect(fold.attributes('aria-expanded')).toBe('false')
    await fold.trigger('click')
    expect(fold.attributes('aria-expanded')).toBe('true')
    expect(w.findAll('.cs-row:not(.cs-fold)')).toHaveLength(10)
    const eight = section([agent('Harbor'), ...Array.from({ length: 7 }, (_, i) => agent(`C${i}`, [role({ state: 'closed' })]))])
    expect(eight.find('[data-testid="cs-closed-fold"]').exists()).toBe(false)
  })
})

describe('the buttons', () => {
  it('Call, on a closed one, at once', async () => {
    const w = section([agent('Wren', [role({ state: 'closed' })])])
    await btn(w, 'call', 'Wren').trigger('click')
    expect(acted(w)).toEqual([['Wren', 'call']])
    expect(btn(w, 'call', 'Wren').attributes('aria-label')).toBe('Call Wren: writes its name into your message')
  })
  it('Cancel call, on a held one, at once', async () => {
    const w = section([agent('Linnet', [role({ state: 'closed', held: 'places' })])])
    await btn(w, 'cancel', 'Linnet').trigger('click')
    expect(acted(w)).toEqual([['Linnet', 'cancel']])
  })
  it('Close, on an idle one, at once', async () => {
    const w = section([agent('Wren', [role({ state: 'idle' })])])
    await btn(w, 'close', 'Wren').trigger('click')
    expect(acted(w)).toEqual([['Wren', 'close']])
    expect(w.find('[data-testid="cs-ask"]').exists()).toBe(false)
  })
  it('Close, on a working one, after one question; "keep it open" sends nothing', async () => {
    const w = section([agent('Wren')])
    await btn(w, 'close', 'Wren').trigger('click')
    expect(w.get('[data-testid="cs-ask"]').text()).toContain('Close Wren?')
    expect(w.text()).toContain('closes after this turn')
    expect(acted(w)).toEqual([])
    expect(document.activeElement).toBe(w.get('[data-testid="cs-ask-no"]').element)
    await w.get('[data-testid="cs-ask-no"]').trigger('click')
    expect(w.find('[data-testid="cs-ask"]').exists()).toBe(false)
    expect(acted(w)).toEqual([])
    await btn(w, 'close', 'Wren').trigger('click')
    await w.get('[data-testid="cs-ask-yes"]').trigger('click')
    expect(acted(w)).toEqual([['Wren', 'close']])
  })
  it('Escape answers the question with no', async () => {
    const w = section([agent('Wren')])
    await btn(w, 'close', 'Wren').trigger('click')
    await w.get('[data-testid="cs-ask"]').trigger('keydown', { key: 'Escape' })
    expect(w.find('[data-testid="cs-ask"]').exists()).toBe(false)
    expect(acted(w)).toEqual([])
  })
  it('Look and Stop now on a waiting one; Stop now asks once and says what is lost', async () => {
    const w = section([agent('Harbor', [role({ state: 'waits' })])])
    await btn(w, 'look', 'Harbor').trigger('click')
    expect(acted(w)).toEqual([['Harbor', 'look']])
    await btn(w, 'stop', 'Harbor').trigger('click')
    expect(w.get('[data-testid="cs-ask"]').text()).toContain('Stop Harbor now?')
    expect(w.get('[data-testid="cs-ask"]').text()).toContain('are lost')
    await w.get('[data-testid="cs-ask-yes"]').trigger('click')
    expect(acted(w)).toEqual([['Harbor', 'look'], ['Harbor', 'stop']])
  })
  it('a line that names an agent with several sessions reaches them all, so it asks and says so', async () => {
    const atlas = agent('Atlas', [role({ state: 'idle' }, {}, { role: 'main' }), role({ state: 'works' }, {}, { role: 'writer' })])
    const w = section([atlas])
    await btn(w, 'close', 'Atlas').trigger('click')
    expect(acted(w)).toEqual([])
    expect(w.get('[data-testid="cs-ask"]').text()).toContain('reaches all of its sessions: 1 more are open')
  })
  it('a question about a session that moved on goes away', async () => {
    const w = section([agent('Wren')])
    await btn(w, 'close', 'Wren').trigger('click')
    await w.setProps({ view: buildSessions([agent('Wren', [role({ state: 'closed' })])], NOW) })
    expect(w.find('[data-testid="cs-ask"]').exists()).toBe(false)
  })
  it('a session in a window has no button and says so', () => {
    const w = section([agent('Tern', [role({ hand: true, memory: 97_000 })])])
    expect(row(w, 'Tern').findAll('button')).toHaveLength(0)
    expect(row(w, 'Tern').text()).toContain('97 K')
    expect(row(w, 'Tern').text()).toContain('in a window, stays open')
  })
})

describe('the row and the foot', () => {
  it('shows what it is at, its helpers and its memory, and what all used', () => {
    const w = section([agent('Wren', [role({ helpers: [2, 3] }, {}, { hours: [{ hour: ago(0), used: [1_000_000, 0, 0, 0] }] })],
      { status: { text: 'Chapter 5, the ferry times' } })])
    const r = row(w, 'Wren')
    expect(r.text()).toContain('works 10 min')
    expect(r.text()).toContain('Chapter 5, the ferry times')
    expect(r.text()).toContain('2 helpers at work')
    expect(r.text()).toContain('142 of 180 K')
    expect(w.get('[data-testid="cs-foot"]').text()).toBe('1M tokens in 24 h')
    expect(w.get('.cs-name').attributes('title')).toBe('did:theprotocol:wren')
  })
  it('the marks say nothing to a screen reader, the words beside them do', () => {
    const w = section([agent('Wren')])
    expect(w.get('.smk').attributes('aria-hidden')).toBe('true')
    const l = line([agent('Wren', [role({ state: 'idle' })])])
    expect(l.get('button').attributes('aria-label')).toBe('Sessions: 1 idle · week 61 %. Show them.')
  })
})
