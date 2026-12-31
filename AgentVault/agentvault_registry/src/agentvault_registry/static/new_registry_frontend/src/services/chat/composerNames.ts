/**
 * 91-CO: the names the writing box knows.
 *
 * Two questions, both about the text a person is writing in a room: "which names fit what stands after this @" (the list
 * above the box) and "does a member's name stand here without its @" (the one line that offers it). Pure: the members come
 * in, the answer goes out. What a mention writes is the panel's own rule (roomMembers.memberMention).
 */
import { memberKind, memberMention, type MemberKind, type RoomMember } from '@/services/chat/roomMembers'

export interface Callable {
  key: string
  /** what the list shows */
  name: string
  /** what a mention writes after "@" */
  mention: string
  kind: MemberKind
}

export const NAMES_MAX = 6
const NAME_MIN = 3

/** The members a mention can reach, without the sender. A person here is called by their handle: one without a handle (an
 *  older registry's sheet names none) cannot be called, so is not offered. */
export function callables(members: RoomMember[], selfKey: string | null | undefined): Callable[] {
  const live = members.filter((m) => !m.state || m.state === 'active')
  const self = String(selfKey || '').toLowerCase()
  const out: Callable[] = []
  for (const m of live) {
    const kind = memberKind(m)
    if (self && String(m.key || '').toLowerCase() === self) continue
    if (kind === 'developer' && !m.handle) continue
    const mention = memberMention(m, live)
    if (!mention) continue
    const shown = String(m.name || '').trim()
    out.push({ key: m.key, name: shown && shown !== m.key ? shown : mention, mention, kind })
  }
  return out
}

/** True where `at` stands inside a code span or a code block. */
function inCode(text: string, at: number): boolean {
  const before = text.slice(0, at)
  if (((before.match(/^```/gm) || []).length) % 2) return true
  const line = before.slice(before.lastIndexOf('\n') + 1)
  return ((line.match(/`/g) || []).length) % 2 === 1
}

function wordStarts(name: string, query: string): boolean {
  const n = name.toLowerCase()
  return n.startsWith(query) || n.split(/[\s_.-]+/).some((w) => w.startsWith(query))
}

/** The names that fit a query, the ones that begin with it first. */
export function matchNames(all: Callable[], query: string, max = NAMES_MAX): Callable[] {
  const q = query.toLowerCase()
  if (!q) return []
  const hits = all.filter((c) => wordStarts(c.name, q) || c.mention.toLowerCase().startsWith(q))
  const first = (c: Callable) => (c.name.toLowerCase().startsWith(q) || c.mention.toLowerCase().startsWith(q) ? 0 : 1)
  return hits.sort((a, b) => first(a) - first(b) || a.name.localeCompare(b.name)).slice(0, max)
}

/** "@" and at least one letter right before the caret: where it starts and what stands after it. A name may hold spaces,
 *  so the query runs back to the last "@" of the line; the list closes by itself once no name fits it. */
export function mentionAt(text: string, caret: number): { from: number; query: string } | null {
  const before = text.slice(0, caret)
  const line = before.slice(before.lastIndexOf('\n') + 1)
  const i = line.lastIndexOf('@')
  if (i < 0) return null
  const from = before.length - line.length + i
  const query = line.slice(i + 1)
  if (!/^\p{L}/u.test(query) || query.length > 120) return null
  if (from > 0 && /[\p{L}\p{N}_@]/u.test(text[from - 1])) return null
  return inCode(text, from) ? null : { from, query }
}

/** The text with the name in place of what was typed, and where the caret goes. */
export function withMention(text: string, caret: number, from: number, mention: string): { text: string; caret: number } {
  const after = text.slice(caret)
  const head = `${text.slice(0, from)}@${mention}`
  const gap = /^\s/.test(after) ? '' : ' '
  return { text: `${head}${gap}${after}`, caret: head.length + 1 }
}

const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Quotes and code are somebody's words or a program's: nothing in them is a call. Blanked, so places keep their index. */
function ownWords(text: string): string {
  const blank = (s: string) => s.replace(/[^\n]/g, ' ')
  return text
    .replace(/```[\s\S]*?(```|$)/g, blank)
    .replace(/`[^`\n]*`/g, blank)
    .replace(/^[ \t]*>.*$/gm, blank)
}

/** The first member whose whole name stands in the text without an "@" and who is not called already. */
export function nameWithoutAt(text: string, all: Callable[], closed: ReadonlySet<string>): { who: Callable; at: number; length: number } | null {
  if (!text || /^\s*\//.test(text)) return null
  const words = ownWords(text)
  let best: { who: Callable; at: number; length: number } | null = null
  for (const who of all) {
    if (closed.has(who.key) || who.name.length < NAME_MIN) continue
    if (new RegExp(`(?<![\\p{L}\\p{N}_@])@${esc(who.mention)}(?![\\p{L}\\p{N}_-])`, 'iu').test(words)) continue
    const m = new RegExp(`(?<![\\p{L}\\p{N}_@.:/-])${esc(who.name)}(?![\\p{L}\\p{N}_@-]|\\.[\\p{L}\\p{N}])`, 'iu').exec(words)
    if (m && (!best || m.index < best.at || (m.index === best.at && m[0].length > best.length))) {
      best = { who, at: m.index, length: m[0].length }
    }
  }
  return best
}

/** The text with the "@" put before the name that stands there. */
export function addAt(text: string, hit: { who: Callable; at: number; length: number }): string {
  return `${text.slice(0, hit.at)}@${hit.who.mention}${text.slice(hit.at + hit.length)}`
}

/** A draft that is only somebody else's words: every line is a quote or empty. */
export function onlyQuoted(text: string): boolean {
  const lines = text.split('\n').filter((l) => l.trim())
  return !!lines.length && lines.every((l) => l.trimStart().startsWith('>'))
}

/** Whether the speaker's chip, at its whole width, would leave the text field under 60 % of its row. */
export function speakerAboveBox(row: number, others: number, chip: number): boolean {
  return row > 0 && chip > 0 && row - others - chip < row * 0.6
}
