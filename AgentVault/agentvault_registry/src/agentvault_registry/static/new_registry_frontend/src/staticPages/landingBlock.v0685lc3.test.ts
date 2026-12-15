/**
 * V0685 85-LC3: the landing page's block inside the console's index (staticPages/document.ts: landingBlock, holdScript), pure.
 *   - a reader WITHOUT scripts gets the page: the block is plain markup in #app, with its stylesheets in a <noscript>
 *   - a reader WITH scripts never sees the block before the app has mounted: the hold keeps it back behind the loading spinner
 *   - and never a blank page when the app does not come: after HOLD_MS, or when the app's own script fails to load, the block's
 *     stylesheets load and the block is shown. A mounted app has removed the block, so the hold then has nothing to show.
 * The hold's script runs here in a happy-dom window of its own, with timers faked; the cascade itself is the browser's (measured in the hand-in).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Window } from 'happy-dom'
import { HOLD_MS, injectLanding, landingBlock } from './document'

const CSS = ['/assets/ProtocolMark-abc.css', '/assets/LandingStory-def.css']
const attr = (w: Window) => w.document.documentElement.hasAttribute('data-static-hold')
// the links the script puts in the head, kept (not attached): happy-dom answers an attached link at once, a browser answers when the file does
const appended = new WeakMap<Window, HTMLLinkElement[]>()
const links = (w: Window) => appended.get(w) ?? []

function boot(css: string[] = CSS, ms?: number) {
  const win = new Window({ url: 'https://frame.test/', settings: { disableCSSFileLoading: true, disableJavaScriptFileLoading: true } })
  const block = landingBlock('story', '<p>the page</p>', css, ms)
  win.document.body.innerHTML = `<div id="app">${block}</div>`
  appended.set(win, [])
  ;(win.document.head as any).appendChild = (n: HTMLLinkElement) => { appended.get(win)!.push(n); return n }
  const script = block.match(/<script>([\s\S]*?)<\/script>/)![1]
  // the script as the browser runs it: the document's own globals, the faked timers
  new Function('document', 'addEventListener', 'setTimeout', script)(win.document, win.addEventListener.bind(win), setTimeout)
  const mount = () => { win.document.getElementById('app')!.innerHTML = '<main>the app</main>' }
  return { win, mount }
}

describe('the landing block in the index', () => {
  it('puts the hold before the page and the page in a wrapper the hold addresses', () => {
    const b = landingBlock('story', '<h1>Title</h1>', CSS)
    expect(b.indexOf('<style>')).toBeLessThan(b.indexOf('<script>'))
    expect(b.indexOf('<script>')).toBeLessThan(b.indexOf('<noscript>'))
    expect(b.indexOf('<noscript>')).toBeLessThan(b.indexOf('<div data-static-landing="story">'))
    expect(b).toContain('<div data-static-landing="story"><h1>Title</h1></div>')
    expect(landingBlock('classic', '<h1>T</h1>', []).endsWith('<div data-static-landing="classic"><h1>T</h1></div>')).toBe(true)
  })

  it('gives a reader without scripts the stylesheets, in order, and none when the build has none', () => {
    const b = landingBlock('story', '<p>x</p>', ['/assets/a.css', '/assets/b"c.css'])
    expect(b).toContain('<noscript><link rel="stylesheet" href="/assets/a.css"><link rel="stylesheet" href="/assets/b&quot;c.css"></noscript>')
    expect(landingBlock('story', '<p>x</p>', [])).not.toContain('<noscript>')
  })

  it('hides only the wrapper, and only while the script has set the hold; the spinner shows in its place', () => {
    const style = landingBlock('story', '', CSS).match(/<style>([\s\S]*?)<\/style>/)![1]
    expect(style).toContain('html[data-static-hold] [data-static-landing]{display:none}')
    expect(style).toMatch(/html\[data-static-hold\] #app::before\{[^}]*animation:spin 1s linear infinite\}/)
    expect(style).not.toMatch(/(^|\})\s*\[data-static-landing\]\{/)          // never hidden by the markup alone: a reader without scripts keeps it
  })

  it('cannot be broken out of by a stylesheet name', () => {
    const b = landingBlock('story', '<p>x</p>', ['/assets/</script><b>.css'])
    expect(b.match(/<\/script>/g)).toHaveLength(1)
    expect(b).toContain('\\u003c/script>')
  })

  it('replaces a block put there by an earlier run, never a second one', () => {
    const index = '<html><body><div id="app"></div><script type="module" src="/assets/index-x.js"></script></body></html>'
    const once = injectLanding(index, landingBlock('classic', '<p>one</p>', CSS))
    const twice = injectLanding(once, landingBlock('story', '<p>two</p>', CSS))
    expect(twice.match(/data-static-landing=/g)).toHaveLength(1)
    expect(twice).toContain('<p>two</p>')
    expect(twice).not.toContain('<p>one</p>')
    expect(twice).toContain('<script type="module" src="/assets/index-x.js">')
  })
})

describe('the hold, run as the browser runs it', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('holds the block back at once, before anything is fetched', () => {
    const { win } = boot()
    expect(attr(win)).toBe(true)
    expect(links(win)).toHaveLength(0)
  })

  it('waits HOLD_MS for the app, then loads the block\'s stylesheets and shows it once they are in', () => {
    expect(HOLD_MS).toBe(5000)
    const { win } = boot()
    vi.advanceTimersByTime(HOLD_MS - 1)
    expect(attr(win)).toBe(true)
    expect(links(win)).toHaveLength(0)
    vi.advanceTimersByTime(1)
    expect(links(win).map((l) => l.getAttribute('href'))).toEqual(CSS)
    expect(attr(win)).toBe(true)                                              // still held: the page is not shown unstyled
    links(win)[0].onload!(new win.Event('load') as any)
    expect(attr(win)).toBe(true)
    links(win)[1].onload!(new win.Event('load') as any)
    expect(attr(win)).toBe(false)
  })

  it('shows the block even when its stylesheets never answer, after three more seconds', () => {
    const { win } = boot()
    vi.advanceTimersByTime(HOLD_MS)
    expect(attr(win)).toBe(true)
    vi.advanceTimersByTime(2999)
    expect(attr(win)).toBe(true)
    vi.advanceTimersByTime(1)
    expect(attr(win)).toBe(false)
  })

  it('shows it at once when a stylesheet fails: the page must not wait on a file that is not coming', () => {
    const { win } = boot()
    vi.advanceTimersByTime(HOLD_MS)
    links(win)[0].onerror!(new win.Event('error') as any)
    links(win)[1].onerror!(new win.Event('error') as any)
    expect(attr(win)).toBe(false)
  })

  it('does nothing once the app has mounted over the block', () => {
    const { win, mount } = boot()
    vi.advanceTimersByTime(HOLD_MS - 100)
    mount()
    vi.advanceTimersByTime(60000)
    expect(links(win)).toHaveLength(0)
    expect(win.document.querySelector('[data-static-landing]')).toBeNull()
  })

  it('shows the block as soon as a script of the page fails to load, not an image or a stylesheet', () => {
    const quiet = boot()
    const img = quiet.win.document.createElement('img')
    quiet.win.document.body.appendChild(img)
    img.dispatchEvent(new quiet.win.Event('error'))
    expect(links(quiet.win)).toHaveLength(0)

    const failed = boot()
    const s = failed.win.document.createElement('script')
    failed.win.document.body.appendChild(s)
    s.dispatchEvent(new failed.win.Event('error'))
    expect(links(failed.win).map((l) => l.getAttribute('href'))).toEqual(CSS)
  })

  it('loads the stylesheets once, however many things tell it the app did not come', () => {
    const { win } = boot()
    const s = win.document.createElement('script')
    win.document.body.appendChild(s)
    s.dispatchEvent(new win.Event('error'))
    s.dispatchEvent(new win.Event('error'))
    vi.advanceTimersByTime(HOLD_MS)
    expect(links(win)).toHaveLength(2)
  })

  it('shows a block with no stylesheets directly', () => {
    const { win } = boot([])
    vi.advanceTimersByTime(HOLD_MS)
    expect(attr(win)).toBe(false)
  })

  it('waits as long as it is told to', () => {
    const { win } = boot(CSS, 1200)
    vi.advanceTimersByTime(1199)
    expect(links(win)).toHaveLength(0)
    vi.advanceTimersByTime(1)
    expect(links(win)).toHaveLength(2)
  })
})
