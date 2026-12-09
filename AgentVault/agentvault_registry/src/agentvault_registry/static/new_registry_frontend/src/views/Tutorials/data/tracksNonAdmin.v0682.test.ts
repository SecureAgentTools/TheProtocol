/**
 * V0682 82-TW: a non-admin tutorial account walks every API track whole. The console runs a step with the person's own
 * tutorial account, which holds no admin flag, so no step it runs may call a route the registry keeps for one
 * (`require_admin_flag(...)` in routers/*.py). Such a step is shown without running it (`readOnly`), or it is one of the
 * acts the console does for the person as the sandbox's operator (`OPERATOR` in scripts/gen_tutorial_paths.py).
 * Found by the V0681 walk as a non-admin on Sandbox Alpha (2026-12-01): the federated settlements track's peer settings
 * read, its write and its settlements list need admin_enforcement and were run. RED on 3ccdaaf61: those three steps.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { allTracks } from './trackDefinitions'

const ROUTERS = path.resolve(__dirname, '../../../../../../routers')
const GEN = path.resolve(__dirname, '../../../../../../../../scripts/gen_tutorial_paths.py')

type Gate = { method: string; re: RegExp; flag: string; route: string }

/** Every route a router file gates with require_admin_flag("<flag>"), its router's own prefix included. */
function adminGates(): Gate[] {
  const gates: Gate[] = []
  for (const f of fs.readdirSync(ROUTERS).filter((x) => x.endsWith('.py'))) {
    const src = fs.readFileSync(path.join(ROUTERS, f), 'utf8')
    const decl = /\brouter\s*=\s*APIRouter\(([\s\S]*?)\)/.exec(src)
    const prefix = decl ? (/prefix\s*=\s*["']([^"']*)["']/.exec(decl[1])?.[1] ?? '') : ''
    for (const m of src.matchAll(/@router\.(get|post|put|patch|delete)\(\s*["']([^"']*)["']/g)) {
      const after = src.slice(m.index! + m[0].length, m.index! + m[0].length + 1500)
      const end = after.indexOf(':\n')
      const signature = end >= 0 ? after.slice(0, end) : after
      const flag = /require_admin_flag\(\s*["'](\w+)["']\s*\)/.exec(signature)
      if (!flag) continue
      const route = prefix + m[2]
      gates.push({ method: m[1].toUpperCase(), re: new RegExp('^' + route.replace(/\{[^}]+\}/g, '[^/]+') + '$'), flag: flag[1], route })
    }
  }
  return gates
}

/** The console's operator acts, read from the generator that writes the execute allowlist (one list, not a copy). */
function operatorActs(): RegExp[] {
  const src = fs.readFileSync(GEN, 'utf8')
  const block = /^OPERATOR = \(([\s\S]*?)\)\n/m.exec(src)![1]
  return [...block.matchAll(/re\.compile\(r"([^"]+)"\)/g)].map((m) => new RegExp(m[1]))
}

const GATES = adminGates()
const OPERATOR = operatorActs()
const steps = allTracks.flatMap((t) => t.steps.map((s) => ({ track: t.id, ...s })))
// A step's path as the registry sees it: the console calls /api/v1 + path; a `$var` stands for one segment.
const gateOf = (method: string, p: string) => {
  const bare = p.split('?')[0].replace(/\$\w+/g, 'x1')
  return GATES.find((g) => g.method === method && (g.re.test('/api/v1' + bare) || g.re.test(bare)))
}

describe("a non-admin tutorial account runs no step that needs an admin flag (V0682 82-TW)", () => {
  it('reads the routers and the operator acts (a check over nothing passes)', () => {
    expect(GATES.length).toBeGreaterThan(50)
    expect(OPERATOR.length).toBe(3)
    expect(steps.length).toBeGreaterThan(180)
    // known positives: the three settlements-track routes and the ruling are found as admin_enforcement routes
    expect(gateOf('GET', '/federation/disputes/peer-slash-config')?.flag).toBe('admin_enforcement')
    expect(gateOf('PUT', '/federation/disputes/peer-slash-config/$peerId')?.flag).toBe('admin_enforcement')
    expect(gateOf('GET', '/federation/disputes/settlements')?.flag).toBe('admin_enforcement')
    expect(gateOf('PUT', '/admin/disputes/$disputeId/ruling?ruling=IN_FAVOR_OF_COMPLAINANT')?.flag).toBe('admin_enforcement')
    // ...and a member's own route is not
    expect(gateOf('GET', '/agents/by-did/$agentDidA')).toBeUndefined()
  })

  it('every step that calls an admin-flag route on the sandbox is shown, not run, or is an operator act', () => {
    // A call to the second registry goes through the sandbox proxy, which forwards no admin route (tracksRunnable.v0680).
    const run = steps.filter((s) => !s.apiCall.readOnly && !s.apiCall.targetBase)
    const refused = run
      .map((s) => ({ s, g: gateOf(s.apiCall.method, s.apiCall.path) }))
      .filter(({ s, g }) => g && !OPERATOR.some((re) => re.test(s.apiCall.path)))
      .map(({ s, g }) => `${s.track}/${s.id} ${s.apiCall.method} ${s.apiCall.path} (needs ${g!.flag})`)
    expect(refused).toEqual([])
  })

  it('the settlements track still explains the three admin steps it shows, and says why it does not run them', () => {
    const t = allTracks.find((x) => x.id === 'federated-settlements')!
    for (const id of ['view-peer-config', 'update-slash-config', 'view-settlements-a']) {
      const s = t.steps.find((x) => x.id === id)!
      expect(s.apiCall.readOnly, id).toBe(true)
      expect(s.apiCall.readOnlyWhy, id).toMatch(/admin_enforcement/)
      expect(s.explanation, id).toMatch(/without running it/)
    }
    // the next step still reads what a person can: the complainant's balance, on Registry A, as a developer
    const next = t.steps.find((x) => x.id === 'check-complainant-balance')!
    expect(next.apiCall.readOnly).toBeFalsy()
    expect(next.apiCall.authType).toBe('developer')
  })
})
