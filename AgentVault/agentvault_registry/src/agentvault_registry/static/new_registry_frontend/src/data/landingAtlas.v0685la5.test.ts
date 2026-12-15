// V0685 (gwo_d3b0ba2b8ff1aa4af4d6c47d, 85-LA5; design C11, C12): the landing page's blueprint band is read from the blueprint data, not typed into
// the page. scripts/gen-landing-atlas.mjs bundles src/data/blueprints in Node and writes src/data/landingAtlas.generated.json (the index, the flagship
// trio and the four numbers); the page imports that small file, never the blueprint modules, so the landing chunk stays light. This file checks the
// generated file against the data by importing the data here, in the test only, a second road to the same facts: a generator that agreed with
// itself would pass its own --check. Red on d05c824a8 (main): no generated file; the page kept 21 rows by hand against 33 in the data.
import { describe, expect, it } from 'vitest'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { BLUEPRINTS, RAILS } from '@/data/blueprints'
import { ARCH_LOADERS, hasDeep } from '@/data/blueprints/arch'
import atlas from './landingAtlas.generated.json'

const FE = path.resolve(__dirname, '../..')
const SCRIPT = path.join(FE, 'scripts/gen-landing-atlas.mjs')
const FILE = path.join(FE, 'src/data/landingAtlas.generated.json')
const byRank = [...BLUEPRINTS].sort((a, b) => a.rank - b.rank)

/** run the generator's --check, as CI does; the exit code and its message */
function check(file?: string): { rc: number; out: string } {
  try {
    const out = execFileSync(process.execPath, [SCRIPT, '--check', ...(file ? [file] : [])], { cwd: FE, encoding: 'utf8', stdio: 'pipe' })
    return { rc: 0, out }
  } catch (e) {
    const err = e as { status?: number; stderr?: string }
    return { rc: err.status ?? 1, out: String(err.stderr ?? '') }
  }
}

describe('the index is the data\'s blueprints, in rank order', () => {
  it('every blueprint the data holds, by id, in rank order, and more than the 21 the page used to keep', () => {
    expect(atlas.index.map((r) => r.id)).toEqual(byRank.map((b) => b.id))
    expect(atlas.index.map((r) => r.rank)).toEqual(byRank.map((b) => b.rank))
    expect(BLUEPRINTS.length, 'the data outgrew the hand-kept list').toBeGreaterThan(21)
  })

  it('each row carries the data\'s system name and industry, word for word', () => {
    for (const [i, b] of byRank.entries()) {
      expect(atlas.index[i], b.id).toEqual({ rank: b.rank, id: b.id, system: b.systemName, industry: b.industry })
    }
  })

  it('the flagship trio is the tier-1 blueprints, each with the promise its card carries', () => {
    const tier1 = byRank.filter((b) => b.tier === 1)
    expect(tier1.length).toBeGreaterThan(0)
    expect(atlas.featured).toEqual(tier1.map((b) => ({ rank: b.rank, id: b.id, system: b.systemName, industry: b.industry, promise: b.promise })))
  })
})

describe('the four numbers are the data\'s', () => {
  it('blueprints and refusal rails are counted in the data', () => {
    expect(atlas.stats.blueprints).toBe(BLUEPRINTS.length)
    expect(atlas.stats.rails).toBe(RAILS.length)
  })

  it('reference architectures and adoption phases are counted over every blueprint that has a deep architecture', async () => {
    let architectures = 0
    let phases = 0
    for (const b of byRank) {
      if (!hasDeep(b.id)) continue
      const { deep } = await ARCH_LOADERS[b.id]!()
      architectures += 1
      phases += deep.plan.length
    }
    expect(architectures, 'the control: the data has architectures to count').toBeGreaterThan(21)
    expect(atlas.stats.architectures).toBe(architectures)
    expect(atlas.stats.phases).toBe(phases)
  })
})

describe('the build writes the file', () => {
  it('both build scripts run the generator before vite builds', () => {
    const scripts = JSON.parse(fs.readFileSync(path.join(FE, 'package.json'), 'utf8')).scripts as Record<string, string>
    for (const name of ['build-only', 'build-quick']) {
      expect(scripts[name], name).toMatch(/^node scripts\/gen-landing-atlas\.mjs && vite build\b/)
    }
  })
})

describe('the generated file is current', () => {
  it('the generator\'s --check passes on the committed file', () => {
    const r = check()
    expect(r.out).toContain('landing atlas: current')
    expect(r.rc).toBe(0)
  }, 60000)

  it('control: --check names a file that differs from the data, and passes a faithful copy', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'atlas-'))
    try {
      const text = fs.readFileSync(FILE, 'utf8')
      const copy = path.join(dir, 'same.json')
      fs.writeFileSync(copy, text)
      expect(check(copy).rc, 'a faithful copy passes').toBe(0)
      const last = atlas.index[atlas.index.length - 1]!.id
      const lines = text.split('\n')
      const dropped = path.join(dir, 'dropped.json')
      fs.writeFileSync(dropped, lines.filter((l) => !l.includes(`"id":"${last}"`) || l.includes('"promise"')).join('\n'))
      const r = check(dropped)
      expect(r.rc, 'a file missing a blueprint fails').toBe(1)
      expect(r.out).toContain('is not what the blueprint data says')
      const stale = path.join(dir, 'stale.json')
      fs.writeFileSync(stale, text.replace(/"phases":\d+/, '"phases":1'))
      expect(check(stale).rc, 'a stale number fails').toBe(1)
    } finally {
      fs.rmSync(dir, { recursive: true, force: true })
    }
  }, 120000)
})
