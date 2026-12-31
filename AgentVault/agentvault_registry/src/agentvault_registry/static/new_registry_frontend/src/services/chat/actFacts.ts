/**
 * 91-CA: what an act will do (`act_facts`), as the registry records it (services/chat_act_facts.py): the pure rules of showing it.
 *
 * A page shows facts whole or not at all: a key it does not know, or a part of another shape, means this page is older than the
 * facts, and the phone's confirmation then stays off (the pattern of planStepsComplete).
 */

import { appLocale } from '@/services/appLocale'

export interface ActFacts {
  does: string[]
  where: string[]
  version: { from: string; to: string } | null
  way_back: string
  starts: string | null
}

export type ActPart = 'does' | 'where' | 'version' | 'way_back' | 'starts'

const KEYS = ['does', 'where', 'version', 'way_back', 'starts']

const isLine = (v: unknown): v is string => typeof v === 'string' && v !== ''

export type ActRowPart = 'where' | 'version' | 'way_back' | 'starts'

/** The time form every time in OurChat takes (OurStateCard's fmtWhen). */
export function startsText(iso: string): string {
  const at = new Date(iso)
  return Number.isNaN(at.getTime()) ? iso
    : at.toLocaleString(appLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

/** The rows of one set of facts as they are painted, in order. A change names on both sides a part only one has (`marks`). ActFacts paints
 *  these and the phone's record of what was on its screen holds them (components/cockpit/presentation.ts): one description, not two. */
export function factRows(facts: ActFacts, marks: { parts: Set<ActPart> } | null | undefined,
                         notStated: string): { part: ActRowPart; value: string }[] {
  const rows: { part: ActRowPart; value: string }[] = []
  const say = (part: ActRowPart, has: unknown, value: () => string) => {
    if (has || marks?.parts.has(part)) rows.push({ part, value: has ? value() : notStated })
  }
  say('where', facts.where.length, () => facts.where.join(', '))
  say('version', facts.version, () => `${facts.version!.from} → ${facts.version!.to}`)
  say('way_back', true, () => facts.way_back)
  say('starts', facts.starts, () => startsText(facts.starts!))
  return rows
}

/** The facts as this page can show them whole, or null (no facts, or some it cannot show). */
export function readActFacts(raw: unknown): ActFacts | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const d = raw as Record<string, unknown>
  if (Object.keys(d).some((k) => !KEYS.includes(k))) return null
  const does = d.does
  if (!Array.isArray(does) || !does.length || !does.every(isLine)) return null
  const where = d.where ?? []
  if (!Array.isArray(where) || !where.every(isLine)) return null
  const version = d.version ?? null
  if (version !== null) {
    const v = version as Record<string, unknown>
    if (typeof version !== 'object' || Object.keys(v).length !== 2 || !isLine(v.from) || !isLine(v.to)) return null
  }
  if (!isLine(d.way_back)) return null
  const starts = d.starts ?? null
  if (starts !== null && !isLine(starts)) return null
  return { does: does as string[], where: where as string[], version: version as ActFacts['version'],
           way_back: d.way_back, starts: starts as string | null }
}

/** True when nothing is said, or everything said can be shown. */
export function actFactsShowable(raw: unknown): boolean {
  return raw === undefined || raw === null || readActFacts(raw) !== null
}

/** Every set of facts a phone's challenge carries: its single acts, its plan's steps and a change's two sides. */
export function challengeActFacts(facts: Record<string, any> | null | undefined): unknown[] {
  const rows = (v: unknown): any[] => (Array.isArray(v) ? v.filter((x) => x && typeof x === 'object') : [])
  const change = facts?.amendment
  return [...rows(facts?.acts).map((a) => a.act_facts), ...rows(facts?.plan_steps).map((s) => s.act_facts),
          change?.old?.act_facts, change?.new?.act_facts]
}

export function challengeActsShowable(facts: Record<string, any> | null | undefined): boolean {
  return challengeActFacts(facts).every(actFactsShowable)
}

/** What differs between two sets of facts: the parts, and the lines of `does` by their place (0 first). */
export function actFactsDiff(a: ActFacts | null, b: ActFacts | null): { parts: Set<ActPart>; lines: Set<number> } {
  const parts = new Set<ActPart>()
  const lines = new Set<number>()
  const x = a?.does ?? []
  const y = b?.does ?? []
  for (let i = 0; i < Math.max(x.length, y.length); i++) if (x[i] !== y[i]) lines.add(i)
  if (lines.size) parts.add('does')
  if (JSON.stringify(a?.where ?? []) !== JSON.stringify(b?.where ?? [])) parts.add('where')
  if (a?.version?.from !== b?.version?.from || a?.version?.to !== b?.version?.to) parts.add('version')
  if (a?.way_back !== b?.way_back) parts.add('way_back')
  if (a?.starts !== b?.starts) parts.add('starts')
  return { parts, lines }
}
