import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0662 (OurChat lane, the batch's item 11): the session board section. It draws what the registry reports per session (state, wake
 * mode, last wake, wakes in 24 hours), never guesses ("unknown" stays unknown and shows no count), reads again every minute, and is not
 * there at all for a viewer the registry refuses. BASE (f6a47e3c9): no component.
 */
const h = vi.hoisted(() => ({ status: (async (..._a: any[]) => ({ sessions: [] })) as any }))
vi.mock('@/services/api/chat', () => ({ chatApi: { agentStatus: (...a: any[]) => h.status(...a) } }))

import ChatAgentStatus from './ChatAgentStatus.vue'

const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString()
const row = (key: string, over: Record<string, any> = {}) => ({ key, name: key.replace('agt:', ''), state: 'active', wake_mode: 'listen', wakes_24h: 12,
  last_wake_at: ago(180), reported_at: ago(20), age_s: 20, ...over })
const flush = async () => { for (let i = 0; i < 4; i++) await flushPromises() }
const board = (extra: Record<string, any> = {}) => mount(ChatAgentStatus, { props: { token: 'dev.tok', conversationId: 'room-a', ...extra } })

describe('the session board', () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] }) })
  afterEach(() => { vi.useRealTimers() })

  it('draws each session: state, wake mode, wakes in 24 h, last wake and how old the report is', async () => {
    h.status = vi.fn().mockResolvedValue({ sessions: [row('agt:session-lead'), row('agt:session-code', { state: 'paused', wake_mode: 'off', wakes_24h: 3, last_wake_at: null })] })
    const w = board()
    await flush()
    expect(h.status).toHaveBeenCalledWith('dev.tok', 'room-a')
    const lead = w.find('[data-testid="ost-agent-agt:session-lead"]')
    expect(lead.text()).toContain('active')
    expect(lead.text()).toContain('wake mode: listen')
    expect(lead.text()).toContain('12 wakes in 24 h')
    expect(lead.text()).toContain('last wake 3 min ago')
    expect(lead.text()).toContain('reported 20 s ago')
    const code = w.find('[data-testid="ost-agent-agt:session-code"]')
    expect(code.text()).toContain('paused')
    expect(code.text()).toContain('no wake yet')
  })
  it('an unknown session stays unknown: no mode, no count', async () => {
    h.status = vi.fn().mockResolvedValue({ sessions: [row('agt:old', { state: 'unknown', wake_mode: null, wakes_24h: null, age_s: 900 })] })
    const w = board()
    await flush()
    const r = w.find('[data-testid="ost-agent-agt:old"]')
    expect(r.text()).toContain('unknown')
    expect(r.text()).not.toContain('wakes in 24 h')
    expect(r.text()).not.toContain('wake mode')
    expect(r.text()).toContain('reported 15 min ago')
  })
  it('says so when the desk has not reported anything', async () => {
    h.status = vi.fn().mockResolvedValue({ sessions: [] })
    const w = board()
    await flush()
    expect(w.find('[data-testid="ost-agent-status-empty"]').exists()).toBe(true)
  })
  it('is not there for a viewer the registry refuses (never "nobody")', async () => {
    h.status = vi.fn().mockRejectedValue(Object.assign(new Error('x'), { status: 403 }))
    const w = board()
    await flush()
    expect(w.find('[data-testid="ost-agent-status"]').exists()).toBe(false)
  })
  it('reads again every minute and follows the answer, and stops when it goes', async () => {
    h.status = vi.fn().mockResolvedValueOnce({ sessions: [row('agt:a', { wakes_24h: 1 })] }).mockResolvedValue({ sessions: [row('agt:a', { wakes_24h: 9 })] })
    const w = board()
    await flush()
    expect(w.text()).toContain('1 wakes in 24 h')
    await vi.advanceTimersByTimeAsync(60_000)
    await flush()
    expect(h.status).toHaveBeenCalledTimes(2)
    expect(w.text()).toContain('9 wakes in 24 h')
    w.unmount()
    await vi.advanceTimersByTimeAsync(120_000)
    expect(h.status).toHaveBeenCalledTimes(2)
  })
  it('an answer for a conversation no longer shown is dropped', async () => {
    let late: (v: any) => void = () => {}
    h.status = vi.fn().mockImplementationOnce(() => new Promise((res) => { late = res })).mockResolvedValue({ sessions: [] })
    const w = board()
    await w.setProps({ conversationId: 'room-b' })
    late({ sessions: [row('agt:old-room')] })
    await flush()
    expect(w.find('[data-testid="ost-agent-agt:old-room"]').exists()).toBe(false)
  })
})

/**
 * V0677 77-LA (DESIGN_2026-11-25_CHAT_LINK.md, parts 1 L2 and L3, and 4): the room's side panel shows whether each seat is heard
 * and its wake rules. The registry says heard, not heard or unknown (77-L3) and the rules on the seat (77-L2); the board draws them
 * in words and never a cause (why a seat is not heard is nobody's business here), and nothing when the registry says nothing.
 * The two fields are test doubles of their stated shape until 77-L2 and 77-L3 land: `listening` and `wake_rules`.
 */
describe('the board: heard, not heard or unknown, and the wake rules', () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] }) })
  afterEach(() => { vi.useRealTimers() })

  it('says heard, not heard or unknown for each seat, and unknown when the registry says nothing', async () => {
    h.status = vi.fn().mockResolvedValue({ sessions: [
      row('agt:a', { listening: 'heard' }), row('agt:b', { listening: 'not_heard' }), row('agt:c'), row('agt:d', { listening: 'asleep' }),
    ] })
    const w = board()
    await flush()
    expect(w.find('[data-testid="ost-heard-agt:a"]').text()).toBe('heard')
    expect(w.find('[data-testid="ost-heard-agt:b"]').text()).toBe('not heard')
    expect(w.find('[data-testid="ost-heard-agt:c"]').text()).toBe('heard: unknown')
    expect(w.find('[data-testid="ost-heard-agt:d"]').text()).toBe('heard: unknown')
    expect(w.find('[data-testid="ost-heard-agt:b"]').attributes('title') || '').not.toMatch(/because|since|offline|crash/i)
  })
  it('draws the wake rules the seat carries, and none when it carries none', async () => {
    h.status = vi.fn().mockResolvedValue({ sessions: [
      row('agt:a', { wake_rules: { gather_seconds: 120, budget_per_hour: 12, quiet_hours: '22:00-07:00' } }),
      row('agt:b', { wake_rules: { gather_seconds: null, budget_per_hour: 6, quiet_hours: null } }),
      row('agt:c'),
    ] })
    const w = board()
    await flush()
    const a = w.find('[data-testid="ost-rules-agt:a"]').text()
    expect(a).toContain('gathers 2 min')
    expect(a).toContain('at most 12 wakes an hour')
    expect(a).toContain('quiet 22:00-07:00')
    const b = w.find('[data-testid="ost-rules-agt:b"]').text()
    expect(b).toContain('at most 6 wakes an hour')
    expect(b).not.toContain('gathers')
    expect(w.find('[data-testid="ost-rules-agt:c"]').exists()).toBe(false)
  })
})
