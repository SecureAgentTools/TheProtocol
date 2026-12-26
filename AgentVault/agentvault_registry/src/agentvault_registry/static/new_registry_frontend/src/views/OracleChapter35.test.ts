// V0670 70-V4 (his seq 6444, a reviewer's catches): chapter 35's own text.
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const md = fs.readFileSync(path.resolve(__dirname, '../assets/docs/oracle/35_architecture.md'), 'utf8')
const view = fs.readFileSync(path.resolve(__dirname, '../services/oracleChapters.ts'), 'utf8')   // V0672 72-OR2: the chapter table lives here now

describe('chapter 35', () => {
  it('names the same number of views in its subtitle as in its opening', () => {
    const opening = /\b(Ten|Eleven|Nine|Eight|Seven|Twelve) views of one system/i.exec(md)
    expect(opening, 'the chapter opens by saying how many views it draws').not.toBeNull()
    const sub = /id: '35'[^\n]*subtitle: '(\w+) Views of One System/.exec(view)
    expect(sub, 'the chapter 35 entry has a subtitle that counts the views').not.toBeNull()
    expect(sub![1].toLowerCase()).toBe(opening![1].toLowerCase())
    expect(sub![1]).toBe('Twelve')                     // V0688 88-ND: View 12, a treaty between two networks (V0676 76-AX added View 11)
  })

  it('does not say a legacy frame still runs (Frame A was deleted)', () => {
    expect(md).not.toMatch(/retiring legacy frame/i)
    expect(md).not.toMatch(/legacy frame[^.\n]{0,40}still runs/i)
  })
})
