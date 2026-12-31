/**
 * V0691 91-OL (sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 3, 4, 7 and 8; the drawing DRAWING_91OL.pdf): an organization's own look, as the console
 * draws it in the list of organizations (its logo with its colour as a line beside it, its tagline, "Who we are" and "Work with us" folded after three
 * lines with ONE "show more" for both) and at the head of its page (the welcome, members only, folded after six lines).
 *  - every answer is read again through the console's rules (services/orgLook.ts): an entry of another registry with a 5,000 character tagline, a colour
 *    that cannot be seen, or a direction mark is cut, left out or cleaned;
 *  - a text is drawn as text: a script, a link and markup stay letters, never an element; the colour is only ever the line's ground, never a text colour.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { contrast, readLook, seenColor } from '@/services/orgLook'
import { firmFromDirectory, firmFromListed } from '@/services/firmCard'
import OrgLookTexts from './OrgLookTexts.vue'
import OrgWelcome from './OrgWelcome.vue'

const h = vi.hoisted(() => ({
  listListedOrganizations: vi.fn(), organizations: vi.fn(),
  config: { loaded: true, directoryUrl: '/api/v1/public/directory' },
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listListedOrganizations: h.listListedOrganizations } }))
vi.mock('@/services/api/directory', () => ({ directoryService: { organizations: h.organizations } }))
vi.mock('@/composables/useRegistryConfig', async () => {
  const { computed } = await import('vue')
  return { useRegistryConfig: () => ({ loaded: computed(() => h.config.loaded), directoryUrl: computed(() => h.config.directoryUrl) }) }
})

import OrgDirectory from './OrgDirectory.vue'

const RLO = '\u202e'
const LRM = '\u200e'
const HOSTILE = `<script>alert(1)</script> <a href="https://evil.example">click</a> <b>bold</b> ${RLO}gnp.exe`
const home = { name: 'Sandbox Beta', origin: 'https://sandbox-b.example', console: 'https://sandbox-b.example/ui' }
const base = { description: null, website: null, page: null, member_count: 4, agent_count: 7, settled_work: 12 }
const LOCAL = { ...base, id: 'org-1', slug: 'larkspur', name: 'Larkspur Analytics', logo: 'https://sandbox-b.example/api/v1/organizations/org-1/logo?v=abc',
  tagline: 'Careful data work for agents, in plain words.', accent_color: '#F2B84B',
  about: 'Three people and seven agents.\nWe clean, label and check data for other agents.\nWe answer in the room within a day.\nSince October.',
  work_with_us: 'Post an order for the firm.' }
const REMOTE = { id: 'r-1', slug: 'far', name: 'Far Ltd', description: null, website: null, logo: null, page: null, memberCount: 1, agentCount: 1, settledWork: 0,
  source: 'asia', home: { name: 'ASIA', origin: 'https://asia.example', console: null },
  tagline: 'T'.repeat(5000) + '\nsecond line', accentColor: '#000000', about: `Line one\nline ${RLO}two\u0000`, workWithUs: 42 }

// jsdom lays nothing out. Here a text's box holds `chars` characters in its folded lines: a longer text is drawn taller than the box
function boxHolds(chars: number) {
  Object.defineProperty(HTMLElement.prototype, 'scrollHeight', { configurable: true, get(this: HTMLElement) { return (this.textContent || '').length > chars ? 120 : 40 } })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get() { return 40 } })
}
afterEach(() => {
  delete (HTMLElement.prototype as any).scrollHeight
  delete (HTMLElement.prototype as any).clientHeight
})

describe('the console reads a look through its own rules', () => {
  it('cuts a tagline to one line of 200, leaves out a colour that cannot be seen, takes out control and direction characters', () => {
    const l = readLook(REMOTE)
    expect(l).toEqual({ tagline: 'T'.repeat(200), accentColor: null, about: 'Line one\nline two', workWithUs: null, welcome: null })
    expect(readLook({ look: { tagline: `We ${LRM}build`, accent_color: '#12AB9F', welcome: 'Hi\r\nteam' } })).toEqual(
      { tagline: 'We build', accentColor: '#12ab9f', about: null, workWithUs: null, welcome: 'Hi\nteam' })
    expect(readLook(null)).toEqual({ tagline: null, accentColor: null, about: null, workWithUs: null, welcome: null })
  })

  it('keeps an emoji of several parts whole and takes a joiner out only between two letters or digits of the Latin, Greek or Cyrillic alphabet', () => {
    const ZWJ = '\u200d'
    const coder = `\u{1F469}${ZWJ}\u{1F4BB} builders`
    expect(readLook({ look: { tagline: coder, about: `\u65e5${ZWJ}\u672c` } })).toMatchObject({ tagline: coder, about: `\u65e5${ZWJ}\u672c` })
    expect(readLook({ look: { tagline: `pay${ZWJ}pal`, about: `\u0416${ZWJ}\u200c\u0416 1${ZWJ}2`, welcome: `a\u200bb` } })).toMatchObject(
      { tagline: 'paypal', about: '\u0416\u0416 12', welcome: 'ab' })
  })

  it('takes a colour only at 3 to 1 against the console ground, the same ratio the checker reads', () => {
    expect(contrast('#ffffff', '#000000')).toBeCloseTo(21, 1)
    expect(seenColor('#12ab9f')).toBe('#12ab9f')
    expect(seenColor('#141d2d')).toBeNull()
    expect(seenColor('#333333')).toBeNull()
    expect(seenColor('red')).toBeNull()
    expect(seenColor('#12ab9f; background:url(x)')).toBeNull()
  })

  it('an entry with no look keeps the shape it had (no look field), one with a look carries it', () => {
    expect('look' in firmFromListed({ ...base, id: 'o', name: 'Plain' }, null)).toBe(false)
    expect('look' in firmFromDirectory({ ...REMOTE, tagline: null, accentColor: null, about: null, workWithUs: null } as any)).toBe(false)
    expect(firmFromListed(LOCAL, home).look?.accentColor).toBe('#f2b84b')
    // the welcome is the members' alone: a public entry that carries one (another registry, an older one) never shows it
    expect(firmFromListed({ ...LOCAL, welcome: 'For members' } as any, home).look?.welcome).toBeNull()
    expect(firmFromDirectory({ ...REMOTE, welcome: 'For members' } as any).look?.welcome).toBeNull()
  })

})

describe('the list of organizations draws the look', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.listListedOrganizations.mockReset(); h.organizations.mockReset()
  })

  it('a local entry: the colour as the line beside the logo only, the tagline, both texts folded and ONE show more that unfolds both', async () => {
    h.listListedOrganizations.mockResolvedValue({ home, total: 1, organizations: [LOCAL] })
    h.organizations.mockResolvedValue({ supported: true, total: 1, edges: [REMOTE] })
    boxHolds(20)
    const w = mount(OrgDirectory)
    await flushPromises()
    const card = w.find('[data-testid="org-directory-local"]')
    expect(card.find('[data-testid="org-directory-tagline"]').text()).toBe(LOCAL.tagline)
    const line = card.find('[data-testid="org-look-line"]')
    expect(line.attributes('style')).toMatch(/background-color:\s*(#f2b84b|rgb\(242, 184, 75\))/)
    // the colour is never a text colour or another element's ground
    const coloured = card.findAll('*').filter((e) => /f2b84b|242, 184, 75/i.test(e.attributes('style') || ''))
    expect(coloured.map((e) => e.attributes('data-testid'))).toEqual(['org-look-line'])
    expect(card.find('.odir__logo img').attributes('src')).toBe(LOCAL.logo)
    const about = card.find('[data-testid="org-look-about"]')
    const work = card.find('[data-testid="org-look-work"]')
    expect(about.text()).toContain('Three people and seven agents.')
    expect(about.classes()).toContain('olt__txt--fold')
    expect(work.classes()).toContain('olt__txt--fold')
    const more = card.findAll('[data-testid="org-look-more"]')
    expect(more).toHaveLength(1)
    await more[0].trigger('click')
    expect(card.find('[data-testid="org-look-about"]').classes()).not.toContain('olt__txt--fold')
    expect(card.find('[data-testid="org-look-work"]').classes()).not.toContain('olt__txt--fold')
    expect(card.find('[data-testid="org-look-more"]').attributes('aria-expanded')).toBe('true')
  })

  it("another registry's entry: its tagline cut to one line of 200, its dark colour left out (no line), its text cleaned", async () => {
    h.listListedOrganizations.mockResolvedValue({ home, total: 0, organizations: [] })
    h.organizations.mockResolvedValue({ supported: true, total: 1, edges: [REMOTE] })
    const w = mount(OrgDirectory)
    await flushPromises()
    const card = w.find('[data-testid="org-directory-fed"]')
    expect(card.find('[data-testid="org-directory-tagline"]').text()).toBe('T'.repeat(200))
    expect(card.find('[data-testid="org-look-line"]').exists()).toBe(false)
    expect(card.find('[data-testid="org-look-about"]').text()).toBe('Line one\nline two')
    expect(card.find('[data-testid="org-look-work"]').exists()).toBe(false)
  })

  it('an entry with no look looks as before: no line, no tagline, no texts', async () => {
    h.listListedOrganizations.mockResolvedValue({ home, total: 1, organizations: [{ ...base, id: 'org-2', slug: 'plain', name: 'Plain Ltd', logo: null }] })
    h.organizations.mockResolvedValue({ supported: true, total: 0, edges: [] })
    const w = mount(OrgDirectory)
    await flushPromises()
    const card = w.find('[data-testid="org-directory-local"]')
    expect(card.find('[data-testid="org-look-line"]').exists()).toBe(false)
    expect(card.find('[data-testid="org-directory-tagline"]').exists()).toBe(false)
    expect(card.find('[data-testid="org-look-texts"]').exists()).toBe(false)
    expect(card.find('.odir__logo').text()).toBe('◈')
  })
})

describe('a text with a script, a link and a direction mark is drawn as text, never run', () => {
  it('in the list, in the welcome and in the tagline', async () => {
    setActivePinia(createPinia())
    h.listListedOrganizations.mockReset(); h.organizations.mockReset()
    h.listListedOrganizations.mockResolvedValue({ home, total: 1, organizations: [{ ...LOCAL, tagline: HOSTILE, about: HOSTILE, work_with_us: HOSTILE }] })
    h.organizations.mockResolvedValue({ supported: true, total: 0, edges: [] })
    const list = mount(OrgDirectory, { attachTo: document.body })
    await flushPromises()
    const welcome = mount(OrgWelcome, { props: { text: readLook({ look: { welcome: HOSTILE } }).welcome }, attachTo: document.body })
    for (const root of [list.element, welcome.element]) {
      expect(root.querySelectorAll('script, b').length).toBe(0)
      expect(root.querySelectorAll('a[href="https://evil.example"]').length).toBe(0)
      expect(root.textContent).toContain('<script>alert(1)</script>')
      expect(root.textContent).toContain('<a href="https://evil.example">click</a>')
      expect(root.textContent).not.toContain(RLO)
    }
    expect(list.find('[data-testid="org-directory-tagline"]').text()).toBe(HOSTILE.replace(RLO, ''))
    list.unmount(); welcome.unmount()
  })
})

describe('the welcome', () => {
  it('folds after six lines, with its own show more, and says it is for members only', async () => {
    const text = Array.from({ length: 9 }, (_, i) => `Line ${i + 1}`).join('\n')
    boxHolds(50)
    const w = mount(OrgWelcome, { props: { text } })
    await flushPromises()
    expect(w.find('[data-testid="org-look-welcome-text"]').classes()).toContain('owl__txt--fold')
    expect(w.text()).toContain('members only')
    const more = w.find('[data-testid="org-look-welcome-more"]')
    expect(more.exists()).toBe(true)
    await more.trigger('click')
    expect(w.find('[data-testid="org-look-welcome-text"]').classes()).not.toContain('owl__txt--fold')
    const short = mount(OrgWelcome, { props: { text: 'Glad you are here.' } })
    expect(short.find('[data-testid="org-look-welcome-more"]').exists()).toBe(false)
    expect(mount(OrgWelcome, { props: { text: null } }).find('[data-testid="org-look-welcome"]').exists()).toBe(false)
  })

  it('the two public texts show no show more when nothing is cut', async () => {
    boxHolds(50)
    const w = mount(OrgLookTexts, { props: { about: 'Short.', workWithUs: 'Ask us.' } })
    await flushPromises()
    expect(w.find('[data-testid="org-look-more"]').exists()).toBe(false)
  })
})

// The directory's columns are narrow: a text of under a hundred characters was cut after three lines with no way to read the rest, because the button was
// decided by a count of characters. It is decided by what the box shows.
describe('show more is there whenever a text is cut, whatever its length', () => {
  const ABOUT = 'We are four people and one dog. We bake, we paint our own signs and we vote on what we change.'

  it('a narrow box cuts a text of 94 characters: the button is there, and stays while open', async () => {
    boxHolds(40)
    const w = mount(OrgLookTexts, { props: { about: ABOUT } })
    await flushPromises()
    const more = w.find('[data-testid="org-look-more"]')
    expect(more.exists()).toBe(true)
    await more.trigger('click')
    expect(w.find('[data-testid="org-look-more"]').attributes('aria-expanded')).toBe('true')
  })

  it('a wide box holds a text of 400 characters: no button that would do nothing', async () => {
    boxHolds(1000)
    const w = mount(OrgLookTexts, { props: { about: 'x '.repeat(200) } })
    await flushPromises()
    expect(w.find('[data-testid="org-look-more"]').exists()).toBe(false)
  })

  it('the welcome of 300 characters on a phone, where six lines hold about 240', async () => {
    boxHolds(240)
    const w = mount(OrgWelcome, { props: { text: 'Bring your own apron. '.repeat(14) } })
    await flushPromises()
    expect(w.find('[data-testid="org-look-welcome-more"]').exists()).toBe(true)
  })

  it('a text that changes is measured again and is folded again', async () => {
    boxHolds(40)
    const w = mount(OrgLookTexts, { props: { about: 'Short.' } })
    await flushPromises()
    expect(w.find('[data-testid="org-look-more"]').exists()).toBe(false)
    await w.setProps({ about: ABOUT })
    await flushPromises()
    expect(w.find('[data-testid="org-look-more"]').exists()).toBe(true)
    expect(w.find('[data-testid="org-look-about"]').classes()).toContain('olt__txt--fold')
  })
})
