/**
 * How an entry of e2e/suite/public-wording-allowlist.json matches a sentence (51-public-wording). An entry is ONE exact
 * sentence or line. One exception, on agentvault2-17's word (§BAFIN, 2026-10-04: "the frame's own unit code; the letter
 * discloses the AVT name (B.3.1)"): an entry may hold ONE `{unit}` slot, which takes a unit code and nothing else (2 to 6
 * capital letters: SBXA, SBXB, ECU, ACU, AVT); every other character stays an exact match. A slot entry must refuse its
 * controls (a lowercase word, a longer phrase, a digit, nothing in the slot) and accept real codes: unitSlotControls()
 * names every control it gets wrong, and 51's loader refuses the run on any. Pure functions, no browser: the 51 spec and
 * an offline check import the same code.
 */
export const UNIT_SLOT = '{unit}'
const UNIT_CODE = '[A-Z]{2,6}'
const esc = (x: string) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Whitespace collapsed, ends trimmed: how 51 reads a page's sentences. */
export const normText = (s: string) => s.replace(/\s+/g, ' ').trim()

/** The test an entry applies to a sentence or a line (both already normalised). */
export function entryMatcher(text: string): (s: string) => boolean {
  const t = normText(text)
  if (!t.includes(UNIT_SLOT)) return (s) => s === t
  const parts = t.split(UNIT_SLOT)
  if (parts.length !== 2) throw new Error(`an allowlist entry holds more than one ${UNIT_SLOT}: "${t.slice(0, 80)}"`)
  const re = new RegExp(`^${esc(parts[0])}${UNIT_CODE}${esc(parts[1])}$`)
  return (s) => re.test(s)
}

/** What a slot entry must accept, and what it must refuse (agentvault2-17's condition 2: a lowercase word or a longer
 *  phrase in the slot stays red). Returns every control the entry gets wrong; empty for a sound entry or a plain one. */
export function unitSlotControls(text: string): string[] {
  const t = normText(text)
  if (!t.includes(UNIT_SLOT)) return []
  const m = entryMatcher(t)
  const fill = (v: string) => t.replace(UNIT_SLOT, v)
  const mustAccept = ['SBXA', 'SBXB', 'ECU', 'ACU'].map(fill)
  const mustRefuse = ['sbxa', 'Sbxa', 'SBXA SBXB', 'the frame unit', 'SBXAAAA', 'SBX1', 'S', ''].map(fill)
  return [...mustAccept.filter((s) => !m(s)).map((s) => `refuses "${s}"`), ...mustRefuse.filter((s) => m(s)).map((s) => `accepts "${s}"`)]
}
