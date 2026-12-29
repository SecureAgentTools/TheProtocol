/**
 * 89-CL (G18): "Post a task" fits a phone's screen. A test DOM lays nothing out, so this holds the rules that make it fit. 90-GW: the form is
 * a page (components/guild/PostTask.vue): no grid column, field or fieldset in it may grow with its content, and on a narrow desk and on the
 * phone its columns become one.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const page = readFileSync(resolve(SRC, 'components/guild/PostTask.vue'), 'utf8')
const fields = readFileSync(resolve(SRC, 'components/guild/AcceptanceFields.vue'), 'utf8')

/** The declarations of the one style rule whose selector is exactly `selector`, at the top level of the style block. */
function rule(source: string, selector: string): string {
  const style = source.slice(source.indexOf('<style'))
  const found = style.split('\n').filter((line) => line.startsWith(`${selector} {`))
  expect(found, selector).toHaveLength(1)
  return found[0]!
}
/** The body of the container rule of that width. */
function under(source: string, width: number): string {
  const at = source.indexOf(`@container (max-width: ${width}px) {`)
  expect(at, `the ${width} rule`).toBeGreaterThan(0)
  return source.slice(at, source.indexOf('\n}', at))
}

describe('the post page on a phone', () => {
  it('its columns may shrink, and become one on a narrow desk and on the phone', () => {
    expect(rule(page, '.gp-cols')).toContain('grid-template-columns: minmax(0, 1fr) minmax(0, 360px);')
    expect(rule(page, '.gp-row')).toContain('repeat(3, minmax(0, 1fr))')
    expect(rule(page, '.gp-in')).toContain('width: 100%')
    expect(under(page, 1039)).toContain('.gp-cols { grid-template-columns: minmax(0, 1fr); }')
    expect(under(page, 559)).toContain('.gp-row, .gp-row.two, .gp-row.money { grid-template-columns: minmax(0, 1fr); }')
  })

  it('the agreed test fields do not hold the form wide', () => {
    expect(rule(fields, '.acf')).toContain('min-width: 0')
    const inputs = rule(fields, '.acf-row input, .acf-row textarea, .acf-row select')
    expect(inputs).toContain('width: 100%')
    expect(inputs).toContain('min-width: 0')
  })
})
