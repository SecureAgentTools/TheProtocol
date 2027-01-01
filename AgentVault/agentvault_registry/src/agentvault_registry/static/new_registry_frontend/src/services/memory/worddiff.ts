/**
 * V0692 92-M4: the words that differ between the text in force and the proposed one, for showing them side by side. A plain
 * longest-common-subsequence over words; the texts of a memory are short (4,000 characters at most).
 */
export interface Piece { text: string; changed: boolean }

const split = (s: string): string[] => s.match(/\s+|[^\s]+/g) || []

/** {old, new}: each text as pieces, the ones that are only in that text marked `changed`. Spaces are never marked alone. */
export function wordDiff(before: string, after: string): { old: Piece[]; new: Piece[] } {
  const a = split(before)
  const b = split(after)
  const w = b.length + 1
  const lcs = new Uint16Array((a.length + 1) * w)
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i * w + j] = a[i] === b[j] ? lcs[(i + 1) * w + j + 1] + 1 : Math.max(lcs[(i + 1) * w + j], lcs[i * w + j + 1])
    }
  }
  const old: Piece[] = []
  const now: Piece[] = []
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) { old.push({ text: a[i], changed: false }); now.push({ text: b[j], changed: false }); i++; j++ } else
    if (j >= b.length || (i < a.length && lcs[(i + 1) * w + j] >= lcs[i * w + j + 1])) { old.push({ text: a[i], changed: true }); i++ } else { now.push({ text: b[j], changed: true }); j++ }
  }
  return { old: joined(old), new: joined(now) }
}

/** Neighbouring changed words, and the space between them, read as one mark. */
function joined(pieces: Piece[]): Piece[] {
  const out: Piece[] = []
  for (let k = 0; k < pieces.length; k++) {
    const p = pieces[k]
    const space = /^\s+$/.test(p.text)
    const changed = space ? !!out[out.length - 1]?.changed && !!pieces[k + 1]?.changed : p.changed
    const last = out[out.length - 1]
    if (last && last.changed === changed) last.text += p.text
    else out.push({ text: p.text, changed })
  }
  return out
}
