/**
 * V0680 80-MP (the Commander's modal screenshots, work room 2026-11-29 09:02Z): the caution frame's DEMONSTRATION AUTHORITY legend
 * covered what sat above it: on EU the "held from a demonstration authority" badge and the "Declared regulated by the operator" line,
 * on ASIA the REGULATED BY heading. The legend sits on the frame's top edge and reaches 11 px above it; the frame reserved that with a
 * margin-top, which the modal's own `.rcm-regholding { margin-top: 6px }` overrode and which collapses into the margin above it.
 * Now the frame's root reserves the reach and a clear gap as its own padding (a padding never collapses, and no caller's margin
 * removes it), the stripes are drawn on an inner frame below that reserve, and no caller's class sets a padding or a negative margin
 * on it. Pinned on the components' own style (happy-dom lays nothing out); the browser walk of every production modal measures it.
 * RED on 8f69472ed (v0679/cut): the legend sits in the root itself, which reserves nothing of its own (margin-top: 11px only).
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DemonstrationAuthorityFrame from './DemonstrationAuthorityFrame.vue'
import frameSource from './DemonstrationAuthorityFrame.vue?raw'
import { decl, px, styleRules } from '@/test/sfcStyle'

// every component that draws the frame, read as text (a new caller is checked without being named here)
const SOURCES = import.meta.glob('/src/**/*.vue', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const CALLERS = Object.entries(SOURCES).filter(([f, s]) => !f.endsWith('/DemonstrationAuthorityFrame.vue') && s.includes('DemonstrationAuthorityFrame'))
const CLEAR_GAP = 4   // px of clear space kept between the legend's top and whatever sits above the frame

describe('the caution frame keeps its legend off what sits above it', () => {
  it('the legend sits on an inner striped frame, inside the root that carries the role and the name', () => {
    const w = mount(DemonstrationAuthorityFrame, { slots: { default: '<p>Rosa Regulator</p>' } })
    const root = w.find('[data-testid="demo-authority-frame"]')
    expect(root.element).toBe(w.element)
    const legend = w.find('[data-testid="demo-authority-legend"]').element as HTMLElement
    const frame = legend.parentElement as HTMLElement
    expect(frame, 'the legend is set on the striped frame, not on the root').not.toBe(root.element)
    expect(frame.classList.contains('daf-frame')).toBe(true)
    expect(frame.parentElement).toBe(root.element)
  })

  it('the root reserves the legend\'s reach and a clear gap as its own padding, never as a margin', () => {
    const r = styleRules(frameSource)
    expect(decl(r, '.daf-legend', 'position')).toBe('absolute')
    expect(decl(r, '.daf-frame', 'position'), 'the legend is placed against the striped frame').toBe('relative')
    const reach = -px(decl(r, '.daf-legend', 'top'))
    expect(reach, 'the legend reaches above the frame by a length').toBeGreaterThan(0)
    const reserve = px(decl(r, '.daf', 'padding-top') ?? '0')
    expect(reserve, `the root's own padding covers the ${reach}px reach and a ${CLEAR_GAP}px gap`).toBeGreaterThanOrEqual(reach + CLEAR_GAP)
    expect(decl(r, '.daf', 'margin-top'), 'a margin collapses into the one above it and a caller\'s class overrides it').toBeUndefined()
    expect(decl(r, '.daf', 'background'), 'the stripes are drawn on the inner frame, below the reserve').toBeUndefined()
    expect(decl(r, '.daf-frame', 'background')).toMatch(/repeating-linear-gradient/)
  })

  it('no caller\'s class takes the reserve away', () => {
    expect(CALLERS.length, 'the frame is drawn somewhere').toBeGreaterThanOrEqual(2)
    const bad: string[] = []
    for (const [file, src] of CALLERS) {
      const tags = [...src.matchAll(/<(?:DemonstrationAuthorityFrame\b|component\b(?=[^>]*:is="[^"]*DemonstrationAuthorityFrame))[^>]*>/g)].map((m) => m[0])
      const classes = new Set(tags.flatMap((t) => (/\sclass="([^"]+)"/.exec(t)?.[1] || '').split(/\s+/).filter(Boolean)))
      const rules = styleRules(src)
      for (const c of classes) {
        for (const rule of rules) {
          if (!rule.selectors.some((s) => new RegExp(`\\.${c}(?![\\w-])`).test(s))) continue
          for (const [k, v] of Object.entries(rule.decls)) {
            if (/^padding/.test(k)) bad.push(`${file}: .${c} sets ${k}`)
            if (/^margin(-top)?$/.test(k) && /(^|\s)-\d/.test(v)) bad.push(`${file}: .${c} sets a negative ${k}`)
          }
        }
      }
    }
    expect(bad).toEqual([])
  })
})
