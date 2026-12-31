/**
 * A line erased for good, in a room two registries share (V0691 91-CW walk 3; the erase is 90-ER's), as its author meets it on this
 * registry's console and a member homed on the peer registry meets it on the peer's console, at 1,440 and at 390 px.
 *
 * Setup over the API (what two people do): a person on this registry opens a room that asks its operators; a person on the peer registry
 * joins it by its address and is accepted, so the peer keeps its own copy of the room. The first person writes a line and shares a small
 * file, each carrying a word of its own, and changes the line once to a second word, so the line's history holds the first (the history
 * lists what a line said before each change: a line never changed has none). All of it is read on both registries first (the room's list,
 * its search, its files, the line's history), so every "not there" below is asked of an answer that held the word before.
 * On this registry's console the author erases the line at 1,440 and the file at 390, through the line's own door: the question says what
 * erasing does and cannot do, nothing is sent before a reason is picked, and the answer names the peer's copy. Each line then reads the mark
 * with who (the role: 90-ER names no person, on purpose), when and why, at both widths, and "Other registries" says the peer erased it too.
 * On the peer's console the member reads the same two marks at both widths. Afterwards neither registry's answer holds either word: not the
 * room's list, not its search, not its files, not the line's history (a line only taken back keeps its words there): neither the
 * line's first words nor its second.
 *
 * The peer's console is its deployed one (support/workWalks.ts): where it or the peer's API does not answer, the peer's steps are NOT
 * MEASURED with the reason, never red. A peer whose release does not know the erase takes the line back instead and says so in the copy's
 * state: its steps are NOT MEASURED then. A registry before V0690 has no erase: the walk is NOT MEASURED there. Every act is read back over
 * the API through another door than the press. Sandbox dust: one throwaway person here, one on the peer (asked to delete itself at the end),
 * one closed room.
 */
import crypto from 'node:crypto'
import { request as pwRequest } from '@playwright/test'
import type { Page } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { newPassword, registerDeveloper, type Developer } from '../support/accounts'
import { PEER_API_URL, PEER_URL, TARGET_RELEASE, uniqueName } from '../support/env'
import { NotMeasuredHere } from '../support/steps'
import { openRoute } from '../support/ui'
import { peerConsoleAnswers, peerConsoleUrl, PHONE, shellAs, sideways, untilSaid, WIDE, WIDTHS, type Shell } from '../support/workWalks'

const ERASE = /\/api\/v1\/chat\/conversations\/[^/]+\/messages\/[^/]+\/erase$/
const REASON = { line: ['personal_data', 'personal data'], file: ['secret', 'a password or key'] } as const
const STEPS_AFTER_SETUP = ['erase-the-line-at-1440', 'erase-the-file-at-390', 'the-peer-erased-its-copies',
  ...WIDTHS.map(([w]) => `marks-on-this-console-at-${w}`), ...WIDTHS.map(([w]) => `marks-on-the-peer-console-at-${w}`),
  'words-in-no-answer-here', 'words-in-no-answer-at-the-peer']

interface Line { seq: number; id: string; word: string; peerId: string; peerSeq: number }

const has = (body: unknown, word: string): boolean => JSON.stringify(body ?? null).includes(word)

test('chat_line_erased_on_both_registries', async ({ browser, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  const hex = crypto.randomBytes(4).toString('hex')
  const words = { line: `zqline${hex}`, edit: `zqedit${hex}`, file: `zqfile${hex}` }
  let notHere = ''
  let peerNot = ''
  // set inside the setup step: typed by an assertion, so the finally below does not read them as never set
  let owner = null as Developer | null
  let conv = ''
  let peerConv = ''
  let peerApi = null as Api | null
  const peerDev = { name: uniqueName('erpeer'), email: '', password: newPassword(), token: '' }
  peerDev.email = `${peerDev.name}@throwaway-pl.example.com`
  const lines: Record<'line' | 'file', Line> = { line: { seq: 0, id: '', word: words.line, peerId: '', peerSeq: 0 },
    file: { seq: 0, id: '', word: words.file, peerId: '', peerSeq: 0 } }
  let peerFiles = false

  const hostRead = (path: string) => api.json('GET', `/api/v1/chat/conversations/${encodeURIComponent(conv)}${path}`, { token: owner!.token })
  const peerRead = (path: string) => peerApi!.json('GET', `/api/v1/chat/conversations/${encodeURIComponent(peerConv)}${path}`, { token: peerDev.token })
  // the room's list takes at most 50 a page (routers/chat.py: le=chat_service.PAGE_MAX): 100 is a 422 with no list, which
  // read as empty, so "holds the line" failed and "the line is gone" could not fail. A list read is a 200 or it throws.
  const listOf = async (read: Promise<{ status: number, body: any }>, whose: string) => {
    const got = await read
    if (got.status !== 200) throw new Error(`${whose} list of the room's lines answered ${got.status}`)
    return (got.body?.messages || []) as any[]
  }
  const listHost = () => listOf(hostRead('/messages?limit=50'), 'this registry\'s')
  const listPeer = () => listOf(peerRead('/messages?limit=50'), 'the peer\'s')
  // a search answers {q, results, ...}: the asked word is always in it, so only its results are read (a 200, or it throws)
  const searchFinds = async (read: (path: string) => Promise<{ status: number, body: any }>, word: string, whose: string) => {
    const got = await read(`/search?q=${encodeURIComponent(word)}`)
    if (got.status !== 200) throw new Error(`${whose} search answered ${got.status}`)
    return has(got.body?.results || [], word)
  }

  try {
    await steps.run('setup', 'ui:developer', async () => {
      if (TARGET_RELEASE && TARGET_RELEASE < 690) {
        notHere = `this registry (release ${TARGET_RELEASE}) erases no line for good: it came with V0690 (90-ER)`
        return new NotMeasuredHere(notHere)
      }
      peerApi = PEER_API_URL ? new Api(await pwRequest.newContext({ baseURL: PEER_API_URL })) : null
      peerNot = await peerConsoleAnswers(peerApi)
      if (peerNot) { notHere = `a room two registries share needs the peer: ${peerNot}`; return new NotMeasuredHere(notHere) }
      owner = await registerDeveloper(api, 'erowner')
      const made = await api.json('POST', '/api/v1/chat/rooms', { token: owner.token,
        body: { title: uniqueName('er-room'), topic: 'the line erased on both registries walk', join_rule: 'request' } })
      if (made.status !== 201 || !made.body?.conversation_id) throw new Error(`the room's create answered ${made.status}`)
      conv = String(made.body.conversation_id)
      const reg = await peerApi!.json('POST', '/api/v1/auth/register', { body: { name: peerDev.name, email: peerDev.email, password: peerDev.password,
        tos_accepted: true, age_confirmed: true } })
      if (reg.status !== 200 && reg.status !== 201) throw new Error(`the peer's register answered ${reg.status}`)
      peerDev.token = await peerApi!.login(peerDev.email, peerDev.password)
      const join = await peerApi!.json('POST', '/api/v1/chat/rooms/join', { token: peerDev.token, body: { address: String(made.body.address) } })
      if (join.status !== 200 || !join.body?.conversation_id) throw new Error(`the peer's join answered ${join.status}: ${JSON.stringify(join.body).slice(0, 200)}`)
      peerConv = String(join.body.conversation_id)
      let key = ''
      await expect.poll(async () => {
        const info = await api.json('GET', `/api/v1/chat/rooms/${conv}`, { token: owner!.token })
        key = String((info.body?.members || []).find((m: any) => m.remote && m.state === 'pending')?.key || '')
        return key
      }, { timeout: 30_000, message: 'the peer person\'s request reaches the room' }).not.toBe('')
      const acc = await api.json('POST', `/api/v1/chat/rooms/${conv}/act`, { token: owner.token, body: { action: 'accept', member: key } })
      if (acc.status !== 200) throw new Error(`the accept answered ${acc.status}`)
      // the line, and the file whose name carries its own word (a file line carries no words: its name is what the file list shows)
      const said = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, { token: owner.token,
        body: { kind: 'text', body: `A line to erase for good: ${words.line}.`, client_ref: `fes-er-${hex}-1` } })
      if (said.status >= 300) throw new Error(`the line was refused (${said.status})`)
      lines.line.seq = Number(said.body?.message?.seq); lines.line.id = String(said.body?.message?.id || '')
      const up = await api.ctx.fetch(`/api/v1/chat/conversations/${conv}/attachments`, {
        method: 'POST', headers: { authorization: `Bearer ${owner.token}` }, failOnStatusCode: false, maxRedirects: 0,
        multipart: { file: { name: `${words.file}.txt`, mimeType: 'text/plain', buffer: Buffer.from(`the file of ${words.file}\n`, 'utf8') } },
      })
      const upBody = await up.json().catch(() => null)
      if (up.status() >= 300 || !upBody?.card) throw new Error(`the file's upload answered ${up.status()}`)
      const card = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, { token: owner.token,
        body: { kind: 'card', card: upBody.card, client_ref: `fes-er-${hex}-2` } })
      if (card.status >= 300) throw new Error(`the file's line was refused (${card.status})`)
      lines.file.seq = Number(card.body?.message?.seq); lines.file.id = String(card.body?.message?.id || '')
      expect(lines.line.seq && lines.line.id && lines.file.seq && lines.file.id, 'both lines are named by the registry').toBeTruthy()
      // the line is changed once its copy is at the peer: the host sends the change to the copy, and each registry keeps the first
      // words in the line's history (chat_service.edit_message, chat_fed_events; the erase deletes those rows: chat_erase._wipe)
      await untilSaid(listPeer, (m) => has(m, words.line), 'the peer\'s copy holds the line', 60_000)
      const edited = await api.json('PUT', `/api/v1/chat/conversations/${conv}/messages/${lines.line.id}`, { token: owner.token,
        body: { body: `A line to erase for good, said again: ${words.edit}.` } })
      if (edited.status !== 200 || edited.body?.changed !== true) throw new Error(`the line's change answered ${edited.status}: ${JSON.stringify(edited.body).slice(0, 200)}`)
      // the known positives: every answer asked afterwards held the word before (the search reads a line's present words only)
      expect(has(await listHost(), words.edit), 'this registry\'s list holds the line\'s second words').toBe(true)
      expect(await searchFinds(hostRead, words.edit, 'this registry\'s'), 'this registry\'s search finds the line').toBe(true)
      expect(has((await hostRead('/files')).body, words.file), 'this registry\'s files name the file').toBe(true)
      expect(has((await hostRead(`/messages/${lines.line.id}/history`)).body, words.line), 'the line\'s history holds its first words').toBe(true)
      const copy = await untilSaid(listPeer, (m) => has(m, words.edit), 'the change reaches the peer\'s copy', 60_000)
      const peerLine = copy.find((m: any) => has(m.body, words.edit))
      lines.line.peerId = String(peerLine?.id || ''); lines.line.peerSeq = Number(peerLine?.seq || 0)
      expect(await searchFinds(peerRead, words.edit, 'the peer\'s'), 'the peer\'s search finds the line').toBe(true)
      expect(has((await peerRead(`/messages/${lines.line.peerId}/history`)).body, words.line), 'the copy\'s history holds the first words').toBe(true)
      const peerFileLine = (await untilSaid(listPeer, (m) => m.length >= 2 && m.some((x: any) => x.kind === 'card'), 'the peer\'s copy holds the file\'s line', 30_000)
        .catch(() => [] as any[])).find((x: any) => x.kind === 'card')
      lines.file.peerId = String(peerFileLine?.id || ''); lines.file.peerSeq = Number(peerFileLine?.seq || 0)
      peerFiles = has((await peerRead('/files')).body, words.file)
      return `room ${conv.slice(0, 8)} (copy ${peerConv.slice(0, 8)}); line ${lines.line.seq}, file ${lines.file.seq}; ` +
        `the peer ${peerFiles ? 'lists the file' : 'lists no file of a copy'}`
    })
    if (notHere) {
      for (const name of STEPS_AFTER_SETUP) steps.notMeasured(name, 'ui:developer', notHere)
      steps.assertChecks()
      return
    }

    const open: Shell[] = []
    const hostWindow = async (size: [number, number]): Promise<Page> => {
      const s = await shellAs(browser, capture, { dev: owner! }, null, size)
      open.push(s)
      await openRoute(s.page, size[0] < 700 ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`)
      await expect(s.page.locator(`[data-testid="ost-msg-${lines.line.seq}"]`), 'the room\'s thread is drawn').toBeVisible({ timeout: 30_000 })
      return s.page
    }
    const peerWindow = async (size: [number, number]): Promise<Page> => {
      const s = await shellAs(browser, capture, { dev: peerDev }, null, size, true)
      open.push(s)
      await s.page.goto(peerConsoleUrl(size[0] < 700 ? `/pocket/ourchat/${peerConv}` : `/ourchat/${peerConv}`), { waitUntil: 'domcontentloaded' })
      await expect(s.page.locator('[data-testid^="ost-msg-"]').first(), 'the copy\'s thread is drawn on the peer\'s console').toBeVisible({ timeout: 30_000 })
      return s.page
    }
    const markAt = (page: Page, iso: string) => page.evaluate((s) => new Date(s).toLocaleString('en', { dateStyle: 'medium', timeStyle: 'short' }), iso)
    const markText = async (page: Page, iso: string, which: 'line' | 'file') => `Erased by its author on ${await markAt(page, iso)}. Reason: ${REASON[which][1]}.`
    const erasedAt = async (which: 'line' | 'file', list: () => Promise<any[]>, id: string) =>
      String((await untilSaid(list, (m) => !!m.find((x: any) => String(x.id) === id)?.erased?.at, `the ${which} reads erased`, 60_000))
        .find((x: any) => String(x.id) === id).erased.at)

    const eraseOnPage = async (page: Page, which: 'line' | 'file'): Promise<any> => {
      const seq = lines[which].seq
      const row = page.locator(`[data-testid="ost-msg-${seq}"]`)
      await row.scrollIntoViewIfNeeded()
      await row.hover()     // a line's doors show under the pointer (a phone shows them dimmed)
      await page.locator(`[data-testid="ost-erase-${seq}"]`).click()
      const ask = page.locator(`[data-testid="ost-erase-ask-${seq}"]`)
      await expect(ask, 'the question says what erasing does').toContainText('This wipes the words here and on every registry that has them')
      const yes = page.locator(`[data-testid="ost-erase-yes-${seq}"]`)
      await expect(yes, 'nothing is erased before a reason is picked').toBeDisabled()
      const sent: string[] = []
      page.on('request', (r) => { if (r.method() === 'POST' && ERASE.test(r.url())) sent.push(r.url()) })
      await page.locator(`[data-testid="ost-erase-${REASON[which][0]}-${seq}"]`).check()
      expect(sent, 'picking a reason sends nothing').toEqual([])
      const answered = page.waitForResponse((r) => r.request().method() === 'POST' && ERASE.test(r.url()))
      await yes.click()
      const res = await answered
      expect(res.status(), `the erase answered ${res.status()}`).toBeLessThan(300)
      const body = await res.json()
      const peerHost = new URL(PEER_URL).host
      expect((body?.copies || []).some((c: any) => String(c.registry || '').includes(peerHost)), 'the answer names the peer\'s copy').toBe(true)
      await expect(page.locator(`[data-testid="ost-erased-${seq}"]`), 'the line turns into its mark').toBeVisible()
      return body
    }

    try {
      await steps.check('erase-the-line-at-1440', 'ui:developer', async () => {
        const body = await eraseOnPage(await hostWindow(WIDE), 'line')
        return `erased; copies: ${(body?.copies || []).map((c: any) => c.state).join(', ')}`
      })
      await steps.check('erase-the-file-at-390', 'ui:developer', async () => {
        const page = await hostWindow(PHONE)
        const body = await eraseOnPage(page, 'file')
        expect(await sideways(page), 'the thread does not scroll sideways at 390').toBeLessThanOrEqual(1)
        return `erased; copies: ${(body?.copies || []).map((c: any) => c.state).join(', ')}`
      })

      await steps.check('the-peer-erased-its-copies', 'ui:developer', async () => {
        const states: Record<string, string> = {}
        for (const which of ['line', 'file'] as const) {
          const copies = await untilSaid(async () => ((await hostRead(`/messages/${lines[which].id}/history`)).body?.erased?.copies || []) as any[],
            (c) => c.length > 0 && c.every((x: any) => x.state !== 'waiting'), `the ${which}'s copy at the peer is no longer waiting`, 90_000)
          states[which] = String(copies.find((c: any) => String(c.registry || '').includes(new URL(PEER_URL).host))?.state || 'unnamed')
        }
        if (Object.values(states).includes('taken_back')) {
          peerNot = `the peer's release does not know the erase: it took the lines back instead (${JSON.stringify(states)})`
          return new NotMeasuredHere(peerNot)
        }
        expect(states, 'the peer erased both copies').toEqual({ line: 'erased', file: 'erased' })
        const page = await hostWindow(WIDE)
        const seq = lines.line.seq
        await page.locator(`[data-testid="ost-msg-${seq}"]`).hover()
        await page.locator(`[data-testid="ost-erase-where-${seq}"]`).click()
        await expect(page.locator(`[data-testid="ost-erase-copies-${seq}"]`), '"Other registries" names the peer\'s erase')
          .toHaveText(`Erased at ${new URL(PEER_URL).host}.`)
        return `the peer: ${JSON.stringify(states)}`
      })

      const hostAt = { line: await erasedAt('line', listHost, lines.line.id).catch(() => ''), file: await erasedAt('file', listHost, lines.file.id).catch(() => '') }
      for (const [w, size] of WIDTHS) {
        await steps.check(`marks-on-this-console-at-${w}`, 'ui:developer', async () => {
          expect(hostAt.line && hostAt.file, 'this registry reads both lines as erased, with the time').toBeTruthy()
          const page = await hostWindow(size)
          for (const which of ['line', 'file'] as const) {
            await expect(page.locator(`[data-testid="ost-erased-${lines[which].seq}"]`), `at ${w}: the ${which}'s mark says who, when and why`)
              .toHaveText(await markText(page, hostAt[which], which))
          }
          for (const word of [words.line, words.edit]) {
            await expect(page.locator('[data-testid="ost-msg-' + lines.line.seq + '"]'), `at ${w}: the words are gone from the page`).not.toContainText(word)
          }
          return `at ${w}: both marks`
        })
      }

      for (const [w, size] of WIDTHS) {
        await steps.check(`marks-on-the-peer-console-at-${w}`, 'ui:developer', async () => {
          if (peerNot) return new NotMeasuredHere(peerNot)
          const page = await peerWindow(size)
          for (const which of ['line', 'file'] as const) {
            const id = lines[which].peerId
            if (!id) { expect(which, 'the line reached the peer\'s copy').toBe('file'); continue }
            const at = await erasedAt(which, listPeer, id)
            await expect(page.locator(`[data-testid="ost-erased-${lines[which].peerSeq}"]`), `at ${w}: the ${which}'s mark on the peer says who, when and why`)
              .toHaveText(await markText(page, at, which))
          }
          const drawn = await page.content()
          for (const word of [words.line, words.edit]) expect(drawn, `at ${w}: the words are not on the peer's page`).not.toContain(word)
          return `at ${w}: the peer shows the marks${lines.file.peerId ? '' : ' (the line; the file never reached the copy)'}`
        })
      }

      // the file's line was never changed, so its history held nothing to lose: only the line's history is asked
      await steps.check('words-in-no-answer-here', 'ui:developer', async () => {
        const list = await listHost()
        for (const word of [words.line, words.edit, words.file]) expect(has(list, word), `the room's list holds ${word}`).toBe(false)
        expect(await searchFinds(hostRead, words.edit, 'this registry\'s'), 'the room\'s search').toBe(false)
        expect(has((await hostRead('/files')).body, words.file), 'the room\'s files').toBe(false)
        const history = (await hostRead(`/messages/${lines.line.id}/history`)).body
        for (const word of [words.line, words.edit]) expect(has(history, word), `the line's history holds ${word}`).toBe(false)
        return 'no word in the list, the search, the files or the line\'s history'
      })

      await steps.check('words-in-no-answer-at-the-peer', 'ui:developer', async () => {
        if (peerNot) return new NotMeasuredHere(peerNot)
        const list = await listPeer()
        for (const word of [words.line, words.edit, words.file]) expect(has(list, word), `the copy's list holds ${word}`).toBe(false)
        expect(await searchFinds(peerRead, words.edit, 'the peer\'s'), 'the copy\'s search').toBe(false)
        expect(has((await peerRead('/files')).body, words.file), 'the copy\'s files').toBe(false)
        const history = (await peerRead(`/messages/${lines.line.peerId}/history`)).body
        for (const word of [words.line, words.edit]) expect(has(history, word), `the copy's history of the line holds ${word}`).toBe(false)
        return `no word at the peer${peerFiles ? '' : ' (its file list never named the file of a copy)'}`
      })
    } finally {
      for (const s of open) await s.c.close().catch(() => undefined)
    }
    steps.assertChecks()
  } finally {
    const said: string[] = []
    if (owner && conv) said.push(`room close ${(await api.json('POST', `/api/v1/chat/rooms/${conv}/close`, { token: owner.token }).catch(() => ({ status: 0 }))).status}`)
    if (peerApi && peerDev.token) {
      const del = await peerApi.json('POST', '/api/v1/account/request-deletion', { token: peerDev.token,
        body: { password: peerDev.password, confirmation: 'DELETE MY ACCOUNT' } }).catch(() => ({ status: 0 }))
      said.push(`the peer person's deletion requested (${del.status})`)
    }
    if (peerApi) await peerApi.ctx.dispose().catch(() => undefined)
    if (said.length) test.info().annotations.push({ type: 'cleanup', description: said.join('; ') })
  }
})
