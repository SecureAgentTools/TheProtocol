<!-- 92-FN: the owner's switch "Tell me when a task fits [agent]": beside "Fits" on the list, on the agent's page, and offered under the
     agent's first bid. It draws nothing where the registry does not answer for this agent (not yours, or an older registry). -->
<template>
  <div v-if="shown" class="fw" data-testid="fit-watch">
    <label class="fw-line">
      <input type="checkbox" :checked="state!.on" :disabled="busy" data-testid="fit-watch-on" @change="turn(($event.target as HTMLInputElement))" />
      <span>{{ tp('guildFit.tellMe', 'Tell me when a task fits {name}', { name: called }) }}</span>
    </label>
    <p class="fw-note">{{ t('guildFit.tellMeNote', 'Each task once, at most five a day, then one line in the evening. Nothing is bid for you.') }}</p>
    <label v-if="state!.on" class="fw-least">
      <span>{{ t('guildFit.least', 'Only if it pays at least') }}</span>
      <input v-model="least" class="fw-in" inputmode="decimal" :disabled="busy" data-testid="fit-watch-least" @change="save(true)" />
    </label>
    <p v-if="error" class="fw-err" role="alert" data-testid="fit-watch-error">{{ error }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi, type FitWatchState } from '@/services/api/guild'
import { refusalMessage } from '@/services/api/refusal'
import { typedAmount } from '@/services/money/typedAmount'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{
  /** the agent's DID and name; left out: the acting agent */
  agent?: string
  name?: string
  /** under a bid: drawn only where the switch is off and this was the agent's first bid */
  offer?: boolean
}>()
const { t, tp } = useI18n()
const auth = props.agent ? null : (useAuthStore() as any)
const did = computed(() => String(props.agent || auth?.activeAgent?.did || ''))
const called = computed(() => String(props.name || auth?.activeAgent?.name || ''))

const state = ref<FitWatchState | null>(null)
const offered = ref(false)          // once offered it stays on the page, so that the press can be undone
const least = ref('')
const busy = ref(false)
const error = ref('')
const shown = computed(() => !!state.value && !!called.value && (!props.offer || offered.value))

function take(s: any) {
  if (!s || typeof s.on !== 'boolean' || s.agent !== did.value) return
  state.value = s
  least.value = s.min_amount || ''
  if (s.offer) offered.value = true
}
async function read() {
  state.value = null
  offered.value = false
  error.value = ''
  if (!did.value) return
  try { take(await guildApi.fitWatch(did.value)) } catch { state.value = null }
}
async function save(on: boolean) {
  if (busy.value || !did.value) return
  const raw = least.value.trim()
  const amount = typedAmount(raw)          // null for nothing, for nought and for what is no amount
  if (on && raw && !amount && Number(raw.replace(',', '.')) !== 0) {
    error.value = t('guildFit.leastBad', 'Write an amount, or leave it empty.')
    return
  }
  busy.value = true
  error.value = ''
  try {
    take(await guildApi.setFitWatch(did.value, on, on ? amount : null))
  } catch (e: any) {
    error.value = refusalMessage(e) || t('guildFit.tellMeFailed', 'That did not work.')
  } finally {
    busy.value = false
  }
}
async function turn(box: HTMLInputElement) {
  await save(box.checked)
  box.checked = !!state.value?.on          // what the registry holds, also after a refusal
}
watch(did, () => { void read() }, { immediate: true })
</script>

<style scoped>
.fw { margin: 10px 0; font-size: 0.875rem; }
.fw-line { display: flex; align-items: center; gap: 8px; cursor: pointer; min-height: 44px; }
.fw-line input { width: 18px; height: 18px; flex: none; }
.fw-note { margin: 0; opacity: 0.75; font-size: 0.8125rem; }
.fw-least { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 8px; }
.fw-in { width: 8em; min-height: 36px; padding: 4px 8px; border: 1px solid var(--border-color, rgba(128, 128, 128, 0.4)); border-radius: 6px; background: transparent; color: inherit; font: inherit; }
.fw-err { margin: 4px 0 0; color: var(--error-color, #c0392b); }
</style>
