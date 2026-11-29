<!-- V0677 77-M2 (design 8, DESIGN_2026-11-25_MICROPHONE.md): the microphone button of the four composers (OurChat on the
     desktop and in Pocket's thread, the assistant dock, Pocket's assistant). Hold to talk, or tap to start and tap again to
     stop. While it listens it says so with a word, a shape and a level, and stops by itself at 60 seconds; the take's
     language is the console's, with a switch for this take. The text goes to the composer through `take`: the button never
     sends anything. With no engine ready it says what is needed, and before the first take on the registry's service or the
     browser's own engine it says where the voice goes. -->
<template>
  <div v-if="v.supported" class="vb" :class="{ live: v.listening.value, busy: v.transcribing.value }">
    <button type="button" class="vb-mic" :data-testid="`${testidPrefix}-mic`"
      :aria-pressed="v.listening.value ? 'true' : 'false'"
      :aria-label="v.listening.value ? t('voice.button.stop', 'Stop listening') : t('voice.button.label', 'Hold to talk, or tap to start and stop')"
      :title="v.listening.value ? t('voice.button.stop', 'Stop listening') : t('voice.button.label', 'Hold to talk, or tap to start and stop')"
      :disabled="v.transcribing.value"
      @pointerdown.prevent="down" @pointerup.prevent="up" @pointercancel="cancel"
      @keydown.enter.prevent="toggle" @keydown.space.prevent="toggle">
      <Icon :name="v.listening.value ? 'mdi:stop-circle' : 'mdi:microphone'" />
    </button>

    <div v-if="panel" class="vb-panel" role="status" aria-live="polite">
      <!-- listening: a word, a shape (the ring on the button), a level, and the take's language -->
      <div v-if="panel === 'listening'" class="vb-row" :data-testid="`${testidPrefix}-listening`">
        <span class="vb-word">{{ t('voice.button.listening', 'Listening') }}</span>
        <span class="vb-meter" aria-hidden="true"><span class="vb-level" :data-testid="`${testidPrefix}-level`" :style="{ width: `${Math.round(v.level.value * 100)}%` }" /></span>
        <select class="vb-lang" :aria-label="t('voice.button.language', 'Language of this take')" :value="v.language.value"
          @change="v.setTakeLanguage(($event.target as HTMLSelectElement).value)">
          <option v-for="(name, code) in SUPPORTED_LOCALES" :key="code" :value="code">{{ name }}</option>
        </select>
      </div>
      <p v-else-if="panel === 'transcribing'" class="vb-note">{{ t('voice.button.making', 'Making text…') }}</p>

      <!-- before the first take that leaves this device: where the voice goes -->
      <div v-else-if="panel === 'where'" class="vb-box" :data-testid="`${testidPrefix}-where`">
        <p class="vb-note">{{ whereSentence(v.engine.value) }}</p>
        <button type="button" class="vb-act" :data-testid="`${testidPrefix}-where-ok`" @click="told">{{ t('voice.button.continue', 'Continue') }}</button>
      </div>

      <div v-else-if="panel === 'download'" class="vb-box">
        <p class="vb-note">{{ tp('voice.button.downloadLead', 'Speech is made on this device: your voice stays here. The speech files are {size}; they download once and stay in this browser.', { size: sizeWords(v.packSize.value) }) }}</p>
        <p v-if="slowDevice" class="vb-note">{{ tp('voice.button.slow', 'In this browser a five-second take takes about {n} seconds to become text.', { n: deviceOffer?.waitSeconds }) }}</p>
        <button v-if="!v.downloading.value" type="button" class="vb-act" :data-testid="`${testidPrefix}-download`" @click="v.download()">
          <Icon name="mdi:download" /> {{ tp('voice.button.download', 'Download {size}', { size: sizeWords(v.packSize.value) }) }}
        </button>
        <p v-else class="vb-note">{{ tp('voice.button.downloading', '{done} of {total}', { done: sizeWords(v.progress.value.done), total: sizeWords(v.progress.value.total) }) }}</p>
        <button v-for="o in otherOffers" :key="o.id" type="button" class="vb-alt" @click="choose(o.id)">{{ offerWords(o) }}</button>
      </div>

      <div v-else-if="panel === 'choose'" class="vb-box" :data-testid="`${testidPrefix}-choose`">
        <p v-if="!anyOffer" class="vb-note">{{ t('voice.button.off', 'Voice input is off on this registry, and this browser has no speech engine of its own. Typing works everywhere.') }}</p>
        <template v-else>
          <p class="vb-note">{{ t('voice.button.chooseLead', 'Choose how your voice becomes text:') }}</p>
          <button v-for="o in availableOffers" :key="o.id" type="button" class="vb-alt" :data-testid="`${testidPrefix}-choose-${o.id}`" @click="choose(o.id)">{{ offerWords(o) }}</button>
        </template>
      </div>

      <p v-else-if="panel === 'blocked'" class="vb-note vb-warn" :data-testid="`${testidPrefix}-blocked`">
        {{ t('voice.button.blocked', 'The microphone is blocked for this site. Allow it in this browser\'s settings for the site, then try again.') }}
      </p>
      <p v-else-if="panel === 'busy'" class="vb-note vb-warn">{{ t('voice.button.busy', 'The speech service is busy, try again.') }}</p>
      <p v-else-if="panel === 'error'" class="vb-note vb-warn">{{ v.error.value }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import { useVoice } from '@/composables/useVoice'
import { useI18n } from '@/composables/useI18n'
import { SUPPORTED_LOCALES } from '@/i18n/locales'
import type { EngineId, EngineOffer } from '@/services/voice/engines'
import { sizeWords, offerWords as offerWordsFor } from './voiceWords'

const props = withDefaults(defineProps<{
  /** the data-testid prefix: `<prefix>-mic` and the panel's parts */
  testidPrefix?: string
  /** the parent's own useVoice (the assistants show its listening line), else the button makes its own */
  voice?: ReturnType<typeof useVoice>
}>(), { testidPrefix: 'vb', voice: undefined })
const emit = defineEmits<{ take: [text: string] }>()

const { t, tp } = useI18n()
const v = props.voice ?? useVoice()

const HOLD_MS = 350
let pressedAt = 0
let tapMode = false
const whereFor = ref<EngineId | null>(null)

const TOLD = (id: EngineId) => `tp_voice_told_${id}`
function wasTold(id: EngineId | null) { try { return !id || id === 'device' || localStorage.getItem(TOLD(id)) === '1' } catch { return false } }

const deviceOffer = computed(() => v.offers.value.find(o => o.id === 'device'))
const slowDevice = computed(() => (deviceOffer.value?.waitSeconds ?? 0) > 6)
const availableOffers = computed(() => v.offers.value.filter(o => o.available))
const anyOffer = computed(() => availableOffers.value.length > 0)
const otherOffers = computed(() => availableOffers.value.filter(o => o.id !== 'device'))

const panel = computed(() => {
  if (v.listening.value) return 'listening'
  if (v.transcribing.value) return 'transcribing'
  if (whereFor.value) return 'where'
  const n = v.need.value
  if (n === 'download' || n === 'choose' || n === 'blocked' || n === 'busy') return n
  return v.error.value ? 'error' : null
})

function whereSentence(id: EngineId | null): string {
  if (id === 'frame') {
    const name = v.offers.value.find(o => o.id === 'frame')?.registryName || t('voice.button.thisRegistry', 'this registry')
    return tp('voice.button.whereFrame', 'Your voice goes to {registry} to become text, and to nowhere else. It is held in memory and not kept.', { registry: name })
  }
  return t('voice.button.whereBrowser', "Your voice goes to your browser's maker to become text (Chrome sends it to Google). Speech made on this device keeps it here.")
}

function offerWords(o: EngineOffer): string { return offerWordsFor(o, t, tp) }

function choose(id: EngineId) { v.setEngine(id); v.need.value = null }

function told() {
  const id = whereFor.value
  if (id) { try { localStorage.setItem(TOLD(id), '1') } catch { /* private mode */ } }
  whereFor.value = null
}

async function begin(): Promise<boolean> {
  await v.ensurePack()
  const id = v.engine.value
  if (id && !wasTold(id)) { whereFor.value = id; return false }
  v.start((text) => { if (text) emit('take', text) })
  return true
}

function down() {
  if (v.listening.value) { tapMode = false; v.stop(); return }
  pressedAt = Date.now()
  tapMode = false
  void begin()
}

function up() {
  if (!v.listening.value && !pressedAt) return
  const held = Date.now() - pressedAt
  pressedAt = 0
  if (held < HOLD_MS) { tapMode = true; return }
  if (!tapMode) v.stop()
}

function cancel() { pressedAt = 0; if (!tapMode) v.stop() }

function toggle() {
  if (v.listening.value) { v.stop(); return }
  tapMode = true
  void begin()
}
</script>

<style scoped>
.vb { position: relative; display: inline-flex; }
.vb-mic { width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center; background: rgba(255,255,255,0.04);
  border: 1px solid rgba(255,255,255,0.12); color: inherit; cursor: pointer; touch-action: none; }
.vb-mic :deep(svg) { width: 1rem; height: 1rem; }
.vb.live .vb-mic { border-color: var(--nc-primary, #00d4ff); box-shadow: 0 0 0 3px rgba(0,212,255,0.25); }
.vb.busy .vb-mic { opacity: 0.6; }
.vb-panel { position: absolute; bottom: calc(100% + 6px); right: 0; z-index: 20; min-width: 14rem; max-width: 20rem; padding: 0.5rem 0.6rem;
  border-radius: 10px; background: var(--nc-surface, #0d1117); border: 1px solid rgba(255,255,255,0.14); font-size: 0.74rem; }
.vb-row { display: flex; align-items: center; gap: 0.45rem; }
.vb-word { font-weight: 600; }
.vb-meter { flex: 1; height: 6px; border-radius: 3px; background: rgba(255,255,255,0.08); overflow: hidden; }
.vb-level { display: block; height: 100%; background: var(--nc-primary, #00d4ff); }
.vb-lang { font-size: 0.7rem; background: transparent; color: inherit; border: 1px solid rgba(255,255,255,0.14); border-radius: 6px; }
.vb-box { display: flex; flex-direction: column; gap: 0.35rem; }
.vb-note { margin: 0; line-height: 1.35; }
.vb-warn { color: var(--nc-warning, #f0b429); }
.vb-act, .vb-alt { text-align: left; padding: 0.3rem 0.5rem; border-radius: 8px; border: 1px solid rgba(255,255,255,0.14);
  background: rgba(255,255,255,0.04); color: inherit; cursor: pointer; font-size: 0.72rem; }
.vb-act { display: inline-flex; align-items: center; gap: 0.3rem; border-color: var(--nc-primary, #00d4ff); }
</style>
