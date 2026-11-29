/**
 * The sandbox's mail catcher (mailpit; §FESUITE, 2026-10-10). Both sandbox frames hand every mail to it: sbx-alpha on
 * agentvault_main_network, sbx-beta through the attachment on sbx_beta_network (a runtime one: a recreate of
 * agentvault_mailpit drops it, FINDINGS 2026-10-10 evening). A lifecycle about a mail reads the mail a person reads and
 * opens the link it carries, never a link the suite builds itself: lifecycle 05 built its invitation link from the API's
 * token and so could never see the mail's own link name another host.
 *
 * The runner reads the catcher's API on the host (the browser runs in its namespace; this module runs in the runner).
 * Nothing here prints a mail's body: a link's path is reported without its token.
 *
 * Which catcher is the target's own: the runner names it per target (scripts/fesuite/run.py TARGETS 'mail'), 'none'
 * where the target's mail reaches no catcher. The sandbox operators carry the template's placeholder mail host
 * (2026-10-11): the frames' catcher answers there but never holds their mail, so reading it would turn a missing lane
 * into a red that blames the product.
 */
const NAMED = (process.env.FESUITE_MAILPIT || 'http://127.0.0.1:8025').trim()
export const MAILPIT = NAMED === 'none' ? '' : NAMED.replace(/\/$/, '')

export interface Mail { id: string; subject: string; from: string; html: string; text: string; links: string[] }

async function read(path: string): Promise<any> {
  if (!MAILPIT) throw new Error('no mail catcher is named for this target')
  const r = await fetch(`${MAILPIT}${path}`, { signal: AbortSignal.timeout(10_000) })
  if (!r.ok) throw new Error(`the mail catcher answered ${r.status} for ${path.split('?')[0]}`)
  return r.json()
}

/** null when the catcher answers, else why a lifecycle about mail cannot measure here (NOT MEASURED, never red). */
export async function mailCatcherAbsent(): Promise<string | null> {
  if (!MAILPIT) return 'this target names no mail catcher: its mail reaches nothing the suite can read'
  try { await read('/api/v1/info'); return null } catch (e) { return `the mail catcher does not answer at ${MAILPIT} (${String(e).slice(0, 100)})` }
}

/** The ids of every mail to `address` so far: what an inbox held before the step that sends one. */
export async function inbox(address: string): Promise<Set<string>> {
  const b = await read(`/api/v1/search?query=${encodeURIComponent(`to:"${address}"`)}&limit=100`)
  return new Set(((b?.messages || []) as any[]).map((m) => String(m.ID)))
}

const decode = (s: string) => s.replace(/&amp;/g, '&').replace(/&#x3D;|&#61;/g, '=').replace(/&quot;/g, '"').replace(/&#39;/g, "'")

/** Every link a mail carries: the HTML's hrefs and the text part's URLs, in that order, each once. */
export function linksOf(html: string, text: string): string[] {
  const out = new Set<string>()
  for (const m of html.matchAll(/href\s*=\s*"([^"]+)"/gi)) out.add(decode(m[1]))
  for (const m of text.matchAll(/https?:\/\/[^\s<>"')\]]+/g)) out.add(m[0])
  return [...out].filter((l) => /^https?:\/\//.test(l) || l.startsWith('/'))
}

/** Wait for the next mail to `address` (one not in `before`) whose subject matches: the mail a person would open. */
export async function nextMail(address: string, subject: RegExp, before: Set<string>, timeoutMs = 45_000): Promise<Mail> {
  const t0 = Date.now()
  let seen: string[] = []
  while (Date.now() - t0 < timeoutMs) {
    const b = await read(`/api/v1/search?query=${encodeURIComponent(`to:"${address}"`)}&limit=100`)
    const rows = ((b?.messages || []) as any[]).filter((m) => !before.has(String(m.ID)))
    seen = rows.map((m) => String(m.Subject || ''))
    const hit = rows.find((m) => subject.test(String(m.Subject || '')))
    if (hit) {
      const full = await read(`/api/v1/message/${encodeURIComponent(String(hit.ID))}`)
      const html = String(full?.HTML || '')
      const text = String(full?.Text || '')
      return { id: String(hit.ID), subject: String(hit.Subject || ''), from: String(full?.From?.Address || ''), html, text, links: linksOf(html, text) }
    }
    await new Promise((r) => setTimeout(r, 1500))
  }
  throw new Error(`no mail to ${address} with a subject like ${subject} within ${Math.round(timeoutMs / 1000)} s`
    + (seen.length ? ` (new mail there: ${seen.slice(0, 3).map((s) => JSON.stringify(s)).join(', ')})` : ' (no new mail at all)'))
}

/** A link reported without what it carries: origin, path and the route after the #, its query dropped. */
export function shownLink(link: string): string {
  try {
    const u = new URL(link)
    return `${u.origin}${u.pathname}${u.hash.split('?')[0]}`
  } catch { return link.split('?')[0] }
}
