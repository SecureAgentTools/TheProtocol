/**
 * V0677 77-M1: what the speech worker does, apart from the worker itself so a unit test reaches it.
 *
 * `load` checks the pack (every path on this origin, else nothing is imported), checks that every file of it is kept and
 * checked (packReady, else nothing is imported), imports the runtime from the pack's own path, sets the runtime's
 * settings from transformersEnv() (remote models off, the WebAssembly files from the pack's runtime path: 77-M8's pin, so
 * a missed setting fails loudly instead of fetching from another site), and reads the model files from the kept,
 * checked copies through the runtime's custom cache. `transcribe` makes text from a take and keeps nothing of it.
 */
import { parseSpeechPack, runtimeModuleUrl, transformersEnv, SpeechPackRefused, type ModelSize, type SpeechPack } from './speechPack'
import { SPEECH_CACHE } from './modelDownload'

export interface SpeechRuntime {
  env: any
  pipeline: (task: string, model: string, opts: Record<string, unknown>) => Promise<(audio: Float32Array, o: Record<string, unknown>) => Promise<{ text: string }>>
}

export type WorkerMessage =
  | { type: 'load'; pack: unknown; model: ModelSize }
  | { type: 'transcribe'; audio: Float32Array; language: string }

export type WorkerReply =
  | { type: 'ready' }
  | { type: 'text'; text: string }
  | { type: 'error'; code: string; message: string }

/** The runtime's cache reads the kept, checked copies only (never a network fetch through it, never a write). */
export function keptCopies(cachesRef: CacheStorage | undefined) {
  return {
    async match(req: string | Request) {
      if (!cachesRef) return undefined
      const c = await cachesRef.open(SPEECH_CACHE)
      return c.match(typeof req === 'string' ? req : req.url)
    },
    async put() { /* the download keeps files; the runtime never writes */ },
  }
}

export function createWorkerCore(importRuntime: (url: string) => Promise<SpeechRuntime>,
                                 ready: (pack: SpeechPack, model: ModelSize) => Promise<boolean>,
                                 cachesRef: CacheStorage | undefined = (globalThis as any).caches) {
  let asr: ((audio: Float32Array, o: Record<string, unknown>) => Promise<{ text: string }>) | null = null

  async function handle(msg: WorkerMessage): Promise<WorkerReply> {
    try {
      if (msg.type === 'load') {
        const pack = parseSpeechPack(msg.pack)
        const env = transformersEnv(pack, msg.model)
        if (!(await ready(pack, msg.model))) {
          return { type: 'error', code: 'not_ready', message: 'the speech pack is not downloaded and checked on this device' }
        }
        const rt = await importRuntime(runtimeModuleUrl(pack))
        rt.env.allowRemoteModels = env.allowRemoteModels
        rt.env.allowLocalModels = env.allowLocalModels
        rt.env.localModelPath = env.localModelPath
        rt.env.useBrowserCache = env.useBrowserCache
        rt.env.useCustomCache = env.useCustomCache
        rt.env.customCache = keptCopies(cachesRef)
        rt.env.backends.onnx.wasm.wasmPaths = env.wasmPaths
        asr = await rt.pipeline('automatic-speech-recognition', env.modelId, { device: 'wasm', dtype: 'q8' })
        return { type: 'ready' }
      }
      if (msg.type === 'transcribe') {
        if (!asr) return { type: 'error', code: 'not_loaded', message: 'the model is not loaded' }
        const out = await asr(msg.audio, { language: msg.language, task: 'transcribe', chunk_length_s: 30 })
        return { type: 'text', text: (out?.text || '').trim() }
      }
      return { type: 'error', code: 'unknown', message: 'unknown message' }
    } catch (e: any) {
      if (e instanceof SpeechPackRefused) return { type: 'error', code: e.code, message: e.message }
      return { type: 'error', code: 'failed', message: String(e?.message || e) }
    }
  }

  return { handle }
}
