/**
 * Every test file of the console lies in a folder that CI's and the build's `vitest run` name (V0691, RELEASE_CARRY_V0691):
 * scripts/static-pages/generate.test.mjs ran nowhere for a release because both named only `src postcss`.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const NOT_VITEST = new Set(['node_modules', 'dist', 'coverage', 'e2e'])   // e2e/ is Playwright's (vitest.config.ts)

function testFiles(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(folder, entry.name)
    if (entry.isDirectory()) return NOT_VITEST.has(entry.name) ? [] : testFiles(full)
    return /\.(test|spec)\.[cm]?[jt]sx?$/.test(entry.name) ? [path.relative(root, full)] : []
  })
}

describe('the console test run names every folder that holds tests', () => {
  const ci = readFileSync(path.resolve(root, '../../../../../.forgejo/workflows/ci.yml'), 'utf8')
  const runs = ci.split('\n').filter((line) => /npx vitest run /.test(line))
  const named = runs.length === 1 ? runs[0]!.replace(/>.*$/, '').split(/\s+/).filter((word) => /^[a-z]+$/.test(word)) : []

  it('finds the one run in ci.yml and the test files', () => {
    expect(runs).toHaveLength(1)
    expect(testFiles(root).length).toBeGreaterThan(1000)
  })

  it('leaves no test file outside the folders it names', () => {
    const outside = testFiles(root).filter((file) => !named.includes(file.split(path.sep)[0]!))
    expect(outside).toEqual([])
  })
})
