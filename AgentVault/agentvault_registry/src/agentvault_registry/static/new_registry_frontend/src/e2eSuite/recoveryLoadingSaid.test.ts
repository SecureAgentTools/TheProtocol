/**
 * 90-MV (RELEASE_CARRY_V0691, point 2): the recovery sweep waits until a page no longer says it is loading before it compares
 * the page with itself (e2e/suite/support/loadingSaid.ts). The pipelines page's cells say only a lone "…" while they load
 * (views/CICDList.vue, `v-if="a.loading"`), which none of the sentences matched, so that page was compared half loaded.
 *
 * Pinned: the lone "…" (and "...") the page draws counts as loading, read from the page's own source; the sentences found
 * before still count; a loaded value, an empty mark and a shortened name that ends in "…" do not; the sweep uses this rule
 * and keeps no copy of its own.
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { LOADING_SAID, saysLoading } from '../../e2e/suite/support/loadingSaid'

const read = (rel: string) => fs.readFileSync(path.resolve(__dirname, rel), 'utf8')

describe('what counts as a page still loading', () => {
  it("the pipelines page's loading mark, as its source draws it, counts as loading", () => {
    const src = read('../views/CICDList.vue')
    const marks = [...src.matchAll(/<span v-if="a\.loading"[^>]*>([^<]*)<\/span>/g)].map((m) => m[1].replace(/\s+/g, ' ').trim())
    expect(marks.length).toBeGreaterThan(0)
    for (const mark of marks) expect(saysLoading(mark), `"${mark}"`).toBe(true)
  })

  it('a lone ellipsis counts, in either spelling', () => {
    expect(saysLoading('…')).toBe(true)
    expect(saysLoading('...')).toBe(true)
  })

  it('the sentences found before still count', () => {
    for (const t of ['Loading…', 'Loading pipelines...', 'Reading the ledger', 'Waiting for the store to answer.', 'CONNECTING…', 'connecting...']) {
      expect(saysLoading(t), t).toBe(true)
    }
  })

  it('a loaded value, an empty mark and a shortened name do not count', () => {
    for (const t of ['\u2014', '0', 'No pipelines yet', 'did:theprotocol:sbx-alpha:ab12…', '….', '… …', '2 …', 'Loaded.']) {
      expect(saysLoading(t), t).toBe(false)
    }
  })
})

describe('the sweep reads this rule', () => {
  it('recovery.spec.ts takes LOADING_SAID from the support module and defines no copy', () => {
    const sweep = read('../../e2e/suite/sweeps/recovery.spec.ts')
    expect(sweep).toContain("import { LOADING_SAID } from '../support/loadingSaid'")
    expect(sweep).not.toMatch(/const LOADING_SAID\b/)
    expect(sweep).toContain('[LOADING_SAID, OWNED_ELSEWHERE]')
  })

  it('the rule is the same string the page check builds its expression from', () => {
    expect(new RegExp(LOADING_SAID, 'i').test('…')).toBe(saysLoading('…'))
  })
})
