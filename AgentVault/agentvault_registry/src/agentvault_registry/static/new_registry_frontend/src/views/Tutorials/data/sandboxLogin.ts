/**
 * V0681 80-LC: the sandbox sign-in a track starts with. No step signs in as a shared account any more, and no step asks for or
 * carries a password: a step whose path is `/auth/login` is a SESSION step. The runner asks the console's own registry for
 * this person's sandbox session (POST /admin/tutorial/session); the registry makes it on the server, for an account of the
 * person's own on the sandbox (non-admin, a password nobody holds), keeps the token, and hands the page only a marker
 * (`session:a`, `session:b`). Every credential a later step returns is kept on the server too; the page holds placeholders.
 * The bodies below are never sent: they say what the step is.
 */
export const SANDBOX_TUTORIAL_LOGIN = { session: 'your own sandbox account, signed in for you' } as const

/** the Federation track's operator sign-in: the same session (its registry-wide steps are shown, not run) */
export const SANDBOX_ADMIN_LOGIN = SANDBOX_TUTORIAL_LOGIN

/** V0682 82-TW: a track that needs another developer (the Guild's worker) opens the person's second account, made the same
 *  way; its step carries `sessionRole: 'worker'` and the page holds the marker `session:a:worker` */
export const SANDBOX_WORKER_LOGIN = { session: 'a second sandbox account of your own, for the worker, signed in for you' } as const

/** A step that starts the person's sandbox session rather than calling the sandbox. */
export function isSessionStep(step: { apiCall: { path: string } }): boolean {
  return step.apiCall.path === '/auth/login'
}

const SECRET_SHAPES = [
  /\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\./,          // a JWT
  /\b(?:avreg|apt|att)_[A-Za-z0-9_-]{12,}/,                    // an API key, a payment or capability token
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  /otpauth:\/\//,
]

/** A copy of captured values without anything shaped like a credential: what the page may keep or save. Progress saved by an
 *  older page held the tokens themselves; they are dropped here, on load and on save. */
export function scrubSecrets(values: Record<string, any>): Record<string, any> {
  const out: Record<string, any> = {}
  for (const [k, v] of Object.entries(values || {})) {
    const text = typeof v === 'string' ? v : JSON.stringify(v ?? '')
    if (SECRET_SHAPES.some(rx => rx.test(text))) continue
    out[k] = v
  }
  return out
}

/**
 * Where a track reaches the sandbox's second registry. V0680 80-AT: the tracks named '/sandbox-b', a same-origin lane only
 * the retired Frame A console's vhost served, so on every console since the step answered the registry's own 404. The
 * registry itself proxies its sandboxes (routers/sandbox_proxy.py: ANY /api/v1/sandbox/b/<path>, whitelisted paths,
 * listed in /api/v1/public/registry-config as `sandbox_proxy`), and a direct call is `${targetBase}/api/v1${path}`.
 */
export const SANDBOX_B_BASE = '/api/v1/sandbox/b'
