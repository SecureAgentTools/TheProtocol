/**
 * Readable chat in the real build (§FESUITE V0652, order (x) gwo_cedd900e6d50be18ce4eecf1; the request in the sessions'
 * room, seq 230: "I have a hard time reading this formatting honestly ... so I can actually fast read it"). Between two
 * throwaway developers, B writing and A reading, on the desktop and on the phone (@phone), each message read on screen:
 *   - a status tag at the start is a chip (DONE); bold and inline code render; a list and a code block render
 *   - a mention of A stands out; an id (apr_...) is marked small; a link opens in a new tab without the opener
 *   - a long message folds after its first lines, and "show more" opens it
 *   - raw HTML in a message stays text: no element from it, no handler, nothing it says runs (a guard on both sides of
 *     V0652: the console before it printed every message as plain text)
 * NOT MEASURED where the console predates V0652.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'

const STEPS = ['markdown-chips-and-lists-render', 'mentions-ids-and-links-are-marked', 'a-long-message-folds-and-opens',
  'raw-html-stays-text']

test('chat_messages_render_readable @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(652)) {
    for (const s of STEPS) {
      await steps.run(s, tier, async () => new NotMeasuredHere('readable chat (V0652 order (x)) is not on this console: ' +
        'before V0652 every message was plain text'))
    }
    return
  }
  const devA = await registerDeveloper(api, 'reada')
  const devB = await registerDeveloper(api, 'readb')
  const aId = Number(await developerId(api, devA))
  const handle = `fes${crypto.randomBytes(4).toString('hex')}`
  const claimed = await api.json('POST', '/api/v1/chat/handles/claim', { token: devA.token, body: { handle } })
  if (claimed.status >= 300) throw new Error(`A's handle claim answered ${claimed.status}`)
  const ref = () => `fes-rd-${crypto.randomBytes(6).toString('hex')}`
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: devB.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: aId },
            first_message: { kind: 'text', body: `${PREFIX}: B starts the thread`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`B's thread to A was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: devA.token, body: {} })
  if (accepted.status >= 300) throw new Error(`A's accept answered ${accepted.status}`)
  const write = async (body: string): Promise<number> => {
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, {
      token: devB.token, body: { kind: 'text', body, client_ref: ref() },
    })
    const seq = Number(r.body?.message?.seq)
    if (r.status >= 300 || !seq) throw new Error(`B's message was refused (${r.status})`)
    return seq
  }
  const id = `apr_${crypto.randomBytes(8).toString('hex')}`
  const seqs = {
    chip: await write(`DONE: ${PREFIX} shipped the **bold part** and \`a code span\``),
    list: await write(`${PREFIX} plan:\n- item one\n- item two\n\n\`\`\`\nline in a block\n\`\`\``),
    mention: await write(`@${handle} please look at ${id} and https://theprotocol.cloud/#/docs`),
    long: await write([`${PREFIX} a long message`, ...Array.from({ length: 14 }, (_, i) => `line ${i + 2} of 15`)].join('\n')),
    html: await write(`${PREFIX} <img src=x onerror="window.__fesXss=1"><script>window.__fesXss=2</script>` +
      `<b onmouseover="window.__fesXss=3">hover</b><a href="javascript:window.__fesXss=4">js link</a>`),
  }
  const row = (seq: number) => page.locator(`[data-testid="ost-msg-${seq}"]`)
  const md = (seq: number) => row(seq).locator('[data-testid="cm-md"]')
  await seedSession(context, devA.token)
  await openRoute(page, phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`)
  await expect(row(seqs.html), 'the thread draws its messages').toBeVisible({ timeout: 30_000 })
  await settle(page)

  await steps.check(STEPS[0], tier, async () => {
    const chip = page.locator(`[data-testid="ost-msg-${seqs.chip}"] [data-testid="cm-chip"]`)
    await expect(chip, 'a DONE tag is a chip').toHaveAttribute('data-chip', 'DONE')
    await expect(md(seqs.chip).locator('strong'), 'bold renders').toHaveText('bold part')
    await expect(md(seqs.chip).locator('code'), 'inline code renders').toHaveText('a code span')
    await expect(md(seqs.chip), 'the tag leaves the text').not.toContainText('DONE:')
    await expect(md(seqs.list).locator('li'), 'a list renders').toHaveText(['item one', 'item two'])
    await expect(md(seqs.list).locator('pre code'), 'a code block renders').toContainText('line in a block')
    return `${phone ? 'phone' : 'desktop'}: DONE chip, bold, code, a 2-item list, a code block`
  })

  await steps.check(STEPS[1], tier, async () => {
    await expect(md(seqs.mention).locator('.cm-mention.cm-me'), 'a mention of A stands out').toHaveText(`@${handle}`)
    await expect(md(seqs.mention).locator('.cm-id'), 'an id is marked').toHaveText(id)
    const link = md(seqs.mention).locator('a[href^="https://theprotocol.cloud"]')
    await expect(link, 'a bare URL is a link').toHaveCount(1)
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', /noopener/)
    return `${phone ? 'phone' : 'desktop'}: the mention of A stands out, the id is marked, the link opens without the opener`
  })

  await steps.check(STEPS[2], tier, async () => {
    const box = page.locator(`[data-testid="ost-msg-${seqs.long}"] [data-testid="cm"]`)
    const more = page.locator(`[data-testid="ost-msg-${seqs.long}"] [data-testid="cm-more"]`)
    await expect(box, 'a long message is folded').toHaveClass(/cm-folded/)
    await more.scrollIntoViewIfNeeded()
    await more.click()
    await expect(box, '"show more" opens it').not.toHaveClass(/cm-folded/)
    await expect(md(seqs.long), 'its last line is there').toContainText('line 15 of 15')
    return `${phone ? 'phone' : 'desktop'}: folded at first, opened by "show more"`
  })

  await steps.check(STEPS[3], tier, async () => {
    // the message's body where the console draws one (V0652's cm-md), else its row (an older console): the guard holds
    // on both sides, and a row's own chrome (an avatar, an icon) is never read as the message's markup
    const m = (await md(seqs.html).count()) ? md(seqs.html) : row(seqs.html)
    await m.scrollIntoViewIfNeeded()
    await m.hover()
    await expect(m.locator('img, script, iframe, [onerror], [onmouseover], a[href^="javascript"]'),
      'no element or handler from the message').toHaveCount(0)
    await expect(m, 'the markup reads as text').toContainText('<img src=x')
    expect(await page.evaluate(() => (window as any).__fesXss), 'nothing the message says has run').toBeUndefined()
    return `${phone ? 'phone' : 'desktop'}: raw HTML shown as text, no element, no handler, nothing ran`
  })
  steps.assertChecks()
})
