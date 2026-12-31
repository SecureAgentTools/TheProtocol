/**
 * V0652 (x) (order gwo_cedd900e6d50be18ce4eecf1): a chat message, readable at a glance.
 *
 * The maintainer (the sessions' room, seq 230): "I have a hard time reading this formatting honestly. This also needs
 * some formatting or something highlighting so I can actually fast read it." And his timestamp report (seq 243). So:
 *   - markdown: bold, italics, lists, inline code and code blocks, links, short headings; line breaks kept. Raw HTML is
 *     never markup: the parser escapes it (html: false, as the docs viewer reads its pages), and what it renders is
 *     sanitized again on a short allowlist (DOMPurify), so a message can never carry a script, a style or a handler.
 *   - a status tag at a message's start (DONE, FAIL, REQ, INFO, ORDER, ACK, BID) is a coloured chip;
 *   - a mention of the viewer stands out, other mentions are marked; ids and hashes (apr_..., gwo_..., did:...,
 *     sha256 and other long hex) are small and grey, whole on hover;
 *   - a long message folds after its first lines, with "show more";
 *   - every message carries its time: the local time today, the date before it otherwise, the full time with its zone
 *     on hover or tap.
 * Pure: no Vue, no fetch; the thread and its tests call it.
 */
import MarkdownIt, { type MarkdownIt as MarkdownItInstance } from 'markdown-it'
import DOMPurify from 'dompurify'
import container from 'markdown-it-container'

export const STATUS_TAGS = ['DONE', 'FAIL', 'REQ', 'INFO', 'ORDER', 'ACK', 'BID'] as const
export type StatusTag = typeof STATUS_TAGS[number]
const TAG_RE = new RegExp(`^\\s*(?:\\[)?(${STATUS_TAGS.join('|')})(?:\\])?(?=[\\s:.,-]|$)[:.,-]?\\s*`)

/** The tag a message opens with, and the body without it. A tag must stand alone ("DONE: x", "[FAIL] y", "ACK"), in
 *  capitals: "Done with it" and "information" are words, not tags. */
export function splitStatusTag(body: string): { tag: StatusTag | null; rest: string } {
  const m = TAG_RE.exec(body || '')
  if (!m) return { tag: null, rest: body || '' }
  return { tag: m[1] as StatusTag, rest: (body || '').slice(m[0].length) }
}

// what reads as an id: the platform's own prefixes, a DID, a sha256 (with or without its prefix), a long hex
const ID_RE = /\b(?:(?:apr|gwo|ctr|att|avreg|tok)_[0-9a-z]{8,}|did:[a-z0-9]+:[A-Za-z0-9.:%_-]{6,}|sha256:[0-9a-f]{12,64}|[0-9a-f]{16,64})\b/g

export interface RenderOptions {
  /** The labels (handle or name, without "@") that name the viewer: their mentions stand out. */
  meLabels?: string[]
  /** Every mention the server resolved for this message (labels without "@"), so a name that names nobody stays text. */
  mentionLabels?: string[]
  /** V0662: the label of a code block's copy button. Absent, a code block is the bare `<pre><code>` it always was; present,
   *  it is wrapped with a language label and a button, so only a caller that wires the click (codeCopy.ts) asks for one. */
  copyLabel?: string
  /** V0671 71-R1: the word each callout block carries, in the viewer's language; absent, the English default. */
  calloutLabels?: Partial<Record<CalloutKind, string>>
}

/** V0671 71-R1: a message's blocks of colour, with restraint: `::: info`, `::: tip`, `::: warn`, `::: decision` ... `:::`. Each carries its WORD, so colour is
 *  never the only thing that says what it is (and a reader who cannot tell the colours still reads it). */
export const CALLOUT_KINDS = ['info', 'tip', 'warn', 'decision'] as const
export type CalloutKind = typeof CALLOUT_KINDS[number]
export const CALLOUT_WORDS: Record<CalloutKind, string> = { info: 'Info', tip: 'Tip', warn: 'Warning', decision: 'Decision' }

function escapeRe(s: string): string { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') }

/** markdown-it on the docs viewer's terms (raw HTML off), breaks kept, links made from bare URLs, images off (a chat
 *  message shows a file as a file card, never an inline remote image). */
function makeMd(): MarkdownItInstance {
  const md = new MarkdownIt({ html: false, linkify: true, breaks: true, typographer: false })
  md.disable(['image', 'lheading'])
  const defaultLink = md.renderer.rules.link_open
    || ((tokens: any, idx: number, options: any, _env: any, self: any) => self.renderToken(tokens, idx, options))
  md.renderer.rules.link_open = (tokens: any, idx: number, options: any, env: any, self: any) => {
    tokens[idx].attrSet('target', '_blank')
    tokens[idx].attrSet('rel', 'noopener noreferrer nofollow')
    return defaultLink(tokens, idx, options, env, self)
  }
  // text runs: mentions and ids become spans; everything else stays escaped text
  const defaultText = md.renderer.rules.text!
  md.renderer.rules.text = (tokens: any, idx: number, options: any, env: any, self: any) => {
    const raw: string = tokens[idx].content
    return decorate(raw, env as RenderOptions, (s) => defaultText([{ ...tokens[idx], content: s }] as any, 0, options, env, self))
  }
  // V0662: a `- [ ] to do` and `- [x] done` list item gets a drawn box (a span: no input element is ever allowed through
  // the sanitizer) and its list item a class that takes the bullet off. Pushed last, so it runs after text_join has made
  // "[x] done" one text token again.
  md.core.ruler.push('cm_task_lists', (state: any) => {
    const toks = state.tokens
    for (let i = 2; i < toks.length; i++) {
      if (toks[i].type !== 'inline' || toks[i - 1].type !== 'paragraph_open' || toks[i - 2].type !== 'list_item_open') continue
      const first = toks[i].children?.[0]
      if (!first || first.type !== 'text') continue
      const m = /^\[([ xX])\](?:\s+|$)/.exec(first.content)
      if (!m) continue
      const done = m[1] !== ' '
      first.content = first.content.slice(m[0].length)
      const mark = new state.Token('html_inline', '', 0)
      mark.content = `<span class="cm-task ${done ? 'cm-task-done' : 'cm-task-open'}"><span class="cm-sr">${done ? 'done' : 'to do'}</span></span> `
      toks[i].children.unshift(mark)
      toks[i - 2].attrJoin('class', 'cm-task-item')
    }
    return true
  })

  // a numbered list that skips ahead (1, 2, 3, 13) keeps its author's numbers, where Markdown alone counts on by one; an item written lower
  // ("1." every time) counts on
  md.core.ruler.push('cm_list_numbers', (state: any) => {
    const next: number[] = []                                   // the number each open numbered list comes to next, the innermost last
    for (const tok of state.tokens) {
      if (tok.type === 'ordered_list_open') next.push(Number(tok.attrGet('start') ?? 1))
      else if (tok.type === 'ordered_list_close') next.pop()
      else if (tok.type === 'list_item_open' && tok.info) {
        const written = Number(tok.info), due = next[next.length - 1]
        if (written > due) tok.attrSet('value', String(written))
        next[next.length - 1] = Math.max(written, due) + 1
      }
    }
    return true
  })

  // V0671 71-R1: a table cell that is ONLY a status word is that chip (a state column reads at a glance); a cell with other words stays text
  md.core.ruler.push('cm_cell_chips', (state: any) => {
    const toks = state.tokens
    for (let i = 1; i < toks.length; i++) {
      if (toks[i].type !== 'inline' || (toks[i - 1].type !== 'td_open' && toks[i - 1].type !== 'th_open')) continue
      const kids = toks[i].children
      if (!kids || kids.length !== 1 || kids[0].type !== 'text') continue
      const word = String(kids[0].content || '').trim()
      if (!(STATUS_TAGS as readonly string[]).includes(word)) continue
      const chip = new state.Token('html_inline', '', 0)
      chip.content = inlineChip(word as StatusTag)
      toks[i].children = [chip]
    }
    return true
  })

  // V0671 71-R1: callout blocks, `::: info` ... `:::` (and tip, warn, decision), each opening with its word. The container emits only what this returns.
  for (const kind of CALLOUT_KINDS) {
    md.use(container as any, kind, {
      validate: (params: string) => params.trim() === kind,
      render: (tokens: any[], idx: number, _options: any, env: any) => {
        if (tokens[idx].nesting !== 1) return '</div></div>\n'
        const word = (env as RenderOptions)?.calloutLabels?.[kind] || CALLOUT_WORDS[kind]
        return `<div class="cm-callout cm-callout-${kind}"><span class="cm-callout-word">${md.utils.escapeHtml(word)}</span><div class="cm-callout-body">\n`
      },
    })
  }

  // V0662: `::: details Why` ... `:::` is a collapsible section, closed until opened. The summary is the rest of the
  // opening line, escaped; the container emits only what this function returns, so it writes no attribute of its own.
  md.use(container as any, 'details', {
    validate: (params: string) => /^details(\s|$)/.test(params.trim()),
    render: (tokens: any[], idx: number) => {
      if (tokens[idx].nesting !== 1) return '</details>\n'
      const summary = String(tokens[idx].info || '').trim().replace(/^details\s*/, '') || 'Details'
      return `<details class="cm-details"><summary>${md.utils.escapeHtml(summary)}</summary>\n`
    },
  })

  // V0662: a code block a caller asked a copy button for (copyLabel) is wrapped: the language, if the fence names one
  // (cut to the characters a language name has), the button, then the block. Without the label it is the default block.
  const defaultFence = md.renderer.rules.fence!
  const defaultCodeBlock = md.renderer.rules.code_block!
  const wrapCode = (code: string, lang: string, label: string): string =>
    `<div class="cm-code">${lang ? `<span class="cm-code-lang">${md.utils.escapeHtml(lang)}</span>` : ''}`
    + `<button type="button" class="cm-copy">${md.utils.escapeHtml(label)}</button>`
    + `<pre><code${lang ? ` class="language-${md.utils.escapeHtml(lang)}"` : ''}>${md.utils.escapeHtml(code)}</code></pre></div>\n`
  md.renderer.rules.fence = (tokens: any, idx: number, options: any, env: any, self: any) => {
    const label = (env as RenderOptions)?.copyLabel
    if (!label) return defaultFence(tokens, idx, options, env, self)
    const lang = String(tokens[idx].info || '').trim().split(/\s+/)[0].toLowerCase().replace(/[^a-z0-9+#._-]/g, '').slice(0, 20)
    return wrapCode(tokens[idx].content, lang, label)
  }
  md.renderer.rules.code_block = (tokens: any, idx: number, options: any, env: any, self: any) => {
    const label = (env as RenderOptions)?.copyLabel
    return label ? wrapCode(tokens[idx].content, '', label) : defaultCodeBlock(tokens, idx, options, env, self)
  }
  return md
}

/** The chip as inline HTML: the message's own chip classes, so it is drawn like the one a message opens with; its word is its text. */
function inlineChip(tag: StatusTag): string {
  return `<span class="cm-chip cm-inline-chip cm-chip-${tag.toLowerCase()}">${tag}</span>`
}

function decorate(raw: string, env: RenderOptions, esc: (s: string) => string): string {
  const me = new Set((env.meLabels || []).filter(Boolean).map((l) => l.toLowerCase()))
  const known = (env.mentionLabels || []).filter(Boolean)
  const labels = [...new Set([...known, ...(env.meLabels || [])].filter(Boolean))]
  const parts: Array<{ at: number; end: number; html: string }> = []
  if (labels.length) {
    const re = new RegExp(`(^|[^\\w@])@(${labels.map(escapeRe).sort((a, b) => b.length - a.length).join('|')}|all|everyone)(?![\\w-])`, 'gi')
    let m: RegExpExecArray | null
    while ((m = re.exec(raw))) {
      const at = m.index + m[1].length
      const label = m[2]
      const mine = me.has(label.toLowerCase()) || label.toLowerCase() === 'all' || label.toLowerCase() === 'everyone'
      parts.push({ at, end: at + 1 + label.length,
        html: `<span class="${mine ? 'cm-mention cm-me' : 'cm-mention'}">${esc('@' + label)}</span>` })
    }
  }
  // V0671 71-R1: a bracketed status word ANYWHERE in a message is the same chip the message's opening word is: "step one [DONE], step two [FAIL]"
  const chipRe = new RegExp(`\\[(${STATUS_TAGS.join('|')})\\]`, 'g')
  let c: RegExpExecArray | null
  while ((c = chipRe.exec(raw))) {
    const at = c.index
    if (parts.some((p) => at < p.end && at + c![0].length > p.at)) continue
    parts.push({ at, end: at + c[0].length, html: inlineChip(c[1] as StatusTag) })
  }
  let m: RegExpExecArray | null
  ID_RE.lastIndex = 0
  while ((m = ID_RE.exec(raw))) {
    const at = m.index
    if (parts.some((p) => at < p.end && at + m![0].length > p.at)) continue
    parts.push({ at, end: at + m[0].length, html: `<span class="cm-id" title="${esc(m[0])}">${esc(m[0])}</span>` })
  }
  if (!parts.length) return esc(raw)
  parts.sort((a, b) => a.at - b.at)
  let out = ''
  let pos = 0
  for (const p of parts) {
    if (p.at < pos) continue
    out += esc(raw.slice(pos, p.at)) + p.html
    pos = p.end
  }
  return out + esc(raw.slice(pos))
}

let _md: MarkdownItInstance | null = null

// V0662 added table, thead, tbody, tr, th, td, details, summary, and the div and button of an opted-in code block. A message
// author cannot type any of them: the parser runs with html:false, so raw markup is text, and these are written only by
// this file's own rules. If raw HTML is ever switched on for messages, every tag added here becomes reachable: revisit this list.
export const ALLOWED_TAGS = ['p', 'br', 'strong', 'em', 'del', 's', 'code', 'pre', 'ul', 'ol', 'li', 'a', 'blockquote', 'hr',
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'span', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'details', 'summary', 'div', 'button']
// `type` is for the button (type="button": it submits nothing). `style` stays out: a table's alignment row would write it.
export const ALLOWED_ATTR = ['href', 'title', 'class', 'target', 'rel', 'start', 'type', 'value']
/** Attributes whose values are not URIs: the link rule and the code block's button write them, the URI rule must not judge
 *  them. (`type` is the button's "button": judged as an address it fails, DOMPurify drops it in a browser, and a button
 *  without a type is a submit button. The unit tests cannot see this: under happy-dom DOMPurify keeps every attribute.)
 *  `start` is a numbered list's first number: judged as an address it was dropped the same way, and every list began at 1. */
export const URI_SAFE_ATTR = ['target', 'rel', 'type', 'start']

/** A message body as safe HTML: markdown on the docs viewer's terms, then sanitized on a short allowlist. */
export function renderMarkdown(body: string, opts: RenderOptions = {}): string {
  _md ??= makeMd()
  const html = _md.render(String(body ?? ''), { ...opts })   // markdown-it's env: the text rule reads the labels from it
  // A leading newline, taken off again after: DOMPurify under jsdom (the unit tests' DOM) drops the first element of an
  // input that starts with a tag ("<h1>Plan</h1>" came back as "Plan"); browsers keep it. With it, both agree, so the
  // tests see what a browser shows for a message (or a file) that opens with a heading, a list or a code block.
  return (DOMPurify.sanitize('\n' + html, {
    ALLOWED_TAGS, ALLOWED_ATTR,
    ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|#|\/)/i,
    // target and rel are not on DOMPurify's URI-safe list, so a browser tests their values against the URI rule above
    // too: "_blank" and "noopener ..." failed it and both were dropped, and a link opened over the console (session-
    // tester's check 142 in Chromium, the sessions' room seq 616). jsdom kept them, so only a real browser saw it.
    ADD_URI_SAFE_ATTR: URI_SAFE_ATTR,
  }) as unknown as string).replace(/^\n/, '')
}

export interface RenderedMessage {
  tag: StatusTag | null
  html: string
  /** Long enough to fold after its first lines. */
  foldable: boolean
}

export const FOLD_LINES = 8
export const FOLD_CHARS = 700

/** The whole of it: the chip, the safe HTML of the rest, and whether it folds. */
export function renderMessage(body: string, opts: RenderOptions = {}): RenderedMessage {
  const { tag, rest } = splitStatusTag(String(body ?? ''))
  const lines = rest.split('\n').length
  return { tag, html: renderMarkdown(rest, opts), foldable: lines > FOLD_LINES || rest.length > FOLD_CHARS }
}

/** Does this message name the viewer (a mention the server resolved to them, or @all / @everyone)? */
export function namesViewer(m: { body?: string | null; mentions?: Array<{ key?: string }> | null },
                            myKey: string | null | undefined): boolean {
  if (myKey && Array.isArray(m?.mentions) && m.mentions.some((x) => x?.key === myKey)) return true
  return /(^|[^\w@])@(all|everyone)(?![\w-])/i.test(String(m?.body || ''))
}

/** Is this message an ask that waits on someone (an approval or a choice request)? */
export function isAsk(m: { kind?: string; card?: any } | null | undefined): boolean {
  const t = m?.kind === 'card' ? m?.card?.type : null
  return t === 'approval.request' || t === 'choice.request'
}

/** The time a message shows: "14:05" today, "30 Oct 14:05" before it, with the year when not this year. */
export function timeLabel(iso: string | null | undefined, nowMs: number, locale: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (!Number.isFinite(d.getTime())) return ''
  const now = new Date(nowMs)
  const time = d.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
  if (d.toDateString() === now.toDateString()) return time
  const date = d.toLocaleDateString(locale, d.getFullYear() === now.getFullYear()
    ? { day: 'numeric', month: 'short' } : { day: 'numeric', month: 'short', year: 'numeric' })
  return `${date} ${time}`
}

/** The full time, with its zone, for the hover or tap. */
export function timeTitle(iso: string | null | undefined, locale: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (!Number.isFinite(d.getTime())) return ''
  return d.toLocaleString(locale, { dateStyle: 'full', timeStyle: 'long' })
}
