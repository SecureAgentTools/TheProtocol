/**
 * composables/useVoice.ts — §POCKETBRIDGE3 WS-B2/B4: ears + mouth.
 *
 * V0677 77-M1 (design 8, DESIGN_2026-11-25_MICROPHONE.md, as amended after 77-M0): the ears have three engines, private
 * first (services/voice/engines.ts):
 *   device   Whisper on this device, in a worker, from the registry's own checked speech pack: the audio goes nowhere
 *   frame    this registry's own speech service: the audio goes to this registry only
 *   browser  the browser's built-in engine (the Web Speech API, the only engine before): the audio goes to the browser's
 *            vendor, so it runs only after the person chose it, never by default
 * A press with no engine ready says what is needed (`need`): choose an engine, download the pack (its size named), or
 * allow a blocked microphone. A take is held in the page's memory, stops at 60 seconds, and is dropped once its text is
 * made. The text goes to the caller; nothing is sent by itself here. The brain lives in services/voice/intentGrammar
 * (pure); this composable only listens and speaks.
 */
import { ref, computed, reactive, onBeforeUnmount } from 'vue'
import { getLocale } from '@/i18n'
import { apiClient } from '@/services/api/client'
import { readSpeechPack, packBytes, OFF_PACK, type SpeechPack } from '@/services/voice/speechPack'
import { downloadPack, packReady as packReadyIn } from '@/services/voice/modelDownload'
import { browserFamily, isPhone, engineOffers, defaultEngine, type EngineId, type BrowserFamily, type EngineOffer } from '@/services/voice/engines'
import { createRecorder, MicrophoneRefused } from '@/services/voice/recorder'
import { createDeviceEngine } from '@/services/voice/deviceEngine'
import { transcribeOnFrame, FrameBusy } from '@/services/voice/frameEngine'

const SR: any =
  (globalThis as any).SpeechRecognition || (globalThis as any).webkitSpeechRecognition || null

const canRecord = typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia && typeof WebAssembly !== 'undefined'
/** any engine could listen here: the device or the frame (a microphone and WebAssembly), or the browser's own */
export const speechSupported = !!SR || canRecord
export const ttsSupported = typeof globalThis.speechSynthesis !== 'undefined'

const REPLIES_KEY = 'tp_voice_replies'
const ENGINE_KEY = 'tp_voice_engine'
const SEND_KEY = 'tp_voice_send_on_release'

export type VoiceNeed = null | 'choose' | 'download' | 'blocked' | 'busy'

/** §COOKIES (2026-10-02: voice replies off by default): an answer is read aloud only after the person switches
 *  voice replies on, in Pocket or in the desktop dock (one stored choice). A reply read aloud can leave the device
 *  (Chrome may speak it with an online Google voice), so it is never a default: a browser that never chose starts
 *  silent, and storage that refuses to answer reads as off. */
function storedReplies(): boolean {
  try { return localStorage.getItem(REPLIES_KEY) === 'on' } catch { return false }
}
/** V0677 77-M3: the assistants send a take on release only after the person switched that on (design 8, decision 4). */
function storedSendOnRelease(): boolean {
  try { return localStorage.getItem(SEND_KEY) === 'on' } catch { return false }
}
function storedEngine(): EngineId | null {
  try { const v = localStorage.getItem(ENGINE_KEY); return v === 'device' || v === 'frame' || v === 'browser' ? v : null } catch { return null }
}

/** What the engines need from the page; tests replace it (configureVoice). */
export interface VoiceDeps {
  readPack: () => Promise<any>
  packReady: (pack: SpeechPack, model: 'tiny' | 'base') => Promise<boolean>
  download: (pack: SpeechPack, model: 'tiny' | 'base', onProgress: (done: number, total: number) => void) => Promise<void>
  recorder: () => { start: (o: { onLevel?: (l: number) => void; onCap?: () => void }) => Promise<void>; stop: () => Promise<Float32Array> }
  device: { load: (pack: SpeechPack, model: 'tiny' | 'base') => Promise<void>; transcribe: (t: Float32Array, lang: string) => Promise<string>; close: () => void }
  post: (url: string, body: Blob, cfg: { headers: Record<string, string> }) => Promise<{ data: { text?: string } }>
  family: BrowserFamily
  phone: boolean
  isolated: boolean
  locale: () => string
}

function browserDeps(): VoiceDeps {
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent : ''
  return {
    readPack: () => readSpeechPack(async (url) => {
      const res = await fetch(url, { credentials: 'same-origin' })
      if (!res.ok) throw Object.assign(new Error(`speech pack ${res.status}`), { response: { status: res.status } })
      return res.json()
    }),
    packReady: (pack, model) => packReadyIn(pack, model, { caches: globalThis.caches }),
    download: (pack, model, onProgress) => downloadPack(pack, model, { fetch: globalThis.fetch.bind(globalThis), caches: globalThis.caches }, onProgress),
    recorder: () => createRecorder({
      getUserMedia: (c) => navigator.mediaDevices.getUserMedia(c),
      AudioContext: ((globalThis as any).AudioContext || (globalThis as any).webkitAudioContext),
    }),
    device: createDeviceEngine(),
    post: (url, body, cfg) => apiClient.post(url, body, cfg) as any,
    family: browserFamily(ua),
    phone: isPhone(ua, typeof navigator !== 'undefined' ? navigator.maxTouchPoints : 0),
    isolated: !!(globalThis as any).crossOriginIsolated,
    locale: () => getLocale(),
  }
}

let deps: VoiceDeps | null = null
const shared = reactive({
  pack: null as SpeechPack | null,
  engine: storedEngine() as EngineId | null,
  sendOnRelease: storedSendOnRelease(),
  downloading: false,
  done: 0,
  total: 0,
  ready: null as boolean | null,
})
let packLoad: Promise<SpeechPack> | null = null

/** Tests only: replace what the engines use. */
export function configureVoice(dd: VoiceDeps) { deps = dd; packLoad = null; shared.pack = null; shared.ready = null }
export function resetVoiceForTests() {
  deps = null; packLoad = null
  Object.assign(shared, { pack: null, engine: storedEngine(), sendOnRelease: storedSendOnRelease(), downloading: false, done: 0, total: 0, ready: null })
}
function d(): VoiceDeps { if (!deps) deps = browserDeps(); return deps }

async function ensurePack(): Promise<SpeechPack> {
  if (shared.pack) return shared.pack
  if (!packLoad) packLoad = d().readPack().catch(() => OFF_PACK)
  shared.pack = (await packLoad) as SpeechPack
  return shared.pack
}

export function useVoice() {
  const listening = ref(false)
  const transcribing = ref(false)
  const interim = ref('')
  const error = ref('')
  const need = ref<VoiceNeed>(null)
  const level = ref(0)
  const capped = ref(false)
  const voiceReplies = ref(storedReplies())
  const takeLanguage = ref<string | null>(null)
  let rec: any = null
  let take: ReturnType<VoiceDeps['recorder']> | null = null
  let onFinalFor: ((u: string) => void) | null = null
  let pendingStop = false
  let starting = false

  const ctx = () => ({ pack: shared.pack || OFF_PACK, family: d().family, phone: d().phone, isolated: d().isolated, browserEngine: !!SR })
  const offers = computed<EngineOffer[]>(() => engineOffers(ctx()))
  const engine = computed<EngineId | null>(() => {
    const chosen = shared.engine
    if (chosen && offers.value.find(o => o.id === chosen)?.available) return chosen
    return defaultEngine(ctx())
  })
  const model = computed(() => offers.value.find(o => o.id === 'device')!.model || 'tiny')
  const packSize = computed(() => (shared.pack ? packBytes(shared.pack, model.value) : 0))
  const language = computed(() => takeLanguage.value || d().locale())

  function setReplies(on: boolean) {
    voiceReplies.value = on
    try { localStorage.setItem(REPLIES_KEY, on ? 'on' : 'off') } catch { /* private mode */ }
    if (!on) stopSpeaking()
  }

  function setEngine(id: EngineId | null) {
    shared.engine = id
    try { if (id) localStorage.setItem(ENGINE_KEY, id); else localStorage.removeItem(ENGINE_KEY) } catch { /* private mode */ }
    if (need.value === 'choose') need.value = null
  }

  function setTakeLanguage(code: string | null) { takeLanguage.value = code }

  function setSendOnRelease(on: boolean) {
    shared.sendOnRelease = on
    try { localStorage.setItem(SEND_KEY, on ? 'on' : 'off') } catch { /* private mode */ }
  }

  async function download(): Promise<void> {
    const pack = await ensurePack()
    if (shared.downloading) return
    shared.downloading = true
    error.value = ''
    try {
      await d().download(pack, model.value, (done, total) => { shared.done = done; shared.total = total })
      shared.ready = true
      if (need.value === 'download') need.value = null
    } catch (e: any) {
      error.value = String(e?.message || e)
    } finally {
      shared.downloading = false
    }
  }

  /** The browser's own engine (tier C): only after the person chose it. */
  function startBrowser(onFinal: (utterance: string) => void) {
    rec = new SR()
    rec.lang = language.value
    rec.interimResults = true
    rec.continuous = false
    let finalText = ''
    rec.onresult = (ev: any) => {
      let txt = ''
      for (let i = 0; i < ev.results.length; i++) txt += ev.results[i][0].transcript
      interim.value = txt
      if (ev.results[ev.results.length - 1].isFinal) finalText = txt
    }
    rec.onerror = (ev: any) => {
      // 'no-speech' on release is normal silence, not a failure worth alarming
      if (ev?.error && ev.error !== 'no-speech' && ev.error !== 'aborted') {
        if (ev.error === 'not-allowed') need.value = 'blocked'
        else error.value = `Speech error: ${ev.error}`
      }
      listening.value = false
    }
    rec.onend = () => {
      listening.value = false
      const heard = (finalText || interim.value).trim()
      interim.value = ''
      if (heard) onFinal(heard)
    }
    try {
      rec.start()
      listening.value = true
    } catch {
      error.value = 'Could not start the microphone.'
      listening.value = false
    }
  }

  async function finishTake() {
    const t = take
    take = null
    if (!t) return
    const samples = await t.stop()
    listening.value = false
    level.value = 0
    const onFinal = onFinalFor
    onFinalFor = null
    if (!samples.length || !onFinal) return
    transcribing.value = true
    try {
      const pack = await ensurePack()
      let text = ''
      if (engine.value === 'frame') {
        text = await transcribeOnFrame(samples, language.value, d().post)
      } else {
        await d().device.load(pack, model.value)
        text = await d().device.transcribe(samples, language.value)
      }
      if (text) onFinal(text)
    } catch (e: any) {
      if (e instanceof FrameBusy) need.value = 'busy'
      else error.value = String(e?.message || e)
    } finally {
      transcribing.value = false
    }
  }

  async function startRecorded(onFinal: (utterance: string) => void) {
    const pack = await ensurePack()
    if (engine.value === 'device') {
      const ready = shared.ready ?? (shared.ready = await d().packReady(pack, model.value))
      if (!ready) { need.value = 'download'; return }
    }
    take = d().recorder()
    onFinalFor = onFinal
    capped.value = false
    try {
      await take.start({ onLevel: (l) => { level.value = l }, onCap: () => { capped.value = true; void finishTake() } })
      listening.value = true
    } catch (e: any) {
      take = null
      onFinalFor = null
      if (e instanceof MicrophoneRefused || e?.code === 'blocked') {
        if (e.code === 'blocked') need.value = 'blocked'
        else error.value = String(e?.message || e)
      } else {
        error.value = String(e?.message || e)
      }
      return
    }
    if (pendingStop) { pendingStop = false; void finishTake() }
  }

  /** Hold-to-talk or tap-to-start: start on press; the final text arrives through onFinal. */
  function start(onFinal: (utterance: string) => void) {
    if (listening.value || transcribing.value || starting) return
    error.value = ''
    interim.value = ''
    need.value = null
    pendingStop = false
    starting = true
    void (async () => {
      try {
        await ensurePack()
        const id = engine.value
        if (!id) { need.value = 'choose'; return }
        if (id === 'browser') { startBrowser(onFinal); return }
        await startRecorded(onFinal)
      } finally {
        starting = false
      }
    })()
  }

  /** Release, or the second tap: stop listening; the text follows through onFinal. */
  function stop() {
    if (rec) { try { rec.stop() } catch { /* already stopped */ } rec = null; return }
    if (take) { void finishTake(); return }
    if (starting) pendingStop = true
  }

  function speak(text: string) {
    if (!ttsSupported || !voiceReplies.value || !text) return
    try {
      const u = new SpeechSynthesisUtterance(text)
      u.lang = navigator.language || 'en-US'
      u.rate = 1.05
      speechSynthesis.cancel()
      speechSynthesis.speak(u)
    } catch { /* tts best-effort */ }
  }

  function stopSpeaking() {
    try { speechSynthesis.cancel() } catch { /* ok */ }
  }

  onBeforeUnmount(() => { stop(); stopSpeaking() })

  return {
    supported: speechSupported, tts: ttsSupported, listening, transcribing, interim, error, need, level, capped,
    voiceReplies, setReplies, start, stop, speak, stopSpeaking,
    engine, offers, setEngine, packSize, download, downloading: computed(() => shared.downloading),
    progress: computed(() => ({ done: shared.done, total: shared.total })), language, setTakeLanguage, ensurePack,
    sendOnRelease: computed(() => shared.sendOnRelease), setSendOnRelease,
  }
}
