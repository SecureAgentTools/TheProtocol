import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => {
  const c = { get: (...a: any[]) => h.get(...a), post: vi.fn(), put: vi.fn(), delete: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f?: string, p?: any) => (f ?? _k).replace(/\{(\w+)\}/g, (_m, k) => String(p?.[k] ?? '')) }) }))

import ChatPicture from './ChatPicture.vue'

/** V0664 (order gwo_c101e38685cd18581be34c2f, his phone report): a picture shows as a picture. The bytes still arrive only through the
 *  viewer's own authenticated read (no <img src> naming the registry): shown at once for the viewer's own pictures and for the people of
 *  a room, on a press where the card is a stranger's request (defang). */
const props = (over: Record<string, any> = {}) => ({ attachmentId: 'att-1', name: 'shot.jpg', mime: 'image/jpeg', bytes: 583000, ...over })
const mk = (over: Record<string, any> = {}) => mount(ChatPicture, { props: props(over), global: { stubs: { Icon: true } } })

describe('ChatPicture', () => {
  beforeEach(() => {
    h.get.mockReset()
    ;(URL as any).createObjectURL = vi.fn(() => 'blob:pic-1')
    ;(URL as any).revokeObjectURL = vi.fn()
  })
  afterEach(() => { vi.restoreAllMocks() })

  it('reads the picture with the viewer\'s own token and shows it, named for a screen reader', async () => {
    h.get.mockResolvedValue({ data: new Blob(['x'], { type: 'image/jpeg' }) })
    const w = mk()
    await flushPromises()
    expect(h.get).toHaveBeenCalledWith('/chat/attachments/att-1', { responseType: 'blob' })
    const img = w.find('[data-testid=cp-img]')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('blob:pic-1')
    expect(img.attributes('alt')).toBe('shot.jpg')
  })

  it('on a stranger\'s request reads nothing until it is pressed', async () => {
    h.get.mockResolvedValue({ data: new Blob(['x'], { type: 'image/jpeg' }) })
    const w = mk({ auto: false })
    await flushPromises()
    expect(h.get).not.toHaveBeenCalled()
    expect(w.find('[data-testid=cp-img]').exists()).toBe(false)
    await w.find('[data-testid=cp-show]').trigger('click')
    await flushPromises()
    expect(h.get).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid=cp-img]').exists()).toBe(true)
  })

  it('a press on the picture makes it larger and a second press gives it back', async () => {
    h.get.mockResolvedValue({ data: new Blob(['x'], { type: 'image/jpeg' }) })
    const w = mk()
    await flushPromises()
    expect(w.find('[data-testid=cp-root]').classes()).not.toContain('open')
    await w.find('[data-testid=cp-img]').trigger('click')
    expect(w.find('[data-testid=cp-root]').classes()).toContain('open')
    await w.find('[data-testid=cp-img]').trigger('click')
    expect(w.find('[data-testid=cp-root]').classes()).not.toContain('open')
  })

  it('says a removed file is removed, and any other failure as a failure that can be tried again', async () => {
    h.get.mockRejectedValueOnce({ response: { status: 410 } })
    const w = mk()
    await flushPromises()
    expect(w.find('[data-testid=cp-gone]').exists()).toBe(true)
    h.get.mockRejectedValueOnce({ response: { status: 500 } })
    const w2 = mk()
    await flushPromises()
    expect(w2.find('[data-testid=cp-retry]').exists()).toBe(true)
    h.get.mockResolvedValue({ data: new Blob(['x'], { type: 'image/jpeg' }) })
    await w2.find('[data-testid=cp-retry]').trigger('click')
    await flushPromises()
    expect(w2.find('[data-testid=cp-img]').exists()).toBe(true)
  })

  it('gives the memory back when it goes away', async () => {
    h.get.mockResolvedValue({ data: new Blob(['x'], { type: 'image/jpeg' }) })
    const w = mk()
    await flushPromises()
    w.unmount()
    expect((URL as any).revokeObjectURL).toHaveBeenCalledWith('blob:pic-1')
  })

  it('names the file and its size while it loads', () => {
    h.get.mockReturnValue(new Promise(() => {}))
    const w = mk()
    expect(w.text()).toContain('shot.jpg')
  })
})

// V0674 74-AT: on a copy of a room that keeps its files on its host, the copy answers 409 with the room's own sentence and never asks the host
describe('ChatPicture on a copy of a room that keeps its files on its host', () => {
  beforeEach(() => {
    h.get.mockReset()
    ;(URL as any).createObjectURL = vi.fn(() => 'blob:pic-1')
  })

  it('says so instead of "could not be read", and offers no retry', async () => {
    h.get.mockRejectedValue({ response: { status: 409, data: { detail: 'this room keeps its files on its host: they are not copied to other registries' } } })
    const w = mount(ChatPicture, { props: { attachmentId: 'att-1', name: 'shot.jpg', mime: 'image/jpeg', bytes: 10 }, global: { stubs: { Icon: true } } })
    await flushPromises()
    expect(w.get('[data-testid=cp-on-host]').text()).toContain('keeps its files on its host')
    expect(w.find('[data-testid=cp-retry]').exists()).toBe(false)
  })
})

// V0686 86-IM (the Maintainer, the work room, 2026-12-14 10:44Z): "Open image in new tab" on a chat picture opened a blob: address that
// downloaded a file with no extension. The registry sends every file as application/octet-stream, as a download, on purpose, so the
// blob is typed as the picture it is (the declared type is a picture type AND the first bytes agree) and the download keeps its name.
describe('ChatPicture: the blob it shows is the picture, and its download keeps the name (86-IM)', () => {
  const ascii = (s: string) => Array.from(s, (c) => c.charCodeAt(0))
  const tail = Array.from({ length: 20 }, (_, i) => i)
  const BYTES: Record<string, number[]> = {
    'image/png': [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, ...tail],
    'image/jpeg': [0xff, 0xd8, 0xff, 0xe0, ...tail],
    'image/gif': [...ascii('GIF89a'), ...tail],
    'image/webp': [...ascii('RIFF'), 9, 9, 9, 9, ...ascii('WEBP'), ...tail],
  }
  // what the registry really sends: octet-stream, whatever the file is
  const served = (b: number[]) => ({ data: new Blob([Uint8Array.from(b)], { type: 'application/octet-stream' }) })
  const made = () => (URL as any).createObjectURL.mock.calls.map((c: any[]) => c[0] as Blob)
  beforeEach(() => {
    h.get.mockReset()
    ;(URL as any).createObjectURL = vi.fn(() => 'blob:pic-1')
    ;(URL as any).revokeObjectURL = vi.fn()
  })

  it.each(Object.keys(BYTES))('%s: the address is made from a blob of the picture\'s own type', async (mime) => {
    h.get.mockResolvedValue(served(BYTES[mime]))
    const w = mk({ mime, name: 'shot.bin' })
    await flushPromises()
    expect(made()).toHaveLength(1)
    expect(made()[0].type).toBe(mime)
    expect(made()[0].size).toBe(BYTES[mime].length)
    expect(w.find('[data-testid=cp-img]').attributes('src')).toBe('blob:pic-1')
  })

  it('a declared png whose bytes are a jpeg keeps the octet-stream type', async () => {
    h.get.mockResolvedValue(served(BYTES['image/jpeg']))
    mk({ mime: 'image/png' })
    await flushPromises()
    expect(made()).toHaveLength(1)
    expect(made()[0].type).toBe('application/octet-stream')
  })

  it('a declared png whose bytes are text keeps the octet-stream type', async () => {
    h.get.mockResolvedValue(served(ascii('not a picture at all, just words')))
    mk({ mime: 'image/png' })
    await flushPromises()
    expect(made()[0].type).toBe('application/octet-stream')
  })

  it('SVG never gets an image type', async () => {
    h.get.mockResolvedValue(served(ascii('<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>')))
    mk({ mime: 'image/svg+xml', name: 'logo.svg' })
    await flushPromises()
    expect(made()[0].type).toBe('application/octet-stream')
    expect(made()[0].type).not.toMatch(/^image\//)
  })

  it('the download is a link to the same address, with the file\'s name and extension', async () => {
    h.get.mockResolvedValue(served(BYTES['image/png']))
    const w = mk({ mime: 'image/png', name: 'Quarterly chart (final).png' })
    await flushPromises()
    const a = w.find('[data-testid=cp-download]')
    expect(a.exists()).toBe(true)
    expect(a.element.tagName).toBe('A')
    expect(a.attributes('href')).toBe('blob:pic-1')
    expect(a.attributes('download')).toBe('Quarterly chart (final).png')
    expect(a.text()).toContain('Quarterly chart (final).png')
  })

  it('offers no download before there is a picture, nor for a stranger\'s request until it is pressed', async () => {
    h.get.mockReturnValue(new Promise(() => {}))
    expect(mk().find('[data-testid=cp-download]').exists()).toBe(false)
    h.get.mockReset()
    h.get.mockResolvedValue(served(BYTES['image/png']))
    const w = mk({ auto: false })
    await flushPromises()
    expect(w.find('[data-testid=cp-download]').exists()).toBe(false)
    await w.find('[data-testid=cp-show]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid=cp-download]').exists()).toBe(true)
  })

  it('the address is still given back when the picture goes away', async () => {
    h.get.mockResolvedValue(served(BYTES['image/png']))
    const w = mk()
    await flushPromises()
    w.unmount()
    expect((URL as any).revokeObjectURL).toHaveBeenCalledTimes(1)
    expect((URL as any).revokeObjectURL).toHaveBeenCalledWith('blob:pic-1')
  })

  it('a picture that goes away while its bytes are being read leaves no address behind', async () => {
    let release: (v: unknown) => void = () => {}
    h.get.mockReturnValue(new Promise((res) => { release = res }))
    const w = mk()
    await flushPromises()
    w.unmount()
    release(served(BYTES['image/png']))
    await flushPromises()
    expect((URL as any).createObjectURL).not.toHaveBeenCalled()
  })
})
