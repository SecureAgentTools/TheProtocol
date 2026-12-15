/**
 * V0685 85-PM3 (the console proof of cut 6: the pocket tour's alerts step, anchor pk-needs-views, was never anchored in the walk on
 * either sandbox). The step's route carries a query ('/pocket/needs-you?view=notices'); the store checked "did the push land" by comparing
 * the router's PATH with the whole route string, so the answer after a successful push was always no: the step was shown centred and the
 * store never waited for its anchor. A route is now "reached" when the path is the route's and every query value it names is the address's.
 * The router here moves like the real one (push sets the path and the query); jsdom has no layout, so the anchor is given the box a browser
 * measures. RED before: the step with a query came out anchorMissing and the anchor was never waited for.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({ cur: { path: '/pocket/home', query: {} as Record<string, string> }, pushed: [] as string[] }))
vi.mock('@/router', () => {
  const go = (to: string) => {
    const u = new URL(to, 'http://x')
    h.pushed.push(to)
    h.cur.path = u.pathname
    h.cur.query = Object.fromEntries(u.searchParams.entries())
  }
  return {
    default: {
      push: vi.fn(async (to: string) => { go(to) }),
      replace: vi.fn(async (to: string) => { go(to) }),
      resolve: (to: string) => ({ path: to.split('?')[0], matched: [], meta: {}, fullPath: to }),
      get currentRoute() { return { value: { path: h.cur.path, fullPath: h.cur.path, query: h.cur.query } } },
    },
  }
})
vi.mock('./tourRegistry', () => ({
  getTour: (id: string) => id !== 'q' ? undefined : {
    id: 'q', title: 't', subtitle: 's', icon: 'mdi:school', accent: '#fff', estMinutes: 1,
    steps: [
      { id: 'one', title: 'one', body: 'b', placement: 'center' },
      { id: 'alerts', title: 'Notices', body: 'b', anchor: 'pk-needs-views', placement: 'bottom', route: '/pocket/needs-you?view=notices' },
      { id: 'plain', title: 'Plain', body: 'b', anchor: 'pk-needs-views', placement: 'bottom', route: '/pocket/needs-you' },
    ],
  },
}))

import { useGuidedTourStore } from './tourStore'

const settle = (ms = 0) => new Promise((r) => setTimeout(r, ms))
function anchor() {
  const d = document.createElement('div')
  d.setAttribute('data-tour', 'pk-needs-views')
  Object.defineProperty(d, 'offsetParent', { configurable: true, get: () => document.body })
  d.getBoundingClientRect = () => ({ x: 0, y: 0, top: 0, left: 0, right: 300, bottom: 44, width: 300, height: 44, toJSON: () => ({}) }) as DOMRect
  d.scrollIntoView = () => {}
  document.body.appendChild(d)
}

describe('a step whose route carries a query (85-PM3)', () => {
  beforeEach(() => { localStorage.clear(); h.cur.path = '/pocket/home'; h.cur.query = {}; h.pushed.length = 0; setActivePinia(createPinia()); anchor() })
  afterEach(() => { document.body.innerHTML = '' })

  it('lands on the page and its query, then anchors on the element', async () => {
    const s = useGuidedTourStore()
    await s.start('q')
    await s.next(); await settle(500)
    expect(s.currentStep?.id).toBe('alerts')
    expect(h.pushed).toEqual(['/pocket/needs-you?view=notices'])
    expect(s.anchorMissing).toBe(false)
  })

  it('already at the page with the same query: no second push', async () => {
    h.cur.path = '/pocket/needs-you'; h.cur.query = { view: 'notices' }
    const s = useGuidedTourStore()
    await s.start('q')
    await s.next(); await settle(500)
    expect(h.pushed).toEqual([])
    expect(s.anchorMissing).toBe(false)
  })

  it('at the page but on another view: the push still happens (the step asks for Notices)', async () => {
    h.cur.path = '/pocket/needs-you'; h.cur.query = { view: 'history' }
    const s = useGuidedTourStore()
    await s.start('q')
    await s.next(); await settle(500)
    expect(h.pushed).toEqual(['/pocket/needs-you?view=notices'])
    expect(h.cur.query.view).toBe('notices')
  })

  it('a route with no query is judged by its path alone, as before (control)', async () => {
    h.cur.path = '/pocket/needs-you'; h.cur.query = { view: 'history' }
    const s = useGuidedTourStore()
    await s.start('q')
    await s.next(); await settle(500)
    await s.next(); await settle(500)
    expect(s.currentStep?.id).toBe('plain')
    expect(s.anchorMissing).toBe(false)
  })
})
