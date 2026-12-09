/**
 * V0683 83-DX: the pages a person opens from a mail without a session, which keep working in a tab whose session ended
 * or was revoked meanwhile. On such a page the console asks nothing about the session: the auth store restores none at
 * its start, the router guard leaves it for the next page, a request asked there carries no credential (so its refusal
 * ends nothing), and a refusal answered there never sends the person to sign-in. A page belongs here only when it
 * calls nothing but public routes.
 */
export const SESSION_FREE_PAGES: readonly string[] = ['/device-removal/cancel']

/** The page the hash router shows now (path only, no query). */
export function hashPagePath(): string {
  try { return (window.location.hash || '').replace(/^#/, '').split('?')[0] || '/' } catch { return '' }
}

/** Whether a page (a path, or the page shown now when none is given) is a session-free one. */
export function isSessionFreePage(path?: string | null): boolean {
  const p = (path === undefined || path === null ? hashPagePath() : String(path)).split('?')[0]
  return SESSION_FREE_PAGES.includes(p)
}

/** V0683 83-DY: the router guard's question before the forced password change: send this navigation there? Never a
 *  session-free page (an account whose password must change can still cancel a removal from its mail); otherwise while
 *  a session is held and the flag is set, except the change page itself and sign-in. */
export function forcedPasswordChange(toName: unknown, toPath: string, isAuthenticated: boolean,
  mustChange: boolean): boolean {
  if (!isAuthenticated || !mustChange || isSessionFreePage(toPath)) return false
  return toName !== 'force-password-change' && toPath !== '/login'
}

/** The router guard's question: restore the session before this navigation? Never on the way into a session-free page;
 *  on the way out of one, yes (it restored none); otherwise when a token is held and no user is known yet. */
export function restoreSessionBefore(toPath: string, fromPath: string | undefined, hasUser: boolean,
  hasToken: boolean): boolean {
  if (isSessionFreePage(toPath) || hasUser) return false
  return hasToken || (!!fromPath && isSessionFreePage(fromPath))
}
