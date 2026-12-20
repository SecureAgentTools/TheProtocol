/**
 * V0687 87-SM point 1: no documentation chapter says "tokens" for sign-in credentials in a way the public wording
 * test (e2e/suite/lifecycles/51-public-wording.spec.ts) reads as units.
 *
 * The console suite on the V0686 sandboxes failed that test on one sentence of chapter 12 (MCP), "the key, the agent's
 * secret and its tokens are never written", once in each of its two passes (English and German: the chapters are the
 * same text in both). The rule is `tokens-as-units`: plural "tokens" counts as units unless a credential word comes
 * before it (bearer, session, api, ...). The suite finds it only on a sandbox, after the build; this reads the same
 * chapters offline with the same rule, taken from the spec's own source so that the two cannot drift apart.
 */
import { describe, it, expect } from 'vitest'
import chapter12 from '@/assets/docs/oracle/12_mcp.md?raw'
import wordingSpec from '../../../e2e/suite/lifecycles/51-public-wording.spec.ts?raw'

const CHAPTERS = import.meta.glob('@/assets/docs/**/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

/** the rule's regular expression, read from the spec's source line (`id: 'tokens-as-units', re: /.../gi`) */
function ruleFromSpec(): RegExp {
  const m = /id: 'tokens-as-units', re: (\/.+\/[a-z]*) \}/.exec(wordingSpec)
  if (!m) throw new Error("the spec no longer holds a 'tokens-as-units' rule on one line: read it again")
  const i = m[1].lastIndexOf('/')
  return new RegExp(m[1].slice(1, i), m[1].slice(i + 1))
}

/** the spec's own exemption (codeName): the word a hit sits in is a dotted or slashed identifier, a name and not prose */
function isCodeName(line: string, at: number, phrase: string): boolean {
  let a = at
  let b = at + phrase.length
  while (a > 0 && !/\s/.test(line[a - 1])) a--
  while (b < line.length && !/\s/.test(line[b])) b++
  const word = line.slice(a, b).replace(/^[("'`[{]+/, '').replace(/[,;:!?)\]}"'`]+$/, '').replace(/\.+$/, '')
  return word !== phrase && /[./_]/.test(word)
}

function hits(text: string): string[] {
  const rule = ruleFromSpec()
  const out: string[] = []
  text.split('\n').forEach((line, i) => {
    for (const m of line.matchAll(rule)) {
      if (!isCodeName(line, m.index ?? 0, m[0])) out.push(`line ${i + 1}: ${JSON.stringify(m[0])} in: ${line.slice(Math.max(0, (m.index ?? 0) - 60), (m.index ?? 0) + m[0].length + 40)}`)
    }
  })
  return out
}

describe('the rule the public wording test applies to tokens, read offline', () => {
  it('is the one in the spec, and catches what it is for', () => {
    expect(ruleFromSpec().flags).toContain('g')
    for (const bad of ['the key, the agent\'s secret and its tokens are never written', 'Agents earn tokens for each task.',
      'It grants a token grant to the caller.']) expect(hits(bad), bad).not.toEqual([])
  })

  it('lets a credential called a token stand, and a single token, and an identifier', () => {
    for (const good of ['The bearer tokens stay in the vault.', 'Session tokens expire after a day.', 'API tokens are shown once.',
      'text shaped like a key or a token is masked', 'Call GET /a2a-payment/my-tokens for them.', 'the field `tokens_issued`']) {
      expect(hits(good), good).toEqual([])
    }
  })
})

describe('the documentation chapters', () => {
  it('are all read (the scan is not over an empty set)', () => {
    const names = Object.keys(CHAPTERS)
    expect(names.length).toBeGreaterThan(60)
    expect(names.some((n) => n.endsWith('/oracle/12_mcp.md'))).toBe(true)
    expect(names.some((n) => n.includes('/operator/'))).toBe(true)
  })

  it('chapter 12 (MCP) says nothing the rule reads as units', () => {
    expect(hits(chapter12)).toEqual([])
  })

  it('every chapter says nothing the rule reads as units', () => {
    const found = Object.entries(CHAPTERS).flatMap(([name, md]) => hits(md).map((h) => `${name.replace(/^.*\/assets\/docs\//, '')}: ${h}`))
    expect(found).toEqual([])
  })

  it('chapter 12 still says what the bridge keeps out of its log: the key, the secret and the sign-in credentials', () => {
    const line = chapter12.split('\n').find((l) => l.includes('no credential reaches the bridge')) ?? ''
    expect(line).toContain("the key, the agent's secret and the sign-in credentials issued for it are never written")
    expect(line).toContain('text shaped like a key or a token is masked in every line it writes')
  })
})
