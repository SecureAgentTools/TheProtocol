// V0677 77-KC: no registry card version is written into the console: every title, chip and hint reads the card's own
// registry_card_version (DESIGN_2026-11-25_REGISTRY_CARD.md, What it must never do, 3). Comments are left out: they may
// name the version a change was made for. Blog posts are dated writing, not the console's statement about a card.
import { describe, it, expect } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve, relative } from 'node:path'

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')
// V0677 77-KA: AgentWorld's hover and panel are the shared ones now; nothing is left out.
const LATER: string[] = []
const SKIP = [/\.test\.ts$/, /^views\/BlogView\.vue$/, /\/__fixtures__\//, /^i18n\/locales\//]

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = resolve(dir, n)
    return statSync(p).isDirectory() ? files(p) : (/\.(vue|ts)$/.test(n) ? [p] : [])
  })
}

function code(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/<!--[\s\S]*?-->/g, '').replace(/^\s*\/\/.*$/gm, '').replace(/\s\/\/ .*$/gm, '')
}

// a card version on a line that speaks of a card (A2A's own protocol versions are not a card's)
const WRITTEN = /v0\.[3-9](?:\.\d)?\b/
const ABOUT_A_CARD = /card|\bRC\b/i

export function writtenVersions(text: string): string[] {
  return code(text).split('\n').filter(l => WRITTEN.test(l) && ABOUT_A_CARD.test(l) && !/A2A/.test(l)).map(l => l.trim())
}

describe('no card version is written into the console', () => {
  it('its sources', () => {
    const hits: string[] = []
    for (const f of files(SRC)) {
      const rel = relative(SRC, f)
      if (SKIP.some(r => r.test(rel)) || LATER.includes(rel)) continue
      for (const l of writtenVersions(readFileSync(f, 'utf8'))) hits.push(`${rel}: ${l.slice(0, 120)}`)
    }
    expect(hits).toEqual([])
  })
  it('its nine bundles', () => {
    const hits: string[] = []
    for (const loc of ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']) {
      const walk = (o: unknown, p: string): void => {
        if (o && typeof o === 'object') for (const [k, v] of Object.entries(o)) walk(v, p ? `${p}.${k}` : k)
        else if (typeof o === 'string' && WRITTEN.test(o) && (ABOUT_A_CARD.test(o) || /karte|carte|tarjeta|cartão|карточ|カード|카드|卡/i.test(o))) hits.push(`${loc} ${p}: ${o}`)
      }
      walk(JSON.parse(readFileSync(resolve(SRC, 'i18n', 'locales', `${loc}.json`), 'utf8')), '')
    }
    expect(hits).toEqual([])
  })
  it('the rule catches a written version and passes a comment or an A2A version (control)', () => {
    expect(writtenVersions(`<div class="x">Registry Card v0.3</div>`)).toHaveLength(1)
    expect(writtenVersions(`{{ r.cardSignatureVerified ? 'SIGNED' : 'UNSIGNED' }} v0.4`)).toHaveLength(1)
    expect(writtenVersions(`// Registry Card v0.3 slice\n<!-- card v0.5 -->`)).toHaveLength(0)
    expect(writtenVersions(`const a = 'A2A card v0.3 compat'`)).toHaveLength(0)
  })
})
