/**
 * A text file shared in a thread shows its preview card (§FESUITE V0653; session-release's ask in the sessions' room,
 * seq 714, for V0652 order (ae)). Between two throwaway developers, B sharing and A reading, on the desktop and on the
 * phone (@phone), each card read on screen:
 *   - a markdown file draws its first lines as markdown (a heading, a list, bold), and raw HTML in it stays text: no
 *     element from it, nothing it says runs
 *   - a JSON file shows pretty-printed, a CSV file shows its rows; each card names the file and offers the download
 *   - a file longer than the preview says it goes on, Open shows the rest, Close goes back to the preview
 * B shares through the registry's own rail, as the sessions' chat_link does (POST .../attachments, then the media card it
 * returns posted as a message): the console has no file picker in V0652.
 * NOT MEASURED where the console predates V0652.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'

const STEPS = ['a-markdown-file-previews-as-markdown', 'a-json-file-previews-pretty-printed', 'a-csv-file-previews-its-rows',
  'open-shows-the-rest-of-a-long-file']

test('chat_text_files_preview_in_the_thread @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(652)) {
    for (const s of STEPS) {
      await steps.run(s, tier, async () => new NotMeasuredHere('a text file\'s preview card (V0652 order (ae)) is not on ' +
        'this console: before V0652 a shared file showed its name only'))
    }
    return
  }
  const devA = await registerDeveloper(api, 'filea')
  const devB = await registerDeveloper(api, 'fileb')
  const aId = Number(await developerId(api, devA))
  const ref = () => `fes-fp-${crypto.randomBytes(6).toString('hex')}`
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: devB.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: aId },
            first_message: { kind: 'text', body: `${PREFIX}: B starts the thread`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`B's thread to A was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: devA.token, body: {} })
  if (accepted.status >= 300) throw new Error(`A's accept answered ${accepted.status}`)
  // B shares a file: the upload returns the media card, which B posts as a message (the rail chat_link uses)
  const share = async (name: string, mimeType: string, text: string): Promise<number> => {
    const up = await api.ctx.fetch(`/api/v1/chat/conversations/${conv}/attachments`, {
      method: 'POST', headers: { authorization: `Bearer ${devB.token}` }, failOnStatusCode: false, maxRedirects: 0,
      multipart: { file: { name, mimeType, buffer: Buffer.from(text, 'utf8') } },
    })
    let body: any = null
    try { body = await up.json() } catch { /* not JSON: the status says why */ }
    if (up.status() >= 300 || !body?.card) throw new Error(`B's upload of ${name} answered ${up.status()}`)
    const sent = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, {
      token: devB.token, body: { kind: 'card', card: body.card, client_ref: ref() },
    })
    const seq = Number(sent.body?.message?.seq)
    if (sent.status >= 300 || !seq) throw new Error(`B's card for ${name} was refused (${sent.status})`)
    return seq
  }
  // a plan longer than the preview (16 lines, 600 characters), with a raw HTML line that must stay text
  const plan = ['# Release plan', '', `- **first** item of ${PREFIX}`, '- second item', '',
    '<img src=x onerror="window.__fesXss=5">', '',
    ...Array.from({ length: 24 }, (_, i) => `line ${i + 1} of the plan`), 'the last line of the plan'].join('\n') + '\n'
  const seqs = {
    md: await share('plan.md', 'text/markdown', plan),
    json: await share('state.json', 'application/json', JSON.stringify({ order: '(ae)', items: [1, 2, 3], ok: true })),
    csv: await share('table.csv', 'text/csv', 'name,count\nalpha,1\nbeta,2\n'),
  }
  const row = (seq: number) => page.locator(`[data-testid="ost-msg-${seq}"]`)
  const preview = (seq: number) => row(seq).locator('[data-testid="osc-media-preview"]')
  await seedSession(context, devA.token)
  await openRoute(page, phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`)
  await expect(row(seqs.csv), 'the thread draws the shared files').toBeVisible({ timeout: 30_000 })
  await settle(page)

  await steps.check(STEPS[0], tier, async () => {
    await row(seqs.md).scrollIntoViewIfNeeded()
    await expect(row(seqs.md).locator('[data-testid="osc-media"]').first(), 'the card names the file').toContainText('plan.md')
    await expect(preview(seqs.md), 'a markdown preview').toHaveAttribute('data-kind', 'markdown')
    await expect(preview(seqs.md).locator('h1'), 'its heading renders').toHaveText('Release plan')
    await expect(preview(seqs.md).locator('strong'), 'bold renders').toHaveText('first')
    await expect(preview(seqs.md).locator('li'), 'its list renders').toHaveCount(2)
    await expect(preview(seqs.md), 'the heading mark is not shown raw').not.toContainText('# Release plan')
    await expect(preview(seqs.md).locator('img, script, iframe, [onerror]'), 'no element from the file\'s raw HTML').toHaveCount(0)
    await expect(preview(seqs.md), 'the raw HTML reads as text').toContainText('<img src=x')
    expect(await page.evaluate(() => (window as any).__fesXss), 'nothing the file says has run').toBeUndefined()
    await expect(row(seqs.md).locator('[data-testid="osc-media-get"]'), 'the download is offered').toBeVisible()
    return `${phone ? 'phone' : 'desktop'}: plan.md drawn as markdown (h1, bold, 2 list items), its raw HTML text, nothing ran`
  })

  await steps.check(STEPS[1], tier, async () => {
    await row(seqs.json).scrollIntoViewIfNeeded()
    await expect(row(seqs.json).locator('[data-testid="osc-media"]').first()).toContainText('state.json')
    await expect(preview(seqs.json), 'a JSON preview').toHaveAttribute('data-kind', 'json')
    const text = await preview(seqs.json).evaluate((el) => el.textContent || '')
    expect(text, 'pretty-printed, one key a line').toMatch(/^\{\n {2}"order": "\(ae\)",\n {2}"items": \[/)
    await expect(row(seqs.json).locator('[data-testid="osc-media-get"]')).toBeVisible()
    return `${phone ? 'phone' : 'desktop'}: state.json shown pretty-printed (${text.split('\n').length} lines)`
  })

  await steps.check(STEPS[2], tier, async () => {
    await row(seqs.csv).scrollIntoViewIfNeeded()
    await expect(row(seqs.csv).locator('[data-testid="osc-media"]').first()).toContainText('table.csv')
    await expect(preview(seqs.csv), 'a CSV preview').toHaveAttribute('data-kind', 'csv')
    await expect(preview(seqs.csv), 'its header row').toContainText('name,count')
    await expect(preview(seqs.csv), 'its last row').toContainText('beta,2')
    await expect(row(seqs.csv).locator('[data-testid="osc-media-get"]')).toBeVisible()
    return `${phone ? 'phone' : 'desktop'}: table.csv shown as its rows`
  })

  await steps.check(STEPS[3], tier, async () => {
    const open = row(seqs.md).locator('[data-testid="osc-media-open-btn"]')
    await row(seqs.md).scrollIntoViewIfNeeded()
    await expect(row(seqs.md).locator('[data-testid="osc-media-more"]'), 'the preview says the file goes on').toBeVisible()
    await expect(preview(seqs.md), 'the preview stops before the end').not.toContainText('the last line of the plan')
    await open.click()
    const whole = row(seqs.md).locator('[data-testid="osc-media-open"]')
    await expect(whole, 'Open shows the file').toBeVisible({ timeout: 20_000 })
    await expect(whole).toHaveAttribute('data-kind', 'markdown')
    await expect(whole, 'the rest of it, to its last line').toContainText('the last line of the plan')
    await expect(whole.locator('img, script, iframe, [onerror]'), 'still no element from its raw HTML').toHaveCount(0)
    await expect(open, 'the button closes it').toContainText(/close/i)
    await open.click()
    await expect(whole, 'Close goes back to the preview').toHaveCount(0)
    await expect(preview(seqs.md)).toBeVisible()
    expect(await page.evaluate(() => (window as any).__fesXss), 'nothing the file says has run').toBeUndefined()
    return `${phone ? 'phone' : 'desktop'}: "the file goes on", Open showed it to its last line, Close went back`
  })
  steps.assertChecks()
})
