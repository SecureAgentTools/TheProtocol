<!--
  POCKET FRAME — mobile control surface (f-mobile, 2026-07-07 · AAA pass).
  Two jobs, one mobile-first page:
    1) PAIR THIS PHONE — mint a device-scoped avreg_ API key, render a shown-once
       QR the POCKET FRAME app scans to store the session (Keystore/Enclave).
    2) DEVICES — register/list/revoke push targets (ntfy live; fcm/apns stubbed),
       with per-device notification prefs (delegation always; transfers opt-in).
  V0687 87-PP: the pairings stay listed under the form (the key list the Developer page reads, narrowed to the scope
  'pocket:device'): the code is shown once, the pairing is not lost with it.
  All calls hit developer-JWT endpoints that already exist. No money path.
-->
<template>
  <div class="pf-wrap">
    <header class="pf-head">
      <div class="pf-head-badge"><Icon name="mdi:cellphone-link" /></div>
      <div class="pf-head-txt">
        <h1>POCKET FRAME</h1>
        <p>Pair your phone and control push notifications for your agents.</p>
      </div>
    </header>

    <!-- WEB PUSH (2026-07-25): the Protocol app's OWN notification channel. No second app to
         install, no vendor account — W3C Web Push with a key we generate ourselves. -->
    <section class="pf-card pf-webpush">
      <h2><Icon name="mdi:bell-ring" /> Notifications on this device</h2>
      <p class="pf-sub">
        Get confirmations directly from this app — no separate notification app required.
      </p>
      <div class="pf-wp-row">
        <div class="pf-wp-state">
          <Icon :name="wpSubscribed ? 'mdi:shield-check' : 'mdi:bell-off-outline'"
                :class="wpSubscribed ? 'pf-ok' : 'pf-dim'" />
          <span v-if="!wpSupported">This browser cannot receive push. On iPhone, add this app to your Home Screen first.</span>
          <span v-else-if="wpDenied">Notifications are blocked for this site. Re-allow them in your browser settings, then reload.</span>
          <span v-else-if="wpSubscribed">This device is subscribed. Confirmations arrive here.</span>
          <span v-else>Not subscribed yet — confirmations will not reach this device.</span>
        </div>
        <button v-if="wpSupported && !wpSubscribed" class="pf-btn pf-btn-primary"
                :disabled="wpBusy || wpDenied" @click="wpSubscribe">
          <Icon name="mdi:bell-ring" /> {{ wpBusy ? 'Enabling…' : 'Enable notifications' }}
        </button>
        <button v-else-if="wpSubscribed" class="pf-btn" :disabled="wpBusy" @click="wpUnsubscribe">
          <Icon name="mdi:bell-off-outline" /> Turn off
        </button>
      </div>
      <p v-if="wpMsg" class="pf-wp-msg">{{ wpMsg }}</p>
    </section>

    <!-- ── PAIR ─────────────────────────────────────────────────────── -->
    <section class="pf-card">
      <h2><Icon name="mdi:qrcode" /> Pair this phone</h2>
      <p class="pf-muted" data-testid="pf-pair-what">
        Pairing is for the <strong>POCKET FRAME app</strong>, which is not in the app stores yet. Messages and
        confirmations on this phone do not need it: they need the switch <em>Notifications on this device</em> at the top
        of this page and your fingerprint (Menu, Settings, biometric lock).
      </p>
      <p class="pf-muted">
        Create a key for this phone and scan it with the POCKET FRAME app. The key is
        stored in your phone's secure hardware and the code is shown <strong>only once</strong>; the pairing itself
        stays in the list below until it expires or you take it away.
        It cannot reach admin tools or make other keys, and it expires after {{ PAIR_KEY_DAYS }} days.
        Developer → API Keys can revoke it too.
      </p>
      <div class="pf-field-row">
        <input v-model="pairLabel" class="pf-input" aria-label="Device label" placeholder="Device label (e.g. Commander Pixel 9)" maxlength="60" @keyup.enter="pairPhone()" />
        <button class="pf-btn pf-btn-primary pf-btn-wide" :disabled="pairing" @click="pairPhone()">
          <Icon :name="pairing ? 'mdi:loading' : 'mdi:cellphone'" :class="{ 'pf-spin': pairing }" /> {{ pairing ? 'Creating…' : 'Pair phone' }}
        </button>
      </div>

      <!-- V0687 87-PP: a name that is already paired asks whether the older pairing should go -->
      <div v-if="sameNameAsk" class="pf-same" role="alert" data-testid="pf-same-name">
        <p>
          <strong>{{ sameNameAsk.label }}</strong> is already paired
          <template v-if="sameNameAsk.older.length === 1">(paired {{ day(sameNameAsk.older[0].pairedOn) }}).</template>
          <template v-else>({{ sameNameAsk.older.length }} times).</template>
          Should the older pairing go?
        </p>
        <div class="pf-same-btns">
          <button class="pf-btn pf-btn-primary" :disabled="pairing" data-testid="pf-same-replace" @click="pairPhone('replace')">
            {{ sameNameAsk.older.length === 1 ? 'Pair again and remove the older one' : 'Pair again and remove the older ones' }}
          </button>
          <button class="pf-btn" :disabled="pairing" data-testid="pf-same-keep" @click="pairPhone('keep')">Pair again and keep both</button>
          <button class="pf-btn" :disabled="pairing" data-testid="pf-same-cancel" @click="sameNameAsk = null">Cancel</button>
        </div>
      </div>

      <transition name="pf-fade">
        <div v-if="pairPayload" class="pf-pair-result">
          <canvas ref="pairCanvas" class="pf-qr" width="240" height="240"></canvas>
          <div class="pf-pair-side">
            <p class="pf-warn"><Icon name="mdi:alert-octagon" /> Shown once — scan now or copy it.</p>
            <p v-if="pairExpires" class="pf-muted" data-testid="pf-pair-expires">This key expires on {{ pairExpires }}; pair the phone again then.</p>
            <button class="pf-btn pf-btn-block" :class="{ 'pf-btn-ok': copiedPair }" @click="copy(pairPayload, 'pair')">
              <Icon :name="copiedPair ? 'mdi:check-circle' : 'mdi:content-copy'" /> {{ copiedPair ? 'Copied' : 'Copy pairing data' }}
            </button>
            <details class="pf-details"><summary>What's in this code?</summary>
              <pre class="pf-pre">{{ prettyPair }}</pre>
            </details>
          </div>
        </div>
      </transition>

      <!-- V0687 87-PP: the account's pairings: the keys that carry 'pocket:device', read through the route the Developer
           page uses; a key of another kind never shows up here -->
      <h3 class="pf-sub-h" data-testid="pf-paired-title">Paired phones</h3>
      <div v-if="pairedLoading" class="pf-pairlist" data-testid="pf-paired-loading">
        <div class="pf-prow pf-skel"><span class="pf-skel-ico"></span><span class="pf-skel-line"></span></div>
      </div>
      <ul v-else class="pf-pairlist" data-testid="pf-paired-list">
        <li v-for="p in paired" :key="p.id" class="pf-prow" :data-testid="`pf-paired-${p.id}`">
          <Icon name="mdi:cellphone-link" class="pf-prow-ico" />
          <div class="pf-prow-body">
            <div class="pf-prow-name" :data-testid="`pf-paired-name-${p.id}`">{{ p.name }}
              <span v-if="p.expired" class="pf-tag pf-tag-wait" :data-testid="`pf-paired-expired-${p.id}`">expired</span></div>
            <div class="pf-muted pf-prow-facts" :data-testid="`pf-paired-facts-${p.id}`">
              Paired {{ day(p.pairedOn) }} ·
              {{ p.expiresOn ? (p.expired ? 'expired ' : 'expires ') + day(p.expiresOn) : 'does not expire' }} ·
              {{ p.lastUsed ? 'last used ' + day(p.lastUsed) : 'not used yet' }}
            </div>
          </div>
          <button class="pf-btn pf-btn-icon pf-btn-danger" title="Take this pairing away" :aria-label="`Take the pairing of ${p.name} away`"
                  :data-testid="`pf-paired-remove-${p.id}`" @click="askRevoke(p)"><Icon name="mdi:trash-can-outline" /></button>
        </li>
        <li v-if="pairedFailed && !paired.length" class="pf-empty" data-testid="pf-paired-failed">
          <ReadFailedNotice dense text="Your paired phones could not be read just now." :retry="loadPaired" />
        </li>
        <li v-else-if="!paired.length" class="pf-empty" data-testid="pf-paired-empty">
          <Icon name="mdi:cellphone-link" class="pf-empty-ico" />
          <span>No phone is paired. A pairing you make shows here and stays here.</span>
        </li>
      </ul>
      <p v-if="pairedNote" class="pf-info pf-paired-note" role="status" data-testid="pf-paired-note"><Icon name="mdi:check-circle" /> {{ pairedNote }}</p>
    </section>

    <!-- ── PUSH DEVICES ─────────────────────────────────────────────── -->
    <section class="pf-card">
      <h2><Icon name="mdi:bell-ring" /> Push devices</h2>
      <p class="pf-muted">
        Get a notification the instant an agent is delegated authority, a capability
        permit is issued or revoked, or (opt-in) a large transfer moves. Uses a
        self-hosted <strong>ntfy</strong> topic — install the ntfy app, subscribe to your
        topic, done.
      </p>

      <div class="pf-newdev">
        <label class="pf-lbl">ntfy topic</label>
        <div class="pf-field-row">
          <input v-model="newTopic" class="pf-input pf-mono" placeholder="ntfy topic" maxlength="64" />
          <button class="pf-btn pf-btn-icon" title="Regenerate topic" @click="newTopic = rollTopic()"><Icon name="mdi:refresh" /></button>
        </div>

        <label class="pf-lbl">Label</label>
        <input v-model="newLabel" class="pf-input" placeholder="e.g. My phone" maxlength="60" />

        <label class="pf-toggle">
          <input type="checkbox" v-model="wantTransfers" />
          <span>Also notify me on transfers ≥</span>
          <!-- §COCKPITDESK (2026-10-15): the frame's own unit (it said AVT on a SBXB frame); empty while unknown, never a wrong
               unit. The amount and its unit wrap together (on a phone the unit fell to a line of its own). -->
          <span class="pf-amt">
            <input v-model.number="transferThreshold" class="pf-input pf-tiny" type="number" min="0" :disabled="!wantTransfers" />
            <span class="pf-muted" data-testid="pf-threshold-unit">{{ localCurrency }}</span>
          </span>
        </label>

        <button class="pf-btn pf-btn-primary pf-btn-block" :disabled="registering" @click="registerDevice">
          <Icon :name="registering ? 'mdi:loading' : 'mdi:bell'" :class="{ 'pf-spin': registering }" /> {{ registering ? 'Registering…' : 'Register device' }}
        </button>
      </div>

      <transition name="pf-fade">
        <div v-if="subscribeHint" class="pf-hint">
          <p><Icon name="mdi:check-circle" /> Registered. Subscribe on your phone:</p>
          <ol>
            <li>Install <strong>ntfy</strong> (App Store / Play / F-Droid).</li>
            <li>Add subscription → topic <code class="pf-mono">{{ subscribeHint }}</code>
              <span v-if="ntfyBase"> on server <code class="pf-mono">{{ ntfyBase }}</code></span>.</li>
          </ol>
          <canvas ref="topicCanvas" class="pf-qr pf-qr-sm" width="180" height="180"></canvas>
        </div>
      </transition>

      <!-- V0683 83-DW: removals that wait a day (a code confirmed them): what goes when, and the cancel -->
      <WaitingRemovals :removals="removals" @changed="load" />

      <!-- device list -->
      <div v-if="loading" class="pf-devlist">
        <div v-for="n in 2" :key="n" class="pf-dev pf-skel"><span class="pf-skel-ico"></span><span class="pf-skel-line"></span></div>
      </div>
      <ul v-else class="pf-devlist">
        <li v-for="d in devices" :key="d.id" class="pf-dev">
          <Icon :name="d.platform === 'web' ? 'mdi:devices' : 'mdi:cellphone'" class="pf-dev-ico" />
          <div class="pf-dev-body">
            <div class="pf-dev-title" :data-testid="`pf-dev-name-${d.id}`">{{ rowName(d) }} <span class="pf-tag">{{ d.rail }}</span>
              <span v-if="isThisDevice(d)" class="pf-tag" :data-testid="`pf-this-device-${d.id}`">this device</span>
              <span v-if="d.paired_key" class="pf-tag" :data-paired="d.paired_key_active ? 'active' : 'revoked'">{{ d.paired_key_active ? 'paired key' : 'key revoked' }}</span>
              <span v-if="d.removal" class="pf-tag pf-tag-wait" data-testid="pf-removal-wait">removal waits</span></div>
            <div v-if="keyFacts(d)" class="pf-muted pf-dev-key" :data-testid="`pf-key-facts-${d.id}`">{{ keyFacts(d) }}</div>
            <div class="pf-mono pf-muted pf-dev-target">{{ d.target }}</div>
          </div>
          <button class="pf-btn pf-btn-icon pf-btn-danger" title="Remove device" @click="askRemove(d)"><Icon name="mdi:trash-can-outline" /></button>
        </li>
        <li v-if="devicesFailed && !devices.length" class="pf-empty">
          <ReadFailedNotice dense text="Your push devices could not be read just now." :retry="load" />
        </li>
        <li v-else-if="!devices.length" class="pf-empty">
          <Icon name="mdi:bell" class="pf-empty-ico" />
          <span>No push devices yet — register one above to get instant alerts.</span>
        </li>
      </ul>
    </section>

    <transition name="pf-fade"><p v-if="err" class="pf-err"><Icon name="mdi:alert-octagon" /> {{ err }}</p></transition>
    <transition name="pf-fade"><p v-if="info" class="pf-info" role="status" data-testid="pf-info"><Icon name="mdi:timer-sand" /> {{ info }}</p></transition>

    <ConfirmActionModal
      :show="!!removeTarget"
      title="Remove push device?"
      :message="removeMessage"
      tone="danger"
      confirmText="Remove device"
      busyText="Removing…"
      :busy="removing"
      @confirm="confirmRemove"
      @close="removeTarget = null"
    />
    <!-- V0687 87-PP: after the push device's own question, so a test that takes the first dialog still finds that one -->
    <ConfirmActionModal
      :show="!!revokeTarget"
      title="Take this pairing away?"
      :message="revokeMessage"
      tone="danger"
      confirmText="Take pairing away"
      busyText="Taking away…"
      :busy="revoking"
      @confirm="confirmRevoke"
      @close="revokeTarget = null"
    />
    <!-- V0683 83-DW: a device that holds a key goes with a confirmation, asked in the console's own dialog: an enrolled
         device's fingerprint (this one where it can sign, else Approvals on another) removes it at once; a current
         authenticator code removes it after a day, announced to the account's devices, which can cancel it -->
    <StepUpConfirm v-if="removeStep" :show="true" :challenge="removeStep.challenge" :busy="removing || removeSigning"
                   :error="removeStepError" :can-sign-here="removeDevice.canSign.value" :look-first="removeDevice.mayHoldKey.value"
                   :approvals-door="!removeDevice.canSign.value || removeDevice.mayHoldKey.value"
                   title="Confirm removing this device"
                   lead="This device holds a signing key. With the fingerprint of an enrolled device it is removed at once. With a current code from your authenticator app the removal waits 24 hours: your enrolled devices are told at once and can cancel it."
                   denied-text="The removal was refused: the code typed on the approving device did not match the one shown here. Nothing was removed."
                   expired-text="This confirmation expired. Press Remove device again."
                   @update:show="(v: boolean) => { if (!v) removeStep = null }"
                   @approved="removeStepApproved" @code="removeStepCode" @sign="removeStepSign" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, nextTick, watch } from 'vue'
import QRCode from 'qrcode'
import Icon from '@/components/Icon.vue'
import { useFrames } from '@/composables/useFrames'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import StepUpConfirm from '@/components/membership/StepUpConfirm.vue'   // V0683 83-DW
import { refusalMessage } from '@/services/api/refusal'   // V0683 83-DW
import WaitingRemovals from '@/components/cockpit/WaitingRemovals.vue'   // V0683 83-DW
import { waitingRemovals, deviceName, approverOf, approverFacts, type DeviceRow } from '@/services/cockpit/deviceKey'
import { useThisDeviceApproval } from '@/composables/useThisDeviceApproval'
import { useI18n } from '@/composables/useI18n'
import { pocketCredentialId } from '@/composables/usePocketLock'
import { devicePushApi, randomNtfyTopic, type PushDevice } from '@/services/api/devicePush'
import { parseStepUp, type StepUpChallenge } from '@/services/membership/membership'
import { developerApi } from '@/services/api/developer'
import { pairedPhones, sameName, type PairedPhone } from '@/services/cockpit/pairedPhones'   // V0687 87-PP
import { appLocale } from '@/services/appLocale'

// ── WEB PUSH: this app's own channel ──────────────────────────────────────────────────────
const wpSupported = typeof window !== 'undefined' && 'serviceWorker' in navigator && 'PushManager' in window
const wpSubscribed = ref(false)
const wpDenied = ref(false)
const wpBusy = ref(false)
const wpMsg = ref('')
const { localCurrency } = useFrames()

// TS 5.7+ types a Uint8Array by its buffer; WebAuthn and Push take a BufferSource, which excludes a buffer that could be
// shared, so these helpers say what they return: a fresh ArrayBuffer-backed array.
function urlB64ToUint8Array(b64: string): Uint8Array<ArrayBuffer> {
  const pad = '='.repeat((4 - (b64.length % 4)) % 4)
  const raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from([...raw].map(c => c.charCodeAt(0)))
}

async function wpRefresh() {
  if (!wpSupported) return
  wpDenied.value = Notification.permission === 'denied'
  try {
    const reg = await navigator.serviceWorker.ready
    wpSubscribed.value = !!(await reg.pushManager.getSubscription())
  } catch { wpSubscribed.value = false }
}

async function wpSubscribe() {
  wpBusy.value = true; wpMsg.value = ''
  try {
    const perm = await Notification.requestPermission()
    if (perm !== 'granted') { wpDenied.value = perm === 'denied'; wpMsg.value = 'Permission was not granted.'; return }
    const { application_server_key } = await devicePushApi.webpushKey()
    if (!application_server_key) { wpMsg.value = 'This registry has no push key configured.'; return }
    const reg = await navigator.serviceWorker.ready
    const sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlB64ToUint8Array(application_server_key),
    })
    await devicePushApi.webpushSubscribe(sub.toJSON() as any, 'This device')
    wpSubscribed.value = true
    wpMsg.value = 'Subscribed. Confirmations now arrive on this device.'
  } catch (e: any) {
    wpMsg.value = e?.message || 'Could not enable notifications.'
  } finally { wpBusy.value = false }
}

async function wpUnsubscribe() {
  wpBusy.value = true
  try {
    const reg = await navigator.serviceWorker.ready
    const sub = await reg.pushManager.getSubscription()
    if (sub) { await devicePushApi.webpushUnsubscribe(sub.endpoint).catch(() => {}); await sub.unsubscribe() }
    wpSubscribed.value = false
    wpMsg.value = 'Notifications turned off for this device.'
  } finally { wpBusy.value = false }
}

const devices = ref<PushDevice[]>([])
// V0684 84-DA: each device as the approvals name it, so the device a way out names is the one found here: a row with only
// the name every unnamed device was once given ("This device", which on any other device reads as that one) is a device
// with no name, the row whose key this browser holds says so, and a row that holds an enrolled key carries what the
// approver lines say of it (phone or desk, enrolled, last used)
const { t: tr, tp: trp, locale: trLocale } = useI18n()
const keyWords = computed(() => ({ t: tr, tp: trp, locale: String(trLocale.value || appLocale() || 'en') }))
const keyRow = (d: PushDevice) => d as unknown as DeviceRow
function rowName(d: PushDevice): string {
  return deviceName(d.label) || tr('cockpit.decide.unnamedKey', 'A device with no name')
}
function isThisDevice(d: PushDevice): boolean {
  const cred = keyRow(d).webauthn_credential_id
  return !!cred && cred === pocketCredentialId()
}
function keyFacts(d: PushDevice): string {
  const k = keyRow(d)
  return k.webauthn_enrolled && k.webauthn_credential_id ? approverFacts(approverOf(k), keyWords.value) : ''
}
// §FESUITE (the failing-reads census, 2026-10-04): with the devices' read failed the list said "No push devices yet"
const devicesFailed = ref(false)
const loading = ref(true)
const err = ref('')

// pairing
const pairLabel = ref('')
const pairing = ref(false)
const pairPayload = ref('')
const copiedPair = ref(false)
const pairCanvas = ref<HTMLCanvasElement | null>(null)
const pairExpires = ref('')
// V0687 87-PP: the account's pairings (the keys with the scope 'pocket:device'), what is asked when a name is already
// paired, and the one taken away
const paired = ref<PairedPhone[]>([])
const pairedLoading = ref(true)
const pairedFailed = ref(false)
const pairedNote = ref('')
const sameNameAsk = ref<{ label: string; older: PairedPhone[] } | null>(null)
const revokeTarget = ref<PairedPhone | null>(null)
const revoking = ref(false)
watch(pairLabel, () => { sameNameAsk.value = null })   // the question was about the name that was typed
function day(iso: string | null | undefined): string {
  const at = iso ? new Date(iso) : null
  return at && !Number.isNaN(at.getTime()) ? at.toLocaleDateString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric' }) : ''
}
// §POCKETPAIR: what a paired phone's key may do, and for how long. SEC-10: 'pocket:device' is the phone's own scope
// (it registers its push device with the key), 'mcp:tools' the MCP tools its assistant drives.
const PAIR_KEY_SCOPES = ['mcp:tools', 'pocket:device']
const PAIR_KEY_DAYS = 90
const prettyPair = computed(() => {
  try { return JSON.stringify(JSON.parse(pairPayload.value), null, 2) } catch { return pairPayload.value }
})

// device registration
const newTopic = ref(randomNtfyTopic())
const newLabel = ref('')
const wantTransfers = ref(false)
const transferThreshold = ref(100)
const registering = ref(false)
const subscribeHint = ref('')
const topicCanvas = ref<HTMLCanvasElement | null>(null)
const ntfyBase = ref((import.meta as any).env?.VITE_NTFY_PUBLIC_URL || '')

// remove modal
const removeTarget = ref<PushDevice | null>(null)
const removing = ref(false)

const rollTopic = () => randomNtfyTopic()
const escapeHtml = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] as string))

async function load() {
  loading.value = true
  try {
    // Best-effort: this frame's runtime public ntfy base (from PUSH_NTFY_PUBLIC_URL)
    // overrides the build-time VITE_NTFY_PUBLIC_URL fallback. A failure or empty
    // value leaves the fallback in place — the QR degrades to the bare topic.
    try {
      const cfg = await devicePushApi.getConfig()
      if (cfg?.ntfy_public_url) ntfyBase.value = cfg.ntfy_public_url
    } catch { /* keep build-const fallback */ }
    const { devices: d } = await devicePushApi.listMine()
    devices.value = d
    devicesFailed.value = false
  } catch (e: any) {
    err.value = e?.response?.data?.detail || e?.message || 'Failed to load devices'
    devicesFailed.value = !devices.value.length
  } finally {
    loading.value = false
  }
}

async function pairPhone(choice?: 'replace' | 'keep') {
  err.value = ''; copiedPair.value = false; pairExpires.value = ''; pairedNote.value = ''
  // V0687 87-PP: a name that is already in the list asks first; the older pairing goes only on that answer, and only once
  // the new one exists (a pairing that failed must not leave the phone with none)
  const askedLabel = pairLabel.value.trim() || 'POCKET FRAME device'
  const older = paired.value.filter((p) => sameName(p.name, askedLabel))
  if (!choice && older.length) { sameNameAsk.value = { label: askedLabel, older }; return }
  const toRemove = choice === 'replace' ? (sameNameAsk.value?.older ?? older) : []
  sameNameAsk.value = null
  pairing.value = true
  try {
    // §COCKPITDESK (2026-10-15): the pairing QR never carried a key. This read `key.key` from the legacy
    // /developers/me/apikeys, which answers `plain_api_key` (and drops the name, minting an unlabelled, non-expiring
    // key per press); the phone app (mobile/src/pairing.ts) refuses a payload without an avreg_ key. The canonical rail
    // (/auth/api-keys, FLOW 9) names the key after the device and gives it the server's default expiry.
    const label = pairLabel.value.trim() || 'POCKET FRAME device'
    // §POCKETPAIR (2026-10-15): the phone's key is not a full key. It reaches no admin route and cannot make other keys
    // (both mint rails refuse a key broader than the one asking), and it expires. SEC-10: 'pocket:device' is what lets
    // the phone register its push device with it (an MCP connector's 'mcp:tools' key cannot); removing the phone below
    // revokes the key.
    const created: any = await developerApi.createApiKey(`POCKET FRAME: ${label}`, { scopes: PAIR_KEY_SCOPES, expires_in_days: PAIR_KEY_DAYS })
    const apiKey = created?.plain_api_key
    if (typeof apiKey !== 'string' || !apiKey.startsWith('avreg_')) throw new Error('The registry answered without a key to pair with.')
    const payload = { v: 1, registry_url: window.location.origin, api_key: apiKey, label }
    pairPayload.value = JSON.stringify(payload)
    const exp = created?.api_key_info?.expires_at
    pairExpires.value = exp ? new Date(exp).toLocaleDateString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric' }) : ''
    await nextTick()
    if (pairCanvas.value) await QRCode.toCanvas(pairCanvas.value, pairPayload.value, { width: 240, margin: 1 })
    const failed: string[] = []
    for (const o of toRemove) {
      try { await developerApi.deleteApiKey(o.id) } catch (e: any) { failed.push(detailText(e) || 'it was refused') }
    }
    if (toRemove.length && !failed.length) pairedNote.value = toRemove.length === 1 ? `The older pairing of ${label} was taken away.` : `The ${toRemove.length} older pairings of ${label} were taken away.`
    else if (failed.length) err.value = `The new pairing is made. An older pairing of ${label} could not be taken away (${failed[0]}); it is still in the list.`
    await Promise.all([loadPaired(), load()])
  } catch (e: any) {
    err.value = e?.response?.data?.detail || e?.message || 'Pairing failed'
  } finally {
    pairing.value = false
  }
}

async function loadPaired() {
  pairedLoading.value = true
  try {
    paired.value = pairedPhones(await developerApi.listApiKeys())
    pairedFailed.value = false
  } catch {
    // an unread list is said as unread, never as an empty one, and never kept from before a pairing was taken away
    paired.value = []
    pairedFailed.value = true
  } finally {
    pairedLoading.value = false
  }
}

function askRevoke(p: PairedPhone) { revokeTarget.value = p; err.value = ''; pairedNote.value = '' }
const revokeMessage = computed(() => {
  const p = revokeTarget.value
  if (!p) return ''
  const name = `<strong>${escapeHtml(p.name)}</strong>`
  return `Take the pairing of ${name} away? The POCKET FRAME app on that phone stops working with this account, and the push devices it registered stop sending alerts. Pair the phone again to use the app again. Messages and confirmations on that phone are not affected: they do not use the pairing.`
})
async function confirmRevoke() {
  const t = revokeTarget.value
  if (!t || revoking.value) return
  revoking.value = true
  try {
    await developerApi.deleteApiKey(t.id)
    pairedNote.value = `The pairing of ${t.name} was taken away.`
    revokeTarget.value = null
    await Promise.all([loadPaired(), load()])
  } catch (e: any) {
    revokeTarget.value = null
    err.value = detailText(e) || 'The pairing could not be taken away.'
  } finally {
    revoking.value = false
  }
}

async function registerDevice() {
  err.value = ''
  registering.value = true
  try {
    const prefs: any = {}
    if (wantTransfers.value) prefs.min_transfer_avt = Number(transferThreshold.value) || 0
    await devicePushApi.register({
      platform: 'android', rail: 'ntfy', target: newTopic.value,
      label: newLabel.value || null, prefs: Object.keys(prefs).length ? prefs : null,
    })
    subscribeHint.value = newTopic.value
    await nextTick()
    if (topicCanvas.value) {
      const sub = ntfyBase.value ? `${ntfyBase.value.replace(/\/$/, '')}/${newTopic.value}` : newTopic.value
      await QRCode.toCanvas(topicCanvas.value, sub, { width: 180, margin: 1 })
    }
    newTopic.value = randomNtfyTopic(); newLabel.value = ''
    await load()
  } catch (e: any) {
    err.value = e?.response?.data?.detail || e?.message || 'Registration failed'
  } finally {
    registering.value = false
  }
}

function askRemove(d: PushDevice) { removeTarget.value = d; err.value = '' }
const removeMessage = computed(() => {
  const d = removeTarget.value
  if (!d) return ''
  const name = `<strong>${escapeHtml(d.label || d.target)}</strong>`
  // §POCKETPAIR: a paired phone's key goes with it; say so before the press, not after.
  return d.paired_key && d.paired_key_active
    ? `Stop sending notifications to ${name} and revoke the key this phone was paired with? It will need to be paired again.`
    : `Stop sending notifications to ${name}? You can re-register it any time.`
})
// D6-850: a device that holds a signing key goes with the account's second factor. The first press asks for it (the
// registry answers 428 and names a challenge); once it is approved in Approvals on an enrolled device, the next press
// sends that challenge along.
const removeChallenge = ref<{ deviceId: number; challengeId: string } | null>(null)
// V0683 83-PC: where the registry also takes the account's code (its 428 lists the method), the code is taken here. A
// device whose enrolled key is out of reach is removed with the code alone, and the device in hand can then enrol as the
// account's first one once that removal is complete. V0683 83-DW: asked in the console's own dialog (StepUpConfirm), not
// the browser's prompt; a removal by code waits a day, announced to the account's devices, and is said as such.
const removeStep = ref<{ deviceId: number; challenge: StepUpChallenge } | null>(null)
const removeStepError = ref('')
const removeSigning = ref(false)
const removeDevice = useThisDeviceApproval()
/** what a removal that waits does next: said as information, never as an error */
const info = ref('')
const removals = computed(() => waitingRemovals(devices.value as any[]))
function waitText(due: string | null | undefined): string {
  const at = due ? new Date(due) : null
  const when = at && !Number.isNaN(at.getTime())
    ? at.toLocaleString(appLocale(), { dateStyle: 'medium', timeStyle: 'short' }) : ''
  return `The device is removed in 24 hours${when ? ` (${when})` : ''}. Your enrolled devices are told now, and any of them can cancel it.`
}
function detailText(e: any): string {
  return refusalMessage(e)   // V0683 83-DW: a refusal in words, never its encoded object
}
async function removeWith(id: number, proof?: { challenge_id?: string; totp_code?: string }) {
  const res = await devicePushApi.remove(id, proof)
  removeChallenge.value = null
  removeTarget.value = null
  removeStep.value = null
  info.value = res?.scheduled ? waitText(res.removal?.due_at) : ''
  await load()
}
async function removeStepApproved(challengeId: string) {
  const s = removeStep.value
  if (!s || removing.value) return
  removing.value = true; removeStepError.value = ''
  try { await removeWith(s.deviceId, { challenge_id: challengeId }) }
  catch (e: any) { removeStepError.value = detailText(e) || 'Remove failed' }
  finally { removing.value = false }
}
async function removeStepCode(code: string) {
  const s = removeStep.value
  if (!s || removing.value) return
  removing.value = true; removeStepError.value = ''
  try { await removeWith(s.deviceId, { totp_code: code }) }
  catch (e: any) {
    removeStepError.value = e?.response?.status === 428
      ? 'That code was not accepted. Enter a current one.' : (detailText(e) || 'Remove failed')
  } finally { removing.value = false }
}
async function removeStepSign() {
  const s = removeStep.value
  if (!s || removeSigning.value) return
  removeSigning.value = true; removeStepError.value = ''
  try {
    await removeDevice.approve(s.challenge)
  } catch (e: any) {
    removeStepError.value = detailText(e) || 'Your fingerprint was not confirmed, so nothing was removed.'
    removeSigning.value = false
    return
  }
  removeSigning.value = false
  await removeStepApproved(s.challenge.challengeId)
}
async function confirmRemove() {
  if (!removeTarget.value) return
  removing.value = true
  const id = removeTarget.value.id
  try {
    const held = removeChallenge.value?.deviceId === id ? removeChallenge.value.challengeId : null
    await removeWith(id, held ? { challenge_id: held } : undefined)
  } catch (e: any) {
    const step = e?.response?.status === 428 ? parseStepUp(e?.response?.data) : null
    if (step) {
      removeChallenge.value = { deviceId: id, challengeId: step.challengeId }
      removeTarget.value = null
      removeStepError.value = ''
      await removeDevice.check()
      removeStep.value = { deviceId: id, challenge: step }
    } else {
      err.value = refusalMessage(e, 'Remove failed')
    }
  } finally {
    removing.value = false
  }
}

async function copy(text: string, which: 'pair') {
  try { await navigator.clipboard.writeText(text); if (which === 'pair') { copiedPair.value = true; setTimeout(() => (copiedPair.value = false), 1800) } } catch { /* clipboard blocked */ }
}

onMounted(() => { load(); loadPaired(); wpRefresh() })   // wpRefresh: reflect this device's real subscription state
</script>

<style scoped>
.pf-wrap { max-width: 720px; margin: 0 auto; padding: 1rem; display: flex; flex-direction: column; gap: 1rem; box-sizing: border-box; width: 100%; }
.pf-wrap * { box-sizing: border-box; }
.pf-head { display: flex; gap: 0.8rem; align-items: center; }
.pf-head-badge { width: 2.6rem; height: 2.6rem; border-radius: 12px; display: grid; place-items: center; flex: 0 0 auto;
  background: linear-gradient(135deg, rgba(0,212,255,0.2), rgba(0,212,255,0.05)); border: 1px solid rgba(0,212,255,0.3); }
.pf-head-badge :deep(svg) { width: 1.5rem; height: 1.5rem; color: var(--nc-primary, #00d4ff); }
.pf-head-txt { min-width: 0; }
.pf-head h1 { font-size: 1.35rem; margin: 0; letter-spacing: 0.02em; }
.pf-head p { margin: 0.15rem 0 0; opacity: 0.7; font-size: 0.85rem; }
.pf-card { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); border-radius: 16px; padding: 1.1rem; }
.pf-card h2 { font-size: 1rem; margin: 0 0 0.5rem; display: flex; align-items: center; gap: 0.4rem; }
.pf-card h2 :deep(svg) { width: 1.1rem; height: 1.1rem; color: var(--nc-primary, #00d4ff); }
.pf-muted { opacity: 0.65; font-size: 0.85rem; line-height: 1.45; }
.pf-lbl { display: block; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.06em; opacity: 0.55; margin: 0.6rem 0 0.25rem; }
/* a phone puts the button under the field rather than cutting the field's hint to "Device label (e.g. C" */
.pf-field-row { display: flex; gap: 0.5rem; align-items: stretch; flex-wrap: wrap; }
.pf-field-row > .pf-input { flex: 1 1 14rem; }
.pf-input { flex: 1 1 auto; min-width: 0; width: 100%; background: rgba(0,0,0,0.3); border: 1px solid rgba(255,255,255,0.12); border-radius: 10px; padding: 0.6rem 0.75rem; color: inherit; font-size: 0.9rem; transition: border-color 0.15s; }
.pf-input:focus { outline: none; border-color: var(--nc-primary, #00d4ff); }
.pf-tiny { flex: 0 0 76px; width: 76px; text-align: right; }
.pf-mono { font-family: ui-monospace, monospace; }
.pf-toggle { display: flex; align-items: center; gap: 0.45rem; font-size: 0.85rem; margin: 0.7rem 0 0; flex-wrap: wrap; }
.pf-toggle input[type="checkbox"] { accent-color: var(--nc-primary, #00d4ff); }
.pf-btn { display: inline-flex; align-items: center; justify-content: center; gap: 0.4rem; background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 0.6rem 0.9rem; color: inherit; font-size: 0.88rem; cursor: pointer; transition: background 0.15s, border-color 0.15s; white-space: nowrap; }
.pf-btn:hover:not(:disabled) { background: rgba(255,255,255,0.12); }
/* §COCKPITDESK (2026-10-15), the phone camera: "Enable notifications" was disabled (notifications blocked) and looked pressable */
.pf-btn:disabled { opacity: .45; cursor: not-allowed; }
.pf-amt { display: inline-flex; align-items: center; gap: .35rem; white-space: nowrap; }
.pf-btn :deep(svg) { width: 1rem; height: 1rem; }
.pf-btn-primary { background: var(--nc-primary, #00d4ff); color: #05121a; border-color: transparent; font-weight: 600; }
.pf-btn-primary:hover:not(:disabled) { filter: brightness(1.08); background: var(--nc-primary, #00d4ff); }
.pf-btn-wide { flex: 0 0 auto; }
.pf-btn-block { width: 100%; margin-top: 0.7rem; }
.pf-btn-icon { flex: 0 0 auto; padding: 0.6rem; }
.pf-btn-danger { color: #ff6b6b; border-color: rgba(255,107,107,0.3); }
.pf-btn-ok { color: #34d399; border-color: rgba(52,211,153,0.4); }
.pf-btn:disabled { opacity: 0.5; cursor: default; }
.pf-spin { animation: pf-rot 0.9s linear infinite; }
@keyframes pf-rot { to { transform: rotate(360deg); } }
.pf-pair-result { display: flex; gap: 1rem; margin-top: 0.85rem; flex-wrap: wrap; align-items: flex-start; }
.pf-qr { background: #fff; border-radius: 12px; padding: 6px; flex: 0 0 auto; }
.pf-qr-sm { margin-top: 0.6rem; }
.pf-pair-side { flex: 1 1 190px; min-width: 0; display: flex; flex-direction: column; gap: 0.5rem; }
.pf-warn, .pf-info { display: flex; gap: 0.45rem; align-items: flex-start; margin: 0; font-size: 0.85rem; line-height: 1.45; }
.pf-tag-wait { border-color: rgba(255,170,0,0.5); color: #ffb84d; }
.pf-err { color: #ffcc66; font-size: 0.85rem; display: flex; align-items: center; gap: 0.4rem; }
.pf-warn :deep(svg), .pf-err :deep(svg) { width: 1rem; height: 1rem; flex: 0 0 auto; }
.pf-err { color: #ff6b6b; }
.pf-details { font-size: 0.8rem; opacity: 0.8; }
.pf-pre { background: rgba(0,0,0,0.4); border-radius: 8px; padding: 0.6rem; overflow-x: auto; font-size: 0.72rem; max-width: 100%; }
.pf-newdev { display: flex; flex-direction: column; margin: 0.5rem 0 0; }
.pf-hint { background: rgba(0,212,255,0.06); border: 1px solid rgba(0,212,255,0.2); border-radius: 12px; padding: 0.85rem; margin: 0.85rem 0; font-size: 0.85rem; }
.pf-hint ol { margin: 0.4rem 0 0; padding-left: 1.2rem; line-height: 1.6; }
.pf-hint code { background: rgba(0,0,0,0.4); padding: 0.1rem 0.35rem; border-radius: 5px; word-break: break-all; }
.pf-devlist { list-style: none; margin: 0.85rem 0 0; padding: 0; display: flex; flex-direction: column; gap: 0.45rem; }
.pf-dev { display: flex; align-items: center; gap: 0.65rem; background: rgba(0,0,0,0.2); border: 1px solid rgba(255,255,255,0.05); border-radius: 11px; padding: 0.6rem 0.75rem; }
.pf-dev-ico { width: 1.3rem; height: 1.3rem; opacity: 0.8; flex: 0 0 auto; }
.pf-dev-body { flex: 1 1 auto; min-width: 0; }
.pf-dev-title { font-size: 0.9rem; display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem; }
.pf-dev-target { font-size: 0.72rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pf-dev-key { font-size: 0.75rem; margin: 0.1rem 0; }
.pf-tag { font-size: 0.62rem; text-transform: uppercase; letter-spacing: 0.04em; background: rgba(0,212,255,0.14); color: var(--nc-primary, #00d4ff); padding: 0.08rem 0.4rem; border-radius: 5px; }
.pf-empty { display: flex; align-items: center; gap: 0.6rem; padding: 1.1rem 0.5rem; opacity: 0.55; font-size: 0.85rem; justify-content: center; text-align: center; }
.pf-empty-ico { width: 1.4rem; height: 1.4rem; flex: 0 0 auto; }
.pf-skel { pointer-events: none; }
.pf-skel-ico { width: 1.3rem; height: 1.3rem; border-radius: 6px; background: rgba(255,255,255,0.08); flex: 0 0 auto; }
.pf-skel-line { height: 0.8rem; flex: 1 1 auto; border-radius: 5px; background: linear-gradient(90deg, rgba(255,255,255,0.06), rgba(255,255,255,0.13), rgba(255,255,255,0.06)); background-size: 200% 100%; animation: pf-shim 1.3s ease-in-out infinite; }
@keyframes pf-shim { to { background-position: -200% 0; } }
.pf-fade-enter-active, .pf-fade-leave-active { transition: opacity 0.2s ease; }
.pf-fade-enter-from, .pf-fade-leave-to { opacity: 0; }

/* V0687 87-PP: the paired phones, the same-name question, the sub-heading (a phone is 390 px wide: everything wraps) */
.pf-sub-h { font-size: 0.85rem; margin: 1.1rem 0 0; opacity: 0.85; letter-spacing: 0.02em; }
.pf-paired-note { margin-top: 0.6rem; }
.pf-same { margin-top: 0.85rem; padding: 0.8rem; border-radius: 12px; border: 1px solid rgba(255,170,0,0.4); background: rgba(255,170,0,0.06); font-size: 0.85rem; line-height: 1.45; }
.pf-same p { margin: 0 0 0.6rem; overflow-wrap: anywhere; }
.pf-same-btns { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.pf-same-btns .pf-btn { flex: 1 1 11rem; }
.pf-pairlist { list-style: none; margin: 0.6rem 0 0; padding: 0; display: flex; flex-direction: column; gap: 0.45rem; }
.pf-prow { display: flex; align-items: center; gap: 0.65rem; background: rgba(0,0,0,0.2); border: 1px solid rgba(255,255,255,0.05); border-radius: 11px; padding: 0.6rem 0.75rem; }
.pf-prow-ico { width: 1.3rem; height: 1.3rem; opacity: 0.8; flex: 0 0 auto; }
.pf-prow-body { flex: 1 1 auto; min-width: 0; }
.pf-prow-name { font-size: 0.9rem; display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem; overflow-wrap: anywhere; }
.pf-prow-facts { font-size: 0.75rem; margin: 0.1rem 0; overflow-wrap: anywhere; }

/* WEB PUSH card */
.pf-webpush .pf-wp-row { display:flex; align-items:center; gap:.75rem; flex-wrap:wrap; margin-top:.6rem; }
.pf-webpush .pf-wp-state { display:flex; align-items:center; gap:.5rem; flex:1; min-width:240px; font-size:.85rem; }
.pf-webpush .pf-ok { color:#34d399; }
.pf-webpush .pf-dim { opacity:.5; }
.pf-webpush .pf-wp-msg { font-size:.78rem; opacity:.75; margin-top:.5rem; }
</style>
