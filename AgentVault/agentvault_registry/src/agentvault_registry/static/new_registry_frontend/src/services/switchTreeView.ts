// The switch tree page's rules, kept pure so a unit test holds them (V0682 82-ST). A state is drawn in words and in a
// tone, never by colour alone; a state the page does not know, and every UNKNOWN, is drawn as "cannot tell", never as on.
import type { AutoSlashPeer, SwitchNode, SwitchState, SwitchView, TreeInput } from './api/switches'

export type Tone = 'ok' | 'off' | 'shadow' | 'bad' | 'unknown'

/** the order the page lists states in: what does not work first */
export const STATES: SwitchState[] = ['BLOCKED', 'UNKNOWN', 'SHADOW', 'ON', 'OFF']
const RANK: Record<SwitchState, number> = { BLOCKED: 4, UNKNOWN: 3, SHADOW: 2, ON: 1, OFF: 0 }

/** the English for a state when the read does not carry its sentence */
export const STATE_FALLBACK: Record<SwitchState, string> = {
  ON: 'on, and everything it needs is in place',
  OFF: 'off',
  SHADOW: 'observing: it counts or logs what it would do, and refuses nothing',
  BLOCKED: 'switched on, but something it needs is missing: it does not work',
  UNKNOWN: 'this registry cannot tell',
}

/** a state word from the read, as this page draws it: anything it does not know is UNKNOWN, never ON */
export function knownState(s: string | null | undefined): SwitchState {
  return (STATES as string[]).includes(String(s)) ? (s as SwitchState) : 'UNKNOWN'
}

export function tone(s: string | null | undefined): Tone {
  switch (knownState(s)) {
    case 'ON': return 'ok'
    case 'OFF': return 'off'
    case 'SHADOW': return 'shadow'
    case 'BLOCKED': return 'bad'
    default: return 'unknown'
  }
}

export type Scope = 'described' | 'all' | 'env_only' | 'database' | 'teg' | 'warnings'
export interface SwitchFilter { state: SwitchState | 'any'; scope: Scope; query: string }

export function matches(n: SwitchNode, f: SwitchFilter): boolean {
  if (f.state !== 'any' && knownState(n.state) !== f.state) return false
  if (f.scope === 'described' && n.backfilled) return false
  if (f.scope === 'env_only' && !n.env_only) return false
  if (f.scope === 'database' && n.layer !== 'db') return false
  if (f.scope === 'teg' && n.layer !== 'teg' && n.component !== 'both') return false
  if (f.scope === 'warnings' && !(n.warnings || []).length) return false
  const q = f.query.trim().toLowerCase()
  if (q && !n.name.toLowerCase().includes(q) && !(n.note || '').toLowerCase().includes(q)) return false
  return true
}

/** What does not work first (blocked, then cannot tell), then observing, on, off; described before undescribed. */
export function ordered(nodes: SwitchNode[]): SwitchNode[] {
  return [...nodes].sort((a, b) =>
    RANK[knownState(b.state)] - RANK[knownState(a.state)]
    || Number(a.backfilled) - Number(b.backfilled)
    || a.name.localeCompare(b.name))
}

export function stateCounts(nodes: SwitchNode[]): Record<SwitchState, number> {
  const out: Record<SwitchState, number> = { BLOCKED: 0, UNKNOWN: 0, SHADOW: 0, ON: 0, OFF: 0 }
  for (const n of nodes) out[knownState(n.state)]++
  return out
}

/** What the value column shows: a key (switchTree.value.<key>) with its English, plus the value itself where one is
 *  shown. A text or secret switch says only whether it is set; nothing else the read did not show is made up here. */
export interface ValueText { key: string; text: string; value?: string }
export function valueText(n: Pick<SwitchNode, 'type' | 'source' | 'value' | 'state'>): ValueText {
  if (n.type === 'text' || n.type === 'secret' || n.type === 'config') {
    return n.source === 'set' || n.source === 'row' || n.source === 'profile'
      ? { key: 'set', text: 'set' } : { key: 'notSet', text: 'not set' }
  }
  switch (n.source) {
    case 'empty': return { key: 'empty', text: 'set to nothing' }
    case 'not_read': return { key: 'notRead', text: 'not read' }
    case 'no_row': return { key: 'noRow', text: 'no row' }
    case 'null': return { key: 'null', text: 'empty column' }
    case 'not_stated': return { key: 'notStated', text: 'the TEG has not said' }
    case 'teg_only': return { key: 'tegOnly', text: 'the TEG does not state it' }
    case 'per_row': return { key: 'perRow', text: n.value || 'per row', value: n.value || undefined }
  }
  if (n.value === null || n.value === undefined) {
    return n.source === 'default' ? { key: 'defaultUnstated', text: 'unset: no default stated' } : { key: 'notShown', text: 'not shown' }
  }
  if (n.source === 'default') return { key: 'default', text: 'unset: the default', value: n.value }
  if (n.source === 'profile') return { key: 'profile', text: 'from the network profile', value: n.value }
  if (n.source === 'teg') return { key: 'teg', text: 'as the TEG states it', value: n.value }
  return { key: 'asSet', text: '', value: n.value }
}

/** one input of a worked example: holds, missing, cannot tell, needed only for another word, or shown beside */
export type InputStatus = 'holds' | 'missing' | 'unknown' | 'notNow' | 'beside'
export function inputStatus(i: TreeInput): InputStatus {
  if (i.shown_beside) return 'beside'
  if (!i.applies) return 'notNow'
  if (i.holds === true) return 'holds'
  if (i.holds === false) return 'missing'
  return 'unknown'
}
export const INPUT_FALLBACK: Record<InputStatus, string> = {
  holds: 'in place',
  missing: 'missing',
  unknown: 'cannot tell',
  notNow: 'needed only for another setting',
  beside: 'shown beside: nothing depends on it',
}

/** A peer's automatic slash as a switch: off; on and able to take (a ceiling above 0, a daily cap that is not 0); or
 *  switched on with a zero ceiling or cap, so it takes nothing (blocked). */
export function slashState(p: AutoSlashPeer): SwitchState {
  if (!p.enabled) return 'OFF'
  return p.works ? 'ON' : 'BLOCKED'
}

const OFF_WORDS = new Set(['false', 'off', '0', 'no', 'disabled', ''])
/** The public registry configuration states the switch as set while it does not work here: what is set and what works
 *  are two answers, and the card keeps giving the first (the second is this page's). */
export function statedGap(n: Pick<SwitchNode, 'stated' | 'state'>): boolean {
  if (n.stated === undefined || n.stated === null) return false
  return !OFF_WORDS.has(String(n.stated).trim().toLowerCase()) && knownState(n.state) === 'BLOCKED'
}

/** What this registry and each peer state publicly, one row per switch; a row differs when two stated values differ
 *  (a registry that does not state a switch is not a difference: an older release, or a switch it does not have). */
export interface StatedRow { name: string; here: string | null; peers: Record<string, string | null>; differs: boolean }
export function statedRows(view: SwitchView): { rows: StatedRow[]; peers: string[]; unread: { peer: string; why: string }[] } {
  const all = view.peers || []
  const readable = all.filter((p) => p.peer && Object.keys(p.values || {}).length)
  const unread = all.filter((p) => !p.peer || !Object.keys(p.values || {}).length)
    .map((p) => ({ peer: p.peer || '', why: p.read }))
  const names = new Set<string>(Object.keys(view.stated_here || {}))
  for (const p of readable) for (const k of Object.keys(p.values || {})) names.add(k)
  const rows = [...names].map((name) => {
    const here = view.stated_here?.[name]?.value ?? null
    const peers: Record<string, string | null> = {}
    for (const p of readable) peers[p.peer as string] = p.values?.[name]?.value ?? null
    const stated = [here, ...Object.values(peers)].filter((v): v is string => v !== null)
    return { name, here, peers, differs: new Set(stated).size > 1 }
  })
  rows.sort((a, b) => Number(b.differs) - Number(a.differs) || a.name.localeCompare(b.name))
  return { rows, peers: readable.map((p) => p.peer as string), unread }
}
