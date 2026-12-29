import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/** V0690 90-RM: the block that hands the file button back to the browser hands back its text colour too. With the background
 *  alone, a dark theme's inherited white stands on the browser's light button. */
const css = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), 'main.css'), 'utf8')

describe('the browser\'s file button', () => {
  it('reverts its colour where it reverts its background', () => {
    const blocks = [...css.matchAll(/::file-selector-button\s*\{([^}]*)\}/g)].map((b) => b[1]).filter((b) => b.includes('background-color: revert'))
    expect(blocks).toHaveLength(1)
    expect(blocks[0]).toMatch(/(?<![-\w])color:\s*revert;/)
  })
})
