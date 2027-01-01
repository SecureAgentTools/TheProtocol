// V0672 72-OR2 (order gwo_3b3e84c7; 71-OR1's Rule A, sessionlogs2026/handins_v0671/71-OR1.md): the Oracle's chapters in ONE declared order.
// Five things pinned: every chapter file is listed once and every listed id has a file; per section the front chapters come first and the rest ascend
// (so a chapter cannot be hand-inserted in the wrong place); the console's menu, Previous/Next and search follow the declared order with each section
// drawn once (four headers, not six); an unknown chapter id is said, not silently Welcome; and the view keeps no order of its own.
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import oracleOrder from '@/assets/docs/oracle/_order.json'
import { checkRule, orderChapters, sectionHeaders, neighbours, resolveChapter, type OracleOrder } from './oracleOrder'
import { chapters } from './oracleChapters'

const ORACLE_DIR = path.resolve(__dirname, '../assets/docs/oracle')
const order = oracleOrder as unknown as OracleOrder
const fileIds = fs.readdirSync(ORACLE_DIR).filter((f) => /^\d\d_.*\.md$/.test(f)).map((f) => f.slice(0, 2)).sort()
const declared = order.sections.flatMap((s) => s.ids)
// V0671 71-D1d: a chapter can live in the folder and be INTERNAL: declared under `internal` in _order.json, in no section, not in the console's table
// and not on the docs site, until the maintainer decides to publish it (then it moves into a section and is registered like any chapter).
const internal = ((oracleOrder as unknown as { internal?: Array<{ id: string; file: string; why: string }> }).internal || [])
const internalIds = internal.map((c) => c.id)

describe('the declared order lists every chapter file once', () => {
  it('every oracle/NN_*.md is in _order.json exactly once (in a section, or internal), and every listed id has a file', () => {
    expect(declared.length).toBe(50)                                              // V0692: 49, the memory in lanes, ends Learn; ANP-KEY: 48, registering with a did:wba name, ends Build after 47; V0676 76-DG: 42 and 43 published, and the two guides 44 and 45, all in Operate; V0685 85-LC6: 46, Downloads, in Reference; 86-CL: 47, the chat link, ends Build
    expect([...declared, ...internalIds].sort()).toEqual(fileIds)                 // same set, and sorting shows a duplicate as a longer list
    expect(new Set([...declared, ...internalIds]).size).toBe(declared.length + internalIds.length)
  })
})

describe('inside a section: the front chapters first, then ascending', () => {
  it('the declared order follows the rule', () => {
    expect(checkRule(order)).toEqual([])
  })
  it('a chapter inserted by hand in the wrong place is named (the control)', () => {
    const bad: OracleOrder = { sections: [{ name: 'Build', front: ['32'], ids: ['32', '04', '06', '36', '15', '20'] }] }
    const problems = checkRule(bad)
    expect(problems.length).toBeGreaterThan(0)
    expect(problems.join(' ')).toContain('36')
  })
  it('a front chapter that is not first is named too', () => {
    expect(checkRule({ sections: [{ name: 'Learn', front: ['00', '35'], ids: ['35', '00', '01'] }] }).join(' ')).toContain('front')
  })
})

describe('the console follows it', () => {
  it('the chapters, in order, are the declared ids, each in the declared section, numbered by their id', () => {
    expect(chapters.map((c) => c.id)).toEqual(declared)
    for (const s of order.sections) for (const id of s.ids) expect(chapters.find((c) => c.id === id)?.section).toBe(s.name)
    for (const c of chapters) expect(c.number).toBe(c.id)
  })
  it('the menu draws each section once: four headers, in the section order', () => {
    expect(sectionHeaders(chapters)).toEqual(['Learn', 'Build', 'Operate', 'Reference'])
  })
  it('Previous and Next walk the same order: from the first, Next visits every chapter once in the declared order', () => {
    const seen: string[] = [chapters[0].id]
    for (let n = neighbours(chapters, seen[0]).next; n; n = neighbours(chapters, n.id).next) seen.push(n.id)
    expect(seen).toEqual(declared)
    expect(neighbours(chapters, '38')).toMatchObject({ prev: { id: '23' }, next: { id: '46' } })       // Release Notes sits in Reference, not a stray in Build
    expect(neighbours(chapters, '46')).toMatchObject({ prev: { id: '38' }, next: null })       // V0685 85-LC6: Downloads is the last of Reference
    expect(neighbours(chapters, '40')).toMatchObject({ prev: { id: '39' }, next: { id: '41' } })
    expect(neighbours(chapters, '41')).toMatchObject({ prev: { id: '40' }, next: { id: '47' } })
    expect(neighbours(chapters, '47')).toMatchObject({ prev: { id: '41' }, next: { id: '48' } })
    expect(neighbours(chapters, '48')).toMatchObject({ prev: { id: '47' }, next: { id: '16' } })    // the end of Build leads into Operate, not into a stray chapter
  })
  it('a section without a defined chapter, or a chapter without an id, is refused when the table is built', () => {
    expect(() => orderChapters([{ id: '00' }], { sections: [{ name: 'Learn', front: [], ids: ['00', '01'] }] })).toThrow(/01/)
    expect(() => orderChapters([{ id: '00' }, { id: '01' }], { sections: [{ name: 'Learn', front: [], ids: ['00'] }] })).toThrow(/01/)
  })
})

describe('an unknown chapter id says so', () => {
  it('a known id, with or without its leading zero, opens its chapter', () => {
    expect(resolveChapter(chapters, '5')).toMatchObject({ unknown: false, chapter: { id: '05' } })
    expect(resolveChapter(chapters, '05')).toMatchObject({ unknown: false, chapter: { id: '05' } })
    expect(resolveChapter(chapters, '40')).toMatchObject({ unknown: false, chapter: { id: '40' } })
    expect(resolveChapter(chapters, '41')).toMatchObject({ unknown: false, chapter: { id: '41' } })
  })
  it('no id is the welcome chapter and is not an error', () => {
    expect(resolveChapter(chapters, undefined)).toMatchObject({ unknown: false, chapter: { id: '00' } })
    expect(resolveChapter(chapters, '')).toMatchObject({ unknown: false, chapter: { id: '00' } })
  })
  it('an id that is no chapter is unknown, and says what was asked (the page then shows the notice and the list)', () => {
    expect(resolveChapter(chapters, '50')).toMatchObject({ unknown: true, asked: '50', chapter: { id: '00' } })     // V0692: 49 is a chapter now (the memory); V0685 85-LC6: 46 is a chapter now (Downloads); 86-CL: so is 47; ANP-KEY: and 48
    expect(resolveChapter(chapters, 'abc')).toMatchObject({ unknown: true, asked: 'abc' })
  })
})

describe('the view keeps no order of its own', () => {
  const view = fs.readFileSync(path.resolve(__dirname, '../views/OracleView.vue'), 'utf-8')
  it('OracleView takes the chapters from the one module and defines none, imports none of the chapter files', () => {
    expect(view).toContain("from '@/services/oracleChapters'")
    expect(view).not.toMatch(/const chapters\s*:\s*Chapter\[\]\s*=/)
    expect(view).not.toMatch(/import ch\d\d from/)
  })
})

describe('an internal chapter (71-D1d: a chapter stays internal until the maintainer decides)', () => {
  // V0676 76-DG: chapters 42 and 43 were the two internal ones (design 1); they are published now, with the guides 44 and 45. The rule stays for the next one.
  it('declares no internal chapter now, and 42 to 45 are console chapters in Operate', () => {
    expect(internalIds).toEqual([])
    for (const id of ['42', '43', '44', '45']) {
      expect(chapters.map((c) => c.id), `${id} is a console chapter`).toContain(id)
      expect(order.sections.find((s) => s.name === 'Operate')!.ids, `${id} is in Operate`).toContain(id)
    }
    for (const c of internal) {
      expect(fs.existsSync(path.join(ORACLE_DIR, c.file)), `${c.id}: the file ${c.file} exists`).toBe(true)
      expect(c.file.startsWith(c.id + '_'), `${c.id}: the file is named for its number`).toBe(true)
      expect(c.why.length, `${c.id}: says why it is internal`).toBeGreaterThan(10)
    }
  })
  it('is in no section, in none of the console\'s chapters, and nowhere in the console\'s bundle table', () => {
    for (const id of internalIds) {
      expect(declared, `${id} is not in a section`).not.toContain(id)
      expect(chapters.map((c) => c.id), `${id} is not a console chapter`).not.toContain(id)
    }
    const table = fs.readFileSync(path.resolve(__dirname, 'oracleChapters.ts'), 'utf-8')
    for (const c of internal) expect(table.includes(c.file), `${c.file} is not imported by the console's table`).toBe(false)
    expect(/import\.meta\.glob/.test(table), 'the table imports each chapter by name, never the whole folder').toBe(false)
  })
  it('says it is internal on its first lines, and no public chapter links to it', () => {
    for (const c of internal) {
      const text = fs.readFileSync(path.join(ORACLE_DIR, c.file), 'utf-8')
      expect(text.split('\n').slice(0, 6).join('\n'), `${c.file} opens with the internal notice`).toMatch(/internal/i)
    }
    for (const f of fs.readdirSync(ORACLE_DIR).filter((x) => /^\d\d_.*\.md$/.test(x) && !internal.some((c) => c.file === x))) {
      const text = fs.readFileSync(path.join(ORACLE_DIR, f), 'utf-8')
      for (const id of internalIds) expect(text.includes(`/docs/${id})`), `${f} links to the internal chapter ${id}`).toBe(false)
    }
  })
  it('the unknown-chapter notice still answers for an internal id (it is not published)', () => {
    for (const id of internalIds) expect(resolveChapter(chapters, id).unknown, `#/docs/${id}`).toBe(true)
  })
})
