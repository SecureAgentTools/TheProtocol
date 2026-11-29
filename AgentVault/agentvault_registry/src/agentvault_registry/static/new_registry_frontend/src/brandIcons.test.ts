// @vitest-environment node
// V0676 76-IC: one mark everywhere. The console ships the red Protocol mark (components/ProtocolMark.vue) as its tab icon, its home-screen
// icon and its link preview: the registry serves public/favicon.ico at /favicon.ico on every host (the apex included), and the head names
// the SVG beside it. Before: /favicon.ico answered 204 with no bytes (no file shipped), so no tab had an icon. The files come from
// scripts/brand-icons.mjs; this holds what each one must be, so a file swapped by hand or a mark edited and not re-rendered is caught.
import { readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const FE = resolve(__dirname, '..')
const pub = (f: string) => readFileSync(join(FE, 'public', f))
const mark = readFileSync(join(FE, 'src/components/ProtocolMark.vue'), 'utf8')
const markPaths = [...mark.matchAll(/<path d="(M [^"]+Z)"[^>]*pmark-shape/g)].map((m) => m[1])
const markStops = [...mark.slice(mark.indexOf('<!-- Main red gradient -->'), mark.indexOf('<!-- Bright accent')).matchAll(/stop-color="(#[0-9A-Fa-f]{6})"/g)].map((m) => m[1])

function pngSize(b: Buffer): [number, number] {
  expect(b.subarray(1, 4).toString('latin1')).toBe('PNG')
  return [b.readUInt32BE(16), b.readUInt32BE(20)]
}

function jpegSize(b: Buffer): [number, number] {
  let i = 2
  while (i < b.length) {
    const marker = b[i + 1]
    const len = b.readUInt16BE(i + 2)
    if (marker >= 0xc0 && marker <= 0xc3) return [b.readUInt16BE(i + 7), b.readUInt16BE(i + 5)]
    i += 2 + len
  }
  throw new Error('no JPEG frame header')
}

describe('the console wears the red Protocol mark', () => {
  it('names its icons in the head: /favicon.ico and the SVG mark', () => {
    const html = readFileSync(join(FE, 'index.html'), 'utf8')
    expect(html).toMatch(/<link rel="icon" href="\/favicon\.ico" sizes="16x16 32x32 48x48">/)
    expect(html).toMatch(/<link rel="icon" type="image\/svg\+xml" href="\/static\/favicon\.svg">/)
    expect(html).toMatch(/<link rel="apple-touch-icon" href="\/static\/apple-touch-icon\.png">/)
  })

  it('ships favicon.ico with the mark at 16, 32 and 48 px', () => {
    const ico = pub('favicon.ico')
    expect(ico.readUInt16LE(0)).toBe(0)
    expect(ico.readUInt16LE(2)).toBe(1)
    const n = ico.readUInt16LE(4)
    const sizes = Array.from({ length: n }, (_, i) => {
      const e = 6 + 16 * i
      const png = ico.subarray(ico.readUInt32LE(e + 12), ico.readUInt32LE(e + 12) + ico.readUInt32LE(e + 8))
      const [w, h] = pngSize(png)
      expect(w).toBe(ico[e] || 256)
      return h
    })
    expect(sizes).toEqual([16, 32, 48])
  })

  it('ships favicon.svg drawn from ProtocolMark: its two chevrons and its red gradient', () => {
    expect(markPaths).toHaveLength(2)
    expect(markStops).toHaveLength(3)
    const svg = pub('favicon.svg').toString('utf8')
    for (const d of markPaths) expect(svg).toContain(`d="${d}"`)
    for (const c of markStops) expect(svg).toContain(`stop-color="${c}"`)
  })

  it('ships the home-screen icon at 180 px and the link preview at 1200 by 630', () => {
    expect(pngSize(pub('apple-touch-icon.png'))).toEqual([180, 180])
    expect(jpegSize(pub('og-image.jpg'))).toEqual([1200, 630])
  })
})
