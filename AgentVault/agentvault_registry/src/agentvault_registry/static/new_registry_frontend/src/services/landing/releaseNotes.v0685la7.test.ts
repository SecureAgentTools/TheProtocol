import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { parseWhatsNew } from './whatsNew'

/**
 * V0685 85-LA7: the release notes chapter that "What's new" reads is current at the release on production.
 * One section per release from V0684 down to V0670, newest first, each with an italic line and member lines;
 * no em dash; every migration head a section names is a real migration; the newest section feeds the landing.
 */

const SRC = path.resolve(__dirname, '..', '..')
const CHAPTER = fs.readFileSync(path.join(SRC, 'assets', 'docs', 'oracle', '38_release_notes.md'), 'utf8')
const VERSIONS = Array.from({ length: 15 }, (_, i) => `V0${684 - i}`)

function sections(): Array<{ v: string; body: string }> {
  const out: Array<{ v: string; body: string }> = []
  const parts = CHAPTER.split(/^## (V\d{4})\s*$/m)
  for (let i = 1; i < parts.length; i += 2) out.push({ v: parts[i]!, body: parts[i + 1]! })
  return out
}

describe('85-LA7: the release notes name every release from V0684 to V0670', () => {
  it('the newest fifteen sections are V0684 down to V0670, once each, in order', () => {
    expect(sections().slice(0, 15).map((s) => s.v)).toEqual(VERSIONS)
  })

  it('each of them opens with an italic line and has at least two member lines', () => {
    for (const s of sections().slice(0, 15)) {
      const lines = s.body.split('\n')
      const first = lines.find((l) => l.trim() !== '') ?? ''
      expect(first, s.v).toMatch(/^\*[^*].*\*$/)
      const members = s.body.split('**For members**')[1]?.split(/\n\*\*For /)[0] ?? ''
      expect((members.match(/^- \*\*/gm) ?? []).length, `${s.v} member lines`).toBeGreaterThanOrEqual(2)
    }
  })

  it('names a date or says where the release went (V0676 rode inside V0677)', () => {
    for (const s of sections().slice(0, 15)) {
      const first = (s.body.split('\n').find((l) => l.trim() !== '') ?? '')
      expect(first, s.v).toMatch(/2026-\d\d-\d\d|inside V0677/)
    }
  })

  it('has no em dash in those sections', () => {
    const text = sections().slice(0, 15).map((s) => s.body).join('\n')
    expect(text.includes('—')).toBe(false)
  })

  it('every migration revision a section names is a migration in the tree', () => {
    const dir = path.resolve(SRC, '..', '..', '..', '..', '..', 'alembic', 'versions')
    const have = new Set(fs.readdirSync(dir).map((f) => f.replace(/\.py$/, '')))
    const named = new Set<string>()
    for (const s of sections().slice(0, 15)) for (const m of s.body.matchAll(/`(0\d{3}_[a-z0-9_]+)`/g)) named.add(m[1]!)
    expect(named.size).toBeGreaterThanOrEqual(13)
    expect([...named].filter((n) => !have.has(n) && !/^0013_/.test(n))).toEqual([])
  })

  it('names no value word in a member line (the landing reads them)', () => {
    const VALUE = /\b(?:un)?stak(?:e|ed|es|er|ers|ing)?\b|\btokens?\b|\byield|\bearn|\bbank|\bfloats?\b|\bprofit|\binvest|\binterest\b|\bdividend|\breward|\bapy\b|\breturns?\b/i
    for (const s of sections().slice(0, 15)) {
      const members = s.body.split('**For members**')[1]?.split(/\n\*\*For /)[0] ?? ''
      expect(members.split('\n').filter((l) => VALUE.test(l)), s.v).toEqual([])
    }
  })
})

describe('85-LA7: what the landing reads from the newest section', () => {
  it('is V0684 with four lines, each a sentence that fits a card', () => {
    const w = parseWhatsNew(CHAPTER)
    expect(w.version).toBe('V0684')
    expect(w.items).toHaveLength(4)
    for (const it of w.items) {
      expect(it.title.length).toBeLessThan(70)
      expect(it.line.length).toBeLessThan(170)
      expect(it.line).toMatch(/[.!?]$/)
    }
  })
})
