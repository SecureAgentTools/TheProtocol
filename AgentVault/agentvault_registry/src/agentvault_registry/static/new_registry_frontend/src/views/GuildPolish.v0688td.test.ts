/**
 * V0688 88-TD part 5: the small things the walk of the treaty found in files this order touches anyway.
 *  F2  the English text of the firm note ended in a stray backslash (a cut-off string);
 *  F3  the title input of Post a task was narrow (the field kept the browser's default width inside a block dialog);
 *  F10 the timeline of a contract that crossed a treaty read "Xframe offer accept" and "Xframe milestone submit".
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { contractEventWord } from '@/services/guild/orderView'
import en from '@/i18n/locales/en.json'
import { partyCell, partyWords } from '@/services/workDesk/desk'

const here_ = (p: string) => readFileSync(new URL(p, import.meta.url), 'utf8')
const T = (_k: string, fallback: string) => fallback

describe('the firm note of Post a task', () => {
  it('is a whole sentence in English, with no backslash left in it', () => {
    const note = (en as any).guild.postAsFirmNote as string
    expect(note).not.toContain('\\')
    expect(note).toBe("The bounty is escrowed from the firm's treasury at once; its procurement cap applies, and the order is the firm's.")
  })
})

describe('the title input of Post a task', () => {
  it('fills the dialog like the other fields of it', () => {
    const board = here_('./GuildBoard.vue')
    expect(board).toMatch(/id="gld-post-name"[^>]*class="gld-in gld-in-full"/)
    expect(board).toMatch(/\.gld-in-full \{[^}]*width: 100%/)
  })
})

describe('the words of a contract event that crossed a treaty', () => {
  it('say what happened, and where', () => {
    expect(contractEventWord('xframe_offer_accept', T)).toBe('Offer accepted from another registry')
    expect(contractEventWord('xframe_milestone_submit', T)).toBe('Milestone handed in from another registry')
    expect(contractEventWord('xframe_contract_cancel', T)).toBe('Contract cancelled from another registry')
  })
  it('leave the other types as they always read', () => {
    expect(contractEventWord('milestone_released', T)).toBe('Milestone released')
    expect(contractEventWord('', T)).toBe('Event')
    expect(contractEventWord('xframe_something_new', T)).toBe('Xframe something new')   // a type nobody named yet still reads as its words
  })
})

describe('a party of another network that this registry holds no name for (F4)', () => {
  const here = { did: 'did:theprotocol:eu.test:a', name: null, firm: null, home: { here: true, name: 'EU' } }
  const there = { did: 'did:theprotocol:partner.test:w', name: null, firm: null, home: { here: false, name: 'Partner', network: 'partner.example.net' } }
  const thereNamed = { ...there, name: 'Worker' }

  it('is told apart from one of this network, so no view says "no name" of an agent that has one elsewhere', () => {
    expect(partyWords(here as any)).toMatchObject({ named: false, elsewhere: false })
    expect(partyWords(there as any)).toMatchObject({ named: false, elsewhere: true, home: 'Partner (partner.example.net)' })
    expect(partyWords(thereNamed as any)).toMatchObject({ named: true, elsewhere: true })
  })
  it('is carried by the desk row', () => {
    const row = (provider: any) => ({ kind: 'order', state: { phase: 'in_progress' }, my_role: 'payer', parties: { payer: here, provider } }) as any
    expect(partyCell(row(there), 'my-orders')).toMatchObject({ unnamed: true, elsewhere: true })
    expect(partyCell(row(here), 'my-orders')).toMatchObject({ unnamed: true, elsewhere: false })
  })
  it('reads "an agent" on the desk, in the drawer and on the cards, and "an agent with no name" only where the registry could have a name', () => {
    const desk = here_('./GuildDesk.vue'), detail = here_('../components/workDesk/WorkDetail.vue'), board = here_('./GuildBoard.vue')
    for (const src of [desk, detail]) expect(src).toContain("t('guildDesk.party.unnamedElsewhere', 'an agent')")
    expect(board).toContain("cardName(o.worker_did, !!o.worker_home_root)")
    expect(board).toContain("t('guildDesk.party.unnamedElsewhere', 'an agent')")
  })
})
