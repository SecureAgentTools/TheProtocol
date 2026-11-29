/**
 * V0677 77-M8: nothing in the console loads from cdn.jsdelivr.net. The edge's content policy drops that site (the stack's
 * scripts/edge/csp_no_jsdelivr.py), so this guard keeps every console source and public file free of it: a use would
 * then fail in the browser instead of loading code from another site. Comments and tests may name the site (they say why
 * it is refused); code may not. The control plants a use and the scanner must find it.
 */
import { describe, it, expect } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve, join, relative } from 'node:path'

const FE = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const SITE = /cdn\.jsdelivr\.net/i
const CODE = /\.(ts|js|mjs|vue|html|json|css)$/

/** The text with comments removed: block comments, and line comments that start a line or follow a space. */
export function withoutComments(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|\s)\/\/.*$/gm, '$1').replace(/<!--[\s\S]*?-->/g, '')
}

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === 'dist' || name.startsWith('.')) continue
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, out)
    else if (CODE.test(name) && !/\.test\.(ts|js)$|\.spec\.ts$|\.fixture\.ts$/.test(name)) out.push(p)
  }
  return out
}

describe('no console code loads from cdn.jsdelivr.net', () => {
  it('finds the site in no console source, public file or the page shell', () => {
    const files = [...walk(join(FE, 'src')), ...walk(join(FE, 'public')), join(FE, 'index.html')]
    expect(files.length).toBeGreaterThan(500)
    const hits = files.filter(f => SITE.test(withoutComments(readFileSync(f, 'utf8')))).map(f => relative(FE, f))
    expect(hits).toEqual([])
  })

  it('the control: a planted use is found, a comment naming the site is not', () => {
    expect(SITE.test(withoutComments("env.backends.onnx.wasm.wasmPaths = 'https://cdn.jsdelivr.net/npm/x/'"))).toBe(true)
    expect(SITE.test(withoutComments("// Transformers.js would fetch from cdn.jsdelivr.net\nconst a = 1"))).toBe(false)
    expect(SITE.test(withoutComments('/** fetches from cdn.jsdelivr.net by default */ const b = 2'))).toBe(false)
  })
})
