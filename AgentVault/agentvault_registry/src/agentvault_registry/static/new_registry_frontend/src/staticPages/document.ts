// V0667 static pages (order gwo_a9f121caa4138ec9b369814c): the static document around a view rendered from the app's own source. Pure: no
// framework, no network. A static page carries no script and no handler: it is text, links and the app's own stylesheet.
export const SITE = 'TheProtocol'
export const APEX_ORIGIN = 'https://theprotocol.cloud'
const LANDING_END = '<!--static-landing-end-->'

const ENTITIES: Record<string, string> = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&nbsp;': ' ', '&#x27;': "'" }

export function escapeHtml(s: string): string {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

/** The text a reader without JavaScript gets: no comment (a template's comment is not text), no script, no style, no tag. */
export function pageText(html: string): string {
  return String(html)
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&(?:amp|lt|gt|quot|nbsp|#39|#x27);/g, (m) => ENTITIES[m] ?? ' ')
    .replace(/&[a-z#0-9]+;/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

/** Leave out every region marked data-static="omit" (live data: a number frozen at build time reads as a fact, an empty list as an outage). */
export function omitLive(html: string): string {
  const doc = new DOMParser().parseFromString(`<!DOCTYPE html><html><body>${html}</body></html>`, 'text/html')
  doc.querySelectorAll('[data-static="omit"]').forEach((el) => el.remove())
  return doc.body.innerHTML
}

/** The description: the first paragraph long enough to say something, cut at a word to 160 characters. */
export function descriptionOf(html: string): string {
  for (const m of String(html).matchAll(/<p\b[^>]*>([\s\S]*?)<\/p>/gi)) {
    const t = pageText(m[1])
    if (t.length >= 60) return t.length <= 160 ? t : t.slice(0, 157).replace(/\s+\S*$/, '') + '…'
  }
  return ''
}

export interface PageDoc {
  path: string                                  // the page's own plain path, '/compliance/'
  live: string                                  // its live counterpart in the app
  title: string
  description: string
  body: string                                  // the view's rendered HTML, live regions already left out
  css: string[]                                 // the app's own stylesheets
  nav: { path: string; title: string }[]       // the other static pages
}

export function pageDocument(d: PageDoc): string {
  const nav = d.nav.map((n) => `<a href="${escapeHtml(n.path)}">${escapeHtml(n.title)}</a>`).join(' · ')
  return [
    '<!DOCTYPE html>',
    '<html lang="en">',
    '<head>',
    '<meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    `<title>${escapeHtml(d.title)} · ${SITE}</title>`,
    `<meta name="description" content="${escapeHtml(d.description)}">`,
    `<link rel="canonical" href="${APEX_ORIGIN}${escapeHtml(d.path)}">`,
    ...d.css.map((href) => `<link rel="stylesheet" href="${escapeHtml(href)}">`),
    '</head>',
    '<body class="theme-neural static-page">',
    `<header class="static-page-head"><a href="/">${SITE}</a> · <a href="${escapeHtml(d.live)}">Open this page in the console</a></header>`,
    `<main id="main">${d.body}</main>`,
    `<footer class="static-page-foot"><nav>${nav}</nav></footer>`,
    '</body>',
    '</html>',
    '',
  ].join('\n')
}

/** The index as the build made it: the landing block a previous run put in #app taken out again. A second run reads the head's own stylesheets
 *  from this (the block carries stylesheet links of its own, which are not the head's). */
export function stripLanding(indexHtml: string): string {
  const open = '<div id="app">'
  const at = indexHtml.indexOf(open)
  if (at < 0) return indexHtml
  const from = at + open.length
  const end = indexHtml.indexOf(LANDING_END, from)
  return end < 0 ? indexHtml : indexHtml.slice(0, from) + indexHtml.slice(end + LANDING_END.length)
}

/** The landing page, inside the app's own index.html: in #app, where the app mounts over it; its scripts and head kept. */
export function injectLanding(indexHtml: string, body: string): string {
  const open = '<div id="app">'
  const at = indexHtml.indexOf(open)
  if (at < 0) throw new Error('the index has no #app (<div id="app">): nothing to put the landing page in')
  const from = at + open.length
  const end = indexHtml.indexOf(LANDING_END, from)
  const close = end >= 0 ? end + LANDING_END.length : from                      // a second run replaces what the first put there
  return indexHtml.slice(0, from) + body + LANDING_END + indexHtml.slice(close)
}

/** The gate every page passes, in the render test and in the generator alike: at least its minimum of text, both its phrases, none of its live
 *  data. Answers the reasons a page fails (none: it passes). */
export function pageGate(text: string, inst: { minText: number; phrases: string[]; absent?: string[]; noPlaceholder?: boolean }): string[] {
  return [
    text.length < inst.minText ? `${text.length} characters, fewer than ${inst.minText}` : '',
    ...inst.phrases.filter((ph) => !text.includes(ph)).map((ph) => `no "${ph}"`),
    ...(inst.absent ?? []).filter((ph) => text.includes(ph)).map((ph) => `live data "${ph}"`),
    inst.noPlaceholder && PLACEHOLDER.test(text) ? 'a live figure is left as its placeholder dash' : '',
  ].filter(Boolean)
}

/** A figure the page reads from the network shows as a lone dash until it arrives (the story page's stat cells): a static page must not carry one. */
export const PLACEHOLDER = /(?:^|\s)–(?:\s|$)/

/** How long the page waits for the app before it shows the pre-rendered landing block itself. */
export const HOLD_MS = 5000

export type LandingKind = 'classic' | 'story'

/** V0685 85-LC3: the CSS that holds the block back (and shows the loading spinner in its place) while a script runs and the app has not mounted.
 *  It sits inside #app, so the app's mount removes it with the block. The attribute it keys on is set by the script below, never by the markup:
 *  a reader without scripts never gets it, and the block stays. */
const HOLD_CSS = 'html[data-static-hold] [data-static-landing]{display:none}'
  + 'html[data-static-hold] #app::before{content:"";position:fixed;top:50%;left:50%;width:40px;height:40px;margin:-20px 0 0 -20px;'
  + 'border:3px solid #1f2937;border-top-color:#00d4ff;border-radius:50%;animation:spin 1s linear infinite}'

/** The script of the hold. It holds the block back at once; when the app has not mounted after HOLD_MS, or its own script fails to load, it
 *  loads the block's stylesheets (the page the app would have shown is the page a reader still gets) and shows the block. A mounted app has
 *  removed the block: the script then has nothing left to show. ES5, no dependency: it runs before anything else does. */
export function holdScript(css: string[], ms: number = HOLD_MS): string {
  return '(function(){var d=document,h=d.documentElement,c=' + JSON.stringify(css).replace(/</g, '\\u003c') + ',s=false;'
    + 'h.setAttribute("data-static-hold","");'
    + 'function gone(){return !d.querySelector("[data-static-landing]")}'
    + 'function open(){h.removeAttribute("data-static-hold")}'
    + 'function show(){if(s||gone())return;s=true;var n=c.length;if(!n){open();return}'
    + 'function one(){if(--n<=0)open()}'
    + 'c.forEach(function(u){var l=d.createElement("link");l.rel="stylesheet";l.href=u;l.onload=l.onerror=one;d.head.appendChild(l)});'
    + 'setTimeout(open,3000)}'
    + 'setTimeout(show,' + Math.max(0, Math.floor(ms)) + ');'
    + 'addEventListener("error",function(e){var t=e.target;if(t&&t.tagName==="SCRIPT")show()},true)})()'
}

/** The landing page's block as it goes into the index (inside #app): the hold's style and script, the page's stylesheets for a reader without
 *  scripts, and the page itself in a wrapper the hold addresses. A reader with scripts sees the loading spinner until the app mounts over the
 *  block (and the block itself, styled, if the app does not come); a reader without scripts and a crawler get the page. */
export function landingBlock(kind: LandingKind, body: string, css: string[], ms: number = HOLD_MS): string {
  const links = css.map((href) => `<link rel="stylesheet" href="${escapeHtml(href)}">`).join('')
  return `<style>${HOLD_CSS}</style>`
    + `<script>${holdScript(css, ms)}</script>`
    + (links ? `<noscript>${links}</noscript>` : '')
    + `<div data-static-landing="${kind}">${body}</div>`
}

/** Leave out the regions of a page that only a browser can fill: the story page's live figures, status and strips (found by the test ids its own
 *  tests hold), and what draws on a canvas (a selector). `up`: the region is the element's parent (a figure inside its labelled row); `sep`:
 *  and the separator dot before it. */
export interface LiveRegion { id?: string; sel?: string; up?: boolean; sep?: boolean }
export function omitRegions(html: string, regions: LiveRegion[]): string {
  const doc = new DOMParser().parseFromString(`<!DOCTYPE html><html><body>${html}</body></html>`, 'text/html')
  for (const r of regions) {
    const hits = r.sel ? [...doc.querySelectorAll(r.sel)] : [doc.querySelector(`[data-testid="${r.id}"]`)].filter((e): e is Element => !!e)
    for (const el of hits) {
      const gone = r.up && el.parentElement ? el.parentElement : el
      const dot = r.sep ? gone.previousElementSibling : null
      if (dot && dot.getAttribute('aria-hidden') === 'true' && (dot.textContent ?? '').trim() === '·') dot.remove()
      gone.remove()
    }
  }
  return doc.body.innerHTML
}
