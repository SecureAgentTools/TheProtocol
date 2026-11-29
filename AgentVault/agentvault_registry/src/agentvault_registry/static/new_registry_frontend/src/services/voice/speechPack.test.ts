// V0677 77-M1 / 77-M8: the speech pack is read from this registry only; any file named on another origin is refused.
import { describe, it, expect } from 'vitest'
import {
  parseSpeechPack, readSpeechPack, isOwnOriginPath, packBytes, packFiles, transformersEnv, runtimeModuleUrl,
  SpeechPackRefused, SPEECH_PACK_ROUTE, OFF_PACK,
} from './speechPack'

import { PACK } from './speechPack.fixture'

const sha = (c: string) => c.repeat(64)

describe('the speech pack', () => {
  it('reads a pack whose every file is a path on this origin', () => {
    const p = parseSpeechPack(PACK)
    expect(p.mode).toBe('device+frame')
    expect(packFiles(p, 'tiny').map(f => f.url)).toEqual([
      '/speech/runtime/transformers.min.js', '/speech/runtime/ort-wasm-simd-threaded.jsep.wasm',
      '/speech/models/whisper-tiny/config.json', '/speech/models/whisper-tiny/onnx/encoder_model_quantized.onnx',
    ])
    expect(packBytes(p, 'tiny')).toBe(900 + 21_600 + 2 + 10_100)
    expect(runtimeModuleUrl(p)).toBe('/speech/runtime/transformers.min.js')
  })

  it('refuses a runtime or a model named on another origin (the pin, design rule 3)', () => {
    for (const bad of ['https://cdn.jsdelivr.net/npm/@huggingface/transformers/', '//cdn.jsdelivr.net/x/', 'http://localhost/x/',
                       'blob:https://eu.theprotocol.cloud/x/', '/speech/../../x/', 'speech/runtime/', '/speech\\runtime/']) {
      expect(isOwnOriginPath(bad), bad).toBe(false)
      const runtime = { ...PACK.runtime, path: bad }
      expect(() => parseSpeechPack({ ...PACK, runtime }), bad).toThrow(SpeechPackRefused)
      const tiny = { ...PACK.models.tiny, path: bad }
      expect(() => parseSpeechPack({ ...PACK, models: { tiny } }), bad).toThrow(SpeechPackRefused)
    }
    const evil = { ...PACK.runtime, files: [{ name: 'https://unpkg.com/x.js', sha256: sha('a'), bytes: 1 }] }
    expect(() => parseSpeechPack({ ...PACK, runtime: evil })).toThrow(/another origin/)
  })

  it('refuses a file without a sha256 or a size, and an unknown mode', () => {
    const noSum = { ...PACK.runtime, files: [{ name: 'transformers.min.js', sha256: 'abc', bytes: 900 }] }
    expect(() => parseSpeechPack({ ...PACK, runtime: noSum })).toThrow(SpeechPackRefused)
    const noSize = { ...PACK.runtime, files: [{ name: 'transformers.min.js', sha256: sha('a') }] }
    expect(() => parseSpeechPack({ ...PACK, runtime: noSize })).toThrow(SpeechPackRefused)
    expect(() => parseSpeechPack({ ...PACK, mode: 'cloud' })).toThrow(SpeechPackRefused)
  })

  it('reads as off where the registry serves no pack, and from its own route', async () => {
    const asked: string[] = []
    const none = await readSpeechPack(async (url) => { asked.push(url); const e: any = new Error('nf'); e.response = { status: 404 }; throw e })
    expect(none).toEqual(OFF_PACK)
    expect(asked).toEqual([SPEECH_PACK_ROUTE])
    expect(SPEECH_PACK_ROUTE.startsWith('/') && !SPEECH_PACK_ROUTE.startsWith('//')).toBe(true)
    const p = await readSpeechPack(async () => PACK)
    expect(p.frame.registry_name).toBe('EU')
  })

  it('builds the runtime settings with remote models off and every path on this origin', () => {
    const env = transformersEnv(parseSpeechPack(PACK), 'tiny')
    expect(env).toEqual({ allowRemoteModels: false, allowLocalModels: true, localModelPath: '/speech/models/',
                          modelId: 'whisper-tiny', wasmPaths: '/speech/runtime/', useBrowserCache: false, useCustomCache: true })
    expect(() => transformersEnv(parseSpeechPack({ ...PACK, models: {} }), 'tiny')).toThrow(SpeechPackRefused)
  })
})
