import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * 84-PS, B9 (the Pocket discovery, 83-PD): the chat settings sheet ("Your chat settings", the gear's sheet) was set in IBM Plex Sans while the rest
 * of Pocket is Inter. Both panels are teleported to <body>, outside .nc-app (which carries the app's typeface), so each names its own. IBM Plex
 * Sans is not among the faces the console ships (public/fonts/fonts.css), so it drew in the device's system face. Each now names the app's stack,
 * read from App.vue, so a later change to the app's typeface is measured here too.
 */
const read = (rel: string) => readFileSync(resolve(__dirname, rel), 'utf8')
const fontOf = (src: string, selector: string): string => {
  const i = src.indexOf(`${selector} {`)
  expect(i, `a rule for ${selector}`).toBeGreaterThan(-1)
  const m = src.slice(i, src.indexOf('}', i)).match(/font-family:\s*([^;]+);/)
  expect(m, `${selector} names a font-family`).toBeTruthy()
  return m![1].trim()
}

const APP = fontOf(read('../../App.vue'), '.nc-app')
const SHIPPED = read('../../../public/fonts/fonts.css')

describe('the chat settings panels use the typeface of the rest of Pocket', () => {
  it.each([
    ['ChatYouPanel.vue', '.cyp'],
    ['ChatSettingsMenu.vue', '.csm'],
  ])('%s (%s) names the app stack and not IBM Plex Sans', (file, selector) => {
    const f = fontOf(read(file), selector)
    expect(f).toBe(APP)
    expect(f).not.toMatch(/IBM Plex Sans/)
  })

  it('the typeface they name is one the console ships', () => {
    expect(APP).toMatch(/^'Inter'/)
    expect(SHIPPED).toMatch(/font-family:\s*'Inter'/)
    expect(SHIPPED).not.toMatch(/IBM Plex Sans/)
  })
})
