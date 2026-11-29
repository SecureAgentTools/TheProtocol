#!/usr/bin/env node
// V0676 76-IC: one mark everywhere. Renders the red Protocol mark (components/ProtocolMark.vue, the shapes and gradient the TheProtocol
// organization wears; the brand page at /logo draws the same SVG) into the files a browser, a phone and a link preview ask for:
//
//   public/favicon.svg          the mark as a static SVG (the tab icon of a browser that takes SVG)
//   public/favicon.ico          16, 32 and 48 px (the registry serves it at /favicon.ico on every console, the apex included)
//   public/apple-touch-icon.png 180 px on the brand's dark ground (a phone's home screen)
//   public/og-image.jpg         1200 x 630, the mark and the wordmark (the preview of a console link)
//
// Chromium renders the SVG at each size itself, so every size is anti-aliased for its own grid (no downscaling); the ICO packs those PNGs
// as they are (an ICO may hold PNG images since Windows Vista; every current browser reads them). Run from the console's directory:
//   node scripts/brand-icons.mjs            write the four files
//   node scripts/brand-icons.mjs --check    exit 1 if a file would change (a mark edited in ProtocolMark.vue and not re-rendered)
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { chromium } from 'playwright'

const HERE = dirname(fileURLToPath(import.meta.url))
const FE = resolve(HERE, '..')
const PUBLIC = join(FE, 'public')
const CHECK = process.argv.includes('--check')

// The mark: ProtocolMark.vue's two chevrons and its red gradient, read from the component so the files cannot drift from it.
const vue = readFileSync(join(FE, 'src/components/ProtocolMark.vue'), 'utf8')
const PATHS = [...vue.matchAll(/<path d="(M [^"]+Z)"[^>]*pmark-shape/g)].map((m) => m[1])
const STOPS = [...vue.slice(vue.indexOf('<!-- Main red gradient -->'), vue.indexOf('<!-- Bright accent')).matchAll(/offset="(\d+%)" stop-color="(#[0-9A-Fa-f]{6})"/g)]
  .map((m) => ({ offset: m[1], color: m[2] }))
if (PATHS.length !== 2 || STOPS.length !== 3) throw new Error(`ProtocolMark.vue no longer reads as two chevrons and three stops (${PATHS.length}, ${STOPS.length})`)

// The mark as an SVG. `scan` keeps the component's scanlines (from 48 px up); at 16 and 32 px a line every 6 units falls between pixels and
// muddies the red, so the small sizes draw the chevrons clean. The view box trims the empty margin around the chevrons, so a tab icon is the mark.
export function markSvg({ scan = true } = {}) {
  const stops = STOPS.map((s) => `<stop offset="${s.offset}" stop-color="${s.color}"/>`).join('')
  const scanDefs = scan ? '<pattern id="sc" x="0" y="0" width="200" height="6" patternUnits="userSpaceOnUse"><line x1="0" y1="0" x2="200" y2="0" stroke="#000" stroke-width="1.5" opacity="0.5"/></pattern>' : ''
  const [top, bottom] = PATHS
  const scanTop = scan ? `<path d="${top}" fill="url(#sc)"/>` : ''
  const scanBottom = scan ? `<path d="${bottom}" fill="url(#sc)"/>` : ''
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="15 15 170 170"><defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">${stops}</linearGradient>${scanDefs}</defs>` +
    `<path d="${top}" fill="url(#g)"/>${scanTop}<path d="${bottom}" fill="url(#g)" opacity="0.85"/>${scanBottom}</svg>`
}

// The console's own faces, embedded (a page set from about:blank may not fetch file: fonts): IBM Plex Sans is one variable file for every
// weight (fonts-extra.css names the same latin file for 300 to 600), IBM Plex Mono 400 its latin file.
const FONTS = { sans: '6d5e7fb80500edbb.woff2', mono: '7e3d7e3c7de8e8f7.woff2' }
function fontCss() {
  const data = (f) => `url(data:font/woff2;base64,${readFileSync(join(PUBLIC, 'fonts', f)).toString('base64')}) format('woff2')`
  const css = readFileSync(join(PUBLIC, 'fonts', 'fonts-extra.css'), 'utf8')
  for (const f of Object.values(FONTS)) if (!css.includes(f)) throw new Error(`fonts-extra.css no longer names ${f}`)
  return `@font-face{font-family:'IBM Plex Sans';font-weight:100 700;src:${data(FONTS.sans)}}` +
    `@font-face{font-family:'IBM Plex Mono';font-weight:400;src:${data(FONTS.mono)}}`
}

const GROUND = '#07080c'

async function png(page, html, size, opts = {}) {
  await page.setViewportSize({ width: size, height: size })
  await page.setContent(`<!doctype html><html><head><style>html,body{margin:0;background:${opts.ground || 'transparent'}}svg{display:block;width:${size}px;height:${size}px}</style></head><body>${html}</body></html>`)
  return page.screenshot({ type: 'png', omitBackground: !opts.ground, clip: { x: 0, y: 0, width: size, height: size } })
}

// A phone's home-screen icon: the mark at 128 px on the brand's dark ground (iOS rounds the corners and fills nothing transparent).
async function appleTouchIcon(page) {
  await page.setViewportSize({ width: 180, height: 180 })
  await page.setContent(`<!doctype html><html><head><style>html,body{margin:0;width:180px;height:180px;background:${GROUND}}
    body{display:flex;align-items:center;justify-content:center}svg{display:block;width:128px;height:128px}</style></head><body>${markSvg()}</body></html>`)
  return page.screenshot({ type: 'png', clip: { x: 0, y: 0, width: 180, height: 180 } })
}

async function ogImage(page) {
  await page.setViewportSize({ width: 1200, height: 630 })
  await page.setContent(`<!doctype html><html><head><style>${fontCss()}
    html,body{margin:0;width:1200px;height:630px;background:${GROUND};overflow:hidden}
    .wrap{position:absolute;inset:0;display:flex;align-items:center;padding:0 120px;gap:72px}
    .mark svg{width:260px;height:260px;display:block}
    .rule{position:absolute;left:120px;right:120px;bottom:96px;height:1px;background:rgba(255,255,255,0.14)}
    h1{margin:0;font-family:'IBM Plex Sans',sans-serif;font-weight:300;font-size:96px;letter-spacing:-1px;color:#eef1f5}
    p{margin:18px 0 0;font-family:'IBM Plex Mono',monospace;font-weight:400;font-size:20px;letter-spacing:4px;text-transform:uppercase;color:#8a94a6}
  </style></head><body><div class="wrap"><div class="mark">${markSvg()}</div><div><h1>TheProtocol</h1><p>Sovereign registries for AI agents</p></div></div><div class="rule"></div></body></html>`)
  await page.evaluate(() => document.fonts.ready)
  return page.screenshot({ type: 'jpeg', quality: 90, clip: { x: 0, y: 0, width: 1200, height: 630 } })
}

// An ICO holding PNG images: a 6-byte header, a 16-byte entry per image, then the PNGs.
export function packIco(images) {
  const head = Buffer.alloc(6 + 16 * images.length)
  head.writeUInt16LE(0, 0); head.writeUInt16LE(1, 2); head.writeUInt16LE(images.length, 4)
  let offset = head.length
  images.forEach(({ size, data }, i) => {
    const e = 6 + 16 * i
    head.writeUInt8(size >= 256 ? 0 : size, e); head.writeUInt8(size >= 256 ? 0 : size, e + 1)
    head.writeUInt8(0, e + 2); head.writeUInt8(0, e + 3); head.writeUInt16LE(1, e + 4); head.writeUInt16LE(32, e + 6)
    head.writeUInt32LE(data.length, e + 8); head.writeUInt32LE(offset, e + 12)
    offset += data.length
  })
  return Buffer.concat([head, ...images.map((im) => im.data)])
}

async function main() {
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({ deviceScaleFactor: 1 })
    const files = {
      'favicon.svg': Buffer.from(markSvg() + '\n'),
      'favicon.ico': packIco([
        { size: 16, data: await png(page, markSvg({ scan: false }), 16) },
        { size: 32, data: await png(page, markSvg({ scan: false }), 32) },
        { size: 48, data: await png(page, markSvg(), 48) },
      ]),
      'apple-touch-icon.png': await appleTouchIcon(page),
      'og-image.jpg': await ogImage(page),
    }
    let changed = 0
    for (const [name, data] of Object.entries(files)) {
      const path = join(PUBLIC, name)
      const before = existsSync(path) ? readFileSync(path) : null
      const same = before && Buffer.compare(before, data) === 0
      if (!same) changed += 1
      if (!CHECK) writeFileSync(path, data)
      console.log(`${same ? 'same   ' : CHECK ? 'DIFFERS' : 'wrote  '} public/${name} ${data.length} B sha256 ${createHash('sha256').update(data).digest('hex').slice(0, 16)}`)
    }
    if (CHECK && changed) process.exitCode = 1
  } finally {
    await browser.close()
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) await main()
