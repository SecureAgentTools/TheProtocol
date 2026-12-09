/**
 * V0682 82-ST, the switch tree page's rules: a state the page does not know, and UNKNOWN, are never drawn as on; what
 * does not work is listed first; a text or secret switch shows only whether it is set; a worked example's input says
 * whether it holds, cannot be told, or is needed only for another word; a peer that states nothing is not a difference.
 * Red on 07f959d32: services/switchTreeView.ts does not exist.
 */
import { describe, expect, it } from 'vitest'
import type { AutoSlashPeer, SwitchNode, SwitchView, TreeInput } from './api/switches'
import {
  STATES, inputStatus, knownState, matches, ordered, slashState, stateCounts, statedGap, statedRows, tone, valueText,
} from './switchTreeView'

const node = (over: Partial<SwitchNode>): SwitchNode => ({
  name: 'X', layer: 'env', source: 'set', value: null, word: null, state: 'OFF', decided_by: 'X', missing: [],
  warnings: [], needs: [], env_only: false, backfilled: false, ...over,
})

describe('the switch tree rules', () => {
  it('a state word the page does not know is UNKNOWN, and UNKNOWN is never drawn as on', () => {
    for (const w of ['MAYBE', '', null, undefined, 'on']) expect(knownState(w as string)).toBe('UNKNOWN')
    expect(tone('UNKNOWN')).toBe('unknown')
    expect(tone('whatever')).toBe('unknown')
    expect(tone('ON')).toBe('ok')
    expect(tone('BLOCKED')).toBe('bad')
    expect(STATES[0]).toBe('BLOCKED')
  })

  it('lists what does not work first, described before undescribed, then by name', () => {
    const got = ordered([
      node({ name: 'A_OFF', state: 'OFF' }), node({ name: 'B_ON', state: 'ON', backfilled: true }),
      node({ name: 'C_ON', state: 'ON' }), node({ name: 'D_UNK', state: 'UNKNOWN' }),
      node({ name: 'E_BLK', state: 'BLOCKED' }), node({ name: 'F_SH', state: 'SHADOW' }), node({ name: 'G_ODD', state: 'NEW' as never }),
    ]).map((n) => n.name)
    expect(got).toEqual(['E_BLK', 'D_UNK', 'G_ODD', 'F_SH', 'C_ON', 'B_ON', 'A_OFF'])
    expect(stateCounts([node({ state: 'NEW' as never }), node({ state: 'ON' })])).toEqual({ BLOCKED: 0, UNKNOWN: 1, SHADOW: 0, ON: 1, OFF: 0 })
  })

  it('narrows by state, by scope and by a word in the name or the note', () => {
    const f = (o: object) => ({ state: 'any' as const, scope: 'all' as const, query: '', ...o })
    const undescribed = node({ name: 'SOME_FLAG', backfilled: true })
    expect(matches(undescribed, f({ scope: 'described' }))).toBe(false)
    expect(matches(undescribed, f({}))).toBe(true)
    expect(matches(node({ env_only: true }), f({ scope: 'env_only' }))).toBe(true)
    expect(matches(node({}), f({ scope: 'env_only' }))).toBe(false)
    expect(matches(node({ layer: 'db' }), f({ scope: 'database' }))).toBe(true)
    expect(matches(node({ layer: 'teg' }), f({ scope: 'teg' }))).toBe(true)
    expect(matches(node({ component: 'both' }), f({ scope: 'teg' }))).toBe(true)
    expect(matches(node({}), f({ scope: 'warnings' }))).toBe(false)
    expect(matches(node({ warnings: ['x'] }), f({ scope: 'warnings' }))).toBe(true)
    expect(matches(node({ note: 'Voice input on the device' }), f({ query: 'voice' }))).toBe(true)
    expect(matches(node({ state: 'NEW' as never }), f({ state: 'UNKNOWN' }))).toBe(true)
    expect(matches(node({ state: 'NEW' as never }), f({ state: 'ON' }))).toBe(false)
  })

  it('a text or secret switch says only whether it is set, even if a value came with it', () => {
    expect(valueText({ type: 'secret', source: 'set', value: 'planted-secret', state: 'ON' })).toEqual({ key: 'set', text: 'set' })
    expect(valueText({ type: 'text', source: 'default', value: 'http://x', state: 'OFF' })).toEqual({ key: 'notSet', text: 'not set' })
    expect(valueText({ type: 'config', source: 'unset', value: null, state: 'OFF' }).key).toBe('notSet')
    expect(valueText({ type: 'bool', source: 'empty', value: null, state: 'OFF' }).key).toBe('empty')
    expect(valueText({ type: 'bool', source: 'not_read', value: null, state: 'UNKNOWN' }).key).toBe('notRead')
    expect(valueText({ type: 'bool', source: 'no_row', value: null, state: 'OFF' }).key).toBe('noRow')
    expect(valueText({ type: 'mode', source: 'default', value: 'off', state: 'OFF' })).toEqual({ key: 'default', text: 'unset: the default', value: 'off' })
    expect(valueText({ type: 'mode', source: 'set', value: 'enforce', state: 'ON' })).toEqual({ key: 'asSet', text: '', value: 'enforce' })
    expect(valueText({ type: 'mode', source: 'set', value: null, state: 'OFF' }).key).toBe('notShown')
  })

  it("a worked example's input: in place, missing, cannot tell, needed for another word, or shown beside", () => {
    const i = (o: Partial<TreeInput>): TreeInput => ({ name: 'n', layer: 'env', state: 'ON', ...o })
    expect(inputStatus(i({ applies: true, holds: true }))).toBe('holds')
    expect(inputStatus(i({ applies: true, holds: false }))).toBe('missing')
    expect(inputStatus(i({ applies: true, holds: null }))).toBe('unknown')
    expect(inputStatus(i({ applies: true }))).toBe('unknown')
    expect(inputStatus(i({ applies: false, when: ['device'] }))).toBe('notNow')
    expect(inputStatus(i({ shown_beside: true }))).toBe('beside')
  })

  it("a peer's automatic slash: off, on, or on with a zero ceiling or cap (it takes nothing)", () => {
    const p = (o: Partial<AutoSlashPeer>): AutoSlashPeer => ({ peer: 'p', enabled: false, max_per_request: '0', daily_cap: null, works: false, ...o })
    expect(slashState(p({}))).toBe('OFF')
    expect(slashState(p({ enabled: true, max_per_request: '5', works: true }))).toBe('ON')
    expect(slashState(p({ enabled: true, max_per_request: '0', works: false }))).toBe('BLOCKED')
  })

  it('the card states a switch as set while it does not work here: named; stated off, or working, is not', () => {
    expect(statedGap({ stated: 'true', state: 'BLOCKED' })).toBe(true)
    expect(statedGap({ stated: 'shadow', state: 'BLOCKED' })).toBe(true)
    expect(statedGap({ stated: 'false', state: 'BLOCKED' })).toBe(false)
    expect(statedGap({ stated: 'true', state: 'ON' })).toBe(false)
    expect(statedGap({ stated: undefined, state: 'BLOCKED' })).toBe(false)
    expect(statedGap({ stated: null, state: 'BLOCKED' })).toBe(false)
  })

  it('what the registries state: a difference only where two stated values differ; an unread peer is named', () => {
    const view = {
      stated_here: { A: { value: 'true', via: 'card' }, B: { value: 'off', via: 'catalog' } },
      peers: [
        { peer: 'p1', read: 'ok', values: { A: { value: 'false', via: 'card' }, C: { value: 'on', via: 'catalog' } } },
        { peer: 'p2', read: 'ok', values: { A: { value: 'true', via: 'card' } } },
        { peer: 'p3', read: 'ConnectTimeout', values: {} },
      ],
    } as unknown as SwitchView
    const s = statedRows(view)
    expect(s.peers).toEqual(['p1', 'p2'])
    expect(s.unread).toEqual([{ peer: 'p3', why: 'ConnectTimeout' }])
    const by = Object.fromEntries(s.rows.map((r) => [r.name, r]))
    expect(by.A.differs).toBe(true)
    expect(by.B.differs).toBe(false)          // stated here only: not a difference
    expect(by.C.differs).toBe(false)
    expect(by.C.here).toBeNull()
    expect(s.rows[0].name).toBe('A')
  })
})
