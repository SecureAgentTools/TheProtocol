// V0689 89-CP: a template's form: what is asked, what is sent, what keeps the offer from being sent.
import { describe, expect, it } from 'vitest'
import { fieldsOf, fixedOf, overridesOf, startValues, wrongOf } from './templates'

const SCHEMA = {
  type: 'object', required: ['scope', 'pages', 'extra'],
  properties: {
    scope: { type: 'string', title: 'What is to be done', maxLength: 400 },
    pages: { type: 'integer', description: 'How many pages' },
    tone: { enum: ['plain', 'formal'] },
    due: { type: 'string', format: 'date' },
    urgent: { type: 'boolean' },
    sources: { type: 'array', items: { type: 'string' } },
    shape: { type: 'object' },
  },
}

describe('a template form', () => {
  const fields = fieldsOf(SCHEMA)

  it('asks one field per property, in order, and a required name the form does not describe as text', () => {
    expect(fields.map(f => [f.name, f.kind, f.required])).toEqual([
      ['scope', 'long', true], ['pages', 'integer', true], ['tone', 'choice', false], ['due', 'date', false],
      ['urgent', 'yesno', false], ['sources', 'lines', false], ['shape', 'json', false], ['extra', 'text', true],
    ])
    expect(fields[0].label).toBe('What is to be done')
    expect(fields[1].label).toBe('Pages')
    expect(fieldsOf(null)).toEqual([])
  })

  it('starts with the version\'s own terms and shows the rest as agreed', () => {
    const terms = { scope: 'Read the report', pages: 3, sources: ['a', 'b'], language: 'en', template_provenance: { template_id: 't' } }
    const values = startValues(fields, terms)
    expect(values).toMatchObject({ scope: 'Read the report', pages: '3', sources: 'a\nb', urgent: false, tone: '' })
    expect(fixedOf(terms, fields)).toEqual([{ name: 'Language', value: 'en' }])
  })

  it('does not guess a number that can be read as two, and starts a field so that it has one reading', () => {
    const wrong = wrongOf(fields, { scope: 'x', pages: '1.000', extra: 'y' })
    expect(wrong.unclear).toEqual([{ label: 'Pages', big: '1000', small: '1' }])
    expect(wrong.unreadable).toEqual([])
    expect(overridesOf(fields, { pages: '1,000' })).toEqual({ urgent: false })
    const [amount] = fieldsOf({ properties: { rate: { type: 'number' } } })
    const values = startValues([amount], { rate: 1.125 })
    expect(values.rate).toBe('1.1250')
    expect(overridesOf([amount], values)).toEqual({ rate: 1.125 })
  })

  it('sends what was filled in, typed by its kind, and leaves an empty field to the version', () => {
    const sent = overridesOf(fields, { scope: ' Read it ', pages: '12', tone: 'formal', due: '', urgent: true, sources: 'one\n\n two ', shape: '{"a":1}', extra: '' })
    expect(sent).toEqual({ scope: 'Read it', pages: 12, tone: 'formal', urgent: true, sources: ['one', 'two'], shape: { a: 1 } })
  })

  it('names what is empty and what cannot be read', () => {
    const values = { ...startValues(fields, {}), scope: 'x', pages: '2.5', shape: '{', extra: '' }
    expect(wrongOf(fields, values)).toEqual({ empty: ['Extra'], unclear: [], unreadable: ['Pages', 'Shape'] })
    expect(wrongOf(fields, { ...values, pages: '2', shape: '', extra: 'y' })).toEqual({ empty: [], unclear: [], unreadable: [] })
  })
})
