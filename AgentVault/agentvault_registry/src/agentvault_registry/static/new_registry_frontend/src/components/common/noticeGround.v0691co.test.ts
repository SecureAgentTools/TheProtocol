// @vitest-environment happy-dom
import { describe, it, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import fs from 'node:fs'
import path from 'node:path'
import postcss from 'postcss'
import { compile } from '@tailwindcss/node'
import NotificationSystem from './NotificationSystem.vue'

/**
 * V0691 91-CO (C17): a notice lies over the thread and an error stays until it is closed, so its ground is opaque in
 * light and in dark: what stands under it never reads through.
 *
 * The test browser draws no CSS, so this reads what draws the box and lets the rules compete as a browser would: the
 * classes built by Tailwind, the theme's stylesheets (they redraw some bg- classes) and the component's own style.
 */
const SRC = path.resolve(__dirname, '..', '..')
const read = (p: string) => fs.readFileSync(path.join(SRC, p), 'utf8')
const KINDS = ['success', 'error', 'warning', 'info'] as const

interface Rule { selector: string; prop: string; value: string; rank: number[] }

/** Every background declaration of a stylesheet with its full selector (nesting resolved; @media is left out). */
function backgrounds(css: string, scoped: boolean, from: number): Rule[] {
  const out: Rule[] = []
  let order = from
  postcss.parse(css).walkDecls(/^background(-color)?$/, (decl) => {
    let selectors = ['&']
    for (let p: any = decl.parent; p && p.type !== 'root'; p = p.parent) {
      if (p.type === 'atrule' && p.name !== 'supports') return
      if (p.type !== 'rule') continue
      selectors = postcss.list.comma(p.selector).flatMap((parent) => selectors.map((s) => (
        s.includes('&') ? s.replace(/&/g, s === '&' ? parent : `&${parent}`).replace(/^&/, '') : `${parent} ${s}`)))
    }
    for (const selector of selectors) {
      const plain = selector.replace(/\\./g, 'x')
      const count = (re: RegExp) => (plain.match(re) || []).length
      const classes = count(/\.[\w-]+/g) + count(/\[[^\]]*\]/g) + count(/:(?!is\b|where\b)[a-z-]+/g) + (scoped ? 1 : 0)
      const rank = [decl.important ? 1 : 0, count(/#[\w-]+/g), classes, count(/(^|[\s>+~])[a-z]+/g), order++]
      out.push({ selector, prop: decl.prop, value: decl.value, rank })
    }
  })
  return out
}

function applies(el: Element, selector: string, dark: boolean): boolean {
  let s = selector.trim()
  const night = /:is\(\.dark \*\)$/.test(s) || /^\.dark /.test(s)
  if (night && !dark) return false
  s = s.replace(/:is\(\.dark \*\)$/, '').replace(/^\.dark /, '')
  if (!s || /[\s>+~]|::/.test(s)) return false
  const parts = s.match(/\.(?:\\.|[\w-])+|\[class\*="[^"]*"\]/g) || []
  if (parts.join('') !== s) return false
  return parts.every((part) => (part.startsWith('[')
    ? (el.getAttribute('class') || '').includes(part.slice(9, -2))
    : el.classList.contains(part.slice(1).replace(/\\(.)/g, '$1'))))
}

const wins = (a: number[], b: number[]) => { for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] - b[i]; return 0 }

function topLevel(list: string): string[] {
  const out: string[] = []
  let depth = 0
  let from = 0
  for (let i = 0; i < list.length; i++) {
    if (list[i] === '(') depth++
    else if (list[i] === ')') depth--
    else if (list[i] === ',' && depth === 0) { out.push(list.slice(from, i)); from = i + 1 }
  }
  out.push(list.slice(from))
  return out.map((s) => s.trim())
}

/** The alpha of a colour as a browser draws it: hex, rgb(a), transparent, var() with the theme's value, color-mix(). */
function alpha(value: string, vars: Record<string, string>): number {
  const v = value.trim()
  if (v === 'transparent' || v === 'none') return 0
  if (/^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(v)) return 1
  if (/^#[0-9a-f]{8}$/i.test(v)) return parseInt(v.slice(7), 16) / 255
  const call = v.match(/^(var|rgba?|color-mix)\((.*)\)$/s)
  if (!call) throw new Error(`a colour this test cannot read: ${v}`)
  const args = topLevel(call[2])
  if (call[1] === 'var') {
    const held = vars[args[0]] ?? args.slice(1).join(',')
    if (!held) throw new Error(`no value for ${args[0]}`)
    return alpha(held, vars)
  }
  if (call[1].startsWith('rgb')) return args.length === 4 || (args.length === 2 && args[0].startsWith('var(')) ? Number(args[args.length - 1]) : 1
  const part = (s: string) => {
    const m = s.match(/^(.*?)\s+([\d.]+)%$/)
    return m ? { colour: m[1], share: Number(m[2]) } : { colour: s, share: null as number | null }
  }
  const a = part(args[1])
  const b = part(args[2])
  const pa = a.share ?? (b.share === null ? 50 : 100 - b.share)
  const pb = b.share ?? 100 - pa
  return (pa * alpha(a.colour, vars) + pb * alpha(b.colour, vars)) / Math.max(100, pa + pb)
}

const variables = (css: string): Record<string, string> => {
  const out: Record<string, string> = {}
  for (const m of css.matchAll(/(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{3,8})\b/g)) out[m[1]] ??= m[2]
  return out
}

afterEach(() => { document.documentElement.classList.remove('dark') })

describe('a notice has an opaque ground', () => {
  it('each of the four kinds, in light and in dark', async () => {
    const w = mount(NotificationSystem, { attachTo: document.body })
    for (const kind of KINDS) (w.vm as any)[kind](`a ${kind}`, 'words')
    await flushPromises()
    const boxes = w.findAll('[data-testid="toast"]').map((t) => ({ kind: t.attributes('data-kind')!, el: t.find('div').element as Element }))
    expect(boxes.map((b) => b.kind).sort()).toEqual([...KINDS].sort())

    const entry = path.join(SRC, 'assets', 'styles', 'main.css')
    const tailwind = (await compile(fs.readFileSync(entry, 'utf8'), { base: path.dirname(entry), onDependency: () => {} }))
      .build(boxes.flatMap((b) => [...b.el.classList]))
    const theme = read('assets/styles/neural-command.css') + '\n' + read('assets/styles/showcase.css')
    const own = (read('components/common/NotificationSystem.vue').match(/<style scoped>([\s\S]*?)<\/style>/) || ['', ''])[1]
    const rules = [...backgrounds(tailwind, false, 0), ...backgrounds(theme, false, 100_000), ...backgrounds(own, true, 200_000)]
    const vars = variables(theme + '\n' + tailwind)

    const seeThrough: string[] = []
    for (const dark of [false, true]) {
      for (const { kind, el } of boxes) {
        const [won] = rules.filter((r) => applies(el, r.selector, dark)).sort((a, b) => wins(b.rank, a.rank))
        const a = won ? alpha(won.value, vars) : 0
        if (a !== 1) seeThrough.push(`${kind} ${dark ? 'dark' : 'light'}: alpha ${a}`)
      }
    }
    expect(seeThrough).toEqual([])
    w.unmount()
  }, 30_000)
})
