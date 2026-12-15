/**
 * A picture in a thread opens in a new tab as a picture, and its download keeps the file's name (§FESUITE V0686 86-IM; the
 * Maintainer in the work room, 2026-12-14 10:44Z: right-click on a picture in a chat, "Open image in new tab", opened a
 * blob: address that downloaded a file with no extension instead of showing the picture).
 * Between two throwaway developers, B sending a real PNG and A reading, on the desktop, each read on screen:
 *   - the new tab on the picture's own address is a picture document (image/png, a width, no file saved), which is what
 *     "Open image in new tab" does; Playwright cannot drive the browser's native menu, so the tab is opened on the same address
 *   - the link under the picture is a download that carries the file's own name and extension
 * The registry sends every chat file as application/octet-stream, as a download, on purpose; the console types the blob.
 * B shares through the registry's own rail, as the sessions' chat_link does (POST .../attachments, then the media card it
 * returns posted as a message).
 * NOT MEASURED where the deployed console predates V0685 (the release that carries the fix).
 */
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import zlib from 'node:zlib'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { registerDeveloper, seedSession } from '../support/accounts'
import { DIST_DIR, OUT_DIR, PREFIX, TARGET_RELEASE } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'

/** The release that carries the fix: a deployed console older than this reads NOT MEASURED, a local build is always measured. */
const PICTURE_TYPE_RELEASE = 685
const STEPS = ['open-image-in-new-tab-shows-the-picture', 'the-download-keeps-the-files-name']
const FILE = 'sunrise over the quay (final).png'

function crc32(buf: Buffer): number {
  let crc = ~0
  for (const b of buf) { crc ^= b; for (let k = 0; k < 8; k++) crc = (crc >>> 1) ^ (0xedb88320 & -(crc & 1)) }
  return ~crc >>> 0
}
function chunk(type: string, data: Buffer): Buffer {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length)
  const body = Buffer.concat([Buffer.from(type, 'ascii'), data])
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(body))
  return Buffer.concat([len, body, crc])
}
/** A real, decodable w x h 8-bit RGB PNG: a gradient, so the shot shows something. */
function pngBytes(w: number, h: number): Buffer {
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2
  const stride = w * 3 + 1
  const raw = Buffer.alloc(stride * h)
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const o = y * stride + 1 + x * 3
    raw[o] = Math.round(255 * x / w); raw[o + 1] = Math.round(180 * y / h); raw[o + 2] = 200 - Math.round(120 * x / w)
  }
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))])
}

test('chat_picture_opens_in_a_new_tab_as_a_picture', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const tier = 'ui:developer'
  if (!DIST_DIR && TARGET_RELEASE > 0 && TARGET_RELEASE < PICTURE_TYPE_RELEASE) {
    for (const s of STEPS) {
      await steps.run(s, tier, async () => new NotMeasuredHere(`a picture's own type and its named download (order 86-IM) are not on this console (release V${TARGET_RELEASE}): before it the new tab saved a file`))
    }
    return
  }
  const devA = await registerDeveloper(api, 'pica')
  const devB = await registerDeveloper(api, 'picb')
  const aId = Number(await developerId(api, devA))
  const ref = () => `fes-pic-${crypto.randomBytes(6).toString('hex')}`
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: devB.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: aId },
            first_message: { kind: 'text', body: `${PREFIX}: B starts the thread`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`B's thread to A was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: devA.token, body: {} })
  if (accepted.status >= 300) throw new Error(`A's accept answered ${accepted.status}`)
  const picture = pngBytes(240, 160)
  const up = await api.ctx.fetch(`/api/v1/chat/conversations/${conv}/attachments`, {
    method: 'POST', headers: { authorization: `Bearer ${devB.token}` }, failOnStatusCode: false, maxRedirects: 0,
    multipart: { file: { name: FILE, mimeType: 'image/png', buffer: picture } },
  })
  let upBody: any = null
  try { upBody = await up.json() } catch { /* not JSON: the status says why */ }
  if (up.status() >= 300 || !upBody?.card) throw new Error(`B's upload of the picture answered ${up.status()}`)
  const sent = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, {
    token: devB.token, body: { kind: 'card', card: upBody.card, client_ref: ref() },
  })
  const seq = Number(sent.body?.message?.seq)
  if (sent.status >= 300 || !seq) throw new Error(`B's card for the picture was refused (${sent.status})`)

  await seedSession(context, devA.token)
  await openRoute(page, `/ourchat/${conv}`)
  const row = page.locator(`[data-testid="ost-msg-${seq}"]`)
  const img = row.locator('[data-testid="cp-img"]')
  await expect(img, 'the thread draws the picture').toBeVisible({ timeout: 30_000 })
  await settle(page)
  await expect.poll(() => img.evaluate((el: HTMLImageElement) => (el.complete ? el.naturalWidth : 0)), { message: 'the picture decoded' }).toBe(240)

  const saved: string[] = []
  context.on('page', (p) => { p.on('download', (d) => { saved.push(d.suggestedFilename()) }) })

  await steps.check(STEPS[0], tier, async () => {
    const src = String(await img.getAttribute('src'))
    expect(src, 'the picture is shown from a local address').toMatch(/^blob:/)
    const opened = context.waitForEvent('page', { timeout: 20_000 })
    await page.evaluate((u) => { window.open(u, '_blank', 'noopener') }, src)
    const tab = await opened
    let shown: { type: string; width: number; href: string } | null = null
    try {
      await tab.waitForLoadState('load', { timeout: 20_000 })
      shown = await tab.evaluate(() => ({ type: document.contentType, width: (document.images[0] as HTMLImageElement | undefined)?.naturalWidth || 0, href: location.href }))
      const dir = path.join(OUT_DIR, 'picture-new-tab')
      fs.mkdirSync(dir, { recursive: true })
      await tab.screenshot({ path: path.join(dir, 'open-image-in-new-tab.png') })
    } catch { /* the tab closed: the browser took the address as a file to save */ }
    await tab.close().catch(() => undefined)
    expect(shown, `the new tab did not show the picture (the browser saved ${saved.length ? saved.join(', ') : 'a file'} instead)`).not.toBeNull()
    expect(shown!.type, 'the new tab is a picture document').toBe('image/png')
    expect(shown!.width, 'the picture has its width').toBe(240)
    expect(saved, 'opening it in a new tab saved no file').toEqual([])
    return `desktop: the new tab on the picture's address is image/png, ${shown!.width} px wide, nothing saved`
  })

  await steps.check(STEPS[1], tier, async () => {
    const link = row.locator('[data-testid="cp-download"]')
    await expect(link, 'a download link under the picture').toBeVisible()
    await expect(link, 'the link carries the file\'s own name').toHaveAttribute('download', FILE)
    const [file] = await Promise.all([page.waitForEvent('download', { timeout: 20_000 }), link.click()])
    expect(file.suggestedFilename(), 'the saved file keeps its name and extension').toBe(FILE)
    return `desktop: the link downloaded "${file.suggestedFilename()}"`
  })
  steps.assertChecks()
})
