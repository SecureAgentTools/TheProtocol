/**
 * V0667 static pages (order gwo_a9f121caa4138ec9b369814c): the release step itself, run as a release runs it, on a fixture build, for two of
 * the routes (the whole table is src/staticPages/render.test.ts's). It writes each page at its plain path with mode 644 in a 755 folder (this
 * box's umask would leave nginx unable to read them), the manifest the sitemap reads, and leaves the build's index.html alone when the landing
 * page is not among the routes; a static page carries no script.
 */
import { describe, expect, it } from 'vitest'
import { createHash } from 'node:crypto'
import { mkdtempSync, mkdirSync, readFileSync, statSync, writeFileSync, existsSync, rmSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import os from 'node:os'
import path from 'node:path'

const GEN = path.resolve(__dirname, 'generate.mjs')
const INDEX = '<!DOCTYPE html><html><head><title>TheProtocol</title><link rel="stylesheet" href="/assets/index-abc.css"></head><body><div id="app"></div></body></html>'

describe('the static pages release step', () => {
  it('writes the pages it was asked for at their plain paths, readable by the web server, and their manifest', () => {
    const tmp = mkdtempSync(path.join(os.tmpdir(), 'static-pages-'))
    try {
      mkdirSync(path.join(tmp, 'dist'))
      writeFileSync(path.join(tmp, 'dist', 'index.html'), INDEX)
      const r = spawnSync(process.execPath, [GEN, '--dist', path.join(tmp, 'dist'), '--out', path.join(tmp, 'out'), '--only', '/compliance,/contact'],
        { encoding: 'utf8', timeout: 240000 })
      expect(r.status, r.stdout + r.stderr).toBe(0)
      for (const p of ['compliance', 'contact']) {
        const file = path.join(tmp, 'out', p, 'index.html')
        expect(statSync(file).mode & 0o777).toBe(0o644)
        expect(statSync(path.dirname(file)).mode & 0o777).toBe(0o755)
        const page = readFileSync(file, 'utf8')
        expect(page).toContain(`<link rel="canonical" href="https://theprotocol.cloud/${p}/">`)
        expect(page).toContain('<link rel="stylesheet" href="/assets/index-abc.css">')
        expect(page).not.toMatch(/<script/i)
      }
      const manifest = JSON.parse(readFileSync(path.join(tmp, 'out', 'static-pages.json'), 'utf8'))
      expect(manifest.map((m) => m.path).sort()).toEqual(['/compliance/', '/contact/'])
      expect(readFileSync(path.join(tmp, 'dist', 'index.html'), 'utf8')).toBe(INDEX)
      expect(existsSync(path.join(tmp, 'out', 'index.html'))).toBe(false)
      expect(existsSync(path.join(tmp, 'dist', 'index.story.html'))).toBe(false)     // V0685 85-LC3: the story index goes with the landing page
    } finally { rmSync(tmp, { recursive: true, force: true }) }
    }, 300000)

  // V0685 85-LC3: the STORY landing page is written beside the classic one (<dist>/index.story.html), each held back while a script runs, each
  // with the stylesheets of its own components, and both with the scoped-style ids the build's stylesheets select.
  const FE = path.resolve(__dirname, '..', '..')
  const scoped = (rel) => createHash('sha256').update(rel + readFileSync(path.join(FE, rel), 'utf8')).digest('hex').slice(0, 8)   // @vitejs/plugin-vue, production
  const unscoped = (rel) => createHash('sha256').update(rel).digest('hex').slice(0, 8)                                                // ... and development
  const STORY_VUE = 'src/views/landing/LandingStory.vue'
  const CLASSIC_VUE = 'src/views/LandingPage.vue'
  const MARK_VUE = 'src/components/ProtocolMark.vue'

  function landingRun(skip = [], extra = {}) {
    const tmp = mkdtempSync(path.join(os.tmpdir(), 'static-pages-landing-'))
    const dist = path.join(tmp, 'dist')
    mkdirSync(path.join(dist, 'assets'), { recursive: true })
    writeFileSync(path.join(dist, 'index.html'), INDEX)
    const sheets = {
      'LandingStory-fix1.css': `[data-v-${scoped(STORY_VUE)}]{display:block}`,
      'LandingPage-fix2.css': `[data-v-${scoped(CLASSIC_VUE)}]{display:block}`,
      'ProtocolMark-fix3.css': `[data-v-${scoped(MARK_VUE)}]{display:inline}`,
      'Unrelated-fix4.css': '[data-v-00000000]{color:red}',
      'index-abc.css': `[data-v-${scoped(STORY_VUE)}]{}[data-v-${scoped(MARK_VUE)}]{}`,       // the head's own stylesheet: linked by the head already
    }
    for (const [name, css] of Object.entries({ ...sheets, ...extra })) if (!skip.includes(name)) writeFileSync(path.join(dist, 'assets', name), css)
    const run = () => spawnSync(process.execPath, [GEN, '--dist', dist, '--out', path.join(tmp, 'out'), '--only', '/'], { encoding: 'utf8', timeout: 240000 })
    return { tmp, dist, run, r: run() }
  }
  const visibleText = (html) => html.replace(/<(script|style|noscript)[\s\S]*?<\/\1>/g, ' ').replace(/<!--[\s\S]*?-->/g, ' ').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

  it('writes the story index beside the classic one: each its own page, held back, with its own stylesheets and the production ids', () => {
    const { tmp, dist, r, run } = landingRun()
    try {
      expect(r.status, r.stdout + r.stderr).toBe(0)
      const classic = readFileSync(path.join(dist, 'index.html'), 'utf8')
      const story = readFileSync(path.join(dist, 'index.story.html'), 'utf8')
      expect(statSync(path.join(dist, 'index.story.html')).mode & 0o777).toBe(0o644)
      for (const page of [classic, story]) {
        expect(page).toContain('<link rel="stylesheet" href="/assets/index-abc.css">')       // the build's own head, kept
        expect(page).toContain('<title>TheProtocol</title>')
        expect(page.match(/<!--static-landing-end-->/g)).toHaveLength(1)
        expect(page.match(/data-static-landing=/g)).toHaveLength(1)
        expect(page).toContain('html[data-static-hold] [data-static-landing]{display:none}')
        expect(page).toContain('data-static-hold')
        expect(page).not.toContain('<canvas')
      }
      // the story page, and only the story page
      expect(story).toContain('<div data-static-landing="story">')
      const st = visibleText(story)
      expect(st).toContain('A person stays answerable')
      expect(st).toContain('The operating system for')
      expect(st).not.toContain('A five-pillar distributed system')
      expect(st).not.toMatch(/(?:^|\s)–(?:\s|$)/)                                  // no figure left as its placeholder
      expect(st).not.toContain('Reading the services')
      expect(st.length).toBeGreaterThan(3000)
      // the classic page, and only the classic page
      expect(classic).toContain('<div data-static-landing="classic">')
      const ct = visibleText(classic)
      expect(ct).toContain('A five-pillar distributed system')
      expect(ct).not.toContain('A person stays answerable')
      expect(ct.length).toBeGreaterThan(3000)
      // the stylesheets: the shared one first, the view's own last, the unrelated one never; a reader without scripts and the reveal load them
      expect(story).toContain('<noscript><link rel="stylesheet" href="/assets/ProtocolMark-fix3.css"><link rel="stylesheet" href="/assets/LandingStory-fix1.css"></noscript>')
      expect(story).toContain('c=["/assets/ProtocolMark-fix3.css","/assets/LandingStory-fix1.css"]')
      expect(story).not.toContain('Unrelated-fix4')
      expect(story.match(/index-abc\.css/g)).toHaveLength(1)                                 // only the head's own link: the block does not repeat it
      expect(story).not.toContain('LandingPage-fix2')
      expect(classic).toContain('/assets/LandingPage-fix2.css')
      expect(classic).not.toContain('LandingStory-fix1')
      // the scoped-style ids are the ones the build's stylesheets select (plugin-vue in production), never the development ones
      expect(story).toContain(`data-v-${scoped(STORY_VUE)}`)
      expect(story).not.toContain(`data-v-${unscoped(STORY_VUE)}`)
      expect(classic).toContain(`data-v-${scoped(CLASSIC_VUE)}`)
      expect(classic).not.toContain(`data-v-${unscoped(CLASSIC_VUE)}`)
      // a second run (the step runs again on a build that already has its blocks) replaces them, byte for byte but for the brand mark's gradient
      // id, which the component draws at random on every render
      const same = (html) => html.replace(/pmark-([a-z]+)-[a-z0-9]+/g, 'pmark-$1-ID')
      const r2 = run()
      expect(r2.status, r2.stdout + r2.stderr).toBe(0)
      expect(same(readFileSync(path.join(dist, 'index.html'), 'utf8'))).toBe(same(classic))
      expect(same(readFileSync(path.join(dist, 'index.story.html'), 'utf8'))).toBe(same(story))
    } finally { rmSync(tmp, { recursive: true, force: true }) }
  }, 600000)

  it('refuses a build whose story stylesheet is missing, and writes neither index', () => {
    const { tmp, dist, r } = landingRun(['LandingStory-fix1.css'])
    try {
      expect(r.status, r.stdout + r.stderr).toBe(1)
      expect(r.stdout).toContain('story landing page')
      expect(r.stdout).toContain('LandingStory')
      expect(readFileSync(path.join(dist, 'index.html'), 'utf8')).toBe(INDEX)
      expect(existsSync(path.join(dist, 'index.story.html'))).toBe(false)
    } finally { rmSync(tmp, { recursive: true, force: true }) }
  }, 300000)

  it('refuses a build with two stylesheets for the story page: it cannot tell which one the page takes', () => {
    const { tmp, dist, r } = landingRun([], { 'LandingStory-fix9.css': '[data-v-00000000]{}' })
    try {
      expect(r.status, r.stdout + r.stderr).toBe(1)
      expect(r.stdout).toContain('LandingStory')
      expect(existsSync(path.join(dist, 'index.story.html'))).toBe(false)
    } finally { rmSync(tmp, { recursive: true, force: true }) }
  }, 300000)

  it('still writes the classic page when only its own stylesheet is missing: the block ships without a stylesheet list', () => {
    const { tmp, dist, r } = landingRun(['LandingPage-fix2.css'])
    try {
      expect(r.status, r.stdout + r.stderr).toBe(0)
      const classic = readFileSync(path.join(dist, 'index.html'), 'utf8')
      expect(classic).toContain('<div data-static-landing="classic">')
      expect(classic).not.toContain('<noscript>')
      expect(existsSync(path.join(dist, 'index.story.html'))).toBe(true)
    } finally { rmSync(tmp, { recursive: true, force: true }) }
  }, 300000)

  // V0670 70-D4 (order gwo_34e19fe3): the pages are made with no network, so the legal pages never saw the provider's details and the
  // served imprint showed "[provider details unavailable]" where the provider and the person responsible belong. The step is handed the
  // registry's own answer (GET /api/v1/legal/config) and refuses to write a page that still shows the placeholder.
  const FACTS = {
    legal_name: 'Example Provider', legal_form: 'sole trader', trading_as: 'TheProtocol', street: 'Musterstrasse 1', postal_code: '10115',
    city: 'Berlin', country: 'Germany', country_code: 'DE', legal_email: 'legal@example.org', privacy_email: null, security_email: null,
    support_email: null, supervisory_authority: 'Example Authority', governing_law: 'German law', venue: 'Berlin', business_days: '14',
    vat_id: null, small_business: true, editorial_person: 'Example Person', address_line: 'Musterstrasse 1, 10115 Berlin, Germany',
    full_line: 'Example Provider, Musterstrasse 1, 10115 Berlin, Germany', address_block: 'Example Provider\nMusterstrasse 1\n10115 Berlin\nGermany',
  }
  const CONFIG = { mode: 'theprotocol', provider: FACTS, provider_identified: true, operator_links: null, tos_version: '2.5',
    documents_version: '2.6', effective: '2026-12-17', effective_label: '17 December 2026', published: '2026-11-17' }

  function legalRun(extra) {
    const tmp = mkdtempSync(path.join(os.tmpdir(), 'static-pages-legal-'))
    mkdirSync(path.join(tmp, 'dist'))
    writeFileSync(path.join(tmp, 'dist', 'index.html'), INDEX)
    const r = spawnSync(process.execPath, [GEN, '--dist', path.join(tmp, 'dist'), '--out', path.join(tmp, 'out'), '--only', '/legal/:page',
      ...extra(tmp)], { encoding: 'utf8', timeout: 240000 })
    return { tmp, r }
  }

  it('refuses the legal pages without the registry\'s legal config, naming the placeholder, and writes nothing', () => {
    const { tmp, r } = legalRun(() => [])
    try {
      expect(r.status, r.stdout + r.stderr).toBe(1)
      expect(r.stdout).toContain('/legal/imprint/')
      expect(r.stdout).toContain('[provider details unavailable]')
      expect(r.stdout).toContain('--legal-config')
      expect(existsSync(path.join(tmp, 'out', 'legal', 'imprint', 'index.html'))).toBe(false)
    } finally { rmSync(tmp, { recursive: true, force: true }) }
  }, 300000)

  it('writes the imprint with the provider\'s details from the registry\'s legal config, no placeholder', () => {
    const { tmp, r } = legalRun((dir) => {
      writeFileSync(path.join(dir, 'legal-config.json'), JSON.stringify(CONFIG))
      return ['--legal-config', path.join(dir, 'legal-config.json')]
    })
    try {
      expect(r.status, r.stdout + r.stderr).toBe(0)
      const page = readFileSync(path.join(tmp, 'out', 'legal', 'imprint', 'index.html'), 'utf8')
      expect(page).toContain('Example Provider')
      expect(page).toContain('Musterstrasse 1')
      expect(page).toContain('Example Person')
      expect(page).not.toContain('[provider details unavailable]')
    } finally { rmSync(tmp, { recursive: true, force: true }) }
  }, 300000)

  it('refuses a legal config that cannot be read', () => {
    const { tmp, r } = legalRun((dir) => {
      writeFileSync(path.join(dir, 'legal-config.json'), '{not json')
      return ['--legal-config', path.join(dir, 'legal-config.json')]
    })
    try {
      expect(r.status).toBe(2)
      expect(r.stdout + r.stderr).toContain('cannot be read as JSON')
    } finally { rmSync(tmp, { recursive: true, force: true }) }
  }, 300000)
})
