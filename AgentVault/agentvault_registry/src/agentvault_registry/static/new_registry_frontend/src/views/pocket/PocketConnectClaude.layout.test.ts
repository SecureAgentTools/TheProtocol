/**
 * V0684 84-PB (B2): "Use Claude with this registry" was wider than a phone screen, so the connector address was cut off
 * (156 px wider than 390 on a sandbox). The text column of each step may now shrink to the screen and the address wraps.
 * jsdom lays nothing out, so the rules are read from the view's own style; the console suite measures a 390 px browser
 * (e2e/suite/lifecycles/72-member-views-own-reads).
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const sfc = fs.readFileSync(path.resolve(__dirname, 'PocketConnectClaude.vue'), 'utf8')
const style = sfc.slice(sfc.indexOf('<style scoped>'))
const rule = (selector: string) => {
  const at = style.indexOf(`\n${selector} {`)
  expect(at, `${selector} has a rule`).toBeGreaterThan(-1)
  return style.slice(at, style.indexOf('}', at))
}

describe("Pocket's Claude page on a phone", () => {
  it('lets the step column shrink to the screen', () => {
    expect(rule('.pc-step > div')).toContain('min-width: 0')
  })

  it('wraps the connector address, so it can be read whole', () => {
    expect(rule('.pc-url')).toContain('overflow-wrap: anywhere')
    expect(rule('.pc-url')).not.toContain('nowrap')
    expect(rule('.pc-note code, .pc-honest code')).toContain('overflow-wrap: anywhere')
  })
})
