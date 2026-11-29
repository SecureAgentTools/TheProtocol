/**
 * V0677 77-M1: tier A from the page's side: one speech worker per page, loaded once per pack and model, a take in and its
 * text out. The worker is a module worker served from this origin (speech.worker.ts); the audio never leaves the page.
 */
import type { ModelSize, SpeechPack } from './speechPack'
import type { WorkerMessage, WorkerReply } from './workerCore'

export type WorkerFactory = () => Worker

const makeWorker: WorkerFactory = () => new Worker(new URL('./speech.worker.ts', import.meta.url), { type: 'module' })

export function createDeviceEngine(factory: WorkerFactory = makeWorker) {
  let worker: Worker | null = null
  let loadedKey = ''
  let queue: Promise<unknown> = Promise.resolve()

  function ask(msg: WorkerMessage): Promise<WorkerReply> {
    const run = () => new Promise<WorkerReply>((resolve) => {
      if (!worker) worker = factory()
      const w = worker
      const done = (ev: MessageEvent<WorkerReply>) => { w.removeEventListener('message', done as any); resolve(ev.data) }
      w.addEventListener('message', done as any)
      w.postMessage(msg)
    })
    const next = queue.then(run, run)
    queue = next.catch(() => undefined)
    return next
  }

  async function load(pack: SpeechPack, model: ModelSize): Promise<void> {
    const key = `${model}:${(pack.models[model]?.files || []).map(f => f.sha256).join(',')}`
    if (key === loadedKey) return
    const r = await ask({ type: 'load', pack, model })
    if (r.type !== 'ready') throw new Error(r.type === 'error' ? r.message : 'the speech model did not load')
    loadedKey = key
  }

  async function transcribe(take: Float32Array, language: string): Promise<string> {
    const r = await ask({ type: 'transcribe', audio: take, language })
    if (r.type !== 'text') throw new Error(r.type === 'error' ? r.message : 'no text came back')
    return r.text
  }

  function close() { worker?.terminate(); worker = null; loadedKey = '' }

  return { load, transcribe, close }
}
