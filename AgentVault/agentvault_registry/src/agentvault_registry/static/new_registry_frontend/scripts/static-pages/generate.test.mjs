/**
 * V0667 static pages (order gwo_a9f121caa4138ec9b369814c): the release step itself, run as a release runs it, on a fixture build, for two of
 * the routes (the whole table is src/staticPages/render.test.ts's). It writes each page at its plain path with mode 644 in a 755 folder (this
 * box's umask would leave nginx unable to read them), the manifest the sitemap reads, and leaves the build's index.html alone when the landing
 * page is not among the routes; a static page carries no script.
 */
import { describe, expect, it } from 'vitest'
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
