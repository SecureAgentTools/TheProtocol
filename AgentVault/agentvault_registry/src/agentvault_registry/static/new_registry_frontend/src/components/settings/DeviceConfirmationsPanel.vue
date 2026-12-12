<script setup lang="ts">
/**
 * V0684 84-DA: Settings, Approvals lists the account's device confirmations beside its spend approvals: a new device that
 * waits to be added, a device key's removal, an account recovery, and the cancel of a waiting removal. Each one is
 * answered in Approvals on one of the account's enrolled devices, with that device's fingerprint or screen lock, never
 * with a code and never from here: each row says so and opens Approvals, the enrolled devices that can answer are named
 * (the session's own read of its devices, as the rest of Settings shows them), and where none of them can be reached,
 * the way out (removing the unreachable key with an authenticator code, which waits 24 hours) with the time left of a
 * removal that already waits. Nothing here approves, and nothing here shortens a wait.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { pocketCredentialId } from '@/composables/usePocketLock'
import { liabilityApi } from '@/services/api/liability'
import { devicePushApi } from '@/services/api/devicePush'
import {
  approverLine, approversFor, deviceAddTail, DEVICE_PROMPT_ACTIONS, isOwnDeviceAdd, removalLeftLine, waitingRemovals,
  type Approver, type RemovalGroup,
} from '@/services/cockpit/deviceKey'

interface Prompt { id: string; action_type: string; action_ref?: string | null; created_at?: string; expires_at?: string }

const { t, tp, locale } = useI18n()
const words = computed(() => ({ t, tp, locale: String(locale.value || 'en') }))
const rows = ref<Prompt[]>([])
/** 'off': the registry runs confirmations dark (404), and the panel is not shown */
const read = ref<'loading' | 'ok' | 'failed' | 'off'>('loading')
const approvers = ref<Approver[]>([])
const removals = ref<RemovalGroup[]>([])
const ownTail = ref<string | null>(null)
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
let seq = 0

async function load() {
  const my = ++seq
  try {
    const [res, devs] = await Promise.all([
      liabilityApi.pendingChallenges(),
      devicePushApi.listMine().catch(() => null),
    ])
    if (my !== seq) return
    const all: Prompt[] = Array.isArray((res as any)?.challenges) ? (res as any).challenges : []
    rows.value = all.filter((c) => DEVICE_PROMPT_ACTIONS.includes(c.action_type))
    if (devs) {
      const devices = Array.isArray(devs.devices) ? devs.devices : []
      approvers.value = approversFor(null, devices)
      removals.value = waitingRemovals(devices)
    }
    const local = pocketCredentialId()
    ownTail.value = local ? await deviceAddTail(local) : null
    now.value = Date.now()
    read.value = 'ok'
  } catch (e: any) {
    if (my !== seq) return
    if (e?.response?.status === 404) { rows.value = []; read.value = 'off'; return }
    if (read.value !== 'ok') read.value = 'failed'   // a failed refresh keeps the list that was shown
  }
}

const own = (c: Prompt) => isOwnDeviceAdd(c, ownTail.value)
const addWaits = computed(() => rows.value.some((c) => c.action_type === 'device_add'))

function what(c: Prompt): string {
  switch (c.action_type) {
    case 'device_add':
      return own(c)
        ? t('deviceConfirmations.addOwn', 'This device asks to be added to your account. One of your enrolled devices approves it, typing there the code this device shows.')
        : t('deviceConfirmations.add', 'A new device asks to be added to your account. Approve it only if you are adding it yourself: type there the code the new device shows.')
    case 'device_key_remove':
      return t('deviceConfirmations.remove', "A device key's removal waits for your approval: type there the code the screen that asked it shows.")
    case 'device_keys.recovery':
      return t('deviceConfirmations.recovery', 'An account recovery waits for your approval: type there the code the screen that asked it shows.')
    default:
      return t('deviceConfirmations.cancel', 'The cancel of a waiting device removal waits for your approval.')
  }
}
function when(iso?: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso
    : d.toLocaleString(String(locale.value || 'en'), { dateStyle: 'medium', timeStyle: 'short' })
}

onMounted(() => {
  void load()
  timer = setInterval(() => { void load() }, 20_000)
})
onBeforeUnmount(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div v-if="read !== 'off'" class="dcp-root" data-testid="dcp-root">
    <div>
      <div class="dcp-title">{{ t('deviceConfirmations.title', 'Device confirmations') }}</div>
      <p class="dcp-sub">{{ t('deviceConfirmations.sub',
        "A new device, a device key's removal and an account recovery are approved in Approvals on one of your enrolled devices, with that device's fingerprint or screen lock. A code from your authenticator app does not approve them, and they cannot be approved here.") }}</p>
    </div>

    <div v-if="read === 'loading' && rows.length === 0" class="dcp-empty">{{ t('deviceConfirmations.loading', 'Reading…') }}</div>
    <ReadFailedNotice v-else-if="read === 'failed'" :retry="load" />
    <div v-else-if="rows.length === 0" class="dcp-empty" data-testid="dcp-empty">
      <Icon name="mdi:cellphone-key" />
      {{ t('deviceConfirmations.empty', 'No device confirmation waits.') }}
    </div>

    <template v-else>
      <div class="dcp-rows">
        <div v-for="c in rows" :key="c.id" class="dcp-row" :data-testid="`dcp-row-${c.id}`">
          <p class="dcp-what">{{ what(c) }}</p>
          <p class="dcp-meta">
            {{ tp('deviceConfirmations.asked', 'asked {when}', { when: when(c.created_at) }) }}
            <template v-if="c.expires_at"> · {{ tp('deviceConfirmations.expires', 'expires {when}', { when: when(c.expires_at) }) }}</template>
          </p>
          <a v-if="!own(c)" class="dcp-door" href="#/pocket/approvals" :data-testid="`dcp-door-${c.id}`">
            <Icon name="mdi:fingerprint" /> {{ t('deviceConfirmations.open', 'Open Approvals') }}
          </a>
        </div>
      </div>
      <div class="dcp-approvers" data-testid="dcp-approvers">
        <p class="dcp-label">{{ approvers.length
          ? t('deviceConfirmations.approvers', 'Your enrolled devices, any of which approves these:')
          : t('deviceConfirmations.noApprovers', 'No enrolled device of yours could be named just now.') }}</p>
        <ul v-if="approvers.length">
          <li v-for="(a, i) in approvers" :key="a.id ?? i">{{ approverLine(a, words) }}</li>
        </ul>
      </div>
      <template v-if="addWaits">
        <p class="dcp-way-out" data-testid="dcp-way-out">{{ t('cockpit.decide.signElsewhereWayOutAdd',
          "If you cannot reach any of them: open Pocket Frame and, under Push devices, remove the device you cannot reach with a code from your authenticator app (no app on your account yet? Turn it on under Settings first). A removal by code waits 24 hours, and your enrolled devices are told at once and can cancel it. Once it is complete, the new device enrols as your account's first device, with a code from that app.") }}</p>
        <p v-for="r in removals" :key="r.id" class="dcp-left" :data-testid="`dcp-removal-left-${r.id}`">{{ removalLeftLine(r, words, now) }}</p>
        <a class="dcp-door" href="#/pocket-frame" data-testid="dcp-way-out-door">{{ t('cockpit.decide.openPocketFrame', 'Open Pocket Frame') }}</a>
      </template>
    </template>
  </div>
</template>

<style scoped>
.dcp-root { display: flex; flex-direction: column; gap: 12px; }
.dcp-title { font-size: 14px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
  color: var(--cmd-text, #d7e3ef); }
.dcp-sub { margin: 6px 0 0; font-size: 11.5px; line-height: 1.55; max-width: 640px; color: var(--cmd-text-muted, #758296); }
.dcp-empty { display: flex; align-items: center; gap: 8px; padding: 16px 14px; font-size: 12px;
  color: var(--cmd-text-muted, #758296); border: 1px dashed rgba(120 140 160 / 0.25); border-radius: 8px; }
.dcp-rows { display: flex; flex-direction: column; gap: 8px; }
.dcp-row { padding: 11px 13px; border: 1px solid rgba(120 140 160 / 0.18); border-radius: 8px;
  background: rgba(10 16 22 / 0.35); display: flex; flex-direction: column; gap: 6px; }
.dcp-what { margin: 0; font-size: 12.5px; line-height: 1.5; color: var(--cmd-text, #d7e3ef); }
.dcp-meta { margin: 0; font-size: 10px; color: var(--cmd-text-muted, #758296); }
.dcp-door { align-self: flex-start; display: inline-flex; align-items: center; gap: 5px; padding: 6px 12px;
  font-size: 11px; font-weight: 600; border-radius: 6px; text-decoration: none; color: var(--nc-primary, #58a6ff);
  border: 1px solid rgba(var(--nc-primary-rgb, 64 156 255) / 0.45); }
.dcp-approvers { font-size: 11.5px; color: var(--cmd-text, #d7e3ef); }
.dcp-label { margin: 0 0 4px; }
.dcp-approvers ul { margin: 0; padding-left: 18px; line-height: 1.5; }
.dcp-way-out, .dcp-left { margin: 0; font-size: 11.5px; line-height: 1.55; color: var(--cmd-text-muted, #9aa7b6); }
</style>
