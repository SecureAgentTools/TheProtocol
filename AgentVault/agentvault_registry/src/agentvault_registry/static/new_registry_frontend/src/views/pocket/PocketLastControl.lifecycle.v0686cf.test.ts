/**
 * V0686 86-CF: lifecycle 156 (pocket_last_control_above_the_bar) measured Needs you before the page had finished growing: the attention queue reads its
 * rows 1.2 s after the page is drawn, the suite's settle takes half a second with no request running for done, and on sandbox-b two open votes then
 * pushed the Emergency door 3 px under the bar on a page already scrolled to its end. The check now waits for the queue's word (data-ready), scrolls to
 * the end until the page's height is steady, and scrolls again just before it measures a control. The spec is read as text (the e2e folder is not
 * collected by vitest); the walk on a sandbox runs it.
 * BASE: none of the three is in 168dcc734's spec.
 */
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const ROOT = path.resolve(__dirname, '../../..')
const spec = fs.readFileSync(path.join(ROOT, 'e2e/suite/lifecycles/156-pocket-last-control.spec.ts'), 'utf8')
// 91-IN: the queue on Needs you is the one list (WaitingList), its state the store's
const queue = fs.readFileSync(path.join(ROOT, 'src/components/waiting/WaitingList.vue'), 'utf8')
const store = fs.readFileSync(path.join(ROOT, 'src/stores/waiting.ts'), 'utf8')

/** The body of a top-level function in the spec. */
function body(name: string): string {
  const start = spec.indexOf(`async function ${name}(`)
  expect(start, `${name} is in the spec`).toBeGreaterThan(-1)
  const open = spec.indexOf('{\n', start)
  const close = spec.indexOf('\n}\n', open)
  return spec.slice(open, close)
}

describe('lifecycle 156 measures a Pocket page at its end', () => {
  it('toTheEnd waits for the attention queue to say its rows have arrived', () => {
    const b = body('toTheEnd')
    expect(b).toContain('[data-testid="waiting-list"]')
    expect(b).toMatch(/toHaveAttribute\('data-ready', 'true'/)
  })

  it('toTheEnd keeps scrolling until the page\'s height has been the same three times running, and says so when it never is', () => {
    const b = body('toTheEnd')
    expect(b).toMatch(/steady < 3/)
    expect(b).toContain('document.documentElement.scrollHeight')
    expect(b).toMatch(/throw new Error\('the page kept growing/)
  })

  it('a control is measured after the page is scrolled to its end again', () => {
    const b = body('sitsAboveTheBar')
    expect(b.indexOf('await toTheEnd(page)')).toBeGreaterThan(-1)
    expect(b.indexOf('await toTheEnd(page)')).toBeLessThan(b.indexOf('getBoundingClientRect'))
  })

  it('the attribute it waits for is on the panel\'s root, and it is the panel\'s own state, not a timer', () => {
    expect(queue).toMatch(/data-testid="waiting-list" :data-ready="store\.ready \? 'true' : 'false'"/)
    expect(store).toContain('const ready = computed(() => readOnce.value && !loading.value && foreignDone.value)')
  })
})
