/**
 * V0692 92-M4: how the memory's page says who, when and which kind. Plain functions over the translator the page gives.
 */
import { appLocale } from '@/services/appLocale'
import type { MemoryEntry, MemoryKind, Who } from '@/services/api/memory'
import type { PlainT, TP } from './types'

export const KIND_WORDS: Record<MemoryKind, [string, string]> = {
  rule: ['memory.kind.rule', 'Rule'], decision: ['memory.kind.decision', 'Decision'],
  state: ['memory.kind.state', 'State'], lesson: ['memory.kind.lesson', 'Lesson'],
}

/** "4 rules · 12 decisions": the kinds a lane holds, those with none left out. */
export function holdsWords(counts: Record<MemoryKind, number>, t: PlainT, tp: TP): string {
  const one: Record<MemoryKind, [string, string, string, string]> = {
    rule: ['memory.count.rule', '1 rule', 'memory.count.rules', '{n} rules'],
    decision: ['memory.count.decision', '1 decision', 'memory.count.decisions', '{n} decisions'],
    state: ['memory.count.state', '1 state', 'memory.count.states', '{n} states'],
    lesson: ['memory.count.lesson', '1 lesson', 'memory.count.lessons', '{n} lessons'],
  }
  const parts = (Object.keys(one) as MemoryKind[]).filter(k => counts[k]).map(k => {
    const [key1, en1, keyN, enN] = one[k]
    return counts[k] === 1 ? t(key1, en1) : tp(keyN, enN, { n: counts[k] })
  })
  return parts.join(' · ') || t('memory.count.none', 'nothing yet')
}

/** "you", or the agent's name with its role beside it. */
export function whoName(who: Who | null | undefined, t: PlainT, role?: string | null): string {
  if (!who) return ''
  if (who.owner) return t('memory.you', 'you')
  const name = who.name || (who.did ? `…${who.did.slice(-8)}` : '')
  return role ? `${name} (${role})` : name
}

const fmt = (iso: string, o: Intl.DateTimeFormatOptions) => new Date(iso).toLocaleString(appLocale(), o)

export const day = (iso: string | null) => (iso ? fmt(iso, { day: 'numeric', month: 'long' }) : '')
export const dayTime = (iso: string | null) => (iso ? fmt(iso, { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) : '')

/** "2 hours ago": the largest unit that is at least one. */
export function ago(iso: string | null, now = Date.now()): string {
  if (!iso) return ''
  const s = Math.max(0, (now - Date.parse(iso)) / 1000)
  const [n, unit]: [number, Intl.RelativeTimeFormatUnit] = s < 3600 ? [Math.round(s / 60), 'minute'] : s < 86400 ? [Math.round(s / 3600), 'hour'] : [Math.round(s / 86400), 'day']
  return new Intl.RelativeTimeFormat(appLocale(), { numeric: 'auto' }).format(-n, unit)
}

/** Whole days since. */
export const daysSince = (iso: string, now = Date.now()) => Math.max(0, Math.floor((now - Date.parse(iso)) / 86_400_000))

/** A date field's value (YYYY-MM-DD, this device's day) as the end of that day, and back. */
export const endOfDay = (value: string): string => new Date(`${value}T23:59:59`).toISOString()
export function dateValue(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** The chips under an entry's kind: what binds, what waits, what to check first, a stranger's words. */
export function chipsOf(e: MemoryEntry, t: PlainT): { cls: string; words: string }[] {
  const out: { cls: string; words: string }[] = []
  const binds = e.status === 'in force' && !e.marked && !!e.confirmed && e.kind === 'rule'
  if (binds) out.push({ cls: 'ok', words: t('memory.chip.binds', 'binds') })
  if (e.status === 'waits') out.push({ cls: 'cy', words: t('memory.chip.waits', 'waits for a yes') })
  if (e.status === 'closed') out.push({ cls: '', words: t('memory.chip.closed', 'closed') })
  if (e.status === 'replaced') out.push({ cls: '', words: t('memory.chip.replaced', 'replaced') })
  if (e.finished) out.push({ cls: '', words: t('memory.chip.finished', 'finished') })
  if (e.check_first) out.push({ cls: 'warn', words: t('memory.chip.check', 'check first') })
  if (e.marked) out.push({ cls: 'warn', words: t('memory.chip.stranger', 'words of a stranger') })
  return out
}

/** "by Wren (writer) · yes by you · December 29 · version 3": what stands under an entry's text. `checkDays` is the lane's. */
export function metaWords(e: MemoryEntry, t: PlainT, tp: TP, checkDays?: number): string {
  const parts: string[] = []
  if (e.author) parts.push(tp('memory.meta.by', 'by {who}', { who: whoName(e.author, t, e.role) }))
  const own = !!e.author?.owner && !!e.confirmed?.owner
  if (e.confirmed && !own) parts.push(tp('memory.meta.yesBy', 'yes by {who}', { who: whoName(e.confirmed, t) }))
  const at = day(e.confirmed_at || e.written_at || e.updated_at)
  if (at) parts.push(own && e.confirmed_at ? tp('memory.meta.confirmed', 'confirmed {date}', { date: at }) : at)
  if (e.version > 1) parts.push(tp('memory.meta.version', 'version {n}', { n: e.version }))
  if (e.check_first) {
    if (e.rests.some(r => !r.stands)) parts.push(t('memory.meta.gone', 'rests on something that no longer stands'))
    else if (checkDays) parts.push(tp('memory.meta.older', 'older than {n} days', { n: checkDays }))
  }
  if (e.marked) parts.push(t('memory.meta.marked', 'never loads by itself'))
  if (e.rests.length) parts.push(tp('memory.meta.rests', 'rests on: {what}', { what: e.rests.map(r => r.title || r.id).join(', ') }))
  return parts.join(' · ')
}

/** A title somebody gave. Where nobody did, the registry makes one from the first line: then the text alone is shown. */
export const ownTitle = (e: { title: string | null; text: string | null }): boolean =>
  !!e.title && !!e.text && !e.text.replace(/\s+/g, ' ').trim().startsWith(e.title)
