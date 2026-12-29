/**
 * V0687 87-TG: the console's words for Guild work with another network. The answers are the registry's own (otherNetwork.fixture.ts).
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { crossingOf, onNetwork } from './otherNetwork'
import { DISPUTE_PAID, DISPUTE_RETURNED, NETWORK, OPEN, PAID, RETURNED, SUBMITTED, WAITS } from './otherNetwork.fixture'

const tp = (_key: string, fallback: string, params: Record<string, string | number>) => fallback.replace(/\{(\w+)\}/g, (_m, name) => String(params[name]))

describe('a name with its network', () => {
  it('names another network, and leaves everybody of this one as they were', () => {
    expect(onNetwork('Partner Frame', NETWORK, tp)).toBe('Partner Frame, on another network (partner.example.net)')
    for (const none of [null, undefined, '']) expect(onNetwork('Partner Frame', none, tp)).toBe('Partner Frame')
  })
})

describe('what an order says of a worker on another network', () => {
  it('says nothing before the award, and nothing of a worker of this network', () => {
    expect(crossingOf(OPEN.order, OPEN.events)).toBeNull()
    expect(crossingOf({ ...SUBMITTED.order, cross_root: null }, SUBMITTED.events)).toBeNull()
    expect(crossingOf(undefined, undefined)).toBeNull()
  })

  it.each(['awarded', 'submitted', 'settling', 'disputed', 'resolving'])('%s: the payment is to come, and the room for it is kept there', (status) => {
    expect(crossingOf({ ...SUBMITTED.order, status }, SUBMITTED.events)).toEqual({ network: NETWORK, waits: '', unpaid: true, kept: { amount: '5.25', currency: 'BCU' } })
  })

  it('reads the room from the newest award, in whatever order the events come, and names none when the award does not', () => {
    const earlier = { seq: 2, event_type: 'awarded', payload: { reserved_amount: '9', reserved_currency: 'OLD' } }
    expect(crossingOf(SUBMITTED.order, [...SUBMITTED.events, earlier])?.kept).toEqual({ amount: '5.25', currency: 'BCU' })
    expect(crossingOf(SUBMITTED.order, [{ seq: 4, event_type: 'awarded', payload: {} }])).toMatchObject({ unpaid: true, kept: null })
    expect(crossingOf(SUBMITTED.order, null)).toMatchObject({ unpaid: true, kept: null })
  })

  it('once only an administrator can end the order it says why, and promises no payment', () => {
    expect(crossingOf(WAITS.order, WAITS.events)).toEqual({ network: NETWORK, unpaid: false, kept: null,
      waits: 'the room kept for it has ended (closed by the ledger of pframe.example.net: the treaty with its frame has ended here)' })
  })

  it.each([['returned', RETURNED], ['paid', PAID], ['a dispute returned', DISPUTE_RETURNED], ['a dispute paid', DISPUTE_PAID]])('%s: an order that has ended promises nothing', (_n, read) => {
    expect(crossingOf(read.order, read.events)).toEqual({ network: NETWORK, waits: '', unpaid: false, kept: null })
  })
})

// The partner roots page checks its own words (views/AdminPartners.test.ts); these are the words of the other pages.
describe('the words in all nine languages', () => {
  const SRC = path.resolve(__dirname, '../..')
  const bundle = (l: string) => JSON.parse(fs.readFileSync(path.join(SRC, `i18n/locales/${l}.json`), 'utf8'))
  const at = (b: any, key: string) => key.split('.').reduce((o, k) => o?.[k], b)
  const holders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
  const KEYS = ['guild.network.named', 'guild.network.waits', 'guild.network.paidThere', 'guild.network.kept', 'guild.ev.bidWithdrawn',
    'guildOrderPage.vUndecided', 'guildOrderPage.endedBy', 'guildDesk.detail.vUndecided', 'pocket.earn.hostedOnNetwork',
    ...['kindTreaty', 'endOrder', 'treatyHow', 'treatyReturned', 'treatyReturnedWhat', 'treatyPaid', 'treatyPaidWhat', 'treatyDone', 'treatyFailed', 'guildShareNetwork',
      'heldOrderWhy', 'heldBusy'].map((k) => `disputesView.v2.${k}`)]
  const PAGES = ['services/guild/otherNetwork.ts', 'services/guild/orderView.ts', 'components/guild/OtherNetworkWork.vue', 'components/workDesk/WorkDetail.vue',
    'components/disputes/HeldReleaseForm.vue', 'components/disputes/RulerQueue.vue', 'components/disputes/RulingPanel.vue', 'views/GuildBoard.vue', 'views/GuildOrderPage.vue',
    'views/pocket/PocketEarn.vue',
    'components/pocket/guild/PocketBidSheet.vue'].map((f) => fs.readFileSync(path.join(SRC, f), 'utf8')).join('\n')

  it.each(['de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'])('%s has every one, translated, with the English one\'s placeholders', (l) => {
    const en = bundle('en'), b = bundle(l)
    for (const key of KEYS) {
      expect(typeof at(b, key), `${l} ${key}`).toBe('string')
      expect(at(b, key), `${l} ${key} is still the English`).not.toBe(at(en, key))
      expect(holders(at(b, key)), `${l} ${key}`).toEqual(holders(at(en, key)))
      expect(at(b, key), `${l} ${key}`).not.toContain('—')
    }
  })

  it('the pages fall back to the same English the bundle holds', () => {
    const en = bundle('en')
    for (const key of KEYS) {
      const said = [...PAGES.matchAll(new RegExp(`'${key.replace(/\./g, '\\.')}',\\s*'((?:[^'\\\\]|\\\\.)*)'`, 'g'))].map((m) => m[1].replace(/\\'/g, "'"))
      expect(said.length, `a page asks for ${key}`).toBeGreaterThan(0)
      for (const text of said) expect(text, key).toBe(at(en, key))
    }
  })
})
