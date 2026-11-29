/**
 * V0677 77-M1 and 77-M8: the speech pack a registry serves for voice input (design 8, DESIGN_2026-11-25_MICROPHONE.md).
 *
 * The pack names the runtime (Transformers.js with ONNX Runtime Web's WebAssembly) and the Whisper models, each file with
 * its sha256 and its size, all of them paths on THIS registry's origin. It is read from SPEECH_PACK_ROUTE, which the
 * registry answers in exactly this shape since V0678 78-SP (speechPack.contract.json pins it on both sides): mode off when the
 * pack is switched off, and a group only when all of it is in place. A registry older than V0678 answers 404, read as OFF_PACK.
 *
 * The pin (the design's rule 3, 77-M8): every path must be a path on this origin. An absolute URL, a protocol-relative
 * one, a blob or data URL, a relative path or a ".." segment is refused here, before anything is fetched or imported;
 * Transformers.js would otherwise fetch its runtime from cdn.jsdelivr.net by default. transformersEnv() is the one place
 * the runtime's settings are made: remote models off, local models from the pack's path, the WebAssembly files from the
 * pack's runtime path.
 */

export type VoiceInputMode = 'off' | 'device' | 'device+frame'
export type ModelSize = 'tiny' | 'base'

export interface PackFile { name: string; sha256: string; bytes: number }
export interface PackPart { path: string; files: PackFile[] }
export interface RuntimePart extends PackPart { entry: string }
export interface ModelPart extends PackPart { id: string }

export interface SpeechPack {
  mode: VoiceInputMode
  runtime: RuntimePart | null
  models: Partial<Record<ModelSize, ModelPart>>
  /** tier B (77-M5): the frame's own speech service, and the registry the audio would go to */
  frame: { available: boolean; registry_name: string | null }
}

export const SPEECH_PACK_ROUTE = '/api/v1/public/speech-pack'

export const OFF_PACK: SpeechPack = Object.freeze({
  mode: 'off', runtime: null, models: {}, frame: { available: false, registry_name: null },
}) as SpeechPack

export class SpeechPackRefused extends Error {
  constructor(public code: 'another_origin' | 'malformed', message: string) { super(message) }
}

const MODES: VoiceInputMode[] = ['off', 'device', 'device+frame']
const SIZES: ModelSize[] = ['tiny', 'base']
const SHA256 = /^[0-9a-f]{64}$/

/** A path on this origin: starts with one slash, names no scheme or host, no backslash and no ".." segment. */
export function isOwnOriginPath(p: unknown): p is string {
  if (typeof p !== 'string' || !p.startsWith('/') || p.startsWith('//')) return false
  if (p.includes('\\') || /[\s\u0000-\u001f]/.test(p)) return false
  if (p.split('/').some(seg => seg === '..' || seg === '.')) return false
  return !/^\/*[a-z][a-z0-9+.-]*:/i.test(p)
}

function refuse(code: 'another_origin' | 'malformed', msg: string): never { throw new SpeechPackRefused(code, msg) }

function part(raw: any, what: string): PackPart {
  if (!raw || typeof raw !== 'object') refuse('malformed', `the speech pack's ${what} is not an object`)
  const path = raw.path
  if (!isOwnOriginPath(path) || !path.endsWith('/')) refuse('another_origin', `the speech pack's ${what} is not a path on this registry's origin`)
  if (!Array.isArray(raw.files) || raw.files.length === 0) refuse('malformed', `the speech pack's ${what} names no files`)
  const files: PackFile[] = raw.files.map((f: any) => {
    const name = f?.name
    if (typeof name !== 'string' || !name || name.startsWith('/') || !isOwnOriginPath('/' + name))
      refuse('another_origin', `the speech pack's ${what} names a file on another origin`)
    if (typeof f.sha256 !== 'string' || !SHA256.test(f.sha256)) refuse('malformed', `${name} has no sha256`)
    if (!Number.isInteger(f.bytes) || f.bytes <= 0) refuse('malformed', `${name} has no size`)
    return { name, sha256: f.sha256, bytes: f.bytes }
  })
  return { path, files }
}

export function parseSpeechPack(raw: any): SpeechPack {
  if (!raw || typeof raw !== 'object') refuse('malformed', 'the speech pack is not an object')
  if (!MODES.includes(raw.mode)) refuse('malformed', `the speech pack's mode ${String(raw.mode)} is not one of ${MODES.join(', ')}`)
  let runtime: RuntimePart | null = null
  if (raw.runtime) {
    const p = part(raw.runtime, 'runtime')
    const entry = raw.runtime.entry
    if (typeof entry !== 'string' || !p.files.some(f => f.name === entry)) refuse('malformed', "the runtime's entry is not one of its files")
    runtime = { ...p, entry }
  }
  const models: Partial<Record<ModelSize, ModelPart>> = {}
  for (const size of SIZES) {
    const m = raw.models?.[size]
    if (!m) continue
    const p = part(m, `${size} model`)
    if (typeof m.id !== 'string' || !/^[A-Za-z0-9._-]+$/.test(m.id)) refuse('malformed', `the ${size} model has no id`)
    models[size] = { ...p, id: m.id }
  }
  const frame = { available: !!raw.frame?.available, registry_name: typeof raw.frame?.registry_name === 'string' ? raw.frame.registry_name : null }
  return { mode: raw.mode, runtime, models, frame }
}

/** Read the pack from this registry; a registry without it (404) reads as off. Any other failure is thrown. */
export async function readSpeechPack(get: (url: string) => Promise<any>): Promise<SpeechPack> {
  try {
    return parseSpeechPack(await get(SPEECH_PACK_ROUTE))
  } catch (e: any) {
    if (e?.response?.status === 404) return OFF_PACK
    throw e
  }
}

export interface PackFileUrl extends PackFile { url: string }

/** Every file one take with this model needs, runtime first, each with its URL on this origin. */
export function packFiles(pack: SpeechPack, model: ModelSize): PackFileUrl[] {
  const m = pack.models[model]
  if (!pack.runtime || !m) return []
  return [pack.runtime, m].flatMap(p => p.files.map(f => ({ ...f, url: p.path + f.name })))
}

/** The bytes the download press names before it starts. */
export function packBytes(pack: SpeechPack, model: ModelSize): number {
  return packFiles(pack, model).reduce((n, f) => n + f.bytes, 0)
}

export function runtimeModuleUrl(pack: SpeechPack): string {
  if (!pack.runtime) refuse('malformed', 'the speech pack has no runtime')
  return pack.runtime.path + pack.runtime.entry
}

export interface TransformersEnv {
  allowRemoteModels: false
  allowLocalModels: true
  localModelPath: string
  modelId: string
  wasmPaths: string
  useBrowserCache: false
  useCustomCache: true
}

/** The runtime's settings for this pack: the only place they are made (77-M8's pin). */
export function transformersEnv(pack: SpeechPack, model: ModelSize): TransformersEnv {
  const m = pack.models[model]
  if (!m || !pack.runtime) refuse('malformed', `the speech pack has no ${model} model or no runtime`)
  const localModelPath = m.path.slice(0, m.path.length - m.id.length - 1)
  if (m.path !== `${localModelPath}${m.id}/` || !isOwnOriginPath(localModelPath))
    refuse('malformed', `the ${model} model's path does not end with its id`)
  return { allowRemoteModels: false, allowLocalModels: true, localModelPath, modelId: m.id, wasmPaths: pack.runtime.path,
           useBrowserCache: false, useCustomCache: true }
}
