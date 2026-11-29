/// <reference lib="webworker" />
/**
 * V0677 77-M1: the speech worker (tier A). It runs Whisper through the runtime the registry's speech pack names, imported
 * from this registry's own path; the logic lives in workerCore.ts. The take arrives as samples, the text goes back, and
 * nothing of the take is kept.
 */
import { createWorkerCore, type WorkerMessage } from './workerCore'
import { packReady } from './modelDownload'

const core = createWorkerCore(
  (url) => import(/* @vite-ignore */ url),
  (pack, model) => packReady(pack, model, { caches: self.caches }),
  self.caches,
)

self.onmessage = async (ev: MessageEvent<WorkerMessage>) => {
  self.postMessage(await core.handle(ev.data))
}
