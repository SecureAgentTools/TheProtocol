/**
 * A kit release note in parts (V0681 80-F5). The public channel's note is one long line (beta.40: 1,549 characters) that the release channel
 * printed as a single paragraph full of build names. Its parts: the lead (the first sentence), and the first later sentence that is a list,
 * "Heading: item; item; item" with three items or more, as its heading and items. The whole note stays available as it is.
 */
export interface ReleaseNoteParts { lead: string; heading: string | null; items: string[] }

export function releaseNoteParts(note: string): ReleaseNoteParts {
  const text = String(note || '').trim()
  if (!text) return { lead: '', heading: null, items: [] }
  const sentences = text.split(/(?<=\.)\s+(?=[A-Z])/)
  const lead = sentences[0]
  for (const s of sentences.slice(1)) {
    const m = s.match(/^([^:;]{3,80}):\s+([\s\S]+?)\.?$/)
    if (!m) continue
    const items = m[2].split(/;\s+/).map((x) => x.trim()).filter(Boolean)
    if (items.length >= 3) return { lead, heading: m[1].trim(), items }
  }
  return { lead, heading: null, items: [] }
}
