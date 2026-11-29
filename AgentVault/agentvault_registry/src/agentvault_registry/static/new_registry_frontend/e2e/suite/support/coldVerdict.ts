/**
 * V0672 72-T2: what a cold document that lost the ENTRY's own static imports means for the recovery sweep. Pure (no Playwright import), unit-tested on b230's record
 * (src/e2eSuite/recoveryColdVerdict.test.ts).
 *
 * fes-20261122T131607Z-b230 (recovery_sweep_member, sbx-beta, V0671): the cold load of /pocket/home lost 16 of the entry's own preloaded imports to the suite's own
 * interception (net::ERR_FAILED, "not cancelled by the page", before any API call). index.js never ran, so the page kept index.html's static landing text, and the sweep
 * read that as a kept failure. A document whose entry never started shows nothing the console kept: the page is NOT MEASURED, with the dropped files named.
 * Still judged: a sign-out, a guard's redirect to /login, and any crash (an entry that never ran logs none of these).
 */

/** The paths the document's head names as the entry's own: every script src, every modulepreload and every stylesheet, as pathnames (an address of our own or a path). */
export function entryPathsFromHtml(html: string): string[] {
  const out: string[] = []
  const add = (raw: string | undefined) => {
    if (!raw) return
    let path = raw
    try { path = new URL(raw, 'https://entry.invalid').pathname } catch { return }
    if (path.startsWith('/') && !out.includes(path)) out.push(path)
  }
  // document order: one pass over the script and link tags
  for (const m of html.matchAll(/<(script|link)\b[^>]*>/gi)) {
    const tag = m[0]
    if (m[1].toLowerCase() === 'script') { add(/\bsrc\s*=\s*["']([^"']+)["']/i.exec(tag)?.[1]); continue }
    if (!/\brel\s*=\s*["'](?:modulepreload|stylesheet)["']/i.test(tag)) continue
    add(/\bhref\s*=\s*["']([^"']+)["']/i.exec(tag)?.[1])
  }
  return out
}

/** The dropped rows (calls the suite's interception lost) whose path is one of the entry's own imports. */
export function droppedEntryImports<T extends { path: string }>(dropped: T[], entry: string[]): T[] {
  const own = new Set(entry)
  return dropped.filter((d) => own.has(d.path))
}

export interface EntryDropVerdict {
  /** the row's NOT MEASURED reason, naming the dropped files */
  notMeasured: string
  /** the dropped files (paths), in the order lost */
  files: string[]
}

/** NOT MEASURED for a cold document that lost any of the entry's own imports, when nothing else says what the console did: no sign-out, no redirect to /login, no
 *  crash. null leaves the page judged as before. */
export function entryDropVerdict(a: { dropped: Array<{ path: string }>, entry: string[], signout: string, crashes: string[] }): EntryDropVerdict | null {
  if (a.signout || a.crashes.length) return null
  const lost = droppedEntryImports(a.dropped, a.entry)
  if (!lost.length) return null
  const files = lost.map((d) => d.path)
  const shown = files.slice(0, 5).join(', ') + (files.length > 5 ? `, and ${files.length - 5} more` : '')
  return {
    files,
    notMeasured: `the cold load lost ${files.length} of the entry's own static imports (${a.entry.length} named by the document) to the suite's own interception `
      + `(Capture.interceptionDrop; ${shown}): index.js never ran, the page kept index.html's static text, so there was nothing the console kept to judge`,
  }
}
