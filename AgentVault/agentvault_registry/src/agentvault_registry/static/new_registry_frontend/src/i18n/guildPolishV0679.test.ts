// V0679 79-GP (the Guild board's polish): every line it asks for is in English and German. English is the code's own fallback, word for word;
// German is a text of its own (not the English unchanged, but for the words the two languages share), with the same {placeholders}.
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import en from './locales/en.json'
import de from './locales/de.json'

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const KEYS = [
  'guildDesk.read.at', 'guildDesk.read.stale', 'guildDesk.emptyFiltered', 'guildDesk.col.postedBy', 'guildDesk.party.oneBid', 'guildDesk.party.bids',
  'guildDesk.party.noWorker', 'guildDesk.party.yours', 'guildDesk.party.unnamed', 'guildDesk.due.inMin', 'guildDesk.due.inH', 'guildDesk.due.inD1',
  'guildDesk.due.inD', 'guildDesk.due.overMin', 'guildDesk.due.overH', 'guildDesk.due.overD1', 'guildDesk.due.overD', 'guildDesk.emptyTab.board',
  'guildDesk.emptyTab.myWork', 'guildDesk.emptyTab.myOrders', 'guildDesk.emptyTab.contracts', 'guildDesk.emptyTab.settled', 'guildDesk.emptyTab.all',
  'guildDesk.emptyDoor.findWork', 'guildDesk.emptyDoor.templates', 'guildDesk.tab.board', 'guildDesk.tab.settled', 'guildDesk.tab.myWork',
  'guildDesk.tab.all', 'guild.tab.network', 'guild.tab.inProgress',
]
const SAME_IN_BOTH = new Set(['guildDesk.tab.board'])   // "Board" is the Guild's word in the German console too
const at = (bundle: any, key: string): unknown => key.split('.').reduce((o, k) => (o && typeof o === 'object' ? o[k] : undefined), bundle)
const holes = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
const SOURCES = ['views/GuildDesk.vue', 'views/GuildBoard.vue'].map((f) => readFileSync(resolve(SRC, f), 'utf8')).join('\n')

describe("the Guild board's polish speaks English and German (V0679 79-GP)", () => {
  it.each(KEYS)('%s', (key) => {
    const e = at(en, key), d = at(de, key)
    expect(typeof e, `en lacks ${key}`).toBe('string')
    expect(typeof d, `de lacks ${key}`).toBe('string')
    expect((d as string).trim()).not.toBe('')
    if (!SAME_IN_BOTH.has(key)) expect(d, `${key}: the German is the English unchanged`).not.toBe(e)
    expect(holes(d as string)).toEqual(holes(e as string))
    expect(SOURCES, `${key}: the code's fallback is not en.json's text`).toContain(`'${key}', '${(e as string).replace(/'/g, "\\'")}'`)
  })
})
