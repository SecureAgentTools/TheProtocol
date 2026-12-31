import { describe, it, expect, vi, afterEach } from 'vitest'
import { chatApi } from './chat'

/** V0662 (OurChat lane): the console can upload a file to a thread. BASE (f569f6a6e): `call()` stamped a JSON content type
 *  and stringified every body, and there was no upload method, so a document could not leave the composer. A multipart
 *  body must go out as the FormData it is, with NO content type of ours: the boundary lives in the browser's header. */
afterEach(() => { vi.unstubAllGlobals() })

interface Seen { url: string; init: any }
function capture(answer: any = { id: 'att_1', card: { type: 'media' } }) {
  const seen: Seen[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: any) => {
    seen.push({ url, init })
    return { ok: true, status: 201, json: async () => answer }
  }))
  return seen
}

describe('chatApi.uploadAttachment', () => {
  it('posts the file as multipart to the thread\'s attachments, with the token and no content type of its own', async () => {
    const seen = capture()
    const file = new File(['# Plan'], 'message-20261113-143055.md', { type: 'text/markdown' })
    const r = await chatApi.uploadAttachment('tok', 'conv-1', file)
    expect(seen).toHaveLength(1)
    expect(seen[0].url).toBe('/api/v1/chat/conversations/conv-1/attachments')
    expect(seen[0].init.method).toBe('POST')
    expect(seen[0].init.headers.Authorization).toBe('Bearer tok')
    expect('Content-Type' in seen[0].init.headers).toBe(false)
    expect(seen[0].init.body).toBeInstanceOf(FormData)
    const sent = seen[0].init.body.get('file') as File
    expect(sent.name).toBe('message-20261113-143055.md')
    expect(await sent.text()).toBe('# Plan')
    expect(r.id).toBe('att_1')
    expect(r.card).toEqual({ type: 'media' })
  })

  it('names the file when the caller does, whatever the blob was called', async () => {
    const seen = capture()
    await chatApi.uploadAttachment('tok', 'c', new Blob(['x'], { type: 'text/plain' }), 'notes.txt')
    expect((seen[0].init.body.get('file') as File).name).toBe('notes.txt')
  })

  it('a refusal reaches the caller with the registry\'s own words and its status', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: false, status: 413, headers: { get: () => null },
      json: async () => ({ detail: 'files are limited to 5 MB' }),
    })))
    await expect(chatApi.uploadAttachment('tok', 'c', new Blob(['x']), 'big.md'))
      .rejects.toMatchObject({ status: 413, detail: 'files are limited to 5 MB' })
  })
})

describe('the JSON calls are unchanged', () => {
  it('a message still goes out as stringified JSON with a JSON content type', async () => {
    const seen = capture({ message: { seq: 1 } })
    await chatApi.postMessage('tok', 'conv-1', { kind: 'text', body: 'hi', client_ref: 'ref-12345678' })
    expect(seen[0].init.headers['Content-Type']).toBe('application/json')
    expect(typeof seen[0].init.body).toBe('string')
    expect(JSON.parse(seen[0].init.body)).toEqual({ kind: 'text', body: 'hi', client_ref: 'ref-12345678' })
  })

  it('a bodiless call sends no body and no content type', async () => {
    const seen = capture({ messages: [] })
    await chatApi.getMessages('tok', 'conv-1')
    expect(seen[0].init.body).toBeUndefined()
    expect('Content-Type' in seen[0].init.headers).toBe(false)
  })
})

/** V0691 91-CO (C6): with a watch the upload goes by XMLHttpRequest, so it can say how far it is and be stopped. */
class Xhr {
  static last: Xhr
  method = ''; url = ''; headers: Record<string, string> = {}; body: unknown = null; status = 0; responseText = ''
  upload: { onprogress: ((e: any) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  ontimeout: (() => void) | null = null
  onabort: (() => void) | null = null
  constructor() { Xhr.last = this }
  open(method: string, url: string) { this.method = method; this.url = url }
  setRequestHeader(k: string, v: string) { this.headers[k] = v }
  getResponseHeader() { return null }
  send(body: unknown) { this.body = body }
  abort() { this.onabort?.() }
  answer(status: number, data: unknown) { this.status = status; this.responseText = JSON.stringify(data); this.onload?.() }
}

describe('chatApi.uploadAttachment with a watch', () => {
  const file = () => new File(['# Plan'], 'plan.md', { type: 'text/markdown' })
  function watched() {
    vi.stubGlobal('XMLHttpRequest', Xhr)
    const shares: number[] = []
    const stop = new AbortController()
    const up = chatApi.uploadAttachment('tok', 'conv-1', file(), undefined, { onProgress: (s) => shares.push(s), signal: stop.signal })
    return { up, shares, stop }
  }

  it('posts the same multipart, says how far it is, and answers the registry\'s body', async () => {
    const { up, shares } = watched()
    expect([Xhr.last.method, Xhr.last.url]).toEqual(['POST', '/api/v1/chat/conversations/conv-1/attachments'])
    expect(Xhr.last.headers).toEqual({ Authorization: 'Bearer tok' })
    expect((Xhr.last.body as FormData).get('file')).toBeInstanceOf(File)
    Xhr.last.upload.onprogress!({ lengthComputable: true, loaded: 25, total: 100 })
    Xhr.last.upload.onprogress!({ lengthComputable: false, loaded: 99, total: 0 })
    Xhr.last.answer(201, { attachment_id: 'att_1' })
    expect(await up).toEqual({ attachment_id: 'att_1' })
    expect(shares).toEqual([0.25])
  })

  it('refuses as the other calls do; a lost connection has no status', async () => {
    const a = watched()
    Xhr.last.answer(413, { detail: 'files are limited to 5 MB' })
    await expect(a.up).rejects.toMatchObject({ status: 413, detail: 'files are limited to 5 MB' })
    const b = watched()
    Xhr.last.onerror!()
    const lost = await b.up.catch((e: any) => e)
    expect(lost.status).toBeUndefined()
    expect(lost.stopped).toBeUndefined()
  })

  it('is stopped, and says so', async () => {
    const { up, stop } = watched()
    stop.abort()
    await expect(up).rejects.toMatchObject({ stopped: true })
  })
})
