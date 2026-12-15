import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { decl, styleRules } from '@/test/sfcStyle'

// V0685 85-LC8: the story page's footer names the software the stack runs on, very small, under the footer's links, and
// the classic page's stack section reads the same list: one data module both import, so the two never drift. RED on
// df5e76dba (no module, no row in the footer, the classic page's own copy of the list).

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, f?: string) => f ?? k, tp: (_k: string, f: string) => f, locale: 'en' }) }))

import { STACK_SOFTWARE } from './stackSoftware'
import StoryFooter from '@/components/landing/story/StoryFooter.vue'

const SRC = path.resolve(__dirname, '../..')
const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), 'utf8')

async function mountFooter() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryFooter as any, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return w
}

function walk(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) return e.name === 'node_modules' ? [] : walk(p)
    return /\.(vue|ts)$/.test(e.name) && !/\.(test|spec)\.ts$|\.d\.ts$/.test(e.name) ? [p] : []
  })
}

/** WCAG contrast of two #rrggbb colours */
function contrast(a: string, b: string): number {
  const lum = (hex: string) => {
    const [r, g, bl] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
    return 0.2126 * r! + 0.7152 * g! + 0.0722 * bl!
  }
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x)
  return (hi! + 0.05) / (lo! + 0.05)
}

describe('the stack\'s software, one list (V0685 85-LC8)', () => {
  it('the list holds names only, each once, frozen', () => {
    expect(STACK_SOFTWARE.length).toBeGreaterThanOrEqual(60)
    expect(new Set(STACK_SOFTWARE).size).toBe(STACK_SOFTWARE.length)
    for (const n of STACK_SOFTWARE) expect(n, n).toMatch(/^[^\s<>].{0,30}[^\s<>]$|^[^\s<>]$/)
    expect(Object.isFrozen(STACK_SOFTWARE)).toBe(true)
  })

  it('the footer names each of them, in the list\'s order, under the links and above the copyright line', async () => {
    const w = await mountFooter()
    const row = w.get('[data-testid="story-footer-stack"]')
    expect(row.findAll('li').map((li) => li.text())).toEqual([...STACK_SOFTWARE])
    // names only: no logos, no links
    expect(row.findAll('img, svg, a')).toHaveLength(0)
    const el = row.element as HTMLElement
    expect(el.previousElementSibling?.classList.contains('sfoot-top')).toBe(true)
    expect(el.nextElementSibling?.classList.contains('sfoot-bottom')).toBe(true)
    // a screen reader hears a labelled list of names; the visible label is decoration beside it
    expect(row.get('.sfoot-stack-label').attributes('aria-hidden')).toBe('true')
    expect(row.get('ul').attributes('aria-label')).toBe('Software in this stack')
    w.unmount()
  })

  it('the classic page\'s stack section reads the same module, and no source keeps a copy of the list', () => {
    const landing = read('views/LandingPage.vue')
    expect(landing).toMatch(/import \{ STACK_SOFTWARE \} from '@\/data\/landing\/stackSoftware'/)
    expect(landing).toMatch(/\bconst techs = STACK_SOFTWARE\b/)
    expect(landing).toMatch(/<span class="lp-tech" v-for="tech in techs" :key="tech">\{\{ tech \}\}<\/span>/)
    expect(read('components/landing/story/StoryFooter.vue')).toMatch(/import \{ STACK_SOFTWARE \} from '@\/data\/landing\/stackSoftware'/)
    // the names only the list has: a second copy anywhere in the console's sources would carry them too
    const rare = ['Barretenberg', 'Redpanda/Kafka', 'EigenTrust++', 'VictoriaMetrics', 'NumPy/SciPy', 'Gunicorn/Uvicorn']
    const own = path.join(SRC, 'data/landing/stackSoftware.ts')
    const copies = walk(SRC).filter((f) => f !== own).filter((f) => {
      const text = fs.readFileSync(f, 'utf8')
      return rare.filter((n) => text.includes(`'${n}'`) || text.includes(`"${n}"`)).length >= 3
    })
    expect(copies.map((f) => path.relative(SRC, f))).toEqual([])
  })

  it('each front-end name is a package the console depends on', () => {
    const pkg = JSON.parse(read('../package.json')) as { dependencies?: Record<string, string>; devDependencies?: Record<string, string> }
    const deps = { ...pkg.dependencies, ...pkg.devDependencies }
    const PACKAGE: Record<string, string> = {
      'Vue 3': 'vue', TypeScript: 'typescript', Vite: 'vite', Pinia: 'pinia', 'Vue Router': 'vue-router', 'vue-i18n': 'vue-i18n',
      'Tailwind CSS': 'tailwindcss', PWA: 'vite-plugin-pwa', Axios: 'axios', DOMPurify: 'dompurify', MiniSearch: 'minisearch',
      CesiumJS: 'cesium', 'Three.js': 'three', 'Chart.js': 'chart.js', Mermaid: 'mermaid', 'Markdown-It': 'markdown-it',
      Vitest: 'vitest', Playwright: '@playwright/test', 'axe-core': '@axe-core/playwright',
    }
    for (const [name, p] of Object.entries(PACKAGE)) {
      expect(STACK_SOFTWARE, name).toContain(name)
      expect(deps[p], `${name} (${p}) is in package.json`).toBeTruthy()
    }
  })

  it('very small, quiet, and readable: 4.5:1 or better on the footer\'s #060810', () => {
    const rules = styleRules(read('components/landing/story/StoryFooter.vue'))
    for (const sel of ['.sfoot-stack-label', '.sfoot-stack-list']) {
      const color = decl(rules, sel, 'color')
      expect(color, sel).toMatch(/^#[0-9a-f]{6}$/i)
      expect(contrast(color!, '#060810'), sel).toBeGreaterThanOrEqual(4.5)
      expect(parseFloat(decl(rules, sel, 'font-size') ?? ''), sel).toBeLessThanOrEqual(0.65)
    }
    // the dot between two names is drawn, so it never joins a name that a screen reader reads; it follows a name, so a
    // wrapped line starts with one
    expect(decl(rules, '.sfoot-stack-list li:not(:last-child)::after', 'content')).toBe("''")
    expect(rules.some((r) => r.selectors.some((x) => /\.sfoot-stack-list li \+ li::before/.test(x)))).toBe(false)
    // on a phone the names wrap over many lines, so the lines sit close and the row stays small
    const phoneGap = decl(rules, '.sfoot-stack-list', 'gap', '(max-width: 900px)') ?? ''
    expect(parseFloat(phoneGap), phoneGap).toBeLessThanOrEqual(0.15)
    expect(parseFloat(phoneGap)).toBeLessThan(parseFloat(decl(rules, '.sfoot-stack-list', 'gap') ?? ''))
  })
})
