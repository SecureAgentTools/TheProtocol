// V0677 77-M1: the speech pack downloads on one press that names its size, every file checked against its sha256 before
// it is kept; a changed byte is refused before anything loads, and a kept file is never fetched again.
import { describe, it, expect, vi } from 'vitest'
import { downloadPack, packReady, SpeechDownloadRefused, SPEECH_CACHE, sha256Hex } from './modelDownload'
import { parseSpeechPack } from './speechPack'

async function hex(buf: ArrayBuffer) { return sha256Hex(buf) }

function bytes(s: string) { return new TextEncoder().encode(s).buffer as ArrayBuffer }

async function packOf(files: Record<string, string>) {
  const runtime = { path: '/speech/runtime/', entry: 'transformers.min.js', files: [] as any[] }
  const tiny = { id: 'whisper-tiny', path: '/speech/models/whisper-tiny/', files: [] as any[] }
  for (const [url, body] of Object.entries(files)) {
    const part = url.startsWith('/speech/runtime/') ? runtime : tiny
    part.files.push({ name: url.slice(part.path.length), sha256: await hex(bytes(body)), bytes: bytes(body).byteLength })
  }
  return parseSpeechPack({ mode: 'device', runtime, models: { tiny }, frame: { available: false, registry_name: null } })
}

function fakeCaches() {
  const stores = new Map<string, Map<string, Response>>()
  return {
    stores,
    async open(name: string) {
      if (!stores.has(name)) stores.set(name, new Map())
      const m = stores.get(name)!
      return {
        async match(url: string) { const r = m.get(url); return r ? r.clone() : undefined },
        async put(url: string, res: Response) { m.set(url, res) },
        async delete(url: string) { return m.delete(url) },
      }
    },
    async delete(name: string) { return stores.delete(name) },
  } as unknown as CacheStorage & { stores: Map<string, Map<string, Response>> }
}

const FILES = { '/speech/runtime/transformers.min.js': 'export const pipeline = 1', '/speech/models/whisper-tiny/config.json': '{"a":1}' }

describe('the speech pack download', () => {
  it('fetches each file from this origin, checks it and keeps it, reporting progress against the size it named', async () => {
    const pack = await packOf(FILES)
    const caches = fakeCaches()
    const fetch = vi.fn(async (url: string) => new Response((FILES as any)[url]))
    const seen: Array<[number, number]> = []
    await downloadPack(pack, 'tiny', { fetch: fetch as any, caches, digest: hex }, (d, t) => seen.push([d, t]))
    expect(fetch.mock.calls.map(c => c[0])).toEqual(Object.keys(FILES))
    expect(fetch.mock.calls.every(c => ((c as unknown[])[1] as any).credentials === 'same-origin')).toBe(true)
    const total = Object.values(FILES).reduce((n, s) => n + bytes(s).byteLength, 0)
    expect(seen[seen.length - 1]).toEqual([total, total])
    expect(caches.stores.get(SPEECH_CACHE)!.size).toBe(2)
    expect(await packReady(pack, 'tiny', { caches })).toBe(true)
  })

  it('refuses a file whose bytes changed, keeps nothing of it, and the pack is not ready', async () => {
    const pack = await packOf(FILES)
    const caches = fakeCaches()
    const fetch = vi.fn(async (url: string) => new Response(url.endsWith('config.json') ? '{"a":2}' : (FILES as any)[url]))
    await expect(downloadPack(pack, 'tiny', { fetch: fetch as any, caches, digest: hex })).rejects.toMatchObject({ code: 'checksum' })
    expect(caches.stores.get(SPEECH_CACHE)!.has('/speech/models/whisper-tiny/config.json')).toBe(false)
    expect(await packReady(pack, 'tiny', { caches })).toBe(false)
  })

  it('refuses a file of another size and an answer that is not 200', async () => {
    const pack = await packOf(FILES)
    const short = vi.fn(async () => new Response('x'))
    await expect(downloadPack(pack, 'tiny', { fetch: short as any, caches: fakeCaches(), digest: hex })).rejects.toBeInstanceOf(SpeechDownloadRefused)
    const missing = vi.fn(async () => new Response('', { status: 404 }))
    await expect(downloadPack(pack, 'tiny', { fetch: missing as any, caches: fakeCaches(), digest: hex })).rejects.toMatchObject({ code: 'http' })
  })

  it('never fetches a file it already keeps with the same sha256', async () => {
    const pack = await packOf(FILES)
    const caches = fakeCaches()
    const fetch = vi.fn(async (url: string) => new Response((FILES as any)[url]))
    await downloadPack(pack, 'tiny', { fetch: fetch as any, caches, digest: hex })
    fetch.mockClear()
    await downloadPack(pack, 'tiny', { fetch: fetch as any, caches, digest: hex })
    expect(fetch).not.toHaveBeenCalled()
  })

  it('reads a kept file as not ready once the pack names a new sha256 for it', async () => {
    const pack = await packOf(FILES)
    const caches = fakeCaches()
    await downloadPack(pack, 'tiny', { fetch: (async (url: string) => new Response((FILES as any)[url])) as any, caches, digest: hex })
    const newer = await packOf({ ...FILES, '/speech/models/whisper-tiny/config.json': '{"a":3}' })
    expect(await packReady(newer, 'tiny', { caches })).toBe(false)
  })
})
