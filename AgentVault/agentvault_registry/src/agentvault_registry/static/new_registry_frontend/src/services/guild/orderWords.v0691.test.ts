// 90-GD: a history names who did a step, and a schema test's reason names the field, not the schema's path.
import { describe, it, expect } from 'vitest'
import { eventActor, eventWord } from './orderView'
import { reasonWords } from './acceptanceView'

const t = (_k: string, f: string) => f
const tp = (_k: string, f: string, p: Record<string, any>) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const party = (did: string) => `name of ${did}`

describe('the history in words', () => {
  it('names the step', () => {
    expect(eventWord('price_returned', t)).toBe('Rest of the bounty returned')
    expect(eventWord('test_verdict', t)).toBe('Test result')
  })

  it('names who did it: a party, the registry, or nobody', () => {
    expect(eventActor({ actor: 'did:x:a', type: 'bid' }, party, t)).toBe('name of did:x:a')
    for (const a of ['award', 'reaper', 'auto']) expect(eventActor({ actor: a, type: 'price_returned' }, party, t), a).toBe('the registry')
    expect(eventActor({ actor: null, type: 'test_verdict' }, party, t)).toBe('the registry')
    expect(eventActor({ actor: null, type: 'expired' }, party, t)).toBe('')
  })
})

describe("a verdict's reason", () => {
  const said = (path: string) => reasonWords(`the delivery does not satisfy the agreed schema at ${path}`, t, tp)

  it('names the field a schema check missed, never the path', () => {
    expect(said('#/properties/note/minLength')).toBe('The delivery does not fit the agreed schema (field "note").')
    expect(said('#/properties/report/properties/total/type')).toContain('"report.total"')
    expect(said('#/required')).toBe('The delivery does not fit the agreed schema.')
  })

  it('leaves every other reason as it was written', () => {
    expect(reasonWords('$.uri is required', t, tp)).toBe('$.uri is required')
  })
})
