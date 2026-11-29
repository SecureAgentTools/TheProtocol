/**
 * V0677 77-LA (design sessionlogs2026/DESIGN_2026-11-25_CHAT_LINK.md, part 4): "Add a session" on an organization, the console's
 * pure rules. A role template (lead, code, test, release, watch) fills the agent's wake mode and wake rules in each of the
 * organization's rooms and the MCP profile it connects with; the pass ends in one connector address, and in the runner's command
 * once the registry hands out its single-use invite.
 *
 * The wake rules (77-L2: a gather window, a wake budget per hour, quiet hours) ride the existing PUT /chat/conversations/{id}/wake
 * beside the mode. Until 77-L2 lands that route drops what it does not know and still answers 200, so a rule counts as set only
 * when the answer echoes it (`wake_rules`), never because the call succeeded. The field names are this module's stated shape for
 * 77-L2 (gather_seconds, budget_per_hour, quiet_hours "HH:MM-HH:MM"); the registry's own names replace them when it lands.
 */
import type { WakeMode } from '@/services/api/chat'

export type SessionRole = 'lead' | 'code' | 'test' | 'release' | 'watch'
export const SESSION_ROLES: SessionRole[] = ['lead', 'code', 'test', 'release', 'watch']

export interface WakeRules {
  gather_seconds: number | null
  budget_per_hour: number | null
  quiet_hours: string | null
}

export interface RoleTemplate {
  wake_mode: Exclude<WakeMode, 'off'>
  rules: WakeRules
  /** the MCP preset(s) the session connects with (?profile=) */
  profile: string
}

/** Each role's start; the owner changes any of it before the pass. The lead and the watch hear every line meant for them; the
 *  builders are woken only when named. */
export const ROLE_TEMPLATES: Readonly<Record<SessionRole, RoleTemplate>> = Object.freeze({
  lead: { wake_mode: 'listen', rules: { gather_seconds: 30, budget_per_hour: 30, quiet_hours: null }, profile: 'session' },
  code: { wake_mode: 'on-call', rules: { gather_seconds: 60, budget_per_hour: 12, quiet_hours: null }, profile: 'session,code-session' },
  test: { wake_mode: 'on-call', rules: { gather_seconds: 60, budget_per_hour: 12, quiet_hours: null }, profile: 'session' },
  release: { wake_mode: 'on-call', rules: { gather_seconds: 60, budget_per_hour: 12, quiet_hours: null }, profile: 'session' },
  watch: { wake_mode: 'listen', rules: { gather_seconds: 120, budget_per_hour: 6, quiet_hours: null }, profile: 'session' },
})

/** A copy of a role's template: the pass edits the copy, never the template. */
export function templateFor(role: SessionRole): RoleTemplate {
  const tpl = ROLE_TEMPLATES[role] || ROLE_TEMPLATES.test
  return { wake_mode: tpl.wake_mode, rules: { ...tpl.rules }, profile: tpl.profile }
}

const QUIET = /^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$/

/** The rules out of bounds, by name ([] when all are within): a gather window of 0 to 3600 seconds, a budget of 1 to 120 wakes an
 *  hour, quiet hours as HH:MM-HH:MM; each may be left empty (null). */
export function checkRules(r: WakeRules): Array<keyof WakeRules> {
  const bad: Array<keyof WakeRules> = []
  const whole = (v: unknown, lo: number, hi: number) => typeof v === 'number' && Number.isInteger(v) && v >= lo && v <= hi
  if (r.gather_seconds !== null && !whole(r.gather_seconds, 0, 3600)) bad.push('gather_seconds')
  if (r.budget_per_hour !== null && !whole(r.budget_per_hour, 1, 120)) bad.push('budget_per_hour')
  if (r.quiet_hours !== null && !(typeof r.quiet_hours === 'string' && QUIET.test(r.quiet_hours))) bad.push('quiet_hours')
  return bad
}

/** The body of PUT .../wake for another member: the mode, the member's key and only the rules that are set. */
export function wakeBody(mode: WakeMode, member: string, rules: WakeRules): Record<string, unknown> {
  const body: Record<string, unknown> = { mode, member }
  for (const k of ['gather_seconds', 'budget_per_hour', 'quiet_hours'] as const) if (rules[k] !== null) body[k] = rules[k]
  return body
}

/** Whether the registry kept the rules: 'set' when its answer echoes them (or none were asked), 'mode-only' when it says nothing
 *  of rules (a release without 77-L2), 'differs' when it kept other values. */
export function rulesTook(answer: any, asked: WakeRules): 'set' | 'mode-only' | 'differs' {
  const wanted = (['gather_seconds', 'budget_per_hour', 'quiet_hours'] as const).filter((k) => asked[k] !== null)
  if (!wanted.length) return 'set'
  const kept = answer && typeof answer === 'object' ? answer.wake_rules : null
  if (!kept || typeof kept !== 'object') return 'mode-only'
  return wanted.every((k) => kept[k] === asked[k]) ? 'set' : 'differs'
}

/** The agent's member key in a room (as the member sheet gives it), or null when it holds no seat there. */
export function memberKeyFor(members: any, did: string): string | null {
  const list = Array.isArray(members) ? members : []
  const want = `agt:${did}`.toLowerCase()
  for (const m of list) {
    if (!m || typeof m.key !== 'string') continue
    if (m.pid === did || m.key.toLowerCase() === want) return m.key
  }
  return null
}

/** This console's own MCP connector, with the preset(s) to list. */
export function connectorAddress(origin: string, profile: string): string {
  return `${String(origin || '').replace(/\/+$/, '')}/mcp?profile=${profile}`
}

const INVITE = /^[A-Za-z0-9._~-]{8,200}$/
const REGISTRY = /^https?:\/\/[A-Za-z0-9.-]+(:\d{1,5})?$/

/** The runner's command (77-LR1's `tp-chat init --invite`, 77-SI's invite), only around a well-formed single-use invite the
 *  registry handed out and this registry's own address (the runner redeems the invite there): never a key or a password, and
 *  nothing a shell would read as more than one word each. */
export function runnerCommand(invite: string | null | undefined, registry: string | null | undefined): string | null {
  const base = String(registry || '').replace(/\/+$/, '')
  if (typeof invite !== 'string' || !INVITE.test(invite) || !REGISTRY.test(base)) return null
  return `tp-chat init --invite ${invite} --registry ${base}`
}

/** A refusal of the session invite routes, as the registry names it (77-SI answers "code: sentence"; its switch answers a
 *  sentence alone): the code word when there is one, and the sentence. */
export function refusalOf(err: any): { code: string | null; sentence: string; status: number | null } {
  const text = String(err?.detail || err?.message || '').trim()
  const m = /^([a-z][a-z_]{2,40}): (.+)$/s.exec(text)
  const status = typeof err?.status === 'number' ? err.status : null
  return m ? { code: m[1], sentence: m[2], status } : { code: null, sentence: text, status }
}

/** Whole minutes from now until the invite's expiry (0 once it has passed; null when it cannot be read). */
export function minutesLeft(expiresAt: string | null | undefined, now: number = Date.now()): number | null {
  const t = Date.parse(String(expiresAt || ''))
  if (!Number.isFinite(t)) return null
  return Math.max(0, Math.round((t - now) / 60000))
}

/** The agents an invite may be issued for: the signed-in developer's own (the registry issues one for its owner only). An
 *  unknown developer id offers none. */
export function ownAgents<T extends { owner_developer_id?: number | null }>(agents: T[], developerId: number | null | undefined): T[] {
  if (developerId === null || developerId === undefined) return []
  return (agents || []).filter((a) => a && a.owner_developer_id === developerId)
}
