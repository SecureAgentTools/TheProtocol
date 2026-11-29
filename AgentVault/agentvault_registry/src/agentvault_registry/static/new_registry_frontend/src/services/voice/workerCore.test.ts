// V0677 77-M1: the worker loads the runtime from this registry's own path, only once the pack is kept and checked, with
// remote models off and the runtime's own files pinned to the pack's path (77-M8: a missed setting fails loudly).
import { describe, it, expect, vi } from 'vitest'
import { createWorkerCore } from './workerCore'
import { parseSpeechPack } from './speechPack'
import { PACK } from './speechPack.fixture'

function fakeRuntime() {
  const asr = vi.fn(async (_audio: Float32Array, _o: any) => ({ text: ' And so my fellow Americans ' }))
  const env: any = { backends: { onnx: { wasm: {} } } }
  const pipeline = vi.fn(async () => asr)
  return { rt: { env, pipeline }, asr, env, pipeline }
}

describe('the speech worker', () => {
  it('imports the runtime from the pack path, sets every path on this origin, and makes text from a take', async () => {
    const f = fakeRuntime()
    const imported: string[] = []
    const core = createWorkerCore(async (url) => { imported.push(url); return f.rt }, async () => true)
    expect(await core.handle({ type: 'load', pack: PACK, model: 'tiny' })).toEqual({ type: 'ready' })
    expect(imported).toEqual(['/speech/runtime/transformers.min.js'])
    expect(f.env).toMatchObject({ allowRemoteModels: false, allowLocalModels: true, localModelPath: '/speech/models/',
                                  useBrowserCache: false, useCustomCache: true })
    expect(f.env.backends.onnx.wasm.wasmPaths).toBe('/speech/runtime/')
    expect(f.env.customCache).toBeTruthy()
    expect(f.pipeline).toHaveBeenCalledWith('automatic-speech-recognition', 'whisper-tiny', expect.objectContaining({ device: 'wasm' }))
    const take = new Float32Array(16_000)
    expect(await core.handle({ type: 'transcribe', audio: take, language: 'de' })).toEqual({ type: 'text', text: 'And so my fellow Americans' })
    expect(f.asr).toHaveBeenCalledWith(take, expect.objectContaining({ language: 'de', task: 'transcribe' }))
  })

  it('refuses to load a pack that is not kept and checked, and never imports anything then', async () => {
    const f = fakeRuntime()
    const importer = vi.fn(async () => f.rt)
    const core = createWorkerCore(importer, async () => false)
    expect(await core.handle({ type: 'load', pack: PACK, model: 'tiny' })).toMatchObject({ type: 'error', code: 'not_ready' })
    expect(importer).not.toHaveBeenCalled()
  })

  it('refuses a pack that names another origin before importing anything', async () => {
    const importer = vi.fn()
    const core = createWorkerCore(importer as any, async () => true)
    const bad = { ...PACK, runtime: { ...PACK.runtime, path: 'https://cdn.jsdelivr.net/npm/@huggingface/transformers/' } }
    expect(await core.handle({ type: 'load', pack: bad, model: 'tiny' })).toMatchObject({ type: 'error', code: 'another_origin' })
    expect(importer).not.toHaveBeenCalled()
  })

  it('answers a take before the model is loaded with an error, not a guess', async () => {
    const core = createWorkerCore(async () => fakeRuntime().rt, async () => true)
    expect(await core.handle({ type: 'transcribe', audio: new Float32Array(1), language: 'en' })).toMatchObject({ type: 'error', code: 'not_loaded' })
    expect(parseSpeechPack(PACK).mode).toBe('device+frame')
  })
})
