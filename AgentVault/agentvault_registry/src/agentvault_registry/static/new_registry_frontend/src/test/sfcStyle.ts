/**
 * V0680 80-MP: the rules of a single-file component's <style> blocks, read as text. The unit tests run in happy-dom, which lays
 * nothing out, so a layout rule is pinned on the declarations themselves; the browser walk of the stage measures the result.
 * One level of @media is read (its condition kept on each rule); other at-rules (@keyframes, @supports) are skipped.
 */
export interface StyleRule { media: string | null; selectors: string[]; decls: Record<string, string> }

export function styleRules(sfc: string): StyleRule[] {
  const out: StyleRule[] = []
  for (const m of sfc.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/g)) walk(m[1].replace(/\/\*[\s\S]*?\*\//g, ''), null, out)
  return out
}

function walk(css: string, media: string | null, out: StyleRule[]): void {
  let i = 0
  while (i < css.length) {
    const open = css.indexOf('{', i)
    if (open < 0) break
    const head = css.slice(i, open).trim()
    let depth = 1
    let j = open + 1
    while (j < css.length && depth) { if (css[j] === '{') depth++; else if (css[j] === '}') depth--; j++ }
    const body = css.slice(open + 1, j - 1)
    if (head.startsWith('@media')) walk(body, head.replace(/^@media\s*/, ''), out)
    else if (!head.startsWith('@')) out.push({ media, selectors: head.split(',').map((s) => s.trim()), decls: declsOf(body) })
    i = j
  }
}

function declsOf(body: string): Record<string, string> {
  const d: Record<string, string> = {}
  for (const part of body.split(';')) {
    const k = part.indexOf(':')
    if (k > 0) d[part.slice(0, k).trim()] = part.slice(k + 1).trim()
  }
  return d
}

/** The value a selector's rules give a property, the last one winning, in the given media condition (null: outside any). */
export function decl(rules: StyleRule[], selector: string, prop: string, media: string | null = null): string | undefined {
  let v: string | undefined
  for (const r of rules) if (r.media === media && r.selectors.includes(selector) && prop in r.decls) v = r.decls[prop]
  return v
}

/** The rules for a selector inside any `max-width` media condition, with that width. */
export function narrowRules(rules: StyleRule[], selector: string): { maxWidth: number; decls: Record<string, string> }[] {
  return rules.filter((r) => r.media && r.selectors.includes(selector)).map((r) => {
    const m = /max-width:\s*(\d+)px/.exec(r.media || '')
    return { maxWidth: m ? Number(m[1]) : NaN, decls: r.decls }
  }).filter((r) => !Number.isNaN(r.maxWidth))
}

/** A length in px: `15px`, `-11px`, `0`, or rem (16 px each). NaN for anything else. */
export function px(v: string | undefined): number {
  if (v === undefined) return NaN
  const s = v.trim()
  if (s === '0') return 0
  const m = /^(-?\d*\.?\d+)(px|rem)$/.exec(s)
  if (!m) return NaN
  return Number(m[1]) * (m[2] === 'rem' ? 16 : 1)
}
