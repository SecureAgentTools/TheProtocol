import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { parseWhatsNew } from './whatsNew'

/**
 * V0685 85-LA7: the release notes chapter that "What's new" reads is current at the release on production.
 * One section per release from the newest down to V0670, newest first, each with an italic line and member lines;
 * no em dash; every migration head a section names is a real migration; the newest section feeds the landing.
 *
 * V0687 87-RN: which release that is comes from the image's own version (core/registry_identity.py, BUNDLED_IMAGE_TAG), never from a
 * list kept here. A version that is raised without its section fails, and so does a number that is missing between two releases when no
 * newer section says where it went.
 */

const SRC = path.resolve(__dirname, '..', '..')
const REPO = path.resolve(SRC, '..', '..', '..', '..', '..', '..')
const CHAPTER = fs.readFileSync(path.join(SRC, 'assets', 'docs', 'oracle', '38_release_notes.md'), 'utf8')
const IDENTITY = fs.readFileSync(path.resolve(SRC, '..', '..', '..', 'core', 'registry_identity.py'), 'utf8')
/** the notes name every release from here on; the chapter's older part is kept as it was written */
const OLDEST = 670

interface Section { n: number; opening: string; body: string }

const named = (n: number): string => `V${String(n).padStart(4, '0')}`

/** The chapter's sections in the order they stand: the release's number, its first line and its text. */
function sections(md: string): Section[] {
  const out: Section[] = []
  const parts = md.split(/^## V(\d{4,6})\s*$/m)
  for (let i = 1; i < parts.length; i += 2) {
    const body = parts[i + 1]!
    out.push({ n: Number(parts[i]), opening: body.split('\n').find((l) => l.trim() !== '') ?? '', body })
  }
  return out
}

/** The release the image carries: the trailing V<number> of its tag, as the registry's own parsers read it. */
function imageRelease(py: string): number {
  const m = /^BUNDLED_IMAGE_TAG\s*=\s*["'][^"'\n]*V(\d{3,6})["']/m.exec(py)
  if (!m) throw new Error('core/registry_identity.py states no BUNDLED_IMAGE_TAG that ends in V<number>')
  return Number(m[1])
}

/** What the chapter lacks for an image of release `image`, in words; nothing when it lacks nothing. */
function lacks(md: string, image: number): string[] {
  const all = sections(md)
  const have = new Set(all.map((s) => s.n))
  const newest = all[0]?.n ?? 0
  const out: string[] = []
  if (!have.has(image)) out.push(`no section for ${named(image)}, the release the image carries`)
  if (newest < image) out.push(`the newest section, ${named(newest)}, is older than the image's ${named(image)}`)
  for (let i = 1; i < all.length; i++) {
    if (all[i]!.n >= all[i - 1]!.n) out.push(`${named(all[i]!.n)} stands below ${named(all[i - 1]!.n)}`)
  }
  for (let n = newest - 1; n >= OLDEST; n--) {
    if (have.has(n) || all.some((s) => s.n > n && s.opening.includes(named(n)))) continue
    out.push(`${named(n)} is missing, and no newer section's first line says where it went`)
  }
  return out
}

const IMAGE = imageRelease(IDENTITY)
const ALL = sections(CHAPTER)
const RECENT = ALL.filter((s) => s.n >= OLDEST)
const NEWEST = ALL[0]!.n

/** The chapter without the section of one release. */
const without = (n: number): string => {
  const s = ALL.find((x) => x.n === n)!
  return CHAPTER.replace(`## ${named(n)}\n${s.body}`, '')
}

describe('87-RN: the release notes name the release the image carries', () => {
  it('has its section, newest first, and no number down to V0670 is missing without a word', () => {
    expect(lacks(CHAPTER, IMAGE)).toEqual([])
  })

  it('fails for a version that was raised without its section', () => {
    expect(lacks(CHAPTER, NEWEST + 1)).toEqual([
      `no section for ${named(NEWEST + 1)}, the release the image carries`,
      `the newest section, ${named(NEWEST)}, is older than the image's ${named(NEWEST + 1)}`,
    ])
  })

  it('fails when the newest section is gone, and passes for an image that the notes are ahead of', () => {
    const cut = without(NEWEST)
    expect(sections(cut).map((s) => s.n)).toEqual(ALL.slice(1).map((s) => s.n))
    expect(lacks(cut, NEWEST)[0]).toBe(`no section for ${named(NEWEST)}, the release the image carries`)
    expect(lacks(CHAPTER, ALL[1]!.n)).toEqual([])
  })

  it('fails for a number missing in between, unless a newer section says where it went', () => {
    expect(lacks(without(675), NEWEST)).toEqual([`V0675 is missing, and no newer section's first line says where it went`])
    // V0677's first line says that it carries V0676's changes
    expect(sections(without(676)).some((s) => s.n === 676)).toBe(false)
    expect(lacks(without(676), NEWEST)).toEqual([])
  })

  it('reads a made-up chapter the same way', () => {
    const md = (...ns: Array<[number, string]>): string => ns.map(([n, line]) => `## ${named(n)}\n\n*${line}*\n`).join('\n')
    const floor = Array.from({ length: 3 }, (_, i): [number, string] => [672 - i, 'a day'])
    expect(lacks(md([673, 'a day'], ...floor), 673)).toEqual([])
    expect(lacks(md([674, 'a day'], ...floor), 674)).toEqual([`V0673 is missing, and no newer section's first line says where it went`])
    expect(lacks(md([674, "a day, carrying V0673's changes"], ...floor), 674)).toEqual([])
    expect(lacks(md(...floor, [673, 'a day']), 673)).toEqual([
      `the newest section, V0672, is older than the image's V0673`,
      'V0673 stands below V0670',
    ])
    expect(lacks('# Release Notes\n', 673)[0]).toBe('no section for V0673, the release the image carries')
  })

  it("reads the image's number from its tag, and stops when there is none", () => {
    expect(imageRelease('BUNDLED_IMAGE_TAG = "TheProtocolReleaseV0687"\n')).toBe(687)
    expect(imageRelease("x = 1\nBUNDLED_IMAGE_TAG = 'SomeOtherNameV1000'\n")).toBe(1000)
    expect(() => imageRelease('# BUNDLED_IMAGE_TAG = "TheProtocolReleaseV0687"\n')).toThrow(/states no BUNDLED_IMAGE_TAG/)
    expect(() => imageRelease('BUNDLED_IMAGE_TAG = "latest"\n')).toThrow(/states no BUNDLED_IMAGE_TAG/)
  })
})

describe('85-LA7: each section of the release notes from V0670 on', () => {
  it('opens with an italic line and has at least two member lines', () => {
    expect(RECENT.length).toBeGreaterThanOrEqual(17)
    for (const s of RECENT) {
      expect(s.opening, named(s.n)).toMatch(/^\*[^*].*\*$/)
      const members = s.body.split('**For members**')[1]?.split(/\n\*\*(?:For|Changes for) /)[0] ?? ''
      expect((members.match(/^- \*\*/gm) ?? []).length, `${named(s.n)} member lines`).toBeGreaterThanOrEqual(2)
    }
  })

  it('names a date or says where the release went (V0676 rode inside V0677)', () => {
    for (const s of RECENT) expect(s.opening, named(s.n)).toMatch(/20\d\d-\d\d-\d\d|inside V\d{4}/)
  })

  it('has no em dash', () => {
    expect(RECENT.filter((s) => s.body.includes('—')).map((s) => named(s.n))).toEqual([])
  })

  it('names only migrations that are in the tree, the registry\'s or the ledger\'s', () => {
    const heads = (...at: string[]): string[] => fs.readdirSync(path.join(REPO, ...at)).map((f) => f.replace(/\.py$/, ''))
    const have = new Set([...heads('agentvault_registry', 'alembic', 'versions'), ...heads('agentvault_teg_layer_mvp', 'alembic', 'versions')])
    const says = new Set<string>()
    for (const s of RECENT) for (const m of s.body.matchAll(/`(0\d{3}_[a-z0-9_]+)`/g)) says.add(m[1]!)
    expect(says.size).toBeGreaterThanOrEqual(17)
    expect([...says].filter((n) => !have.has(n))).toEqual([])
  })

  it('names no value word in a member line (the landing reads them)', () => {
    const VALUE = /\b(?:un)?stak(?:e|ed|es|er|ers|ing)?\b|\btokens?\b|\byield|\bearn|\bbank|\bfloats?\b|\bprofit|\binvest|\binterest\b|\bdividend|\breward|\bapy\b|\breturns?\b/i
    for (const s of RECENT) {
      const members = s.body.split('**For members**')[1]?.split(/\n\*\*(?:For|Changes for) /)[0] ?? ''
      expect(members.split('\n').filter((l) => VALUE.test(l)), named(s.n)).toEqual([])
    }
  })
})

describe('85-LA7: what the landing reads from the newest section', () => {
  it('is the newest release with four lines, each a sentence that fits a card', () => {
    const w = parseWhatsNew(CHAPTER)
    expect(w.version).toBe(named(NEWEST))
    expect(w.items).toHaveLength(4)
    for (const it of w.items) {
      expect(it.title.length, it.title).toBeLessThan(70)
      expect(it.line.length, it.line).toBeLessThan(170)
      expect(it.line).toMatch(/[.!?]$/)
    }
  })
})
