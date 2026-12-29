// V0690: the contract tools drive the v2 routes since 89-CS, which record ContractAgreed, ContractMilestoneSubmitted,
// ContractMilestoneReleased and ContractCancelled. AgentWorld knew only the old routes' names, so a v2 contract showed no
// arc and a raw type name in the feed. The view is never driven by a browser suite, so its tables are read from its source.
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), 'AgentWorldCesium.vue'), 'utf8')
const V2 = ['ContractAgreed', 'ContractMilestoneSubmitted', 'ContractMilestoneReleased', 'ContractCancelled']

function table(name: string): string {
  const at = src.indexOf(`const ${name}`)
  expect(at, name).toBeGreaterThan(-1)
  return src.slice(at, src.indexOf('\n}\n', at))
}

describe('AgentWorld and the v2 contract events', () => {
  it.each(['ES_ARC_TYPE', 'ES_FEED_TITLE', 'ES_FEED_TYPE'])('%s names every v2 contract event', (name) => {
    const t = table(name)
    for (const ev of V2) expect(t, `${name} ${ev}`).toMatch(new RegExp(`\\b${ev}: '`))
  })
  it('the feed gives each a readable title, not its type name', () => {
    const t = table('ES_FEED_TITLE')
    for (const ev of V2) expect(t).not.toContain(`${ev}: '${ev}'`)
  })
  it('the contract arc fires on every v2 contract event and labels it', () => {
    const arc = src.slice(src.indexOf("if (['ContractCreated'"), src.indexOf("type: 'contract', label:"))
    for (const ev of V2) {
      expect(arc, ev).toContain(`'${ev}'`)
      expect(arc, ev).toMatch(new RegExp(`${ev}: '[A-Z]`))
    }
  })
  it("the arc finds the parties by the names the v2 routes give them", () => {
    const arc = src.slice(src.indexOf("if (['ContractCreated'"), src.indexOf("type: 'contract', label:"))
    expect(arc).toContain("deepFind(evtData, 'client')")
    expect(arc).toContain("deepFind(evtData, 'provider')")
  })
})
