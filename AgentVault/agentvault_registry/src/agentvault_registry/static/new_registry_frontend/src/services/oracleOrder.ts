// V0672 72-OR2 (71-OR1's Rule A): the Oracle's chapters in ONE declared order (assets/docs/oracle/_order.json), read by the console and the docs site.
// Pure: no component, no import of a chapter file, so a test (and the docs site's build) can use it without the view.

export interface OracleSection { name: string; front: string[]; ids: string[] }
export interface OracleOrder { sections: OracleSection[] }

/** The ways a section's `ids` can break the rule "the front chapters first, then the rest ascending by number". Empty when it holds. */
export function checkRule(order: OracleOrder): string[] {
  const problems: string[] = []
  for (const s of order.sections) {
    const front = s.front || []
    const want = [...front, ...s.ids.filter((i) => !front.includes(i)).sort((a, b) => Number(a) - Number(b))]
    for (const f of front) if (!s.ids.includes(f)) problems.push(`${s.name}: front chapter ${f} is not in the section`)
    if (front.length && s.ids.slice(0, front.length).join() !== front.join()) problems.push(`${s.name}: the front chapters (${front.join(', ')}) are not first`)
    if (s.ids.join() !== want.join()) {
      const at = s.ids.findIndex((id, i) => id !== want[i])
      problems.push(`${s.name}: chapter ${s.ids[at]} is out of place (expected ${want[at]} there; the rule is the front chapters, then ascending)`)
    }
  }
  return problems
}

/** The console's table: the chapter definitions put in the declared order, each with its section and its number (= its id). Refuses a table that does not match. */
export function orderChapters<T extends { id: string }>(defs: T[], order: OracleOrder): Array<T & { section: string; number: string }> {
  const byId = new Map(defs.map((d) => [d.id, d]))
  const declared = order.sections.flatMap((s) => s.ids)
  const missing = declared.filter((id) => !byId.has(id))
  const unlisted = defs.map((d) => d.id).filter((id) => !declared.includes(id))
  const dup = declared.filter((id, i) => declared.indexOf(id) !== i)
  if (missing.length || unlisted.length || dup.length) {
    throw new Error(`the Oracle's declared order and its chapters disagree: declared but not defined ${missing.join(', ') || '-'}; defined but not declared ${unlisted.join(', ') || '-'}; declared twice ${dup.join(', ') || '-'}`)
  }
  return order.sections.flatMap((s) => s.ids.map((id) => ({ ...(byId.get(id) as T), section: s.name, number: id })))
}

/** The group headers a menu draws over `chapters` (one wherever the section changes): one per section when the order keeps each section together. */
export function sectionHeaders(chapters: Array<{ section: string }>): string[] {
  return chapters.filter((c, i) => c.section !== chapters[i - 1]?.section).map((c) => c.section)
}

/** The chapter before and after `id` in the declared order (null at the ends). */
export function neighbours<T extends { id: string }>(chapters: T[], id: string): { prev: T | null; next: T | null } {
  const i = chapters.findIndex((c) => c.id === id)
  return { prev: i > 0 ? chapters[i - 1] : null, next: i >= 0 && i < chapters.length - 1 ? chapters[i + 1] : null }
}

/** What `#/docs/<param>` opens: the chapter (a leading zero optional), the welcome chapter when no id is asked, and for an id that is no chapter the welcome
 *  chapter with `unknown` true and what was `asked`, so the page can say so instead of showing Welcome as if it had been asked for. */
export function resolveChapter<T extends { id: string }>(chapters: T[], param: unknown): { chapter: T; unknown: boolean; asked: string } {
  const asked = String(param ?? '').trim()
  if (!asked) return { chapter: chapters[0], unknown: false, asked }
  const hit = chapters.find((c) => c.id === asked.padStart(2, '0'))
  return hit ? { chapter: hit, unknown: false, asked } : { chapter: chapters[0], unknown: true, asked }
}
