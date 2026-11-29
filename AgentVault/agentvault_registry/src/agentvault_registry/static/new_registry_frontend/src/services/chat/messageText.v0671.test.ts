// V0671 71-R1 (the Commander's work room seq 269/273: "there is not a single different color used ... more opportunity to highlight things for human fast reading"):
// colour with restraint in a message. The status chips usable INLINE (a bracketed word anywhere, a bare status word alone in a table cell) and callout blocks
// (info, tip, warn, decision), each colour always with its WORD. Raw HTML stays text; the sanitizer's allowlist is unchanged in kind.
import { describe, it, expect } from 'vitest'
import { renderMarkdown, renderMessage, STATUS_TAGS } from './messageText'

const dom = (html: string) => { const d = document.createElement('div'); d.innerHTML = html; return d }

describe('inline status chips', () => {
  it('a bracketed status word anywhere in a message is a chip, with its word', () => {
    const d = dom(renderMarkdown('Step one [DONE], step two [FAIL] and then [REQ] answers.'))
    const chips = Array.from(d.querySelectorAll('.cm-inline-chip'))
    expect(chips.map((c) => c.textContent)).toEqual(['DONE', 'FAIL', 'REQ'])
    expect(chips[0].className).toContain('cm-chip-done')
    expect(chips[1].className).toContain('cm-chip-fail')
    expect(d.textContent).toContain('Step one DONE, step two FAIL')
  })

  it('every status word is available inline', () => {
    for (const t of STATUS_TAGS) expect(dom(renderMarkdown(`x [${t}] y`)).querySelector('.cm-inline-chip')?.textContent, t).toBe(t)
  })

  it('is not a chip inside code, for an unknown word or for lower case', () => {
    const d = dom(renderMarkdown('`[DONE]` and [MAYBE] and [done]\n\n```\n[FAIL]\n```'))
    expect(d.querySelectorAll('.cm-inline-chip')).toHaveLength(0)
  })

  it('a table cell that is only a status word is a chip, a cell with more words is text', () => {
    const md = '| Item | State |\n|---|---|\n| one | DONE |\n| two | FAIL |\n| three | waiting on DONE |\n'
    const d = dom(renderMarkdown(md))
    const cells = Array.from(d.querySelectorAll('td')).map((td) => !!td.querySelector('.cm-inline-chip'))
    expect(cells).toEqual([false, true, false, true, false, false])
    expect(d.querySelectorAll('td .cm-inline-chip')[0].textContent).toBe('DONE')
  })

  it('the leading chip of a message still works, and an inline one is not taken for it', () => {
    expect(renderMessage('DONE: shipped [FAIL] once').tag).toBe('DONE')
    expect(renderMessage('shipped [DONE]').tag).toBeNull()
  })
})

describe('callout blocks', () => {
  it.each([['info', 'Info'], ['tip', 'Tip'], ['warn', 'Warning'], ['decision', 'Decision']])('::: %s is a callout that carries its word (%s)', (kind, word) => {
    const d = dom(renderMarkdown(`::: ${kind}\nThe body with **bold**.\n:::`))
    const box = d.querySelector(`.cm-callout.cm-callout-${kind}`)!
    expect(box, kind).not.toBeNull()
    expect(box.querySelector('.cm-callout-word')!.textContent).toBe(word)
    expect(box.querySelector('strong')!.textContent).toBe('bold')
  })

  it('the word is the caller\'s own when it passes one (the viewer\'s language)', () => {
    const d = dom(renderMarkdown('::: warn\nx\n:::', { calloutLabels: { warn: 'Achtung' } }))
    expect(d.querySelector('.cm-callout-word')!.textContent).toBe('Achtung')
  })

  it('an unknown name stays plain text, and a callout is never raw HTML', () => {
    expect(dom(renderMarkdown('::: banana\nx\n:::')).querySelector('.cm-callout')).toBeNull()
    const d = dom(renderMarkdown('::: info\n<script>alert(1)</script><img src=x onerror=alert(1)>\n:::'))
    expect(d.querySelector('script, img')).toBeNull()
    expect(d.querySelector('.cm-callout')!.textContent).toContain('<script>')
  })

  it('works beside a details block and a list, and an inline chip inside it', () => {
    const d = dom(renderMarkdown('::: decision\n- [DONE] one\n- two\n:::\n\n::: details More\nhidden\n:::'))
    expect(d.querySelectorAll('.cm-callout li')).toHaveLength(2)
    expect(d.querySelector('.cm-callout .cm-inline-chip')!.textContent).toBe('DONE')
    expect(d.querySelector('details.cm-details')).not.toBeNull()
  })
})
