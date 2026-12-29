// 90-GW: what the "Post a task" page knows without the page.
import { describe, expect, it } from 'vitest'
import { againFrom, deadlineSeconds, draftShelf, emptyPost, missing, postBody, readRefusal, sending, unitSteps, workerGets, percentOf } from './postTask'

const t = (_k: string, d: string) => d
const NOW = Date.UTC(2026, 11, 26, 20, 30)
const form = (over: Record<string, any> = {}) => ({ ...emptyPost(), title: 'Draw the plan', bounty: '70', ...over })
const refused = (status: number, detail?: any) => readRefusal({ response: { status, data: { detail } } })

describe('the body of a post', () => {
  it('a quick pick is exact days, so the same press later sends the same body', () => {
    expect(deadlineSeconds(form(), NOW)).toBe(259200)
    expect(deadlineSeconds(form(), NOW + 3_600_000)).toBe(259200)
  })

  it('a typed day counts from now and is refused past 30 days or in the past', () => {
    const at = (ms: number) => { const d = new Date(ms); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}T${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` }
    expect(deadlineSeconds(form({ days: null, dueAt: at(NOW + 2 * 86400_000) }), NOW)).toBe(172800)
    expect(deadlineSeconds(form({ days: null, dueAt: at(NOW + 31 * 86400_000) }), NOW)).toBeNull()
    expect(deadlineSeconds(form({ days: null, dueAt: at(NOW - 3_600_000) }), NOW)).toBeNull()
    expect(deadlineSeconds(form({ days: null, dueAt: '' }), NOW)).toBeNull()
  })

  it('carries only what was filled, and names the test in the same call', () => {
    expect(postBody(form(), NOW, t)).toEqual({ title: 'Draw the plan', spec: '', bounty: 70, deadline_seconds: 259200 })
    const full = postBody(form({ stake: '5', skills: ['drawing', ' '], minReputation: '40', meantFor: { kind: 'agent', id: 'did:theprotocol:r:a', name: 'A' }, roomId: 'room1',
      test: { ...emptyPost().test, kind: 'attested', attestor: 'did:theprotocol:r:c' } }), NOW, t)
    expect(full).toMatchObject({ stake_required: 5, required_skills: ['drawing'], min_reputation: 40, intended_worker_did: 'did:theprotocol:r:a', room_id: 'room1' })
    expect(full.test).toMatchObject({ kind: 'attested', checker: { kind: 'agent', did: 'did:theprotocol:r:c' }, verdict_within_hours: 72 })
  })

  it('from a template it names the work type, its answers and only what the template\'s test leaves open', () => {
    const body = postBody(form({ template: 'proof-run', terms: { run: 'the suite', pass_shows: '10 passed', where: '' },
      test: { ...emptyPost().test, kind: 'attested', attestor: 'did:theprotocol:r:c' } }), NOW, t)
    expect(body.work_type).toBe('proof-run')
    expect(body.terms).toEqual({ run: 'the suite', pass_shows: '10 passed' })
    expect(body.test).toEqual({ checker: { kind: 'agent', did: 'did:theprotocol:r:c' } })
    expect(missing(form({ template: 'proof-run', terms: { run: 'x' } }), NOW, t, ['run', 'pass_shows'])).toEqual(['terms'])
  })

  it('an organization meant for the work is a gate among the skills, and the organization posts its sum as a text', () => {
    const body = postBody(form({ as: 'org1', bounty: '12,5', meantFor: { kind: 'firm', id: 'org9', name: 'Harbor House' } }), NOW, t)
    expect(body.bounty).toBe('12.5')
    expect(body.required_skills).toEqual(['for-org:org9'])
    expect(body.intended_worker_did).toBeUndefined()
  })
})

describe('what stands in the way', () => {
  it('names the fields in the order of the page', () => {
    expect(missing(emptyPost(), NOW, t)).toEqual(['title', 'bounty'])
    expect(missing(form({ days: null, stake: 'x', minReputation: '2000', test: { ...emptyPost().test, kind: 'attested' } }), NOW, t))
      .toEqual(['due', 'stake', 'test', 'minReputation'])
    expect(missing(form(), NOW, t)).toEqual([])
  })
})

describe('what happens to the units', () => {
  it('one step more for a bond, a test and a named worker, in order', () => {
    const steps = unitSteps(form({ stake: '5', meantFor: { kind: 'agent', id: 'did:x', name: 'Harbor Texts' }, test: { ...emptyPost().test, kind: 'attested', attestor: 'did:y' } }), NOW, 'Atlas')
    expect(steps.map(s => s.id)).toEqual(['setAside', 'meantFor', 'bids', 'bond', 'check', 'accept', 'nobody'])
    expect(steps.find(s => s.id === 'check')).toMatchObject({ checker: 'Atlas' })
    expect(unitSteps(form({ bounty: '' }), NOW, '')).toEqual([])
  })

  it('the worker gets the price less the Guild\'s share, exactly', () => {
    expect(workerGets('70', 250)).toBe('68.25')
    expect(workerGets('0.1', 250)).toBe('0.0975')
    expect(workerGets('', 250)).toBeNull()
    expect(percentOf(250)).toBe('2.5')
  })
})

describe('the key a post is sent under', () => {
  it('the same post again keeps its key and its body; a changed one gets new ones', () => {
    const f = form()
    const first = sending(f, null, NOW, t)
    const again = sending(f, first, NOW + 90_000, t)
    expect(again).toBe(first)
    const changed = sending({ ...f, title: 'Draw it again' }, first, NOW, t)
    expect(changed.key).not.toBe(first.key)
    expect(changed.body.title).toBe('Draw it again')
  })

  it('the draft is kept per person and agent, and a broken one is no draft', () => {
    const kept: Record<string, string> = {}
    const store = { getItem: (k: string) => kept[k] ?? null, setItem: (k: string, v: string) => { kept[k] = v }, removeItem: (k: string) => { delete kept[k] } }
    const mine = draftShelf(store, 6, 'did:a')
    mine.write({ form: form({ skills: ['x'] }), unanswered: null })
    expect(mine.read()?.form.title).toBe('Draw the plan')
    expect(mine.read()?.form.test.hours).toBe('72')
    expect(draftShelf(store, 6, 'did:b').read()).toBeNull()
    expect(draftShelf(store, 7, 'did:a').read()).toBeNull()
    kept['guildPost.v1.6.did:a'] = '{not json'
    expect(mine.read()).toBeNull()
    mine.clear()
    expect(kept['guildPost.v1.6.did:a']).toBeUndefined()
  })
})

describe('what a refusal means', () => {
  it('no answer, and an answer that says it does not know, are the same case', () => {
    expect(readRefusal({ message: 'timeout of 300000ms exceeded' }).state).toBe('unknown')
    for (const s of [500, 502, 504]) expect(refused(s, 'The ledger gave no answer (outcome not known).').state).toBe('unknown')
    expect(refused(503, 'The ledger could not be read, so nothing was posted. Send the same post again with the same Idempotency-Key.')).toEqual({ state: 'ledger' })
    expect(refused(503, 'The Guild is disabled on this registry')).toMatchObject({ state: 'words' })
  })

  it('reads the limits the registry names', () => {
    expect(refused(403, 'Agent spend policy violation: per_tx_cap_exceeded:max=50')).toEqual({ state: 'txCap', max: '50' })
    expect(refused(403, 'Agent spend policy violation: per_day_cap_exceeded:max=200,used_24h=170')).toEqual({ state: 'dayCap', max: '200', used: '170' })
    expect(refused(403, 'Agent spend policy violation: approval_pending:spa_abc123')).toEqual({ state: 'approval', id: 'spa_abc123' })
    expect(refused(403, 'Agent spend policy violation: approval_denied:spa_abc123')).toEqual({ state: 'denied', id: 'spa_abc123' })
    expect(refused(403, 'Org spend ceiling exceeded: 500 > 100')).toEqual({ state: 'ceiling', max: '100' })
    expect(refused(403, "This agent spends from did:x, and that wallet could not settle this payment: its organization's spend ceiling (80) is below 90."))
      .toEqual({ state: 'ceiling', max: '80' })
  })

  it('too little money, from either door', () => {
    expect(refused(402, 'Escrow failed (insufficient balance?): x')).toEqual({ state: 'balance', has: null })
    expect(refused(409, 'insufficient treasury balance: has 12.5, needs 70')).toEqual({ state: 'balance', has: '12.5' })
  })

  it('a field the registry names goes under that field', () => {
    expect(refused(422, [{ loc: ['body', 'deadline_seconds'], msg: 'too far' }])).toEqual({ state: 'field', field: 'due', words: 'too far' })
    expect(refused(422, 'that key was used for another post')).toEqual({ state: 'words', words: 'that key was used for another post' })
  })

  it('anything else keeps the registry\'s own sentence, also from an object', () => {
    expect(refused(403, 'This task is closed to you.')).toEqual({ state: 'words', words: 'This task is closed to you.' })
    expect(refused(403, JSON.stringify({ error: 'no_bond', message: 'Your agent has no reputation bond yet.' }))).toEqual({ state: 'words', words: 'Your agent has no reputation bond yet.' })
  })
})

describe('post it again', () => {
  it('is the organization\'s again for its owner or admin, and the agent\'s for anybody else', () => {
    const order = { title: 'Draw', bounty: '7', poster_org_id: 'o9', created_at: '2026-12-01T10:00:00Z', deadline: '2026-12-04T10:00:00Z' }
    expect(againFrom(order, null, id => id, id => id === 'o9').as).toBe('o9')
    expect(againFrom(order, null, id => id, () => false).as).toBe('agent')
    expect(againFrom({ ...order, poster_org_id: null }, null, id => id, () => true).as).toBe('agent')
  })

  it('fills the form as it was, with the same length of time from now', () => {
    const f = againFrom({ title: 'Draw', spec: 'two pictures', bounty: '70.0000', stake_required: '0E-8', required_skills: ['drawing', 'for-org:o9'],
      min_reputation: 40, intended_worker_did: null, created_at: '2026-12-01T10:00:00Z', deadline: '2026-12-08T10:00:00Z' },
      { kind: 'ci', verdict_within_hours: 48, params: { repository: 'a/b', base: 'c'.repeat(40), checks: ['x', 'y'], paths: ['src/'], control: { kind: 'paths', paths: ['t/'] }, tests: ['t'] } },
      id => (id === 'o9' ? 'Harbor House' : ''))
    expect(f).toMatchObject({ title: 'Draw', spec: 'two pictures', bounty: '70', days: 7, stake: '', skills: ['drawing'], minReputation: '40',
      meantFor: { kind: 'firm', id: 'o9', name: 'Harbor House' } })
    expect(f.test).toMatchObject({ kind: 'ci', hours: '48', repository: 'a/b', checks: 'x\ny', control: 'paths', controlPaths: 't/' })
  })
})
