/**
 * V0677 77-TR1: one sentence with a part the template draws itself (a bold phrase, a link, a value), kept whole for the
 * translator. The template passes a mark for each part as a tp() parameter, then splits the translated sentence at the
 * marks and draws each part where that language puts it: never a sentence cut into fragments that each translate alone.
 *
 *   tp('k', 'Kept {retained} for 10 years', { retained: mark('retained') })  ->  splitMarks(...)
 *   -> [{ text: 'Kept ' }, { mark: 'retained' }, { text: ' for 10 years' }]
 */
const SEP = '⁣'   // INVISIBLE SEPARATOR: never typed by a translator, never in a bundle

export function mark(name: string): string {
  return `${SEP}${name}${SEP}`
}

export interface MarkPart { mark: string | null, text: string }

export function splitMarks(sentence: string): MarkPart[] {
  return String(sentence || '')
    .split(new RegExp(`(${SEP}[A-Za-z0-9_]+${SEP})`))
    .filter(Boolean)
    .map((p) => {
      const m = p.match(new RegExp(`^${SEP}([A-Za-z0-9_]+)${SEP}$`))
      return m ? { mark: m[1], text: '' } : { mark: null, text: p }
    })
}
