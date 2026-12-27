/** V0689 89-CP: a phrase of services/contracts/next.ts in the reader's language, and the part of it that is drawn strong. */
import type { Phrase } from './next'

export type Tp = (key: string, fallback: string, params: Record<string, any>) => string
export interface Segment { text: string; strong: boolean }

/**
 * The text of a phrase, split where its template says `**`. The values go in after the split, held by marks, so a title that
 * holds two asterisks or a bracket stays what it is.
 */
export function segments(tp: Tp, phrase: Phrase): Segment[] {
  const params = phrase.params || {}
  const marks = Object.fromEntries(Object.keys(params).map(k => [k, `\u0001${k}\u0001`]))
  return tp(phrase.key, phrase.fallback, marks)
    .split('**')
    .map((piece, i) => ({ text: piece.replace(/\u0001(\w+)\u0001/g, (_m, k) => String(params[k] ?? '')), strong: i % 2 === 1 }))
    .filter(s => s.text !== '')
}

export const say = (tp: Tp, phrase: Phrase): string => segments(tp, phrase).map(s => s.text).join('')
