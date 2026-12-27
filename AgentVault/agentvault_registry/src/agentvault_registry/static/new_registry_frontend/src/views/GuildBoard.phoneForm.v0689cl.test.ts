/**
 * 89-CL (G18): the form "Post a task" fits a phone's screen. A test DOM lays nothing out, so this holds the rules that
 * make it fit (measured in a browser at 390 px: the dialog ran from 16 to 476 before them, 16 to 374 after): no grid
 * column, field or fieldset in the dialog may grow with its content, and a form taller than the screen scrolls.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const board = readFileSync(resolve(SRC, 'views/GuildBoard.vue'), 'utf8')
const fields = readFileSync(resolve(SRC, 'components/guild/AcceptanceFields.vue'), 'utf8')

/** The declarations of the one style rule whose selector is exactly `selector`. */
function rule(source: string, selector: string): string {
  const style = source.slice(source.indexOf('<style'))
  const found = style.split('\n').filter((line) => line.startsWith(`${selector} {`))
  expect(found, selector).toHaveLength(1)
  return found[0]!
}

describe('the post form on a phone', () => {
  it('the backdrop and the two number fields have columns that may shrink', () => {
    expect(rule(board, '.gld-modal-bg')).toContain('grid-template-columns: minmax(0, 1fr);')
    expect(rule(board, '.gld-modal-row')).toContain('grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);')
    expect(rule(board, '.gld-modal-row .gld-in')).toContain('width: 100%')
  })

  it('a form taller than the screen scrolls inside the dialog', () => {
    const dialog = rule(board, '.gld-modal')
    expect(dialog).toContain('max-height: calc(100dvh - 2rem);')
    expect(dialog).toContain('overflow-y: auto')
    expect(dialog).toContain('box-sizing: border-box')
  })

  it('the agreed test fields do not hold the dialog wide', () => {
    expect(rule(fields, '.acf')).toContain('min-width: 0')
    const inputs = rule(fields, '.acf-row input, .acf-row textarea, .acf-row select')
    expect(inputs).toContain('width: 100%')
    expect(inputs).toContain('min-width: 0')
  })
})
