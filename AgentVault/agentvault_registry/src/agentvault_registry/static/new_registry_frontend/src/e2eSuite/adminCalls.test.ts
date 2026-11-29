/**
 * V0674 74-AC (Guild gwo_a73da326bb194d653e9a143b): the member and visitor sweeps fail a page that asks an admin route (layer 1 of
 * sessionlogs2026/PLAN_2026-11-13_NO_ADMIN_CALLS_FOR_NON_ADMINS.md). The pure half, pinned: what counts as an admin ask, the two ways a page asks one (a request
 * that left the browser; the client guard's refusal, which sends nothing), the open list, and the control that an entry nothing used says so.
 */
import { describe, expect, it } from 'vitest'
import { OPEN_ADMIN_CALLS, describeOpen, guardAsk, isAdminPath, judgeAdminAsks, registryPath, sentAsk, type OpenAdminCall } from '../../e2e/suite/support/adminCalls'
import { adminFlagsFor } from '@/services/api/adminGuard'
import { noteRefusal, _resetAdminGuard } from '@/services/api/adminGuard'
import { vi } from 'vitest'

describe('which paths are admin routes', () => {
  it('everything under /api/v1/admin, as the registry sees it or as a view writes it', () => {
    expect(isAdminPath('/api/v1/admin/events/search')).toBe(true)
    expect(isAdminPath('/admin/federation/topology-overview')).toBe(true)
    expect(isAdminPath('/api/v1/admin')).toBe(true)
    expect(isAdminPath('/api/v1/admin/events/search?limit=5#x')).toBe(true)
  })
  it('nothing else: a path that only contains the word, a member route, a static asset', () => {
    expect(isAdminPath('/api/v1/administrators')).toBe(false)
    expect(isAdminPath('/api/v1/organizations/admin/logo')).toBe(false)
    expect(isAdminPath('/api/v1/developers/me')).toBe(false)
    expect(isAdminPath('/assets/admin-ab12.js')).toBe(false)
    expect(isAdminPath('/api/v1/public/registry-config')).toBe(false)
  })
  it('registryPath adds the client base the way the guard does', () => {
    expect(registryPath('/admin/x?y=1')).toBe('/api/v1/admin/x')
    expect(registryPath('admin/x')).toBe('/api/v1/admin/x')
    expect(registryPath('/api/v1/admin/x')).toBe('/api/v1/admin/x')
  })
})

describe('a request that left the browser', () => {
  it('is an ask when it is an admin route, with the page it was made on and the chunk that asked', () => {
    expect(sentAsk('get', '/api/v1/admin/events/search', '/federation', 'Federation:load')).toEqual(
      { kind: 'sent', method: 'GET', path: '/api/v1/admin/events/search', route: '/federation', by: 'Federation:load' })
  })
  it('is no ask when it is any other call', () => {
    expect(sentAsk('GET', '/api/v1/agents/by-did/x', '/community')).toBeNull()
  })
})

describe("the client guard's refusal", () => {
  it("reads the guard's own line, as services/api/adminGuard.ts prints it (the real function, not a copy of its text)", () => {
    _resetAdminGuard()
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    noteRefusal('get', '/admin/events/search?limit=5', ['events'] as any)
    const line = String(warn.mock.calls[0][0])
    warn.mockRestore()
    expect(line.startsWith('[admin guard] not sent: GET /admin/events/search needs admin_events')).toBe(true)
    expect(guardAsk(line, '/federation')).toEqual({ kind: 'guard', method: 'GET', path: '/api/v1/admin/events/search', route: '/federation' })
  })
  it('is read from a line cut at the capture\'s 300 characters', () => {
    const line = '[admin guard] not sent: POST /admin/federation/drift-scan needs admin_federation and admin_events, which this session does not hold. The page should not ask (services/api/adminCallSites.test.ts).'
    expect(guardAsk(line.slice(0, 300), '/federation')?.path).toBe('/api/v1/admin/federation/drift-scan')
  })
  it('is no ask when the line is any other warning', () => {
    expect(guardAsk('[Vue warn]: Extraneous non-props attributes', '/x')).toBeNull()
    expect(guardAsk('admin guard not sent', '/x')).toBeNull()
  })
})

describe('what is a finding', () => {
  const open: OpenAdminCall[] = [
    { route: /^\/tutorials$/, call: /^POST \/api\/v1\/admin\/tutorial\/execute$/, sample: 'POST /api/v1/admin/tutorial/execute', reason: 'a developer may run a tour step (it needs no admin flag)' },
  ]
  it('an admin route asked by a page is a finding, whichever way it was asked, and says which', () => {
    const r = judgeAdminAsks([
      { kind: 'sent', method: 'GET', path: '/api/v1/admin/events/search', route: '/federation', by: 'Federation:load' },
      { kind: 'guard', method: 'POST', path: '/api/v1/admin/federation/drift-scan', route: '/federation' },
    ], open)
    expect(r.problems).toHaveLength(2)
    expect(r.problems[0]).toContain('GET /api/v1/admin/events/search was sent to the registry')
    expect(r.problems[0]).toContain('asked by Federation:load')
    expect(r.problems[1]).toContain('POST /api/v1/admin/federation/drift-scan was asked')
    expect(r.problems[1]).toContain('guard refused it and sent nothing')
  })
  it('an open entry names a call on its own page only: the same call on another page is a finding', () => {
    const ask = (route: string) => ({ kind: 'sent' as const, method: 'POST', path: '/api/v1/admin/tutorial/execute', route })
    expect(judgeAdminAsks([ask('/tutorials')], open).problems).toEqual([])
    expect(judgeAdminAsks([ask('/tutorials')], open).hits).toEqual([1])
    expect(judgeAdminAsks([ask('/mission-control')], open).problems).toHaveLength(1)
  })
  it('an open entry names a method too: another method on the same path is a finding', () => {
    expect(judgeAdminAsks([{ kind: 'sent', method: 'GET', path: '/api/v1/admin/tutorial/execute', route: '/tutorials' }], open).problems).toHaveLength(1)
  })
  it('an entry nothing used says so (a claim the run did not measure), and no ask is no finding', () => {
    const r = judgeAdminAsks([], open)
    expect(r.problems).toEqual([])
    expect(r.hits).toEqual([0])
    expect(describeOpen(open, r.hits)[0]).toContain('(used 0x)')
    expect(describeOpen(open, r.hits)[0]).toContain('a developer may run a tour step')
  })
  it('an empty open list names nothing: every ask is a finding', () => {
    expect(judgeAdminAsks([{ kind: 'sent', method: 'GET', path: '/api/v1/admin/x', route: '/y' }], []).problems).toHaveLength(1)
    expect(describeOpen([])).toEqual([])
  })
})

describe('the real open list', () => {
  it('names every entry with a reason, a sample the entry matches, and a route the registry serves with no admin flag (an entry may never hide a route that needs one)', () => {
    expect(OPEN_ADMIN_CALLS.length).toBeGreaterThan(0)
    for (const o of OPEN_ADMIN_CALLS) {
      expect(o.reason.length, `${o.sample}: a reason`).toBeGreaterThan(40)
      expect(o.call.test(o.sample), `${o.sample}: the entry matches its own sample`).toBe(true)
      const [method, path] = o.sample.split(' ')
      expect(isAdminPath(path), `${o.sample}: an admin route (else it needs no entry)`).toBe(true)
      expect(adminFlagsFor(method, path), `${o.sample}: the registry's rule lists it with no admin flag`).toEqual([])
    }
  })
  it('names the Tutorials hub\'s health read on its own page, and nothing else on it', () => {
    const on = (route: string, method: string, path: string) =>
      judgeAdminAsks([{ kind: 'sent', method, path, route }], OPEN_ADMIN_CALLS).problems.length
    expect(on('/tutorials', 'GET', '/api/v1/admin/tutorial/health')).toBe(0)
    expect(on('/mission-control', 'GET', '/api/v1/admin/tutorial/health')).toBe(1)
    expect(on('/tutorials', 'GET', '/api/v1/admin/dashboard')).toBe(1)
    expect(on('/tutorials', 'POST', '/api/v1/admin/tutorial/health')).toBe(1)
  })
  it('an admin-flagged route is not a candidate: the registry\'s rule says what it needs', () => {
    expect(adminFlagsFor('GET', '/api/v1/admin/events/search')?.length).toBeGreaterThan(0)
  })
})
