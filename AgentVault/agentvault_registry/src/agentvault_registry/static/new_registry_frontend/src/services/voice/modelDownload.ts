/**
 * V0677 77-M1: the speech pack's download, which the person starts with one press that names its size (never part of a
 * page load). Every file is fetched from this registry's origin, its size and sha256 checked before it is kept, and kept
 * in the browser's Cache Storage under SPEECH_CACHE with its sha256 beside it. A file whose bytes changed is refused and
 * nothing of it is kept, so the worker, which loads only a pack packReady() confirms, never runs a changed byte.
 * A file kept with the sha256 the pack names is never fetched again.
 */
import { packFiles, type ModelSize, type SpeechPack } from './speechPack'

export const SPEECH_CACHE = 'tp-speech-v1'
const SHA_HEADER = 'x-tp-sha256'

export class SpeechDownloadRefused extends Error {
  constructor(public code: 'http' | 'size' | 'checksum' | 'empty', public file: string, message: string) { super(message) }
}

export interface DownloadDeps {
  fetch: typeof fetch
  caches: CacheStorage
  digest?: (buf: ArrayBuffer) => Promise<string>
}

export async function sha256Hex(buf: ArrayBuffer): Promise<string> {
  const d = await crypto.subtle.digest('SHA-256', buf)
  return Array.from(new Uint8Array(d), b => b.toString(16).padStart(2, '0')).join('')
}

async function keptSha(cache: Cache, url: string): Promise<string | null> {
  const hit = await cache.match(url)
  return hit ? hit.headers.get(SHA_HEADER) : null
}

/** Every file of the runtime and this model kept with the sha256 the pack names now. */
export async function packReady(pack: SpeechPack, model: ModelSize, deps: Pick<DownloadDeps, 'caches'>): Promise<boolean> {
  const files = packFiles(pack, model)
  if (files.length === 0) return false
  const cache = await deps.caches.open(SPEECH_CACHE)
  for (const f of files) if ((await keptSha(cache, f.url)) !== f.sha256) return false
  return true
}

export async function downloadPack(pack: SpeechPack, model: ModelSize, deps: DownloadDeps,
                                   onProgress?: (done: number, total: number) => void): Promise<void> {
  const files = packFiles(pack, model)
  if (files.length === 0) throw new SpeechDownloadRefused('empty', '', `this registry's speech pack has no ${model} model`)
  const digest = deps.digest ?? sha256Hex
  const cache = await deps.caches.open(SPEECH_CACHE)
  const total = files.reduce((n, f) => n + f.bytes, 0)
  let done = 0
  for (const f of files) {
    if ((await keptSha(cache, f.url)) === f.sha256) { done += f.bytes; onProgress?.(done, total); continue }
    const res = await deps.fetch(f.url, { credentials: 'same-origin', cache: 'no-store' })
    if (!res.ok) throw new SpeechDownloadRefused('http', f.name, `${f.name}: the registry answered ${res.status}`)
    const buf = await res.arrayBuffer()
    if (buf.byteLength !== f.bytes) throw new SpeechDownloadRefused('size', f.name, `${f.name}: ${buf.byteLength} bytes, the pack names ${f.bytes}`)
    const sum = await digest(buf)
    if (sum !== f.sha256) {
      await cache.delete(f.url)
      throw new SpeechDownloadRefused('checksum', f.name, `${f.name}: its bytes do not match the pack's sha256, so it is not used`)
    }
    const type = res.headers.get('content-type') || 'application/octet-stream'
    await cache.put(f.url, new Response(buf, { headers: { 'content-type': type, [SHA_HEADER]: sum } }))
    done += f.bytes
    onProgress?.(done, total)
  }
}

/** Forget the downloaded pack (the person's own choice in the options). */
export async function dropPack(deps: Pick<DownloadDeps, 'caches'>): Promise<boolean> {
  return deps.caches.delete(SPEECH_CACHE)
}
