/**
 * V0688 88-TD: every new text of the order is in every language the console speaks (the fallback is English, but a person reading German or Japanese
 * should not meet the one English sentence on a door that moves money). Placeholders must survive the translation.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const KEYS: Record<string, string[]> = {
  'agentDetails.bond.fromOwn': [],
  'agentDetails.bond.ownShort': ['{ccy}', '{have}', '{need}'],
  'agentDetails.bond.noSource': ['{ccy}', '{have}', '{need}'],
  'bridge.replica.placeBond': [],
  'bridge.replica.handedIn': ['{home}', '{n}'],
  'bridge.replica.deliverAgain': [],
  'guildDesk.detail.yourSide': [],
  'guildDesk.detail.actAsProvider': ['{name}'],
  'guildDesk.party.unnamedElsewhere': [],
  'guild.cev.offerAccept': [],
  'guild.cev.milestoneSubmit': [],
  'guild.cev.contractCancel': [],
  'guild.relayed.title': [],
  'guild.relayed.line': ['{host}'],
  'guild.relayed.deliverable': [],
  'guild.relayed.submit': [],
  'guild.relayed.done': ['{host}'],
  'guild.relayed.again': [],
  'guild.relayed.refused': ['{host}', '{why}'],
  'guild.relayed.failed': [],
  'guild.relayed.actAs': ['{name}'],
  'guild.relayed.readFailed': [],
  'guild.relayed.several': []
}
const LANGS = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const load = (l: string) => JSON.parse(readFileSync(resolve(__dirname, `./locales/${l}.json`), 'utf8'))
const at = (d: any, path: string) => path.split('.').reduce((n, k) => (n && typeof n === 'object' ? n[k] : undefined), d)
const holes = (s: string) => (s.match(/\{[a-z]+\}/g) || []).sort().join(',')

describe('the texts of 88-TD', () => {
  const english = load('en')
  for (const l of LANGS) {
    it(`${l} has every one, with the placeholders of the English`, () => {
      const d = load(l)
      for (const [path, holesOf] of Object.entries(KEYS)) {
        const v = at(d, path)
        expect(typeof v, `${l} ${path}`).toBe('string')
        expect((v as string).length, `${l} ${path}`).toBeGreaterThan(0)
        expect(holes(v as string), `${l} ${path} placeholders`).toBe(holesOf.join(','))
        if (l !== 'en') expect(v, `${l} ${path} is still the English`).not.toBe(at(english, path))
      }
    })
  }
})
