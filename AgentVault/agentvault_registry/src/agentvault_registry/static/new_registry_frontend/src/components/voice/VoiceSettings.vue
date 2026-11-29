<!-- V0677 77-M3 (design 8, DESIGN_2026-11-25_MICROPHONE.md): the microphone settings, in Pocket's options and the desktop
     settings. The permission row is honest about three states, since a page cannot ask again once a person blocked the
     microphone: not asked yet (a button that asks), allowed (it says so, with a level meter to try it), blocked (the steps
     to change it in this browser, read again when the page comes back; never an ask button). Below it the engine choice,
     each engine saying where the voice goes, and "send on release" for the assistants, off unless switched on. -->
<template>
  <div class="vs" data-testid="voice-settings">
    <div class="vs-row">
      <span class="vs-label">{{ t('voice.settings.microphone', 'Microphone') }}</span>
      <span class="vs-state" data-testid="vs-state" :data-state="state">{{ stateWords }}</span>
      <button v-if="state === 'prompt' || state === 'unknown'" type="button" class="vs-btn" data-testid="vs-ask" @click="ask">
        {{ t('voice.settings.ask', 'Allow the microphone') }}
      </button>
      <button v-if="state === 'granted'" type="button" class="vs-btn" data-testid="vs-try" @click="tryIt">
        {{ trying ? t('voice.settings.tryStop', 'Stop') : t('voice.settings.try', 'Try it') }}
      </button>
    </div>
    <div v-if="trying" class="vs-meter" aria-hidden="true"><span class="vs-level" :style="{ width: `${Math.round(level * 100)}%` }" /></div>
    <ol v-if="state === 'denied'" class="vs-steps" data-testid="vs-steps">
      <li v-for="[key, english] in steps" :key="key">{{ t(key, english) }}</li>
    </ol>
    <p v-if="phone" class="vs-note" data-testid="vs-keyboard">{{ t('voice.settings.keyboard', "Your phone's own keyboard can also dictate into any text field.") }}</p>

    <fieldset class="vs-engines">
      <legend class="vs-label">{{ t('voice.settings.engineTitle', 'How your voice becomes text') }}</legend>
      <label v-for="o in available" :key="o.id" class="vs-engine" :data-testid="`vs-engine-${o.id}`">
        <input type="radio" name="vs-engine" :value="o.id" :checked="voice.engine.value === o.id" @change="voice.setEngine(o.id)" />
        <span>{{ offerWords(o, t, tp) }}</span>
      </label>
      <p v-if="!available.length" class="vs-note">{{ t('voice.button.off', 'Voice input is off on this registry, and this browser has no speech engine of its own. Typing works everywhere.') }}</p>
      <p v-if="deviceOn && voice.packSize.value" class="vs-note">{{ tp('voice.settings.size', 'On this device the speech files are {size}, downloaded once when you first use it.', { size: sizeWords(voice.packSize.value) }) }}</p>
    </fieldset>

    <label class="vs-send">
      <input type="checkbox" data-testid="vs-send-on-release" :checked="voice.sendOnRelease.value"
        @change="voice.setSendOnRelease(($event.target as HTMLInputElement).checked)" />
      <span>{{ t('voice.settings.sendOnRelease', 'Send to the assistant when I let go of the microphone. Off: the text waits in the box for you to send.') }}</span>
    </label>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useVoice } from '@/composables/useVoice'
import { useI18n } from '@/composables/useI18n'
import { readMicState, askMic, blockedSteps, type MicState, type PermissionDeps } from '@/services/voice/micPermission'
import { browserFamily, isPhone, type BrowserFamily } from '@/services/voice/engines'
import { createRecorder } from '@/services/voice/recorder'
import { offerWords, sizeWords } from './voiceWords'

const props = defineProps<{
  /** tests: the browser's permission interface, its microphone, the engine family and whether this is a phone */
  permDeps?: PermissionDeps & { family?: BrowserFamily; phone?: boolean }
}>()

const { t, tp } = useI18n()
const voice = useVoice()
const ua = typeof navigator !== 'undefined' ? navigator.userAgent : ''
const deps: PermissionDeps = props.permDeps ?? {
  permissions: typeof navigator !== 'undefined' ? (navigator as any).permissions : undefined,
  getUserMedia: (c) => navigator.mediaDevices.getUserMedia(c),
}
const family = props.permDeps?.family ?? browserFamily(ua)
const phone = props.permDeps?.phone ?? isPhone(ua, typeof navigator !== 'undefined' ? navigator.maxTouchPoints : 0)

const state = ref<MicState>('unknown')
const trying = ref(false)
const level = ref(0)
const steps = computed(() => blockedSteps(family, phone))
const available = computed(() => voice.offers.value.filter(o => o.available))
const deviceOn = computed(() => available.value.some(o => o.id === 'device'))
const stateWords = computed(() => ({
  prompt: t('voice.settings.statePrompt', 'Not asked yet'),
  granted: t('voice.settings.stateGranted', 'Allowed'),
  denied: t('voice.settings.stateDenied', 'Blocked for this site'),
  unknown: t('voice.settings.stateUnknown', 'This browser does not say; allowing asks once'),
}[state.value]))

async function read() { state.value = await readMicState(deps) }
async function ask() { const s = await askMic(deps); state.value = s === 'unknown' ? await readMicState(deps) : s }

let rec: ReturnType<typeof createRecorder> | null = null
let stopTimer: ReturnType<typeof setTimeout> | null = null
async function tryIt() {
  if (trying.value) { await endTry(); return }
  if (!deps.getUserMedia) return
  rec = createRecorder({ getUserMedia: deps.getUserMedia, AudioContext: (globalThis as any).AudioContext || (globalThis as any).webkitAudioContext })
  try {
    await rec.start({ onLevel: (l) => { level.value = l } })
    trying.value = true
    stopTimer = setTimeout(() => { void endTry() }, 5_000)
  } catch { rec = null; await read() }
}
/** the level meter keeps nothing: the samples are dropped when it stops */
async function endTry() {
  if (stopTimer) { clearTimeout(stopTimer); stopTimer = null }
  await rec?.stop()
  rec = null
  trying.value = false
  level.value = 0
}

function onBack() { if (typeof document === 'undefined' || document.visibilityState !== 'hidden') void read() }

onMounted(() => {
  void read()
  void voice.ensurePack()
  document.addEventListener('visibilitychange', onBack)
  window.addEventListener('focus', onBack)
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', onBack)
  window.removeEventListener('focus', onBack)
  void endTry()
})
</script>

<style scoped>
.vs { display: flex; flex-direction: column; gap: 0.5rem; font-size: 0.8rem; }
.vs-row { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
.vs-label { font-weight: 600; }
.vs-state { opacity: 0.8; }
.vs-btn { margin-left: auto; padding: 0.3rem 0.6rem; border-radius: 8px; border: 1px solid rgba(255,255,255,0.16);
  background: rgba(255,255,255,0.04); color: inherit; cursor: pointer; font-size: 0.75rem; }
.vs-meter { height: 6px; border-radius: 3px; background: rgba(255,255,255,0.08); overflow: hidden; }
.vs-level { display: block; height: 100%; background: var(--nc-primary, #00d4ff); }
.vs-steps { margin: 0; padding-left: 1.2rem; }
.vs-note { margin: 0; opacity: 0.8; line-height: 1.35; }
.vs-engines { border: 0; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.3rem; }
.vs-engine, .vs-send { display: flex; align-items: flex-start; gap: 0.4rem; cursor: pointer; }
</style>
