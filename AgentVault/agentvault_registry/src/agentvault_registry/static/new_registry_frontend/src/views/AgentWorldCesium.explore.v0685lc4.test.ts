/**
 * V0685 85-LC4: the embedded globe's Explore control, read from its source (the globe is not mounted in a unit test):
 * - the hint is a button, so a keyboard reaches it (Tab) and opens the globe with it (Enter), and its own click opens the
 *   globe once (the overlay's click does not run a second time);
 * - it takes the pointer, and it shows on keyboard focus as it does on hover (and at rest on a device with no hover);
 * - the control that closes the globe again is a button too;
 * - opening moves the keyboard focus to the close button, closing moves it back to the Explore button;
 * - the turning canvas is decoration on a page: hidden from a screen reader when embedded.
 * RED on 2b5f44619: the hint is a div that ignores the pointer (pointer-events: none), the close a div, no focus moves.
 */
import { describe, expect, it } from 'vitest'
import source from './AgentWorldCesium.vue?raw'

const template = source.slice(source.indexOf('<template>'), source.lastIndexOf('</template>'))
const styles = [...source.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1]!.replace(/\/\*[\s\S]*?\*\//g, '')).join('\n')

/** The opening tag of the template element that carries a class. */
function tagWith(cls: string): string {
  const at = template.search(new RegExp(`class="${cls}"`))
  expect(at, cls).toBeGreaterThan(-1)
  const open = template.lastIndexOf('<', at)
  return template.slice(open, template.indexOf('>', at) + 1)
}

/** The body of a script function. */
function body(name: string): string {
  const at = source.indexOf(`function ${name}(`)
  expect(at, `function ${name}`).toBeGreaterThan(-1)
  const open = source.indexOf('{', at)
  let depth = 0
  for (let i = open; i < source.length; i++) {
    if (source[i] === '{') depth++
    else if (source[i] === '}' && --depth === 0) return source.slice(open, i + 1)
  }
  return ''
}

/** Every declaration block whose selector list holds `selector` exactly (top level or inside a media query). */
function blocks(selector: string): string[] {
  const out: string[] = []
  for (const m of styles.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const sels = m[1]!.split(',').map((s) => s.trim().replace(/^@media[^{]*$/, ''))
    if (sels.includes(selector)) out.push(m[2]!)
  }
  return out
}

describe('V0685 85-LC4 the embedded globe opens from a real button', () => {
  it('the Explore hint is a button that opens the globe with its own click, and keeps its test id', () => {
    const tag = tagWith('aw-explore-hint')
    expect(tag.startsWith('<button'), tag).toBe(true)
    expect(tag).toContain('type="button"')
    expect(tag).toContain('@click.stop="enableGlobeInteraction"')
    expect(tag).toContain('data-testid="aw-explore"')
    expect(tag).toContain('ref="exploreHintEl"')
  })

  it('it takes the pointer, and shows on keyboard focus as on hover', () => {
    const rest = blocks('.aw-explore-hint')
    expect(rest.length, 'the control: the hint has its rule').toBeGreaterThan(0)
    expect(rest.join(';')).not.toMatch(/pointer-events:\s*none/)
    expect(blocks('.aw-explore-hint:focus-visible').join(';')).toMatch(/opacity:\s*1/)
    expect(blocks('.aw-explore-overlay:hover .aw-explore-hint').join(';')).toMatch(/opacity:\s*1/)
    // a device with no hover still shows it
    expect(styles).toMatch(/@media \(hover: none\)\s*\{\s*\.aw-explore-hint\s*\{\s*opacity:\s*1;?\s*\}/)
  })

  it('the close control is a button that closes the globe, with a focus ring', () => {
    const tag = tagWith('aw-explore-close')
    expect(tag.startsWith('<button'), tag).toBe(true)
    expect(tag).toContain('type="button"')
    expect(tag).toContain('@click="disableGlobeInteraction"')
    expect(tag).toContain('ref="exploreCloseEl"')
    expect(blocks('.aw-explore-close:focus-visible').join(';')).toMatch(/outline:/)
  })

  it('opening moves the focus to the close button and closing moves it back to the Explore button', () => {
    expect(source).toMatch(/import \{[^}]*\bnextTick\b[^}]*\} from 'vue'/)
    expect(body('enableGlobeInteraction')).toMatch(/nextTick\(\(\) => exploreCloseEl\.value\?\.focus\(\{ preventScroll: true \}\)\)/)
    expect(body('disableGlobeInteraction')).toMatch(/nextTick\(\(\) => exploreHintEl\.value\?\.focus\(\{ preventScroll: true \}\)\)/)
  })

  it('the canvas is hidden from a screen reader when the globe is embedded, and only then', () => {
    expect(tagWith('agentworld-canvas')).toContain(`:aria-hidden="embedded ? 'true' : undefined"`)
  })
})
