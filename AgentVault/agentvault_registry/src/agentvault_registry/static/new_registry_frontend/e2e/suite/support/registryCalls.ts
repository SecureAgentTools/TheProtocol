/**
 * The calls the registry answers (the sweeps fail these, the loading sweep holds them), as ONE source: the regex every sweep matches a URL's path against, the roots it
 * is built from and, since V0672 72-T2, the URL patterns the narrow failer hands to the browser's Fetch domain so that ONLY these calls are paused (a static asset is
 * never held: a request the suite's interception holds loses Chromium's own retry of a refused HTTP/2 stream, Capture.interceptionDrop). Pure: no Playwright import.
 */
export const REGISTRY_CALL_ROOTS = ['api', 'mcp', '.well-known'] as const

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

export const REGISTRY_CALL = new RegExp(`^/(${REGISTRY_CALL_ROOTS.map(escapeRe).join('|')})/`)

/** `<origin>/<root>/*` for every root: the CDP Fetch.enable patterns of the narrow failer. */
export function registryCallPatterns(origin: string): string[] {
  return REGISTRY_CALL_ROOTS.map((root) => `${origin}/${root}/*`)
}
