/**
 * V0687 87-EV: what a person typed in an act (a reason, a note) is kept in the registry's audit log, and the event names that
 * row. Where a registry answers with events it puts the text beside them: `words` by the field's name and, for an
 * administrator, `by` with who acted. An event of an earlier release still carries both in its own data.
 */
export interface EventWithWords {
  data?: Record<string, unknown> | null
  words?: Record<string, string> | null
  by?: string | null
}

const text = (value: unknown): string => (value == null ? '' : String(value))

/** What was typed under this name: the kept text, else what the event itself says. */
export function eventWord(ev: EventWithWords | null | undefined, name: string): string {
  return text(ev?.words?.[name] ?? ev?.data?.[name])
}

/** Who acted: what stands beside the event, else what an event of an earlier release says under this name. */
export function eventBy(ev: EventWithWords | null | undefined, name: string): string {
  return text(ev?.by ?? ev?.data?.[name])
}

/** The kept texts of one event in a line, with who typed them where the registry says so; '' when it has none. */
export function eventWordsLine(ev: EventWithWords | null | undefined): string {
  const said = Object.entries(ev?.words || {}).map(([name, value]) => `${name.replace(/_/g, ' ')}: ${value}`)
  return said.length && ev?.by ? [...said, ev.by].join(' · ') : said.join(' · ')
}

/** An event's data as it is shown raw, with the kept texts in it. */
export function eventDataWithWords(ev: EventWithWords): Record<string, unknown> {
  return { ...(ev.data || {}), ...(ev.words ? { words: ev.words } : {}), ...(ev.by ? { by: ev.by } : {}) }
}
