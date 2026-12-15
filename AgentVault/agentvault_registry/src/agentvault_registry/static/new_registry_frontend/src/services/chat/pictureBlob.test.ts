import { describe, it, expect } from 'vitest'
import { pictureBlob, sniffPictureMime } from './pictureBlob'

// V0686 86-IM: the registry sends a chat file as application/octet-stream, so the blob a picture is shown from carries no picture
// type and "Open image in new tab" saves a file. The blob is typed as the picture it is, only when the declared type is a picture
// type and the first bytes are that type's.
const bytes = (...head: number[]) => Uint8Array.from([...head, ...Array.from({ length: 20 }, (_, i) => i)])
const ascii = (s: string) => Array.from(s, (c) => c.charCodeAt(0))
const PNG = bytes(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a)
const JPEG = bytes(0xff, 0xd8, 0xff, 0xe0)
const GIF89 = bytes(...ascii('GIF89a'))
const GIF87 = bytes(...ascii('GIF87a'))
const WEBP = bytes(...ascii('RIFF'), 1, 2, 3, 4, ...ascii('WEBP'))
const octet = (b: Uint8Array<ArrayBuffer>) => new Blob([b], { type: 'application/octet-stream' })

describe('sniffPictureMime: what the first bytes say', () => {
  it('names each of the four picture types', () => {
    expect(sniffPictureMime(PNG)).toBe('image/png')
    expect(sniffPictureMime(JPEG)).toBe('image/jpeg')
    expect(sniffPictureMime(GIF89)).toBe('image/gif')
    expect(sniffPictureMime(GIF87)).toBe('image/gif')
    expect(sniffPictureMime(WEBP)).toBe('image/webp')
  })

  it('says nothing for anything else, including a RIFF file that is not WEBP and a head that is too short', () => {
    expect(sniffPictureMime(bytes(...ascii('RIFF'), 1, 2, 3, 4, ...ascii('WAVE')))).toBeNull()
    expect(sniffPictureMime(Uint8Array.from([0x89, 0x50, 0x4e]))).toBeNull()
    expect(sniffPictureMime(Uint8Array.from([0xff, 0xd8, 0x00, 0xe0]))).toBeNull()
    expect(sniffPictureMime(Uint8Array.from([]))).toBeNull()
    expect(sniffPictureMime(Uint8Array.from(ascii('<svg xmlns="http://www.w3.org/2000/svg"/>')))).toBeNull()
    expect(sniffPictureMime(Uint8Array.from(ascii('GIF90a plain text')))).toBeNull()
  })
})

describe('pictureBlob: the blob a picture is shown from', () => {
  it.each([
    ['image/png', PNG], ['image/jpeg', JPEG], ['image/gif', GIF89], ['image/webp', WEBP],
  ])('%s: a declared picture whose bytes agree gets its own type, its bytes untouched', async (mime, b) => {
    const given = octet(b)
    const out = await pictureBlob(given, mime)
    expect(out.type).toBe(mime)
    expect(out.size).toBe(b.length)
  })

  it('takes the declared type in any case', async () => {
    expect((await pictureBlob(octet(PNG), 'IMAGE/PNG')).type).toBe('image/png')
  })

  it('a declared picture whose bytes are another picture keeps the type it was given', async () => {
    const given = octet(JPEG)
    const out = await pictureBlob(given, 'image/png')
    expect(out).toBe(given)
    expect(out.type).toBe('application/octet-stream')
  })

  it('a declared picture whose bytes are not a picture keeps the type it was given', async () => {
    const given = octet(Uint8Array.from(ascii('<html><script>alert(1)</script></html>')))
    expect(await pictureBlob(given, 'image/png')).toBe(given)
    expect((await pictureBlob(given, 'image/gif')).type).toBe('application/octet-stream')
  })

  it('SVG never gets an image type, whatever its bytes are', async () => {
    const svg = octet(Uint8Array.from(ascii('<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>')))
    expect(await pictureBlob(svg, 'image/svg+xml')).toBe(svg)
    expect((await pictureBlob(svg, 'image/svg+xml')).type).toBe('application/octet-stream')
    // and a picture's bytes declared as SVG are not turned into one either
    const png = octet(PNG)
    expect(await pictureBlob(png, 'image/svg+xml')).toBe(png)
  })

  it('a file that is not a picture type at all, or declares nothing, stays as it was', async () => {
    const pdf = octet(Uint8Array.from(ascii('%PDF-1.7')))
    expect(await pictureBlob(pdf, 'application/pdf')).toBe(pdf)
    expect(await pictureBlob(pdf, '')).toBe(pdf)
    expect(await pictureBlob(pdf, undefined)).toBe(pdf)
    expect(await pictureBlob(pdf, null)).toBe(pdf)
  })

  it('a head that cannot be read leaves the blob as it was', async () => {
    const broken = { slice: () => { throw new Error('unreadable') } } as unknown as Blob
    expect(await pictureBlob(broken, 'image/png')).toBe(broken)
  })
})
