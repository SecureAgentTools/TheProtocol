// V0678 78-SP: the speech pack's one contract, read here and by the registry's test (tests/test_speech_pack_console_route_v0678.py).
// speechPack.contract.json holds the registry's exact answers at SPEECH_PACK_ROUTE for a small pin in each case, and for its own pin
// with every file in place. The registry's test compares its route's answers with them; this file reads them with the console's own
// parser, so the two sides cannot drift apart without one of the two tests failing.
import { describe, expect, it } from 'vitest'
import contract from './speechPack.contract.json'
import { OFF_PACK, SPEECH_PACK_ROUTE, packBytes, packFiles, parseSpeechPack, readSpeechPack, transformersEnv, type ModelSize } from './speechPack'

const filesBase = (version: string) => contract.files_route.replace('{version}', version).replace('{path}', '')
const cases = contract.small.cases

describe('the speech pack contract, read by the console', () => {
  it('names the route the console asks', () => {
    expect(contract.route).toBe(SPEECH_PACK_ROUTE)
  })

  it.each(cases.map((c) => [c.name, c] as const))('%s: the registry answer parses as it was given', (_name, c) => {
    expect(parseSpeechPack(c.answer)).toEqual(c.answer)
  })

  it('off and an unknown mode read as the console reads a registry without the pack', async () => {
    for (const name of ['off', 'an_unknown_mode_reads_off']) {
      const c = cases.find((x) => x.name === name)!
      expect(await readSpeechPack(async () => c.answer)).toEqual(OFF_PACK)
    }
  })

  it('every file the console would fetch is the registry\'s files route, and nothing else', () => {
    const c = cases.find((x) => x.name === 'device_everything_in_place')!
    const pack = parseSpeechPack(c.answer)
    const base = filesBase(contract.small.version)
    const paths = contract.small.files.map((f) => base + f.path).sort()
    const urls = (['tiny', 'base'] as ModelSize[]).flatMap((m) => packFiles(pack, m).map((f) => f.url))
    expect([...new Set(urls)].sort()).toEqual(paths)
    for (const m of ['tiny', 'base'] as ModelSize[]) {
      const env = transformersEnv(pack, m)
      expect(env.localModelPath + env.modelId + '/').toBe(pack.models[m]!.path)
      expect(env.wasmPaths).toBe(pack.runtime!.path)
    }
  })

  it('a model not installed, or changed, is not offered, and the other still is', () => {
    const missing = parseSpeechPack(cases.find((x) => x.name === 'device_the_base_model_not_installed')!.answer)
    expect(packFiles(missing, 'base')).toEqual([])
    expect(packFiles(missing, 'tiny').length).toBeGreaterThan(0)
    const changed = parseSpeechPack(cases.find((x) => x.name === 'device_a_tiny_file_changed')!.answer)
    expect(packFiles(changed, 'tiny')).toEqual([])
    expect(packFiles(changed, 'base').length).toBeGreaterThan(0)
    expect(packFiles(parseSpeechPack(cases.find((x) => x.name === 'device_nothing_installed')!.answer), 'tiny')).toEqual([])
  })

  it('the registry\'s own pin parses, both models load from its origin, and the sizes are the pin\'s', () => {
    const pack = parseSpeechPack(contract.real.answer)
    const base = filesBase(contract.real.version)
    for (const m of ['tiny', 'base'] as ModelSize[]) {
      const files = packFiles(pack, m)
      expect(files.every((f) => f.url.startsWith(base))).toBe(true)
      const pinned = [contract.real.answer.runtime, contract.real.answer.models[m]].flatMap((p) => p.files)
      expect(packBytes(pack, m)).toBe(pinned.reduce((n, f) => n + f.bytes, 0))
      expect(transformersEnv(pack, m).modelId).toBe(`whisper-${m}`)
    }
  })
})
