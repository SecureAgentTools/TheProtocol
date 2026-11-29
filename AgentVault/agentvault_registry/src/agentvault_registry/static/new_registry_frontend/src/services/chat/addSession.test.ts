import { describe, it, expect } from 'vitest'
import {
  ROLE_TEMPLATES, SESSION_ROLES, templateFor, checkRules, connectorAddress, wakeBody, rulesTook, memberKeyFor, runnerCommand,
  refusalOf, minutesLeft, ownAgents,
} from './addSession'
import V from './sessionInvite.vectors.json'

/**
 * V0677 77-LA (DESIGN_2026-11-25_CHAT_LINK.md, part 4): "Add a session" on an organization, the console's pure rules. A role
 * template (lead, code, test, release, watch) fills the agent's wake mode and wake rules in each of its rooms and the MCP profile
 * it connects with; the pass ends in one connector address (and the runner's command once the registry hands out its invite).
 * The wake rules (77-L2) ride the existing PUT .../wake; they count as set only when the registry's answer says so, never because
 * the call answered 200 (a route that does not know a field drops it in silence). BASE (v0676/cut): no module.
 */
describe('Add a session: the role templates', () => {
  it('has the five roles, each with a wake mode, rules within bounds and the session profile', () => {
    expect(SESSION_ROLES).toEqual(['lead', 'code', 'test', 'release', 'watch'])
    for (const r of SESSION_ROLES) {
      const tpl = ROLE_TEMPLATES[r]
      expect(['listen', 'on-call']).toContain(tpl.wake_mode)
      expect(checkRules(tpl.rules)).toEqual([])
      expect(tpl.profile.split(',')).toContain('session')
    }
    expect(ROLE_TEMPLATES.lead.wake_mode).toBe('listen')
    expect(ROLE_TEMPLATES.code.wake_mode).toBe('on-call')
    expect(ROLE_TEMPLATES.code.profile.split(',')).toContain('code-session')
  })
  it('hands out a copy, so editing a pass never edits the template', () => {
    const a = templateFor('test')
    a.rules.budget_per_hour = 99
    expect(ROLE_TEMPLATES.test.rules.budget_per_hour).not.toBe(99)
  })
})

describe('Add a session: the wake rules', () => {
  it('takes empty rules and rules within bounds', () => {
    expect(checkRules({ gather_seconds: null, budget_per_hour: null, quiet_hours: null })).toEqual([])
    expect(checkRules({ gather_seconds: 0, budget_per_hour: 1, quiet_hours: '22:00-07:00' })).toEqual([])
  })
  it('names each rule out of bounds', () => {
    expect(checkRules({ gather_seconds: -1, budget_per_hour: 0, quiet_hours: '25:00-07:00' }))
      .toEqual(['gather_seconds', 'budget_per_hour', 'quiet_hours'])
    expect(checkRules({ gather_seconds: 3601, budget_per_hour: 121, quiet_hours: '7-9' }))
      .toEqual(['gather_seconds', 'budget_per_hour', 'quiet_hours'])
    expect(checkRules({ gather_seconds: 1.5, budget_per_hour: null, quiet_hours: null })).toEqual(['gather_seconds'])
  })
  it('sends the mode, the member and only the rules that are set', () => {
    expect(wakeBody('on-call', 'agt:did:x:a', { gather_seconds: 60, budget_per_hour: null, quiet_hours: '22:00-07:00' }))
      .toEqual({ mode: 'on-call', member: 'agt:did:x:a', gather_seconds: 60, quiet_hours: '22:00-07:00' })
  })
  it('counts the rules as set only when the answer echoes them', () => {
    const rules = { gather_seconds: 60, budget_per_hour: 12, quiet_hours: null }
    expect(rulesTook({ mode: 'on-call', wake_rules: { gather_seconds: 60, budget_per_hour: 12, quiet_hours: null } }, rules)).toBe('set')
    expect(rulesTook({ mode: 'on-call', changed: true }, rules)).toBe('mode-only')
    expect(rulesTook({ mode: 'on-call', wake_rules: { gather_seconds: 30, budget_per_hour: 12, quiet_hours: null } }, rules)).toBe('differs')
    expect(rulesTook({ mode: 'on-call' }, { gather_seconds: null, budget_per_hour: null, quiet_hours: null })).toBe('set')
  })
})

describe('Add a session: the member, the address and the command', () => {
  const members = [
    { key: 'dev:6', ptype: 'developer', pid: 6 },
    { key: 'agt:did:theprotocol:eu.test:lead', ptype: 'agent', pid: 'did:theprotocol:eu.test:LEAD' },
  ]
  it("finds the agent's member key in the room, or says it is not seated", () => {
    expect(memberKeyFor(members, 'did:theprotocol:eu.test:LEAD')).toBe('agt:did:theprotocol:eu.test:lead')
    expect(memberKeyFor(members, 'did:theprotocol:eu.test:other')).toBeNull()
    expect(memberKeyFor(null, 'did:x')).toBeNull()
  })
  it("names this console's own MCP connector with the profile", () => {
    expect(connectorAddress('https://eu.example.org/', 'session')).toBe('https://eu.example.org/mcp?profile=session')
    expect(connectorAddress('https://eu.example.org', 'session,code-session')).toBe('https://eu.example.org/mcp?profile=session,code-session')
  })
  it('writes the runner command only around a well-formed single-use invite and this registry (77-SI)', () => {
    const inv = V.issue_201.invite_example                      // the form the registry hands out
    expect(runnerCommand(inv, 'https://eu.theprotocol.cloud/')).toBe(`tp-chat init --invite ${inv} --registry https://eu.theprotocol.cloud`)
    expect(runnerCommand(inv, '')).toBeNull()                    // the runner redeems it at a registry it must be told
    expect(runnerCommand(inv, 'https://eu.theprotocol.cloud; rm -rf /')).toBeNull()
    expect(runnerCommand('', 'https://eu.theprotocol.cloud')).toBeNull()
    expect(runnerCommand('a b; rm -rf /', 'https://eu.theprotocol.cloud')).toBeNull()
    expect(runnerCommand(undefined as any, 'https://eu.theprotocol.cloud')).toBeNull()
  })
})

describe('the registry\'s answers (77-SI, captured from its own routes)', () => {
  it('names every refusal by its code and keeps its sentence; the switch speaks a sentence alone', () => {
    for (const [code, r] of Object.entries(V.refusals) as Array<[string, { status: number; detail: string }]>) {
      const got = refusalOf(Object.assign(new Error(r.detail), { status: r.status, detail: r.detail }))
      if (code === 'switched_off') {
        expect(got).toEqual({ code: null, sentence: r.detail, status: 403 })
      } else {
        expect(got.code).toBe(code)
        expect(`${got.code}: ${got.sentence}`).toBe(r.detail)
        expect(got.status).toBe(r.status)
      }
    }
  })
  it('reads the invite\'s minutes from its expiry, and offers only the signed-in developer\'s own agents', () => {
    const now = Date.parse('2026-11-27T14:00:00Z')
    expect(minutesLeft(new Date(now + V.issue_201.expires_in_seconds * 1000).toISOString(), now)).toBe(15)
    expect(minutesLeft('soon', now)).toBeNull()
    expect(minutesLeft('2026-11-27T13:00:00Z', now)).toBe(0)
    const agents = [{ did: 'a', owner_developer_id: 6 }, { did: 'b', owner_developer_id: 7 }, { did: 'c' }]
    expect(ownAgents(agents, 6).map((a) => a.did)).toEqual(['a'])
    expect(ownAgents(agents, null)).toEqual([])
  })
})
