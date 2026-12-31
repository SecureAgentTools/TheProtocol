/**
 * 84-PS, B11 (the Pocket discovery, 83-PD): after sign-in on a phone two notes ("Agent Activated", "Welcome back") covered the header's Needs
 * you, bell and microphone for about 4.5 s, because the stack is pinned top right on every page. In Pocket's shell the notes go to the
 * bottom, above the tab bar; on the desk the stack stands bottom right (91-CO). jsdom lays nothing out: the class is proven here by route, the
 * placement by the rule's source, and what the phone draws by the before/after shots in the hand-in.
 */
import { describe, it, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createMemoryHistory, createRouter } from 'vue-router'
import NotificationSystem from './NotificationSystem.vue'
import { floorOfBox, noticeFloor, setNoticeFloor, setSheetOpen } from '@/composables/useNoticeFloor'

const Page = { template: '<div />' }
async function mountAt(path: string | null) {
  if (path === null) return mount(NotificationSystem)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      // the real /pocket record carries meta.shell once and its children inherit it (router/index.ts)
      { path: '/pocket', component: Page, meta: { shell: 'pocket' }, children: [{ path: 'home', component: Page }, { path: 'ourchat/:id', component: Page }] },
      { path: '/mission-control', component: Page },
    ],
  })
  await router.push(path); await router.isReady()
  return mount(NotificationSystem, { global: { plugins: [router] } })
}
const stackOf = (w: Awaited<ReturnType<typeof mountAt>>) => w.find('[data-testid="nsys-stack"]')

describe('where the notice stack sits', () => {
  it.each(['/pocket/home', '/pocket/ourchat/abc'])('in Pocket (%s) it is the Pocket stack: bottom, above the tab bar', async (path) => {
    const w = await mountAt(path)
    expect(stackOf(w).classes()).toContain('nsys-stack--pocket')
  })

  it('on the desktop it stands bottom right, not in Pocket\'s stack (91-CO; the control)', async () => {
    const w = await mountAt('/mission-control')
    expect(stackOf(w).classes()).not.toContain('nsys-stack--pocket')
    expect(stackOf(w).classes()).toEqual(expect.arrayContaining(['nsys-stack--desk', 'right-4']))
  })

  it('with no router at all it mounts, shows a note and is not a Pocket stack', async () => {
    const w = await mountAt(null)
    ;(w.vm as any).success('Welcome back', 'Logged in')
    await flushPromises()
    expect(stackOf(w).classes()).not.toContain('nsys-stack--pocket')
    expect(w.find('[data-testid="toast"]').text()).toContain('Welcome back')
  })

  it('a note raised in Pocket is drawn inside the Pocket stack', async () => {
    const w = await mountAt('/pocket/home')
    ;(w.vm as any).success('Agent Activated', 'Now acting as Test')
    await flushPromises()
    expect(stackOf(w).find('[data-testid="toast"]').text()).toContain('Agent Activated')
  })
})

// 90-GD: the note of a sign-in that happens by itself must not lie over the bid field of an open sheet
describe('while a sheet is open', () => {
  afterEach(() => setSheetOpen(false))

  it('in Pocket the stack goes to the top, and comes back down when the sheet closes', async () => {
    const w = await mountAt('/pocket/home')
    expect(stackOf(w).classes()).not.toContain('nsys-stack--sheet')
    setSheetOpen(true); await flushPromises()
    expect(stackOf(w).classes()).toContain('nsys-stack--sheet')
    setSheetOpen(false); await flushPromises()
    expect(stackOf(w).classes()).not.toContain('nsys-stack--sheet')
  })

  it('on the desk nothing moves (the control)', async () => {
    const w = await mountAt('/mission-control')
    setSheetOpen(true); await flushPromises()
    expect(stackOf(w).classes()).not.toContain('nsys-stack--sheet')
  })

  it('the rule frees the bottom and keeps clear of the top edge', () => {
    const src = readFileSync(resolve(__dirname, 'NotificationSystem.vue'), 'utf8')
    const rule = src.match(/\.nsys-stack--pocket\.nsys-stack--sheet \{([^}]*)\}/)?.[1] ?? ''
    expect(rule).toMatch(/bottom:\s*auto/)
    expect(rule).toMatch(/top:\s*max\(0\.5rem, env\(safe-area-inset-top/)
  })
})

describe('the Pocket stack rule', () => {
  const src = readFileSync(resolve(__dirname, 'NotificationSystem.vue'), 'utf8')
  const rule = src.match(/\.nsys-stack--pocket \{([^}]*)\}/)?.[1] ?? ''
  const shell = readFileSync(resolve(__dirname, '../../views/pocket/PocketShell.vue'), 'utf8')

  it('frees the top, keeps both sides in the screen and lifts the stack above the tab bar and the safe area', () => {
    expect(rule).toMatch(/top:\s*auto/)
    expect(rule).toMatch(/left:\s*12px/)
    expect(rule).toMatch(/right:\s*12px/)
    const m = rule.match(/bottom:\s*max\(calc\(([\d.]+)rem \+ env\(safe-area-inset-bottom/)
    expect(m, 'a bottom offset in rem plus the safe area, never less').toBeTruthy()
    expect(Number(m![1])).toBeGreaterThanOrEqual(4.5)
  })

  it('and, when a thread has published where its composer is, above that plus a margin (the larger of the two wins)', () => {
    expect(rule).toMatch(/bottom:\s*max\([^;]*calc\(var\(--nsys-floor, 0px\) \+ 0\.5rem\)\)/)
  })

  it('the tab bar it clears is one rem-sized row, shorter than that offset', () => {
    // bar = 0.3rem padding twice + a button of an icon (1.3rem), a 0.16rem gap and one label line: well under 4.75rem
    expect(shell).toMatch(/\.pk-bar \{[^}]*bottom: 0;/)
    expect(shell).toMatch(/\.pk-bar \{[^}]*padding: 0\.3rem 0\.4rem; padding-bottom: calc\(0\.3rem \+ env\(safe-area-inset-bottom/)
  })

  it('is set by the shell marker on the /pocket route record, which every Pocket route inherits', () => {
    const router = readFileSync(resolve(__dirname, '../../router/index.ts'), 'utf8')
    expect(router).toMatch(/path: '\/pocket',\s*component: \(\) => import\('@\/views\/pocket\/PocketShell\.vue'\),[\s\S]{0,300}?shell: 'pocket'/)
  })
})

describe('a note over a thread keeps clear of the composer (84-PS follow-up to B11)', () => {
  afterEach(() => setNoticeFloor(0))

  it('floorOfBox: the distance from the screen bottom to the top of the box; a box with no size keeps nothing clear', () => {
    expect(floorOfBox(700, 120, 844)).toBe(144)         // a composer 120 px tall, its bottom 24 px above the screen's (the tab bar)
    expect(floorOfBox(400, 120, 844)).toBe(444)         // the keyboard's lift moved it up: the floor rises with it
    expect(floorOfBox(700, 0, 844)).toBe(0)             // hidden / not laid out
    expect(floorOfBox(900, 120, 844)).toBe(0)           // below the screen
    expect(floorOfBox(NaN, 120, 844)).toBe(0)
    expect(floorOfBox(700, 120, 0)).toBe(0)
  })

  it('setNoticeFloor takes only a positive, finite number', () => {
    setNoticeFloor(143.6); expect(noticeFloor.value).toBe(144)
    setNoticeFloor(-5); expect(noticeFloor.value).toBe(0)
    setNoticeFloor(Number.NaN); expect(noticeFloor.value).toBe(0)
  })

  it('in Pocket a published floor reaches the stack as --nsys-floor; with none published the stack carries no style', async () => {
    const w = await mountAt('/pocket/ourchat/abc')
    expect(stackOf(w).attributes('style') ?? '').not.toContain('--nsys-floor')
    setNoticeFloor(300); await flushPromises()
    expect(stackOf(w).attributes('style')).toContain('--nsys-floor: 300px')
    setNoticeFloor(0); await flushPromises()
    expect(stackOf(w).attributes('style') ?? '').not.toContain('--nsys-floor')
  })

  it('on the desktop it keeps above a published floor too, without becoming the Pocket stack (91-CO)', async () => {
    const w = await mountAt('/mission-control')
    setNoticeFloor(300); await flushPromises()
    expect(stackOf(w).attributes('style')).toContain('--nsys-floor: 300px')
    expect(stackOf(w).classes()).toContain('nsys-stack--desk')
    expect(stackOf(w).classes()).not.toContain('nsys-stack--pocket')
  })
})
