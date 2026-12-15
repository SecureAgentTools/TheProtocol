// V0666 (gwo_dc5050837e93b0a64d1fdae7, room seq 4424): the landing page's "What's new", read from the docs' release
// notes (assets/docs/oracle/38_release_notes.md, newest release first, one page per release). The newest release's member
// lines ("**For members**", each "- **Lead-in.** body"): the lead-in and the body's first sentence, links and code marks
// taken out, at most a few, and never a line that says a value word (the console's wording sweep reads the landing page).
//
// V0685 85-LA5 (design C36): a line comes in two shapes and the strip keeps a WHOLE sentence of either. "**Lead-in.** A sentence."
// is a heading and its sentence (`run` false: two rows). "**The first words** of a sentence, and the rest." is one sentence whose
// first words are bold (`run` true: the strip draws title and line as one run, so the tail never stands alone as "now records the
// acts of every door" or ", and a poster can take an order back"). A sentence ends at a stop followed by a capital, a digit, a quote or
// the end, so "e.g. a name" and "1.19" do not end it.

export interface WhatsNewItem {
  title: string
  /** for a heading (`run` false) its sentence; for a run the rest of the sentence, with its leading space or punctuation as written */
  line: string
  run: boolean
}
export interface WhatsNew { version: string; items: WhatsNewItem[] }

const VALUE_WORDS = /\b(?:un)?stak(?:e|ed|es|er|ers|ing)?\b|\btokens?\b|\byield|\bearn|\bbank|\bfloats?\b|\bprofit|\binvest|\binterest\b|\bdividend|\breward|\bapy\b|\breturns?\b/i

/** A line of the notes as plain text: a markdown link keeps its words, a trailing chapter link goes, code marks go. */
function plain(s: string): string {
  return s.replace(/\s*\(\[[^\]]*\]\([^)]*\)\)\s*$/, '').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/`/g, '').replace(/\*\*/g, '').trim()
}

function firstSentence(s: string): string {
  const m = /^(.*?[.!?][)"”’']*)(?=\s+[A-Z0-9"“(‘']|\s*$)/.exec(s)
  return (m ? m[1]! : s).trim()
}

const SENTENCE_START = /^[A-Z0-9"“(‘']/

/** The newest release's member lines, or the named release's (`release`, "V0669"). */
export function parseWhatsNew(md: string, max = 4, release = ''): WhatsNew {
  const lines = md.split('\n')
  const start = lines.findIndex((l) => release ? l.trim() === `## ${release}` : /^## V\d{4,6}\s*$/.test(l))
  if (start < 0) return { version: '', items: [] }
  const version = lines[start]!.replace(/^##\s*/, '').trim()
  const items: WhatsNewItem[] = []
  let inMembers = false
  for (const l of lines.slice(start + 1)) {
    if (/^## /.test(l)) break
    if (/^\*\*[^*]+\*\*\s*$/.test(l.trim())) { inMembers = /^\*\*For members\*\*$/.test(l.trim()); continue }
    if (!inMembers) continue
    const m = /^- \*\*(.+?)\*\*\s*(.*)$/.exec(l)
    if (!m) continue
    const bold = plain(m[1]!)
    const rest = plain(m[2]!)
    if (!bold || !rest) continue
    let item: WhatsNewItem
    if (/[.!?]$/.test(bold) || SENTENCE_START.test(rest)) {
      // "**Lead-in.** A sentence.": a heading, and the sentence under it
      item = { title: bold.replace(/[.:]\s*$/, '').trim(), line: firstSentence(rest), run: false }
    } else {
      // "**The first words** of a sentence, and the rest.": one sentence, its first words bold; the line keeps the joint as written
      const whole = firstSentence(bold + (/^[,;:.]/.test(rest) ? '' : ' ') + rest)
      item = { title: bold, line: whole.slice(bold.length), run: true }
    }
    if (!item.title || !item.line.trim() || VALUE_WORDS.test(item.title) || VALUE_WORDS.test(item.line)) continue
    items.push(item)
    if (items.length >= max) break
  }
  return { version, items }
}
