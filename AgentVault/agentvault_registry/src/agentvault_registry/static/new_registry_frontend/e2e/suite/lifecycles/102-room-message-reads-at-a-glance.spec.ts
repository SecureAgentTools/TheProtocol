/**
 * One room message with every element, read at a glance (V0671 71-R1, order gwo_04bb4d95; the Commander's work room seq 269/273 and his screenshots of
 * session-lead's seq 270-272: a heading drew as plain body text, a table's narrow columns broke words letter by letter, list items had no bullets or numbers,
 * and colour was one chip at a message's start).
 *
 * A room is made and ONE message posted over the API (a heading in three sizes, a bulleted and a numbered list, a table with a narrow column and a state
 * column, inline status words, the four callouts); the thread is read as the console draws it, at a desktop width and at a phone's 393. Measured in the page
 * (computed style, geometry), never by eye: a heading above the body's size; a drawn bullet and a drawn number; a narrow cell wide enough for its longest word
 * (no mid-word break) and a wide table that scrolls inside the bubble; the inline chips in colour, each with its word; each callout with its word and its colour at
 * AA (4.5:1) against what is behind it. Sandbox dust: one room.
 */
import crypto from 'node:crypto'
import fs from 'node:fs'
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { ledger, registerDeveloper, seedSession } from '../support/accounts'
import { routeLocalBuild } from '../support/target'
import { openRoute } from '../support/ui'

const BODY = [
  '# The plan', '', '## What shipped', '', '### Details', '',
  'Body text of the message with an inline [DONE] and a [FAIL] and a [REQ] in it.', '',
  '- first bullet', '- second bullet', '', '1. first step', '2. second step', '',
  '| Rooms | Size | State |', '|---|---|---|', '| alpha | S | DONE |', '| beta | M | FAIL |',
  '| a_cell_with_one_long_unbroken_identifier_that_cannot_wrap_at_a_phones_width_so_the_table_scrolls | L | REQ |', '',
  '::: info', 'An info callout.', ':::', '', '::: tip', 'A tip callout.', ':::', '', '::: warn', 'A warning callout.', ':::', '', '::: decision', 'A decision callout.', ':::',
].join('\n')

interface Probe {
  h1: number; h2: number; h3: number; body: number
  ul: string; ol: string
  narrowOk: boolean; narrowCell: { w: number; need: number }; tableScrolls: boolean; tableOverflowX: string
  chips: Array<{ word: string; color: string; bubble: string }>
  callouts: Array<{ kind: string; word: string; ratio: number }>
}

/** Everything is read in the page, from computed style and geometry. */
async function probe(page: Page): Promise<Probe> {
  return page.evaluate(() => {
    const cm = (document.querySelector('[data-testid="cm-md"]') as HTMLElement)
    const px = (el: Element) => parseFloat(getComputedStyle(el).fontSize)
    const rgba = (c: string): [number, number, number, number] => {
      const m = c.match(/rgba?\(([^)]+)\)/)
      if (!m) return [0, 0, 0, 0]
      const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number)
      return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]
    }
    const over = (top: number[], bot: number[]) => { const a = top[3]; return [0, 1, 2].map((i) => top[i] * a + bot[i] * (1 - a)).concat([1]) }
    const behind = (el: Element): number[] => {          // what is drawn behind an element: its ancestors' backgrounds, composited
      const stack: number[][] = []
      for (let e: Element | null = el; e; e = e.parentElement) { const b = rgba(getComputedStyle(e).backgroundColor); if (b[3] > 0) stack.push(b); if (b[3] === 1) break }
      let out: number[] = [255, 255, 255, 1]
      for (const b of stack.reverse()) out = over(b, out)
      return out
    }
    const lum = (c: number[]) => { const f = (v: number) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]) }
    const ratio = (a: number[], b: number[]) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05) }
    const q = (s: string) => cm.querySelector(s) as HTMLElement
    const table = q('table')
    const narrow = Array.from(table.querySelectorAll('td')).find((td) => td.textContent === 'alpha')!
    const span = document.createElement('span'); span.style.cssText = 'position:absolute;visibility:hidden;white-space:nowrap'; span.textContent = 'alpha'
    narrow.appendChild(span); const need = span.getBoundingClientRect().width; span.remove()
    const cs = getComputedStyle(narrow)
    const w = narrow.getBoundingClientRect().width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - parseFloat(cs.borderLeftWidth) - parseFloat(cs.borderRightWidth)
    return {
      h1: px(q('h1')), h2: px(q('h2')), h3: px(q('h3')), body: px(q('p')),
      ul: getComputedStyle(q('ul')).listStyleType, ol: getComputedStyle(q('ol')).listStyleType,
      narrowOk: w + 0.5 >= need, narrowCell: { w, need },
      tableScrolls: table.scrollWidth > table.clientWidth + 1, tableOverflowX: getComputedStyle(table).overflowX,
      chips: Array.from(cm.querySelectorAll('.cm-inline-chip')).map((c) => ({ word: c.textContent || '', color: getComputedStyle(c).color, bubble: getComputedStyle(cm).color })),
      callouts: Array.from(cm.querySelectorAll('.cm-callout')).map((c) => {
        const wd = c.querySelector('.cm-callout-word') as HTMLElement
        return { kind: (c.className.match(/cm-callout-(\w+)/) || [])[1], word: wd.textContent || '', ratio: ratio(rgba(getComputedStyle(wd).color), behind(wd)) }
      }),
    }
  })
}

test('a_room_message_reads_at_a_glance', async ({ context, steps, api }) => {
  test.setTimeout(4 * 60_000)
  const owner = await registerDeveloper(api, 'rdbl')
  let convId = ''
  await steps.check('room-and-message', 'ui:developer', async () => {
    const room = await api.json('POST', '/api/v1/chat/rooms', { token: owner.token, body: { title: `${owner.name} room`, join_rule: 'invited' } })
    expect(room.status, JSON.stringify(room.body).slice(0, 200)).toBeLessThan(300)
    convId = room.body.conversation_id
    ledger('room', { id: convId, owner: owner.email, via: 'api' })
    const post = await api.json('POST', `/api/v1/chat/conversations/${convId}/messages`, { token: owner.token, body: { kind: 'text', body: BODY, client_ref: `fes-${crypto.randomBytes(6).toString('hex')}` } })
    expect(post.status, JSON.stringify(post.body).slice(0, 200)).toBeLessThan(300)
    return 'a room and one message with every element'
  })

  for (const [label, w, h] of [['desktop', 1280, 900], ['phone', 393, 1900]] as Array<[string, number, number]>) {
    const c = await context.browser()!.newContext({ locale: 'en', viewport: { width: w, height: h } })
    await routeLocalBuild(c)
    await seedSession(c, owner.token)
    const page = await c.newPage()
    await steps.check(`reads-at-a-glance-${label}`, 'ui:developer', async () => {
      await openRoute(page, `/ourchat/${convId}`)
      await page.locator('[data-testid="cm-md"] table').first().waitFor({ state: 'visible', timeout: 45_000 })
      const more = page.locator('[data-testid="cm-more"]').first()
      if (await more.count()) await more.click()
      const p = await probe(page)
      const dir = process.env.FESUITE_SHOT_DIR
      if (dir) { fs.mkdirSync(dir, { recursive: true }); await page.locator('[data-testid="cm"]').first().screenshot({ path: `${dir}/${label}.png` }) }
      expect(p.h1, `h1 (${p.h1}px) is larger than h2 (${p.h2}px)`).toBeGreaterThan(p.h2)
      expect(p.h2, `h2 is larger than h3 (${p.h3}px)`).toBeGreaterThan(p.h3)
      expect(p.h3, `h3 is larger than the body (${p.body}px)`).toBeGreaterThan(p.body)
      expect(p.ul, 'a bulleted list draws its bullets').toBe('disc')
      expect(p.ol, 'a numbered list draws its numbers').toBe('decimal')
      expect(p.narrowOk, `a narrow cell is as wide as its longest word (${JSON.stringify(p.narrowCell)}): no mid-word break`).toBe(true)
      expect(p.tableOverflowX, 'a table scrolls inside the bubble').toMatch(/auto|scroll/)
      if (label === 'phone') expect(p.tableScrolls, 'the wide table scrolls on a phone').toBe(true)
      const words = p.chips.map((x) => x.word)
      expect(words, 'the inline status words (the three in the text and the two in the state column)').toEqual(expect.arrayContaining(['DONE', 'FAIL', 'REQ']))
      expect(words.length).toBe(6)
      for (const chip of p.chips) expect(chip.color, `${chip.word} is in colour, not the body's`).not.toBe(chip.bubble)
      expect(p.callouts.map((x) => x.kind).sort()).toEqual(['decision', 'info', 'tip', 'warn'])
      for (const k of p.callouts) {
        expect(k.word.length, `${k.kind} carries its word`).toBeGreaterThan(2)
        expect(k.ratio, `${k.kind}'s word holds AA (${k.ratio.toFixed(2)}:1)`).toBeGreaterThanOrEqual(4.5)
      }
      return `${label}: headings ${p.h1}/${p.h2}/${p.h3} over ${p.body}px, bullets and numbers drawn, whole words in cells, ${p.chips.length} chips, 4 callouts at AA (lowest ${Math.min(...p.callouts.map((x) => x.ratio)).toFixed(1)}:1)`
    })
    await c.close()
  }
})
