// V0686 86-IM: a chat picture opened in a new tab shows the picture.
//
// The registry sends every chat file as application/octet-stream, as a download, on purpose (routers/chat.py, the attachment read:
// nosniff, a sandboxing CSP, never inline). ChatPicture turns that body into a local blob, and a blob made from it carries the same
// type, so "Open image in new tab" on the picture saved a file with no extension instead of showing it. The fix is here and only
// here: the blob is given the picture's own type when, and only when, the picture's declared type is one of the four the chat
// accepts (attachmentGroups.isPictureMime: png, jpeg, webp, gif; SVG never, it carries script) AND the first bytes are that type's.
// A file whose bytes are not what it says (a declared png that is not a png) keeps the type the server gave it. The server's
// headers do not change.
// Pure: no Vue, no fetch.
import { isPictureMime } from '@/services/chat/attachmentGroups'

const ascii = (s: string): number[] => Array.from(s, (c) => c.charCodeAt(0))
const PNG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]
const JPEG = [0xff, 0xd8, 0xff]
const GIF87 = ascii('GIF87a')
const GIF89 = ascii('GIF89a')
const RIFF = ascii('RIFF')
const WEBP = ascii('WEBP')
const HEAD_BYTES = 12

/** The picture type the first bytes say, or null when they say none of the four. */
export function sniffPictureMime(b: Uint8Array): string | null {
  const at = (i: number, sig: number[]): boolean => sig.every((v, k) => b[i + k] === v)
  if (at(0, PNG)) return 'image/png'
  if (at(0, JPEG)) return 'image/jpeg'
  if (at(0, GIF87) || at(0, GIF89)) return 'image/gif'
  if (at(0, RIFF) && at(8, WEBP)) return 'image/webp'
  return null
}

async function head(blob: Blob): Promise<Uint8Array> {
  const part = blob.slice(0, HEAD_BYTES)
  if (typeof part.arrayBuffer === 'function') return new Uint8Array(await part.arrayBuffer())
  return await new Promise<Uint8Array>((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(new Uint8Array(r.result as ArrayBuffer))
    r.onerror = () => reject(r.error)
    r.readAsArrayBuffer(part)
  })
}

/** The blob to show: typed as the picture it is when its declared type is a picture type and its first bytes agree, else the very
 *  blob it was given (anything else stays as it was; an unreadable head is "else"). */
export async function pictureBlob(data: Blob, declared: string | null | undefined): Promise<Blob> {
  if (!isPictureMime(declared)) return data
  const want = String(declared).toLowerCase()
  let found: string | null
  try { found = sniffPictureMime(await head(data)) } catch { return data }
  return found === want ? new Blob([data], { type: want }) : data
}
