/**
 * V0685 85-LC3: the STORY landing page in the static step (staticPages/render.ts: renderStoryLanding, STORY_LIVE; pages.ts: STORY_LANDING).
 * Rendered from its own view (views/landing/LandingStory.vue) by Vue's server renderer, no browser, no network:
 *   - it carries the story page's own text (the headline's fixed start and the section title only the story page has; no copy that the polish may change) and all seven of its sections
 *   - none of its live regions: the figures, the status, the strips, the release strings, the glitch overlay and every canvas; and no figure
 *     left as its placeholder dash (the app fills them when it mounts)
 *   - the gate it passes is the generator's own (pageGate with STORY_LANDING), and it refuses what it must
 *   - the value-word rule of the console: no stake word, no token word
 */
import { beforeAll, describe, expect, it } from 'vitest'
import { installNoNetwork } from './noNetwork'
import { STORY_LANDING } from './pages'
import { omitRegions, pageGate, pageText } from './document'
import { STORY_LIVE } from './render'

beforeAll(() => { installNoNetwork(globalThis as any) })

const SECTIONS = ['what-it-is', 'it-runs', 'who-answers', 'connect', 'blueprints', 'check', 'architecture', 'run-your-own']

describe('the story landing page, rendered for readers without JavaScript', () => {
  it('carries the story page and passes its gate', async () => {
    const { renderStoryLanding } = await import('./render')
    const out = await renderStoryLanding()
    const text = pageText(out.body)
    expect(pageGate(text, STORY_LANDING), text.slice(0, 300)).toEqual([])
    expect(out.body).toContain('data-testid="landing-story"')
    for (const s of SECTIONS) expect(out.body, s).toContain(`data-testid="story-section-${s}"`)
    expect(text).toContain('The operating system for')
    expect(text).not.toContain('A five-pillar distributed system')                    // the classic page's own phrase
    expect(out.title).toMatch(/^The operating system for \S/)
    expect(out.description.length).toBeGreaterThan(40)
  }, 120000)

  it('leaves out every live region, the overlay and the canvases, and keeps every static label next to them', async () => {
    const { renderStoryLanding } = await import('./render')
    const out = await renderStoryLanding()
    for (const r of STORY_LIVE.filter((x) => x.id)) expect(out.body, r.id).not.toContain(`data-testid="${r.id}"`)
    expect(out.body).not.toContain('<canvas')
    expect(out.body).not.toContain('class="gx"')
    expect(out.body).not.toContain('data-static="omit"')
    const text = pageText(out.body)
    // where only the figure went, the label stays; where a label could not stand without its figure (a fee row), the row went whole
    for (const kept of ['Python SDK', 'TP-PROXY', 'Active development', 'ISO/IEC 42001', 'Supply, live']) expect(text, kept).toContain(kept)
    for (const gone of ['On this registry', 'To another registry']) expect(text, gone).not.toContain(gone)
    expect(text).not.toMatch(/(?:^|\s)–(?:\s|$)/)
    expect(text).not.toMatch(/(?:Beta|Active development) ·/)                         // the dot that joined a label to its release string went with the string
  }, 120000)

  it('has no stake word and no token word (the console\'s value-word rule)', async () => {
    const { renderStoryLanding } = await import('./render')
    const text = pageText((await renderStoryLanding()).body)
    expect(text).not.toMatch(/\b(?:un)?stak(?:e|ed|es|er|ers|ing)?\b/i)
    expect(text).not.toMatch(/\btokens?\b/i)
  }, 120000)
})

describe('the gate the story page is held to', () => {
  const good = `${'x '.repeat(1600)} The operating system for. A person stays answerable.`
  it('passes a page with its text and none of its live data', () => {
    expect(pageGate(good, STORY_LANDING)).toEqual([])
  })
  it('refuses a page that lost its text or its phrases', () => {
    expect(pageGate('short', STORY_LANDING).join(';')).toContain('fewer than 3000')
    expect(pageGate('x '.repeat(1600), STORY_LANDING).join(';')).toContain('no "A person stays answerable"')
  })
  it('names the live data it keeps out: the four figures, the status and the strips, the ISO count and the status link', () => {
    for (const live of ['Registries live', 'Agents on the ledger', 'Ledger events', 'Supply drift', 'Reading the services', 'AGORA · LISTINGS',
      'Self-assessed against', 'Status page']) expect(STORY_LANDING.absent, live).toContain(live)
    expect(STORY_LANDING.noPlaceholder).toBe(true)
    expect(STORY_LANDING.minText).toBe(3000)
  })
  it.each(STORY_LANDING.absent!)('refuses live data: "%s"', (live) => {
    expect(pageGate(`${good} ${live}`, STORY_LANDING).join(';')).toContain(`live data "${live}"`)
  })
  it('refuses a figure left as its placeholder dash, and not a dash inside a word or a range', () => {
    expect(pageGate(`${good} Live · –`, STORY_LANDING).join(';')).toContain('placeholder dash')
    expect(pageGate(`${good} – sources`, STORY_LANDING).join(';')).toContain('placeholder dash')
    expect(pageGate(`${good} one–two and a re-sync – then more`, STORY_LANDING).join(';')).toContain('placeholder dash')   // the spaced dash is the placeholder
    expect(pageGate(`– sources ${good}`, STORY_LANDING).join(';')).toContain('placeholder dash')                        // one that opens the text
    expect(pageGate(`${good} a figure of –5 below`, STORY_LANDING)).toEqual([])                                         // a sign, not a placeholder
    expect(pageGate(`${good} one–two`, STORY_LANDING)).toEqual([])
  })
})

describe('leaving out the regions only a browser can fill', () => {
  const html = '<div><p data-testid="a">keep</p><dl><div><dt>Label</dt><dd data-testid="fig">–</dd></div><div><dt>Other</dt><dd>2</dd></div></dl>'
    + '<p><span>Beta</span><span aria-hidden="true">·</span><span data-testid="rel">–</span></p>'
    + '<p><span>Plain</span><span>·</span><span data-testid="rel2">–</span></p><canvas></canvas><b class="gx">overlay</b><canvas></canvas></div>'
  it('removes the element a test id names, and nothing else', () => {
    const out = omitRegions(html, [{ id: 'a' }])
    expect(out).not.toContain('keep')
    expect(out).toContain('Label')
  })
  it('removes the parent row with `up`: the label does not stay without its figure', () => {
    const out = omitRegions(html, [{ id: 'fig', up: true }])
    expect(out).not.toContain('Label')
    expect(out).toContain('Other')
  })
  it('removes the separator dot before the element with `sep`, only when it is a hidden dot', () => {
    const out = omitRegions(html, [{ id: 'rel', sep: true }, { id: 'rel2', sep: true }])
    expect(out).toContain('<span>Beta</span></p>')
    expect(out).toContain('<span>Plain</span><span>·</span></p>')                   // not a hidden separator: left alone
  })
  it('removes every match of a selector, and a missing region is no error', () => {
    const out = omitRegions(html, [{ sel: 'canvas' }, { sel: '.gx' }, { id: 'absent' }])
    expect(out).not.toContain('<canvas')
    expect(out).not.toContain('overlay')
    expect(out).toContain('keep')
  })
})
