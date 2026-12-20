/**
 * POCKET biometric app-lock (2026-07-08) — WebAuthn PLATFORM authenticator (Face ID / Touch ID /
 * Android fingerprint) as a device-local lock over the Pocket shell.
 *
 * HONEST SCOPE: this is an app-LOCK (client-side gate over an already-authenticated session),
 * not passkey server auth. The session JWT is untouched; the lock keeps casual access off an
 * unlocked phone — the exact pattern consumer phone apps use for their in-app biometric lock.
 * Full passkey LOGIN (server-side WebAuthn ceremony) is the flagged follow-up.
 */
import { ref, readonly } from 'vue'
import {
  credentialVault, vaultKeyFromPrf, deviceVaultKey, newVaultSalt, b64uToBuf as vB64uToBuf,
} from '@/services/credentialVault'
// V0683 83-DW: the registration loop lives in services/cockpit/deviceEnrol (the desk's queue uses it too); exported here as before
import { askAgainAt, registerDeviceCredential, shownMinute } from '@/services/cockpit/deviceEnrol'
import { enrolledCredentialIds } from '@/services/cockpit/deviceKey'   // V0687 87-FP
import { refusalMessage } from '@/services/api/refusal'
import { appLocale } from '@/services/appLocale'   // V0684 84-DA: the time a new ask opens, on this device's clock
export { registerDeviceCredential }

/** The one note of this device's keys (V0687 87-FP: two keys in one note, never one replacing the other):
 *   credId         the key of the LOCK and of the sealed credentials (a vault sealed under a key opens only with that key)
 *   confirmCredId  the key this device CONFIRMS with: the one the registry recorded (or this device found again)
 *  They are the same key on most devices. Where they differ, both stay: the lock opens with its key, the confirmations
 *  are signed with theirs. */
const KEY = 'pk_biolock'          // { enabled: true, credId: <b64url>, prf?: boolean, confirmCredId?: <b64url> }
const SESSION_KEY = 'pk_unlocked' // sessionStorage — unlocked for this browser session
const GRACE_MS = 2 * 60 * 1000    // background grace before relock

const locked = ref(false)
const enabled = ref(false)
const busy = ref(false)
let hiddenAt = 0
let wired = false

/** Where this device's server-side registration stands: the lock itself is local and works either way. V0684 84-DA:
 *  `limited`, refused by the hourly limit on new-device asks (the note says when this device can ask again). */
export type ServerEnrolState = 'idle' | 'waiting_device' | 'registered' | 'timed_out' | 'needs_code' | 'refused' | 'limited'
  | 'skipped'
  /** V0687 87-FP: this device already held an enrolled key of the account: it is used again and no second one is made */
  | 'found'
const serverEnrol = ref<{ state: ServerEnrolState; note: string }>({ state: 'idle', note: '' })
/** V0687 87-FP: the key an enrolment just made, while the registry has not recorded it (an enrolled device is asked to approve it): the
 *  code the approving device types is this key's, and the note still names the key the registry honours. Null when no enrolment runs. */
const pendingCredId = ref<string | null>(null)

function b64uToBuf(s: string): ArrayBuffer {
  const b = atob(s.replace(/-/g, '+').replace(/_/g, '/'))
  const a = new Uint8Array(b.length)
  for (let i = 0; i < b.length; i++) a[i] = b.charCodeAt(i)
  return a.buffer
}
function bufToB64u(b: ArrayBuffer): string {
  return btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}
// TS 5.7+ types a Uint8Array by its buffer; WebAuthn and Push take a BufferSource, which excludes a buffer that could be
// shared, so these helpers say what they return: a fresh ArrayBuffer-backed array.
function rand(n = 32): Uint8Array<ArrayBuffer> { const a = new Uint8Array(n); crypto.getRandomValues(a); return a }
interface Note { enabled?: boolean; credId?: string; prf?: boolean; confirmCredId?: string }
function readCfg(): Note & { enabled: boolean } {
  try {
    const n = JSON.parse(localStorage.getItem(KEY) || '{}')
    return n && typeof n === 'object' ? { ...n, enabled: !!n.enabled } : { enabled: false }
  } catch { return { enabled: false } }
}
/** merge into the note, never replace it: what a patch does not name stays (V0687 87-FP) */
function writeCfg(patch: Partial<Note>): void {
  try { localStorage.setItem(KEY, JSON.stringify({ ...readCfg(), ...patch })) } catch { /* storage refused */ }
}

/**
 * §POCKETBRIDGE #PK32 — ONE CEREMONY, BOTH JOBS.
 * When the credential vault is sealed under 'webauthn-prf', every biometric
 * assertion this file performs also asks the authenticator to evaluate the
 * vault's PRF salt, and a successful prompt UNSEALS the vault in the same
 * breath. Without this, unlocking Pocket and then sending money would cost
 * two fingerprints for one intent — the exact double-prompt the approve-login
 * screen's comment warns about.
 */
function vaultPrfRequest(): { extensions: any; salt: string } | null {
  try {
    if (credentialVault.state() !== 'sealed-locked') return null
    if (credentialVault.kdf() !== 'webauthn-prf') return null
    const salt = credentialVault.saltB64u()
    if (!salt) return null
    return { extensions: { prf: { eval: { first: vB64uToBuf(salt) } } }, salt }
  } catch { return null }
}

async function maybeUnsealFromAssertion(assertion: any, salt: string | null): Promise<void> {
  if (!salt) return
  try {
    const prfOut = assertion?.getClientExtensionResults?.()?.prf?.results?.first
    if (!prfOut) return   // authenticator did not evaluate — vault stays locked, honestly
    const key = await vaultKeyFromPrf(prfOut, salt)
    await credentialVault.unseal(key)
  } catch (e) {
    // A failed unseal must never fail the UNLOCK — the session is still valid,
    // the vault just stays sealed and consumers say so.
    console.warn('[pocket-lock] vault unseal failed', e)
  }
}

/** device-key vaults need no biometric for the KEY — open them as soon as the
 *  shell asks. (The lock screen still gates the UI exactly as before.) */
export async function maybeUnsealDeviceKeyVault(): Promise<void> {
  try {
    if (credentialVault.state() !== 'sealed-locked') return
    if (credentialVault.kdf() !== 'device-key') return
    await credentialVault.unseal(await deviceVaultKey())
  } catch (e) { console.warn('[pocket-lock] device-key unseal failed', e) }
}

/** Router-visible lock state. The lock USED to be only an overlay inside PocketShell, which
 *  meant the Android back button simply navigated out of the shell and landed in advanced mode
 *  with no biometric ever provided (Commander-found, 2026-07-25). A dismissible overlay is not
 *  an access control; the guard in router/index.ts consults this so the lock is enforced on
 *  every route, not just the one that happens to render the overlay. */
/** The ONE credential this device holds. Everything that needs a biometric — the lock, a
 *  liability confirmation, a sign-in approval — signs with THIS id. Handing an empty or unknown
 *  allowCredentials to the browser is what makes it fall back to the account passkey picker
 *  (the "Google approval" sheet the Commander hit), so callers must always pass it. */
export function pocketCredentialId(): string | null {
  const cfg = readCfg()
  return cfg.confirmCredId || cfg.credId || null
}

/** V0687 87-FP: the key of the lock and of the sealed credentials, which is not always the key that confirms. */
export function pocketLockCredentialId(): string | null {
  return readCfg().credId || null
}

/** V0687 87-FP: this device signs its confirmations with this key (the registry recorded it, or this device found it
 *  again among the account's enrolled keys). The lock's key is untouched. */
export function noteConfirmKey(credId: string): boolean {
  if (!credId) return false
  writeCfg({ confirmCredId: credId })
  return readCfg().confirmCredId === credId   // a browser that refused the write says so
}

/** V0687 87-FP: this device's key was revoked: it no longer confirms with it. The lock's own key stays (the lock and a
 *  sealed vault do not depend on the registry). */
export function forgetConfirmKey(): void {
  const cfg = readCfg()
  if (!cfg.confirmCredId) return
  const { confirmCredId: _gone, ...rest } = cfg
  try { localStorage.setItem(KEY, JSON.stringify(rest)) } catch { /* storage refused */ }
}

/** a vault sealed under the lock key's PRF opens only with that key: the lock's key must not move off it */
function vaultSealedUnderLockKey(): boolean {
  try { return credentialVault.isSealed() && credentialVault.kdf() === 'webauthn-prf' } catch { return false }
}

/** Mark the session as biometrically satisfied. Called after a biometric LOGIN so the shell does
 *  not immediately demand a second fingerprint for the same human, in the same breath. */
export function markPocketUnlocked(): void {
  try { sessionStorage.setItem(SESSION_KEY, '1') } catch {}
}

export function pocketLockEngaged(): boolean {
  try {
    const raw = localStorage.getItem(KEY)
    const cfg = raw ? JSON.parse(raw) : null
    if (!cfg?.enabled || !cfg?.credId) return false
    return sessionStorage.getItem(SESSION_KEY) !== '1'
  } catch { return false }
}


export function usePocketLock() {
  enabled.value = !!readCfg().enabled

  async function available(): Promise<boolean> {
    try {
      return !!window.PublicKeyCredential &&
        await (PublicKeyCredential as any).isUserVerifyingPlatformAuthenticatorAvailable()
    } catch { return false }
  }

  /** V0687 87-FP: this device already holds one of the account's enrolled keys (the browser said so when a second one was
   *  asked for): ask for it by id, with the fingerprint, and take it up again. Nothing new is made and nothing is asked
   *  of another device. Returns false where the person did not give the fingerprint. */
  async function takeUpHeldKey(ids: string[]): Promise<boolean> {
    let a: any = null
    try {
      a = await navigator.credentials.get({
        publicKey: {
          challenge: rand(),
          allowCredentials: ids.map((id) => ({ type: 'public-key' as const, id: b64uToBuf(id), transports: ['internal' as const] })),
          userVerification: 'required',
          timeout: 60000,
        },
      })
    } catch { return false }
    const credId = typeof a?.id === 'string' ? a.id : (a?.rawId ? bufToB64u(a.rawId) : '')
    // only a key of the list that was asked for: a browser or an extension may answer with another passkey for this address
    if (!credId || !ids.includes(credId)) return false
    noteConfirmKey(credId)
    if (!(readCfg().enabled && readCfg().credId)) writeCfg({ enabled: true, credId })   // the lock has none yet: this one
    enabled.value = true
    try { sessionStorage.setItem(SESSION_KEY, '1') } catch {}
    serverEnrol.value = { state: 'found', note: 'This device already holds a key of your account. It is used again; no second key was made.' }
    return true
  }

  /** Enroll the device biometric (creates a platform credential kept on-device).
   *  V0687 87-FP: the keys of the account the registry honours are named to the browser, so a device that holds one is
   *  never given a second (it takes the one it holds up again), and the new key replaces nothing: the note of a key the
   *  registry honours stays until the registry has recorded the new one (cancelled, refused, lapsed, limited, the app
   *  closed in between: the old note stays), and a vault sealed under the lock's key keeps that key as the lock's. */
  async function enroll(opts: { upgradeLock?: boolean } = {}): Promise<boolean> {
    busy.value = true
    serverEnrol.value = { state: 'idle', note: '' }
    try {
      // the account's enrolled keys (read before the ceremony; a read that fails names none, as before)
      let honoured: string[] = []
      try {
        const { devicePushApi } = await import('@/services/api/devicePush')
        honoured = enrolledCredentialIds((await devicePushApi.listMine()).devices as any[])
      } catch { honoured = [] }
      // the upgrade of a lock key that predates PRF makes a new key beside it: that one key is not named to the browser
      const lockKeyNow = readCfg().credId
      const excluded = opts.upgradeLock && lockKeyNow ? honoured.filter((id) => id !== lockKeyNow) : honoured
      // D6-850: the credential answers the registry's OWN challenge (used once, ten minutes), or the registry will not
      // bind it. Without one (device keys dark on this registry, or the read failed) the lock still works on this
      // device alone, as it always has, and nothing is sent to the server.
      let serverChallenge: string | null = null
      try {
        const { liabilityApi } = await import('@/services/api/liability')
        const opts = await liabilityApi.webauthnSelfOptions()
        serverChallenge = typeof opts?.challenge === 'string' && opts.challenge ? opts.challenge : null
      } catch { serverChallenge = null }
      let cred: any
      try {
        cred = await navigator.credentials.create({
          publicKey: {
            challenge: serverChallenge ? b64uToBuf(serverChallenge) : rand(),
            rp: { name: 'Pocket', id: location.hostname },
            user: { id: rand(16), name: 'pocket-lock', displayName: 'Pocket lock' },
            // ES256 ONLY. RS256 was accepted here before, but the server-side verifier speaks
            // ES256 — an RS256 credential would lock fine and then fail every signed confirmation.
            pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
            // V0687 87-FP (A2): the browser refuses to make a key on a device that holds one of these
            excludeCredentials: excluded.map((id) => ({ type: 'public-key' as const, id: b64uToBuf(id) })),
            authenticatorSelection: { authenticatorAttachment: 'platform', userVerification: 'required', residentKey: 'discouraged' },
            timeout: 60000,
            attestation: 'none',
            // #PK32 — ask for the PRF extension at CREATE time. Without it, the
            // authenticator will not evaluate PRF at get() time and the sealed
            // vault cannot use this credential. Harmless where unsupported.
            extensions: { prf: {} } as any,
          },
        })
      } catch (e: any) {
        if (e?.name === 'InvalidStateError' && excluded.length && !opts.upgradeLock) return await takeUpHeldKey(honoured)
        return false
      }
      if (!cred?.rawId) return false
      const credId = bufToB64u(cred.rawId)
      const prfEnabled = !!cred.getClientExtensionResults?.()?.prf?.enabled
      // the lock works on this device alone and nothing is lost by moving it, so it moves to the new key at once, as it
      // always did, except where a vault is sealed under the old lock key (it opens only with that key). The key this device
      // CONFIRMS with is not the lock's: it stays what it was (a note that held only the lock's key keeps that key as
      // the one it confirms with) until the registry has recorded the new one.
      const before = readCfg()
      const hadLockKey = !!(before.enabled && before.credId)
      if (!hadLockKey) writeCfg({ enabled: true, credId, prf: prfEnabled })
      else if (before.credId !== credId && !vaultSealedUnderLockKey()) {
        writeCfg({ credId, prf: prfEnabled, ...(before.confirmCredId ? {} : { confirmCredId: before.credId }) })
      }
      enabled.value = true
      try { sessionStorage.setItem(SESSION_KEY, '1') } catch {}
      // the new key's own code is what the approving device types while this device waits: kept apart from the note
      pendingCredId.value = credId

      // Register the SAME credential server-side so it can also sign confirmations and sign-in
      // approvals. One enrolment, one credential, one prompt — instead of the lock and the
      // signer each minting their own. Best-effort: if the registry has the feature dark, the
      // local lock still works exactly as before.
      if (!serverChallenge) {
        serverEnrol.value = { state: 'skipped', note: '' }
        return true
      }
      try {
        const { apiClient } = await import('@/services/api/client')
        const out = await registerDeviceCredential(
          // V0683 83-PC: while this device waits (or asks a code) the registry answers 428, which the enrolment reads
          // and says beside the key on every try: an answer, never the client's global alarm
          // V0684 84-DA: and the hourly limit's 429, said beside the key with when a new ask opens (no rate-limit notice),
          // and the registry's end of a press whose ask lapsed (410), said as the ask lapsed
          (b) => apiClient.post('/liability/webauthn/register', b, { expectedStatuses: [410, 428, 429], quietRateLimit: true }),
          {
            attestation_object: bufToB64u(cred.response.attestationObject),
            client_data_json: bufToB64u(cred.response.clientDataJSON),
          },
          (_reason, code) => {
            serverEnrol.value = {
              state: 'waiting_device',
              // V0683 83-DW: the approving device's person types the code this device shows (it is not shown there)
              // V0684 84-DA: with what (that device's fingerprint): a device that is not enrolled cannot approve it
              note: "Approve this new device on one of your enrolled devices, with that device's fingerprint or screen lock: "
                + 'open Approvals there (on a phone, Pocket, then Approvals; on a desk, Pocket mode, then Approvals)'
                + (code ? ` and type the code ${code} shown here` : ' and type the code this device shows')
                + '. A device that is not enrolled cannot approve it. This screen finishes by itself.',
            }
          },
          {
            // the account's first device, with 2FA on: a current code from the authenticator app
            askCode: async (reason) => {
              try {
                return window.prompt(`Enter a current code from your authenticator app to add this device (${reason}).`)
              } catch { return null }
            },
          },
        )
        if (out === 'registered') {
          // only now does the new key take a place: the registry has recorded it
          noteConfirmKey(credId)
        }
        serverEnrol.value = out === 'registered'
          ? { state: 'registered', note: '' }
          : out === 'needs_code'
            ? { state: 'needs_code', note: 'A first device on an account with 2FA takes a current authenticator code. Enrol again to enter one.' }
            // V0684 84-DA: the registry ended the press's one ask (it lapsed), and nobody was asked again
            : { state: 'timed_out', note: "This device's ask lapsed: no enrolled device approved it while the ask was open. "
                + 'Enrol again to ask once more; each ask counts toward an hourly limit.' }
      } catch (e: any) {
        // V0683 83-DW: in words. V0684 84-DA: the hourly limit on new-device asks says when this device can ask again
        const again = askAgainAt(e)
        serverEnrol.value = again
          ? { state: 'limited', note: 'This account asked to add a new device as often as an hour allows. '
              + `This device can ask again at ${shownMinute(again).toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit' })}.` }
          : { state: 'refused', note: refusalMessage(e, 'The registry refused this device.') }
        console.warn('[pocket-lock] biometric enrolled locally but not registered server-side', e)
      }
      return true
    } catch { return false }
    finally { busy.value = false; pendingCredId.value = null }
  }

  /** Turn the lock off. Refused while the vault is sealed under this
   *  credential's PRF — removing the lock then would strand the only key that
   *  can ever open the vault. Unseal first (Menu → Settings → sealed credentials). */
  function disable(): { ok: boolean; reason?: string } {
    try {
      if (credentialVault.isSealed() && credentialVault.kdf() === 'webauthn-prf') {
        return { ok: false, reason: 'Credentials are sealed with this fingerprint key. Unseal them first, then turn the lock off.' }
      }
    } catch { /* vault unreadable — do not block the lock over it */ }
    // V0687 87-FP: the lock goes, the key this device confirms with stays (it belongs to the registry's record, not the lock)
    const keep = readCfg().confirmCredId
    try { if (keep) localStorage.setItem(KEY, JSON.stringify({ enabled: false, confirmCredId: keep })); else localStorage.removeItem(KEY) } catch {}
    enabled.value = false
    locked.value = false
    return { ok: true }
  }

  /** Biometric prompt against the enrolled credential. A sealed vault rides
   *  the same assertion (PRF eval) and opens with it — one prompt, both jobs. */
  async function unlock(): Promise<boolean> {
    const cfg = readCfg()
    if (!cfg.enabled || !cfg.credId) { locked.value = false; return true }
    busy.value = true
    const prfReq = vaultPrfRequest()
    try {
      const a: any = await navigator.credentials.get({
        publicKey: {
          challenge: rand(),
          allowCredentials: [{ type: 'public-key', id: b64uToBuf(cfg.credId) }],
          userVerification: 'required',
          timeout: 60000,
          ...(prfReq ? { extensions: prfReq.extensions } : {}),
        },
      })
      if (a) {
        await maybeUnsealFromAssertion(a, prfReq?.salt ?? null)
        locked.value = false
        try { sessionStorage.setItem(SESSION_KEY, '1') } catch {}
        try { (navigator as any).vibrate?.(8) } catch {}
        return true
      }
      return false
    } catch { return false }
    finally { busy.value = false }
  }

  /** One-off biometric CONFIRM for a sensitive action (send / approve). Does NOT touch lock state.
   *  Returns true if verified. If biometrics aren't enrolled, resolves true (no gate to apply). */
  async function verify(): Promise<boolean> {
    const cfg = readCfg()
    if (!cfg.enabled || !cfg.credId) return true
    busy.value = true
    const prfReq = vaultPrfRequest()
    try {
      const a: any = await navigator.credentials.get({
        publicKey: { challenge: rand(), allowCredentials: [{ type: 'public-key', id: b64uToBuf(cfg.credId) }], userVerification: 'required', timeout: 60000,
          ...(prfReq ? { extensions: prfReq.extensions } : {}) },
      })
      if (a) {
        await maybeUnsealFromAssertion(a, prfReq?.salt ?? null)
        try { (navigator as any).vibrate?.(8) } catch {}
        return true
      }
      return false
    } catch { return false }
    finally { busy.value = false }
  }

  /* ── #PK32 the sealed-vault ceremonies ─────────────────────────────────────
   * All three return a reason instead of throwing: the More screen renders the
   * reason verbatim, and a blocked control must say why (TPPS-1 S5). */

  function vaultInfo(): { state: string; kdf: string | null } {
    try { return { state: credentialVault.state(), kdf: credentialVault.kdf() } }
    catch { return { state: 'empty', kdf: null } }
  }

  /** Seal under the lock credential's PRF. `prf-unavailable` means the
   *  enrolled credential predates PRF (or the platform lacks it) — the caller
   *  offers re-enrolment or the device-key fallback, explicitly. */
  async function sealCredentials(): Promise<{ ok: boolean; mode?: 'webauthn-prf'; reason?: string }> {
    const cfg = readCfg()
    if (!cfg.enabled || !cfg.credId) return { ok: false, reason: 'Enroll the biometric lock first — the seal is built on its key.' }
    if (credentialVault.isSealed()) return { ok: false, reason: 'Already sealed.' }
    busy.value = true
    try {
      const salt = newVaultSalt()
      const a: any = await navigator.credentials.get({
        publicKey: {
          challenge: rand(),
          allowCredentials: [{ type: 'public-key', id: b64uToBuf(cfg.credId) }],
          userVerification: 'required', timeout: 60000,
          extensions: { prf: { eval: { first: vB64uToBuf(salt) } } } as any,
        },
      })
      const prfOut = a?.getClientExtensionResults?.()?.prf?.results?.first
      if (!prfOut) return { ok: false, reason: 'prf-unavailable' }
      const key = await vaultKeyFromPrf(prfOut, salt)
      await credentialVault.seal(key, salt, 'webauthn-prf')
      return { ok: true, mode: 'webauthn-prf' }
    } catch (e: any) {
      return { ok: false, reason: e?.message || 'Sealing failed — nothing was changed.' }
    } finally { busy.value = false }
  }

  /** The honest fallback: seal under a NON-EXTRACTABLE device key. Defends the
   *  copyable storage tiers, not code running in this origin — labeled so. */
  async function sealCredentialsDeviceKey(): Promise<{ ok: boolean; mode?: 'device-key'; reason?: string }> {
    if (credentialVault.isSealed()) return { ok: false, reason: 'Already sealed.' }
    busy.value = true
    try {
      const key = await deviceVaultKey()
      await credentialVault.seal(key, newVaultSalt(), 'device-key')
      return { ok: true, mode: 'device-key' }
    } catch (e: any) {
      return { ok: false, reason: e?.message || 'Sealing failed — nothing was changed.' }
    } finally { busy.value = false }
  }

  /** Decrypt back to plaintext storage (the explicit opt-out). */
  async function unsealCredentialsToPlain(): Promise<{ ok: boolean; reason?: string }> {
    const blobKdf = credentialVault.kdf()
    if (!blobKdf) return { ok: false, reason: 'Nothing is sealed.' }
    busy.value = true
    try {
      if (blobKdf === 'device-key') {
        await credentialVault.unsealToPlain(await deviceVaultKey())
        return { ok: true }
      }
      const cfg = readCfg()
      const salt = credentialVault.saltB64u()
      if (!cfg.credId || !salt) return { ok: false, reason: 'The sealing key is gone — restore this device’s lock enrolment or re-import the credentials.' }
      const a: any = await navigator.credentials.get({
        publicKey: {
          challenge: rand(),
          allowCredentials: [{ type: 'public-key', id: b64uToBuf(cfg.credId) }],
          userVerification: 'required', timeout: 60000,
          extensions: { prf: { eval: { first: vB64uToBuf(salt) } } } as any,
        },
      })
      const prfOut = a?.getClientExtensionResults?.()?.prf?.results?.first
      if (!prfOut) return { ok: false, reason: 'The fingerprint key would not evaluate — vault left sealed.' }
      await credentialVault.unsealToPlain(await vaultKeyFromPrf(prfOut, salt))
      return { ok: true }
    } catch (e: any) {
      return { ok: false, reason: e?.message || 'Unseal failed — vault left sealed.' }
    } finally { busy.value = false }
  }

  /** Call once from the Pocket shell: locks on entry (fresh session) + after background grace. */
  function arm() {
    const cfg = readCfg()
    let unlockedThisSession = false
    try { unlockedThisSession = sessionStorage.getItem(SESSION_KEY) === '1' } catch {}
    if (cfg.enabled && !unlockedThisSession) locked.value = true
    if (wired) return
    wired = true
    document.addEventListener('visibilitychange', () => {
      if (!readCfg().enabled) return
      if (document.visibilityState === 'hidden') { hiddenAt = Date.now() }
      else if (hiddenAt && Date.now() - hiddenAt > GRACE_MS) {
        locked.value = true
        try { sessionStorage.removeItem(SESSION_KEY) } catch {}
        // #PK32 — relocking the shell also drops the vault key: past the grace
        // window the decrypted secrets leave memory with the session they
        // belonged to. (device-key vaults reopen without a prompt; prf vaults
        // reopen with the same fingerprint that unlocks the shell.)
        try { if (credentialVault.kdf() === 'webauthn-prf') credentialVault.relock() } catch {}
      }
    })
  }

  return {
    locked, enabled, busy, available, enroll, disable, unlock, verify, arm, serverEnrol,
    pendingCredentialId: readonly(pendingCredId),
    vaultInfo, sealCredentials, sealCredentialsDeviceKey, unsealCredentialsToPlain,
  }
}
