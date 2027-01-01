/** 91-WP: an arrival as a line of an organization's money movements (the dashboard's short list). */
import { describe, expect, it } from 'vitest'
import { ARRIVED_KINDS, arrivalMove, exchangeWords } from './arrivalWords'

const t = (key: string, p?: Record<string, any>) => (p ? `${key}:${Object.values(p).join(',')}` : key)
const short = (did: string) => did.slice(0, 8)
const row = { kind: 'payment.arrived', amount: '9.5', at: '2027-01-02T10:00:00Z', counterparty: 'did:theprotocol:far:client',
  registry: 'Sandbox Beta', memo: 'thank you', work: null }

describe('an arrival among the money movements', () => {
  it('is money received, from the payer and its registry, with the note as the payer wrote it', () => {
    expect(arrivalMove(row, 'Harbor Clerk', short, t)).toEqual({ way: 'received', amount: '9.5', at: row.at,
      who: 'Harbor Clerk, arrival.from:Sandbox Beta', memo: 'arrival.payerNote:thank you' })
    expect(arrivalMove(row, undefined, short, t).who).toBe('did:thep, arrival.from:Sandbox Beta')
  })

  it('says what it does not know, and a returned payment names no payer', () => {
    expect(arrivalMove({ ...row, counterparty: null, registry: null, memo: null }, undefined, short, t))
      .toMatchObject({ who: 'arrival.payerUnnamed, statement.fromElsewhere', memo: '' })
    expect(arrivalMove({ ...row, kind: 'payment.came_back', counterparty: null }, undefined, short, t).who).toBe('statement.cameBack')
    expect(ARRIVED_KINDS).toEqual(['payment.arrived', 'payment.came_back'])
  })
})

// 92-FX
describe('a payment that arrived through the currency exchange', () => {
  const sent = { via: 'exchange', payer: null, sent_amount: '1', sent_currency: 'AVTA', rate: '0.5' }

  it('says what was sent and at what rate, or only that it came through the exchange', () => {
    expect(exchangeWords(sent, t)).toBe('arrival.sentThrough:1,AVTA,0.5')
    expect(exchangeWords({ via: 'exchange', payer: 'did:theprotocol:far:client' }, t)).toBe('arrival.throughExchange')
    expect(exchangeWords({ via: 'exchange', payer: null }, t), 'the payer\'s place says it already').toBeNull()
    expect(exchangeWords({ payer: 'did:theprotocol:far:client' }, t)).toBeNull()
    expect(exchangeWords(null, t)).toBeNull()
  })

  it('is money received; nobody unknown is said to be from another registry', () => {
    const unknown = { ...row, ...sent, counterparty: null, registry: null, memo: null }
    expect(arrivalMove(unknown, undefined, short, t).who).toBe('arrival.throughExchange')
    expect(arrivalMove({ ...row, via: 'exchange' }, 'Harbor Clerk', short, t).who).toBe('Harbor Clerk, arrival.from:Sandbox Beta')
  })
})
