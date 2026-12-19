/**
 * V0686 86-PC (order gwo_7f195e6d8234b004e075f83e): no text about games is left on the compliance page, its docs chapter, the eight documents
 * it renders or the legal texts (English and German): the games were removed in V0674. The financial-regulation card stays, and so do the words
 * "evaluation arena" (the Forge's evaluation arena is not a game).
 *
 * This file is GREEN on the base for every surface that exists there (the page, the chapter, the documents and the legal texts): V0674's removal had
 * already taken every game word out of them, and this pins it; only the rows file is new in this order. It can fail: its control shows the pattern sees
 * each game word, and the surface list is read whole (an empty read is a failure, not a pass).
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const SRC = path.resolve(__dirname, '..') // .../new_registry_frontend/src
const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), 'utf8')

// a game, a game's name, a stake in one, or the MiCA card the games once needed
const GAME_EN = /\bgames?\b|\bgaming\b|\bgamers?\b|\barcade\b|\bcasino\b|\bgambl\w*|\bbetting\b|\bwagers?\b|\bMiCA\b|\bRobo Wars\b|\bTower Defen[cs]e\b|\bSnake Arena\b|\bMarket Mayhem\b/i
// German nouns, case-sensitive: "spielen" (to play, to matter) is a verb and a different word
const GAME_DE = /\bSpiele\b|\bSpielen\b(?= (und|oder|im|in|auf)\b)|\bSpieler\w*|Glücksspiel\w*|Computerspiel\w*|Wettspiel\w*/
/** the game word a line holds, or null */
const gameWord = (line: string): string | null => line.match(GAME_EN)?.[0] ?? line.match(GAME_DE)?.[0] ?? null

const SURFACES: Record<string, string> = {
  'the compliance page': 'views/ComplianceDocs.vue',
  'its rows': 'views/compliance/physicalAiRows.ts',
  'its docs chapter': 'assets/docs/oracle/19_compliance.md',
  'the legal texts, English': 'content/legal/suiteV2.ts',
  'the legal texts, German': 'content/legal/suiteV2.de.ts',
}
for (const f of fs.readdirSync(path.join(SRC, 'content/compliance')).filter((n) => n.endsWith('.md')).sort()) SURFACES[`the document ${f}`] = `content/compliance/${f}`

describe('no text about games is left where the compliance page, its chapter and the legal texts speak', () => {
  it('its control: the pattern sees each game word, in both languages, and not the evaluation arena or a financial card', () => {
    for (const w of ['the games lobby', 'Robo Wars', 'a game of chance', 'Tower Defense', 'Snake Arena', 'MiCA', 'die Spiele', 'Glücksspiel', 'a wager', 'betting', 'arcade']) expect(gameWord(w), w).not.toBeNull()
    for (const ok of ['the evaluation arena', 'the Forge evaluation arena', 'Financial regulation', 'no crypto-assets on a blockchain', 'Beispiel', 'Gamma', 'Organisationspunkte spielen für eine Vergütung keine Rolle']) expect(gameWord(ok), ok).toBeNull()
  })

  it('every surface is read whole, and none holds a game word', () => {
    const names = Object.keys(SURFACES)
    expect(names.length, 'the page, its rows, the chapter, two legal texts and the eight documents').toBeGreaterThanOrEqual(13)
    for (const [name, rel] of Object.entries(SURFACES)) {
      const text = read(rel)
      expect(text.length, `${name} was read`).toBeGreaterThan(500)
      const hits = text.split('\n').map((l, i) => ({ w: gameWord(l), i: i + 1 })).filter(({ w }) => w !== null).map(({ w, i }) => `${rel}:${i}: ${w}`)
      expect(hits, `${name} still speaks of games`).toEqual([])
    }
  })

  it('the financial-regulation card stays, and says what it said', () => {
    const page = read('views/ComplianceDocs.vue')
    expect(page).toContain("title: 'Financial regulation'")
    expect(page).toContain('No authority has confirmed a classification')
  })
})
