/**
 * V0692 92-SP3: made-up reports for the tests of the sessions beside the chat, in the shape the registry's read gives
 * (GET /api/v1/agents/mine/sessions). Only tests import this file.
 */
import type { SessionAgent, SessionForm, SessionRole } from '@/services/api/agentSessions'

export const NOW = Date.parse('2026-12-30T14:20:00Z')
export const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString()
export const ahead = (seconds: number) => new Date(NOW + seconds * 1000).toISOString()

export function form(over: Partial<SessionForm> = {}, keeper: Partial<SessionForm['keeper']> = {}): SessionForm {
  return {
    state: 'works', since: ago(600), opened: ago(3600), hand: false, by: 'owner', held: null, memory: 142_000, mark: 180_000, helpers: [0, 0],
    ...over,
    keeper: { next: 60, windows: { week: { percent: 61, resets: ahead(86_400) }, five_hours: { percent: 20, resets: ahead(3600) } },
      exact: true, stop: 94, ended: false, ...keeper },
  }
}

export function role(over: Partial<SessionForm> = {}, keeper: Partial<SessionForm['keeper']> = {}, more: Partial<SessionRole> = {}): SessionRole {
  return { role: 'main', received: ago(20), form: form(over, keeper), hours: [], changes: [], calls: [], ...more }
}

export function agent(name: string, roles: SessionRole[] = [role()], more: Partial<SessionAgent> = {}): SessionAgent {
  return { did: `did:theprotocol:${name.toLowerCase()}`, name, icon_url: null, status: null, roles, ...more }
}
