// 90-HA: after a failed agreed test the work is handed in again, and accept, release and reject name the delivery that was looked at.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { actionsFor } from './guildActions'
import { nextOf, type ContractLike, type Formats, type Viewer } from './contracts/next'
import { say } from './contracts/say'
import { liveCardView } from './chat/liveWork'

vi.mock('./api/client', () => ({ apiClient: { get: vi.fn(), post: vi.fn().mockResolvedValue({ data: {} }) } }))

const f: Formats = { sum: (v, c) => `${Number(v)} ${c}`, num: v => `${Number(v)}`, day: iso => iso.slice(5, 10), clock: iso => iso.slice(11, 16) }
const tp = (_k: string, fallback: string, params: Record<string, any> = {}) => fallback.replace(/\{(\w+)\}/g, (_m, k) => String(params[k]))
const NOW = Date.parse('2026-12-28T12:00:00Z')
const AHEAD = '2027-01-02T18:00:00Z', PAST = '2026-12-27T18:00:00Z'

describe('a Guild order whose test failed', () => {
  const order = { status: 'submitted', poster_did: 'did:p', worker_did: 'did:w', hand_in_again: { until: AHEAD, number: 2 } }
  it('offers its worker the hand-in, and its poster still the verify', () => {
    expect(actionsFor(order, 'did:w').actions.map(a => a.key)).toEqual(['submit'])
    expect(actionsFor(order, 'did:p').actions.map(a => a.key)).toEqual(['verify'])
    expect(actionsFor({ ...order, hand_in_again: null }, 'did:w').actions).toEqual([])
  })

  const card = (data: Record<string, any>) => ({ type: 'guild.order.live', data: { order_id: 'gwo_1', title: 'Survey', status: 'submitted', bounty: '5', currency: 'ECU', poster_did: 'did:p', poster_name: 'Mara', worker_did: 'did:w', worker_name: 'Harbor', ...data } })
  const sentence = (c: any, mine: Record<string, string>) => {
    const v = liveCardView(c, { mine, f, now: NOW } as any)!
    return { word: say(tp, v.word), text: v.sentence ? say(tp, v.sentence) : '', act: v.act?.kind ?? null }
  }
  it('the card asks the worker to hand it in again until then', () => {
    const c = card({ acts: { did: 'did:w', what: 'hand_in' }, again: { until: AHEAD, then: 'did:p' } })
    expect(sentence(c, { 'did:w': 'Harbor' })).toEqual({ word: 'Test failed', text: 'The test failed. Hand it in again by 01-02 18:00.', act: 'hand_in' })
    expect(sentence(c, { 'did:p': 'Mara' }).text).toBe('The test failed. Harbor can hand in again until 01-02 18:00.')
  })
  it('once that time is over the card asks the poster to look', () => {
    const c = card({ acts: { did: 'did:w', what: 'hand_in' }, again: { until: PAST, then: 'did:p' } })
    expect(sentence(c, { 'did:p': 'Mara' })).toEqual({ word: 'Handed in', text: 'The work is here. Look at it, then pay or reject.', act: 'check' })
    expect(sentence(c, { 'did:w': 'Harbor' }).act).toBeNull()
  })
  it('a new delivery is said to be new', () => {
    const c = card({ acts: { did: 'did:p', what: 'check' }, again_delivery: 2 })
    expect(sentence(c, { 'did:p': 'Mara' }).text).toBe('The work is here again. Look at it, then pay or reject.')
  })
})

describe('a contract part whose test failed', () => {
  const PAYER: Viewer = { acting: 'did:a:payer', actingName: 'Mara', mine: { 'did:a:payer': 'Mara' } }
  const WORKER: Viewer = { acting: 'did:a:worker', actingName: 'Harbor', mine: { 'did:a:worker': 'Harbor' } }
  const part = (more: Record<string, any>) => ({ seq: 1, title: 'Part 1', amount: '10', status: 'submitted', due_at: AHEAD, submitted_at: '2026-12-28T09:00:00Z', ...more })
  const contract = (more: Record<string, any>): ContractLike => ({
    id: 'ctr_1', title: 'Survey', client_did: 'did:a:payer', provider_did: 'did:a:worker', currency: 'ECU', total_amount: '10', status: 'in_progress',
    escrow_ref: 'ctrref:ctr_1', paid: '0', held: '10', deadline: AHEAD, milestones: [part(more)],
    parties: { payer: { did: 'did:a:payer', name: 'Mara' }, provider: { did: 'did:a:worker', name: 'Harbor' } }, events: [],
  } as unknown as ContractLike)
  const read = (c: ContractLike, v: Viewer) => {
    const n = nextOf(c, v, f, NOW)
    return { words: n.lines.map(l => say(tp, l)).join(' '), buttons: n.buttons.map(b => [b.act, b.delivery ?? null]) }
  }
  it('asks the provider for delivery 2', () => {
    const r = read(contract({ delivery: 1, again_until: AHEAD }), WORKER)
    expect(r.words).toBe('The test failed on Part 1. Hand it in again by 01-02, 18:00.')
    expect(r.buttons[0]).toEqual(['hand_in', 2])
  })
  const styles = (c: ContractLike) => nextOf(c, PAYER, f, NOW).buttons.map(b => b.style)
  it('while it is open the payer reads only that the test failed, and release does not stand out', () => {
    const open = contract({ delivery: 1, again_until: AHEAD })
    const r = read(open, PAYER)
    expect(r.words).toBe('The test failed on Part 1. Harbor can hand in again until 01-02, 18:00.')
    expect(r.buttons).toEqual([['release', 1], ['reject', 1]])
    expect(styles(open)).toEqual(['neutral', 'danger'])
  })
  it('once the time has passed the payer is asked to look and release as before', () => {
    const closed = contract({ delivery: 3, again_until: PAST })
    const r = read(closed, PAYER)
    expect(r.words).toContain('handed in Part 1. If it is right, release it')
    expect(r.words).not.toContain('test failed')
    expect(r.buttons).toEqual([['release', 3], ['reject', 3]])
    expect(styles(closed)).toEqual(['primary', 'danger'])
  })
  it('somebody who is no party of the work reads the same one line', () => {
    const other: Viewer = { acting: 'did:a:other', actingName: 'Ola', mine: { 'did:a:other': 'Ola' } }
    const r = read(contract({ delivery: 1, again_until: AHEAD }), other)
    expect(r.words).toBe('The test failed on Part 1. Harbor can hand in again until 01-02, 18:00.')
    expect(r.buttons).toEqual([])
  })
  it('without an open time the provider only waits', () => {
    expect(read(contract({ delivery: 1, again_until: null }), WORKER).buttons.map(b => b[0])).not.toContain('hand_in')
  })
})

describe('the calls name the delivery', () => {
  beforeEach(() => vi.clearAllMocks())
  it('on the Guild', async () => {
    const api = (await import('./api/client')).apiClient as any
    const { guildApi } = await import('./api/guild')
    await guildApi.submitWork('gwo_1', { text: 'x' }, 2)
    await guildApi.verify('gwo_1', true, 5, undefined, 2)
    expect(api.post.mock.calls[0][1]).toEqual({ deliverable: { text: 'x' }, delivery: 2 })
    expect(api.post.mock.calls[1][1]).toEqual({ accept: true, stars: 5, delivery: 2 })
    await guildApi.submitWork('gwo_1', { text: 'x' })
    expect(api.post.mock.calls[2][1]).toEqual({ deliverable: { text: 'x' } })
  })
})
