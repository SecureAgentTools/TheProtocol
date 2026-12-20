/**
 * V0687 87-WD point 2: every documentation chapter (the user pages, assets/docs/oracle, and the operator pages,
 * assets/docs/operator) is read for the critical wording BEFORE a release, with the console suite's own function.
 *
 * The suite reads each page of a running registry for the words of its wording rule (e2e/suite/support/wording.ts:
 * the words, the kept senses, the cues, the negation) and fails a row on a word in no kept sense. It found chapter 12 in
 * V0685 and chapter 15 in V0686 only in the last proof before the release. This test runs the SAME function
 * (criticalWording, imported, not copied) on the chapters as the console renders them, so the list has one source and
 * what the suite finds on a registry is unchanged: the function reads whatever document it is evaluated in, and the
 * page object below evaluates it in this test's own document.
 *
 * What is read: the chapter's body, rendered by the docs renderer with the options the two views pass (class prefix,
 * heading anchors), and in BOTH states a registry can be in: every switch said on (a frame that runs staking rewards,
 * the AGORA distributions and the euro purchase lane: sbx-alpha) and every switch said off (EU, ASIA, sbx-beta). A
 * part marked `<!-- on: ... -->` shows only in the first, an `off` part only in the second, so the two passes together
 * hold every part of every chapter. Not read here: the chrome the views add around a chapter (the menu, the notes of
 * the switches, the chapter title). A diagram is read as its source text without the lines that only style it
 * (`classDef`, `class`, `style`, `linkStyle`, `click`, comments): a style class's name is never drawn, and the page
 * draws every label, which the source holds.
 *
 * Elements here have no layout, so the suite's visibility test (a box with a width and a height) would hide
 * everything: the boxes are stubbed to one size. A part a page folds away (the suite sees none of it) is read here too.
 */
import { describe, it, expect, beforeAll, afterAll, afterEach, vi } from 'vitest'
import type { Page } from '@playwright/test'
import { criticalWording, liveHits, wordingProblem } from '../../../e2e/suite/support/wording'
import { renderDocsMarkdown, type DocsClassPrefix } from './useDocsMarkdown'
import { applySwitchBlocks, DOC_SWITCHES, type DocSwitch, type KnownSwitches } from './switchBlocks'

const ORACLE = import.meta.glob('@/assets/docs/oracle/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const OPERATOR = import.meta.glob('@/assets/docs/operator/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

/** the suite's own function evaluates in the document it is given: here, this test's */
const HERE = { evaluate: async (fn: (arg: unknown) => unknown, arg: unknown) => fn(arg) } as unknown as Page

const allSwitches = (on: boolean): KnownSwitches =>
  Object.fromEntries((Object.keys(DOC_SWITCHES) as DocSwitch[]).map((k) => [k, on])) as KnownSwitches
const STATES: [string, KnownSwitches][] = [['every switch on', allSwitches(true)], ['every switch off', allSwitches(false)]]

/** a page of one chapter, as a view renders it (class prefix and anchors as OracleView and OperatorDocsView pass them) */
function placeChapter(md: string, prefix: DocsClassPrefix, known: KnownSwitches): void {
  const gated = applySwitchBlocks(md, known)
  document.title = ''
  document.body.innerHTML = `<main class="${prefix}-content">${renderDocsMarkdown(gated.text, { classPrefix: prefix, headingAnchors: true })}</main>`
  for (const el of Array.from(document.querySelectorAll('.mermaid'))) {
    el.textContent = (el.textContent || '').split('\n').filter((l) => !/^\s*(?:classDef|class|style|linkStyle|click)\s|^\s*%%/.test(l)).join('\n')
  }
}

/** a chapter's words the suite would fail a row on, as its own problem line says them ('' when there is none) */
async function liveWordingOf(md: string, prefix: DocsClassPrefix, route: string): Promise<string[]> {
  const found: string[] = []
  for (const [state, known] of STATES) {
    placeChapter(md, prefix, known)
    const live = liveHits(await criticalWording(HERE, route))
    if (live.length) found.push(`${state}: ${wordingProblem(live, 20)}`)
  }
  return found
}

beforeAll(() => {
  const box = { x: 0, y: 0, top: 0, left: 0, right: 200, bottom: 20, width: 200, height: 20, toJSON: () => ({}) } as DOMRect
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(box)
})
afterEach(() => { document.body.innerHTML = '' })
afterAll(() => { vi.restoreAllMocks() })

const nameOf = (path: string) => path.replace(/^.*\/assets\/docs\//, '')

describe('the suite\'s wording function, run on a rendered chapter, reads and judges as it does on a registry', () => {
  it('finds the words it is for, in prose and in a code comment, and not in a name', async () => {
    placeChapter(
      'Agents earn tokens for each task, and the staking pool pays a reward.\n\n'
      + '```bash\n# staking is off here\ncurl -X POST /api/v1/staking/stake\n```\n\nThe permission `staking.manage` is a name.',
      'orc', allSwitches(false))
    const hits = await criticalWording(HERE, '/docs/99')
    const words = hits.map((h) => h.word.toLowerCase())
    for (const w of ['earn', 'tokens', 'staking', 'reward']) expect(words, w).toContain(w)
    expect(hits.some((h) => h.where === 'code comment' && /staking/i.test(h.word)), 'the code comment is prose').toBe(true)
    expect(hits.filter((h) => /staking\.manage|\/staking\/stake/.test(h.text) && !h.kept), 'a name is never a hit').toEqual([])
    expect(liveHits(hits).length).toBeGreaterThan(0)
  })

  it('returns a word in a kept sense with its sense, and a row does not fail on it', async () => {
    placeChapter('Zero revenue share. These are not investments. The bearer tokens stay in the vault.', 'orc', allSwitches(false))
    const hits = await criticalWording(HERE, '/docs/99')
    expect(hits.length, 'the words are read').toBeGreaterThan(0)
    expect(hits.every((h) => !!h.kept), JSON.stringify(hits)).toBe(true)
    expect(liveHits(hits)).toEqual([])
  })

  it('reads the two sentences chapter 15 of the operator pages used to say, as live hits', async () => {
    placeChapter('The two shares limit only what this frame takes from the partner frame\'s reserve. '
      + 'Here the page also works out the two parts from this frame\'s own shares: the part for promised work is the cap.', 'opd', allSwitches(false))
    const live = liveHits(await criticalWording(HERE, '/operator-docs/15'))
    expect(live.map((h) => h.word.toLowerCase())).toEqual(['shares', 'shares'])
  })

  it('reads the labels of a diagram and not the names of its style classes', async () => {
    placeChapter('```mermaid\nflowchart LR\n  A["Staking pool"]:::unstaked --> B["Closed"]\n  classDef unstaked fill:#2a230e\n  %% a staking comment\n```', 'orc', allSwitches(false))
    const words = (await criticalWording(HERE, '/docs/99')).map((h) => h.word.toLowerCase())
    expect(words, 'the drawn label is read').toContain('staking')
    expect(words, 'a style class name is not drawn').not.toContain('unstaked')
    expect(words.filter((w) => w === 'staking'), 'nor a comment line').toHaveLength(1)
  })

  it('reads a page of the right size: a chapter placed in the document is read, not an empty body', async () => {
    placeChapter('# A heading\n\nSome words about **tokens** and a list:\n\n- one\n- two', 'orc', allSwitches(false))
    expect(document.body.textContent).toContain('Some words about')
    expect((await criticalWording(HERE, '/docs/99')).some((h) => /^tokens$/i.test(h.word))).toBe(true)
  })

  it('shows a part marked `on` only with its switch on, and an `off` part only with it off (the two passes hold every part)', () => {
    const md = 'before\n\n<!-- on: staking_rewards -->\nONLY-WHEN-ON\n<!-- /on -->\n\n<!-- off: staking_rewards -->\nONLY-WHEN-OFF\n<!-- /off -->\n\nafter'
    placeChapter(md, 'orc', allSwitches(true))
    expect(document.body.textContent).toContain('ONLY-WHEN-ON')
    expect(document.body.textContent).not.toContain('ONLY-WHEN-OFF')
    placeChapter(md, 'orc', allSwitches(false))
    expect(document.body.textContent).toContain('ONLY-WHEN-OFF')
    expect(document.body.textContent).not.toContain('ONLY-WHEN-ON')
  })
})

describe('the documentation chapters', () => {
  it('are all read (the scan is not over an empty set)', () => {
    expect(Object.keys(ORACLE).length).toBeGreaterThan(45)
    expect(Object.keys(OPERATOR).length).toBeGreaterThan(20)
    expect(Object.keys(ORACLE).some((n) => n.endsWith('/oracle/12_mcp.md'))).toBe(true)
    expect(Object.keys(OPERATOR).some((n) => n.endsWith('/operator/15_frame_federation.md'))).toBe(true)
  })

  it('operator chapter 15 says percentages where it means percentages', () => {
    const ch15 = Object.entries(OPERATOR).find(([n]) => n.endsWith('/operator/15_frame_federation.md'))?.[1] ?? ''
    expect(ch15).toContain('The two percentages limit only what this frame takes')
    expect(ch15).toContain("from this frame's own percentages: the part for promised work")
    expect(ch15).toContain('`TREATY_WORK_CAP_SHARE`')   // the setting names stay as they are
    expect(ch15).toContain('`TREATY_A2A_CAP_SHARE`')
  })

  describe.each([
    ['user pages', ORACLE, 'orc', '/docs/'],
    ['operator pages', OPERATOR, 'opd', '/operator-docs/'],
  ] as const)('the %s', (_label, chapters, prefix, route) => {
    it.each(Object.entries(chapters).sort(([a], [b]) => a.localeCompare(b)))('%s has no critical word in no kept sense', async (path, md) => {
      const found = await liveWordingOf(md, prefix, route + (/\/(\d+)_/.exec(path)?.[1] ?? ''))
      expect(found, nameOf(path)).toEqual([])
    }, 60_000)
  })
})
