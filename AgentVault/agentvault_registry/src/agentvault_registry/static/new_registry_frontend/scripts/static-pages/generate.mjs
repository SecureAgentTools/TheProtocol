#!/usr/bin/env node
// V0667 the public pages readable without JavaScript (order gwo_a9f121caa4138ec9b369814c; his approval, room seq 5381). A RELEASE STEP, after
// the console's build (npm run build-only) and before its image: every page of src/staticPages/pages.ts, rendered from the app's own view and
// en.json (src/staticPages/render.ts), written as a static page at its plain path, and the landing page put into the build's own index.html
// (inside #app, where the app mounts over it). Each page passes the render test's gate here too (its minimum text, its two phrases, none of
// its live data) or NOTHING is written: a release never ships a page that lost its text.
//
//   node scripts/static-pages/generate.mjs --dist dist --out <dir> [--legal-config <file>] [--only /route,/route]
//     --dist   the console's build: its index.html gives the stylesheets and receives the landing page
//     --out    where the static pages go (<out>/<path>/index.html, and <out>/static-pages.json, the manifest the sitemap reads)
//     --only   render only these routes (a test); never with --dist pointing at a real build
//     --legal-config  V0670 70-D4: the registry's own answer to GET /api/v1/legal/config (read before this step: the step has no
//              network). The legal pages render the provider's details from it, as the live console does; a page that still shows
//              the placeholder ("[provider details unavailable]") refuses the step, so a release never serves an imprint without them.
// V0685 85-LC3: the STORY landing page is rendered too, from its own view, and written beside the classic one as <dist>/index.story.html (the same
//   index with the story page in #app); a frame whose landing page reads story serves that file (main.py). Both blocks are held back while a
//   script runs and the app has not mounted, and shown (styled) when it does not come (src/staticPages/document.ts: landingBlock). The step runs
//   in PRODUCTION mode, so the scoped-style ids on the markup are the ones the build's own stylesheets select (a development-mode render gave
//   every element an id no built rule matched). Each stylesheet comes from the build: assets/LandingStory-*.css, assets/LandingPage-*.css.
// It runs in a network namespace with no interfaces where the host allows (unshare -n, as root); the stand-ins keep the network out besides.
import { mkdirSync, readFileSync, readdirSync, renameSync, writeFileSync, chmodSync, existsSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => (a.startsWith('--') ? [...acc, [a.slice(2), all[i + 1]]] : acc), []))
if (!args.dist || !args.out) { console.error('usage: generate.mjs --dist <console build> --out <dir> [--legal-config <file>] [--only /a,/b]'); process.exit(2) }
let legalConfig = null
if (args['legal-config']) {
  try { legalConfig = JSON.parse(readFileSync(path.resolve(args['legal-config']), 'utf8')) } catch (e) {
    console.error(`static pages: --legal-config ${args['legal-config']} cannot be read as JSON (${e.message}): nothing written`)
    process.exit(2)
  }
}

// the pages are made as the app is built: production mode (vue's scoped-style ids, and every `import.meta.env` branch, read as the build reads them)
process.env.NODE_ENV = 'production'

// `unshare -n true` proves the namespace can be made here (a container without the privilege has unshare and cannot use it)
if (process.env.STATIC_PAGES_NETNS !== 'inside' && process.getuid?.() === 0 && spawnSync('unshare', ['-n', 'true']).status === 0) {
  const r = spawnSync('unshare', ['-n', process.execPath, fileURLToPath(import.meta.url), ...process.argv.slice(2)],
    { stdio: 'inherit', env: { ...process.env, STATIC_PAGES_NETNS: 'inside' } })
  process.exit(r.status ?? 1)
}
if (process.env.STATIC_PAGES_NETNS !== 'inside') console.log('static pages: no network namespace here; the stand-ins alone keep the network out')

const { withDom, loadApp, ROOT } = await import('./runtime.mjs')
const dist = path.resolve(ROOT, args.dist)
const out = path.resolve(ROOT, args.out)
const only = args.only ? new Set(args.only.split(',')) : null
const indexPath = path.join(dist, 'index.html')
if (!existsSync(indexPath)) { console.error(`no ${indexPath}: build the console first`); process.exit(2) }
const indexHtml = readFileSync(indexPath, 'utf8')
let css = []                                             // the head's own stylesheets: read from the index without a previous run's landing block (below)

/** The stylesheets a landing block needs, as hrefs: the lazy view's own (named after it by the build, assets/<View>-<hash>.css: none or two of
 *  them and the view is not found), and every other stylesheet of the build that holds scoped rules for a component the block carries (the
 *  build splits a shared component's styles into a chunk of its own, loaded with the view). The head's own stylesheets are not repeated. */
const sheetText = new Map()
function viewCss(view, body) {
  const dir = path.join(dist, 'assets')
  const sheets = existsSync(dir) ? readdirSync(dir).filter((f) => f.endsWith('.css')) : []
  const own = sheets.filter((f) => new RegExp(`^${view}-[A-Za-z0-9_-]+\\.css$`).test(f))
  if (own.length !== 1) return []
  const ids = [...new Set([...body.matchAll(/data-v-([a-f0-9]{8})/g)].map((m) => m[1]))]
  const shared = sheets.filter((f) => {
    if (f === own[0] || css.includes(`/assets/${f}`)) return false
    if (!sheetText.has(f)) sheetText.set(f, readFileSync(path.join(dir, f), 'utf8'))
    const text = sheetText.get(f)
    return ids.some((id) => text.includes(`[data-v-${id}]`))
  }).sort()
  return [...shared, own[0]].map((f) => `/assets/${f}`)
}

function writeAtomic(file, text) {
  mkdirSync(path.dirname(file), { recursive: true, mode: 0o755 })
  chmodSync(path.dirname(file), 0o755)
  const tmp = `${file}.tmp-${process.pid}`
  writeFileSync(tmp, text, { mode: 0o644 })
  chmodSync(tmp, 0o644)                                  // this box's umask (027) would leave the web server unable to read it
  renameSync(tmp, file)
}

const say = console.log
const failures = []
let written = 0
await withDom(async () => {
  console.log = () => {}; console.info = () => {}; console.warn = () => {}; console.error = () => {}    // the views' own chatter
  const { load, close } = await loadApp()
  try {
    ;(await load('/src/staticPages/noNetwork.ts')).installNoNetwork(globalThis)
    const legal = await load('/src/services/legal/config.ts')
    if (legalConfig) legal.seedLegalConfig(legalConfig)     // V0670 70-D4: the provider's details, as the registry states them
    const { renderPage, renderStoryLanding } = await load('/src/staticPages/render.ts')
    const { PAGES, STORY_LANDING, liveLink, plainPath } = await load('/src/staticPages/pages.ts')
    const { pageDocument, injectLanding, landingBlock, stripLanding, pageText, pageGate } = await load('/src/staticPages/document.ts')
    css = [...stripLanding(indexHtml).matchAll(/<link\b[^>]*rel="stylesheet"[^>]*href="([^"]+)"[^>]*>/g)].map((m) => m[1])
    const done = []
    let story = null
    for (const page of PAGES) {
      if (only && !only.has(page.route)) continue
      for (const inst of page.instances) {
        const r = await renderPage(page.route, inst.params)
        const text = pageText(r.body)
        const why = pageGate(text, inst)
        if (text.includes(legal.UNRESOLVED)) {
          // V0670 70-D4: never a page that says the provider's details are unavailable while the registry states them
          why.push(`shows "${legal.UNRESOLVED}": the provider's details did not reach it (pass --legal-config <file>, the registry's GET /api/v1/legal/config)`)
        }
        if (why.length) failures.push(`${plainPath(page.route, inst.params)}: ${why.join('; ')}`)
        done.push({ path: plainPath(page.route, inst.params), live: liveLink(page.route, inst.params), title: r.title,
          description: r.description, body: r.body, chars: text.length })
      }
    }
    // V0685 85-LC3: the story landing page, whenever the landing page is among the routes: its own render, its own gate, its own stylesheet
    if (done.some((d) => d.path === '/')) {
      const r = await renderStoryLanding()
      const text = pageText(r.body)
      const why = pageGate(text, STORY_LANDING)
      const sheets = viewCss('LandingStory', r.body)
      if (!sheets.length) why.push('no single assets/LandingStory-<hash>.css in the build: the story page would reach a reader without its styles')
      if (why.length) failures.push(`/ (the story landing page): ${why.join('; ')}`)
      else story = { body: r.body, css: sheets, chars: text.length }
    }
    if (failures.length) return
    const nav = done.filter((d) => d.path !== '/').map((d) => ({ path: d.path, title: d.title }))
    for (const d of done) {
      if (d.path === '/') {
        writeAtomic(indexPath, injectLanding(indexHtml, landingBlock('classic', d.body, viewCss('LandingPage', d.body))))
        if (story) writeAtomic(path.join(dist, 'index.story.html'), injectLanding(indexHtml, landingBlock('story', story.body, story.css)))
      } else writeAtomic(path.join(out, d.path, 'index.html'),
        pageDocument({ path: d.path, live: d.live, title: d.title, description: d.description, body: d.body, css, nav }))
      written++
    }
    writeAtomic(path.join(out, 'static-pages.json'), JSON.stringify(done.map(({ body, ...m }) => m), null, 1) + '\n')
  } finally { await close() }
})
console.log = say
if (failures.length) {
  say(`static pages REFUSED: ${failures.length} page(s) lost their text, nothing written:`)
  for (const f of failures) say(`  ${f}`)
  process.exit(1)
}
say(`static pages: ${written} written (${only ? 'only ' + [...only].join(',') : 'all'}), the manifest at ${path.join(out, 'static-pages.json')}`)
process.exit(0)
