/**
 * V0686 86-FX, Administration > Files (#/admin/files): every file uploaded to this registry, drawn from the two reads the page
 * makes (GET /admin/files and /admin/files/summary). The storage by kind, the disk against the rows with the files named either
 * way, the top uploaders, 30 days, the two quotas, the tree (kind, then uploader, then room or organization), the list with its
 * filters, search and pages, and a file's detail with every field and a link to each page it names. A chat file's content is
 * never shown, and its detail says who can read it. A failed read says it failed. The page asks only GETs.
 * RED on 60a86699b: the page, its reads and its route do not exist.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import fs from 'node:fs'
import path from 'node:path'

const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a) }, default: {} }))

import AdminFiles from './AdminFiles.vue'

const SRC = path.resolve(__dirname, '..')
const dev12 = { key: 'dev:12', kind: 'developer', developer: { id: 12, name: 'Ada Admin', email: 'ada@files.dev' }, agent: null, remote: null, host: null }
const dev14 = { key: 'dev:14', kind: 'developer', developer: { id: 14, name: 'Bo Builder', email: 'bo@files.dev' }, agent: null, remote: null, host: null }
const agt = { key: 'agt:did:theprotocol:eu:a1', kind: 'agent', developer: null,
  agent: { did: 'did:theprotocol:eu:a1', name: 'Scout', developer: { id: 14, name: 'Bo Builder', email: 'bo@files.dev' } }, remote: null, host: null }
const rem = { key: 'mara@https://asia.example', kind: 'remote', developer: null, agent: null, remote: { address: 'mara', registry: 'https://asia.example' }, host: null }
const nobody = { key: null, kind: 'unknown', developer: null, agent: null, remote: null, host: null }
const room = { conversation: { id: 'c1', title: 'Ops room', kind: 'org', host: null }, organization: { id: 'o1', name: 'Lantern Works', slug: 'lantern-works', listed: true }, agent: null, card: false }
const T = '2026-12-14T10:00:00+00:00'
const base = { sha256: 'a'.repeat(64), created: T, removed_at: null, subtype: null, stored_bytes: null, preview_url: null }

const CHAT = { ...base, uid: 'chat:f1', kind: 'chat', id: 'f1', name: 'plan.png', type: 'image/png', size: 1_000_000, state: 'stored', storage: 'disk',
  on_disk: true, uploader: dev12, place: room, content_readable_by: 'room', fetches: { served: 2, refused: 1, gone: 0, last_at: T } }
const AGENT_CHAT = { ...base, uid: 'chat:f2', kind: 'chat', id: 'f2', name: 'notes.md', type: 'text/markdown', size: 2048, state: 'stored', storage: 'disk',
  on_disk: true, uploader: agt, place: room, content_readable_by: 'room' }
const RELAYED = { ...base, uid: 'chat:f3', kind: 'chat', id: 'f3', name: 'gone.png', type: 'image/png', size: 1_000_000, state: 'relayed', storage: 'disk',
  on_disk: false, uploader: rem, place: room, content_readable_by: 'room' }
const LOGO = { ...base, uid: 'org_logo:o1', kind: 'org_logo', id: 'o1', name: 'logo', type: 'image/png', size: 20480, state: 'stored', storage: 'database',
  on_disk: null, stored_bytes: 20480, uploader: dev12, preview_url: '/api/v1/organizations/o1/logo', content_readable_by: 'public',
  place: { conversation: null, organization: { id: 'o1', name: 'Lantern Works', slug: 'lantern-works' }, agent: null, card: false } }
const BUNDLE = { ...base, uid: 'bundle:b1', kind: 'bundle', id: 'b1', name: 'scout-snapshot.tpb', type: 'application/x-theprotocol-bundle', size: 5_242_880,
  state: 'stored', storage: 'disk', on_disk: true, subtype: 'snapshot', visibility: 'private', uploader: dev14, content_readable_by: 'private',
  place: { conversation: null, organization: null, agent: { did: 'did:theprotocol:eu:a1', name: 'Scout' }, card: false } }
const REGULATOR = { ...base, uid: 'card_image:regulator', kind: 'card_image', id: 'regulator', name: 'binding.pdf', type: 'application/pdf', size: 60_000,
  state: 'stored', storage: 'database', on_disk: null, stored_bytes: 60_000, subtype: 'regulator', uploader: nobody, preview_url: '/api/v1/registry/regulator-binding',
  content_readable_by: 'public', place: { conversation: null, organization: null, agent: null, card: true } }
const ROWS = [CHAT, AGENT_CHAT, RELAYED, LOGO, BUNDLE, REGULATOR]

const DAYS = Array.from({ length: 30 }, (_, i) => {
  const d = new Date(Date.UTC(2026, 10, 15 + i))
  return { day: d.toISOString().slice(0, 10), files: i === 29 ? 3 : i % 7 === 0 ? 1 : 0, bytes: i === 29 ? 3_002_048 : i % 7 === 0 ? 1024 : 0, kinds: {} }
})
const store = (o: Record<string, unknown>) => ({ folder_exists: true, scan_complete: true, scan_capped: false, unreadable_folders: 0, unreadable_files: 0, rows: 0, row_bytes: 0, disk_files: 0, disk_bytes: 0,
  orphan_files: { count: 0, bytes: 0, named: [] }, missing_files: { count: 0, bytes: 0, named: [] }, rows_outside_folder: 0, ...o })
const SUMMARY = {
  kinds: {
    chat: { files: 3, bytes: 2_002_048, held: { files: 3, bytes: 2_002_048 }, states: { stored: { files: 2, bytes: 1_002_048 }, relayed: { files: 1, bytes: 1_000_000 } } },
    org_logo: { files: 1, bytes: 20480, held: { files: 1, bytes: 20480 }, states: { stored: { files: 1, bytes: 20480 } } },
    room_logo: { files: 0, bytes: 0, held: { files: 0, bytes: 0 }, states: {} },
    bundle: { files: 1, bytes: 5_242_880, held: { files: 1, bytes: 5_242_880 }, states: { stored: { files: 1, bytes: 5_242_880 } } },
    card_image: { files: 1, bytes: 60_000, held: { files: 1, bytes: 60_000 }, states: { stored: { files: 1, bytes: 60_000 } } },
  },
  totals: { files: 6, bytes: 7_325_408, held: { files: 6, bytes: 7_325_408 }, removed: { files: 0, bytes: 0 } },
  stores: {
    chat: store({ rows: 3, row_bytes: 2_002_048, disk_files: 3, disk_bytes: 1_502_048,
      orphan_files: { count: 1, bytes: 500_000, named: ['ab/cd/orphan.bin'] }, missing_files: { count: 1, bytes: 1_000_000, named: [{ id: 'f3', path: 'ef/gh/gone.png' }] } }),
    bundle: store({ rows: 1, row_bytes: 5_242_880, disk_files: 1, disk_bytes: 5_242_880, quarantined: { files: 2, bytes: 4096 } }),
    database: { org_logo: { rows: 1, row_bytes: 20480, stored_bytes: 20480 }, room_logo: { rows: 0, row_bytes: 0, stored_bytes: 0 }, card_image: { rows: 1, row_bytes: 60_000, stored_bytes: 60_000 } },
  },
  top_uploaders: {
    by_bytes: [{ uploader: dev14, files: 1, bytes: 5_242_880 }, { uploader: dev12, files: 2, bytes: 1_020_480 }],
    by_count: [{ uploader: dev12, files: 2, bytes: 1_020_480 }, { uploader: dev14, files: 1, bytes: 5_242_880 }],
    unrecorded: { files: 1, bytes: 60_000 },
  },
  per_day: DAYS,
  chat_quota: { files_per_day: 50, bytes_per_day: 104_857_600, max_file_bytes: 5_242_880, uploaders_total: 1,
    uploaders: [{ uploader: dev12, files: 45, bytes: 1_000_000, files_pct: 90, bytes_pct: 0.95 }] },
  bundle_quota: {
    defaults: { max_bundle_count: 100, max_bundle_total_bytes: 1_073_741_824, max_individual_bundle_bytes: 104_857_600, bundle_create_rate_per_day: 10 },
    developers_total: 1,
    developers: [{ key: 'dev:14', uploader: dev14, bundles: 2, bytes: 5_242_880, largest: 5_242_880, created_24h: 1, count_pct: 100, bytes_pct: 0.49,
      quota: { max_bundle_count: 2, max_bundle_total_bytes: 1_073_741_824, max_individual_bundle_bytes: 104_857_600, bundle_create_rate_per_day: 10, is_default: false } }],
  },
  tree: [
    { kind: 'chat', uploader: dev12, place: { key: 'conv:c1', kind: 'conversation', label: 'Ops room', conversation_kind: 'org' }, files: 1, bytes: 1_000_000, last: T },
    { kind: 'chat', uploader: rem, place: { key: 'conv:c1', kind: 'conversation', label: 'Ops room', conversation_kind: 'org' }, files: 1, bytes: 1_000_000, last: T },
    { kind: 'chat', uploader: agt, place: { key: 'conv:c1', kind: 'conversation', label: 'Ops room', conversation_kind: 'org' }, files: 1, bytes: 2048, last: T },
    { kind: 'org_logo', uploader: dev12, place: { key: 'org:o1', kind: 'organization', label: 'Lantern Works' }, files: 1, bytes: 20480, last: T },
    { kind: 'bundle', uploader: dev14, place: { key: 'none', kind: 'none', label: null }, files: 1, bytes: 5_242_880, last: T },
    { kind: 'card_image', uploader: nobody, place: { key: 'card', kind: 'card', label: null }, files: 1, bytes: 60_000, last: T },
  ],
  tree_included: true,
  tree_total: 6,
  tree_truncated: false,
  read_at: '2026-12-14T14:00:00+00:00',
}

type Params = Record<string, string | number>
let listAnswer: (p: Params) => unknown
let summaryAnswer: () => unknown
const listCalls = () => h.get.mock.calls.filter((c) => c[0] === '/admin/files').map((c) => (c[1]?.params || {}) as Params)
const summaryCalls = () => h.get.mock.calls.filter((c) => c[0] === '/admin/files/summary')
const lastCall = (): Params => { const c = listCalls(); return c[c.length - 1] || {} }
const listOf = (items: unknown[], p: Params, total = items.length) => ({
  items, total, total_bytes: 7_325_408, limit: Number(p.limit || 50), offset: Number(p.offset || 0),
  next_offset: Number(p.offset || 0) + items.length < total ? Number(p.offset || 0) + Number(p.limit || 50) : null,
  sort: p.sort || 'created', order: p.order || 'desc', filters: {},
})

beforeEach(() => {
  h.get.mockReset()
  listAnswer = (p) => listOf(ROWS, p)
  summaryAnswer = () => SUMMARY
  h.get.mockImplementation(async (url: string, cfg?: { params?: Params }) => {
    if (url === '/admin/files/summary') return { data: await summaryAnswer() }
    if (url === '/admin/files') return { data: await listAnswer(cfg?.params || {}) }
    throw new Error(`unexpected read ${url}`)
  })
})

function makeRouter(): Router {
  const Blank = { render: () => null }
  return createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/files', name: 'admin-files', component: Blank },
    { path: '/admin/developers', name: 'admin-developers', component: Blank },
    { path: '/agent/:agentId', name: 'agent-details', component: Blank },
    { path: '/desk/ourchat/:id', name: 'desk-ourchat-thread', component: Blank },
    { path: '/firms', name: 'public-firms', component: Blank },
  ] })
}
const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }
async function page(query: Record<string, string> = {}): Promise<{ w: VueWrapper<any>; router: Router }> {
  const router = makeRouter()
  await router.push({ name: 'admin-files', query })
  await router.isReady()
  const w = mount(AdminFiles, { global: { plugins: [router], stubs: { Icon: true } }, attachTo: document.body })
  await settle()
  return { w, router }
}
const tid = (w: VueWrapper<any>, id: string) => w.find(`[data-testid="${id}"]`)
const rowOf = (w: VueWrapper<any>, name: string) => w.findAll('[data-testid="fx-row"]').find((r) => r.text().includes(name))!

describe('the storage', () => {
  it('draws the totals, each kind with its states, and one bar whose label names every kind', async () => {
    const { w } = await page()
    expect(tid(w, 'fx-totals').text()).toBe('6 files, 7.0 MB')
    expect(tid(w, 'fx-kind-chat').text()).toContain('Chat files')
    expect(tid(w, 'fx-kind-chat').text()).toContain('3 files, 1.9 MB')
    expect(tid(w, 'fx-kind-chat').text()).toContain('from another registry 1')
    expect(tid(w, 'fx-kind-bundle').text()).toContain('5.0 MB')
    const label = tid(w, 'fx-stack').attributes('aria-label')!
    for (const k of ['Chat files', 'Organization logos', 'Room logos', 'Agent bundles', 'Registry card images']) expect(label).toContain(k)
    const segs = w.findAll('.fx-stack-seg')
    expect(segs).toHaveLength(5)
    expect(segs.filter((s) => (s.attributes('style') || '').includes('display: none'))).toHaveLength(1)   // the room logos hold nothing
  })

  it('counts the bytes the registry holds: a removed file is named apart, its bytes gone, and the bar leaves it out', async () => {
    const chat = { ...SUMMARY.kinds.chat, held: { files: 2, bytes: 1_002_048 }, states: { ...SUMMARY.kinds.chat.states, removed: { files: 1, bytes: 1_000_000 } } }
    summaryAnswer = () => ({ ...SUMMARY, kinds: { ...SUMMARY.kinds, chat },
      totals: { files: 6, bytes: 7_325_408, held: { files: 5, bytes: 6_325_408 }, removed: { files: 1, bytes: 1_000_000 } } })
    const { w } = await page()
    expect(tid(w, 'fx-totals').text()).toBe('5 files, 6.0 MB')
    expect(tid(w, 'fx-removed').text()).toBe('Not counted here: 1 removed file (977 KB when it was uploaded). Its row stays; its bytes are gone.')
    expect(tid(w, 'fx-kind-chat').text()).toContain('2 files, 979 KB')
    expect(tid(w, 'fx-stack').attributes('aria-label')).toContain('Chat files: 979 KB')
    expect(tid(w, 'fx-tree-kind-chat').text()).toContain('3 · 1.9 MB')        // the tree leads into the list, which lists removed files too
  })

  it('no removed file, no line about them', async () => {
    const { w } = await page()
    expect(tid(w, 'fx-removed').exists()).toBe(false)
  })

  it('names the files on disk that no row names and the rows whose file is not there', async () => {
    const { w } = await page()
    const chat = tid(w, 'fx-store-chat')
    expect(chat.find('[data-testid="fx-orphans"]').text()).toContain('A file on disk that no row names (488 KB)')
    expect(chat.find('[data-testid="fx-orphans"]').text()).toContain('ab/cd/orphan.bin')
    expect(chat.find('[data-testid="fx-missing"]').text()).toContain('ef/gh/gone.png')
    expect(chat.find('[data-testid="fx-store-match"]').exists()).toBe(false)
    const bundle = tid(w, 'fx-store-bundle')
    expect(bundle.find('[data-testid="fx-store-match"]').exists()).toBe(true)
    expect(bundle.find('[data-testid="fx-quarantined"]').text()).toContain('2 files, 4.0 KB')
    expect(tid(w, 'fx-store-database').text()).toContain('Organization logos')
  })

  it('says one as one and more as more', async () => {
    const { w } = await page()
    const chat = tid(w, 'fx-store-chat')
    expect(chat.find('[data-testid="fx-missing"]').text()).toContain('A row whose file is not there (')
    expect(tid(w, 'fx-kind-org_logo').text()).toContain('1 file, 20 KB')
    expect(tid(w, 'fx-kind-chat').text()).toContain('3 files, ')
    expect(tid(w, 'fx-store-bundle').find('[data-testid="fx-quarantined"]').text()).toContain('2 files, 4.0 KB')
    expect(w.text()).toContain('Uploader not recorded: 1 file, ')
    const titles = w.findAll('.fx-day').map((d) => d.attributes('title') || '')
    expect(titles.filter((x) => /: 1 file, /.test(x)).length).toBeGreaterThan(0)
    expect(titles.filter((x) => /: 3 files, /.test(x))).toHaveLength(1)
    expect(w.text()).not.toMatch(/\b1 (files|rows|bytes|bundles)\b/)
    listAnswer = (p) => listOf([LOGO], p)
    await tid(w, 'fx-chip-kind-org_logo').trigger('click')
    await settle()
    expect(tid(w, 'fx-shown').text()).toBe('1 file (7.0 MB)')
    w.unmount()
  })

  it('a scan that stopped early says the missing files were not counted, and a missing folder says so', async () => {
    summaryAnswer = () => ({ ...SUMMARY, stores: { ...SUMMARY.stores, chat: { ...SUMMARY.stores.chat, scan_complete: false, scan_capped: true }, bundle: store({ folder_exists: false }) } })
    const { w } = await page()
    expect(tid(w, 'fx-store-chat').find('[data-testid="fx-scan-partial"]').exists()).toBe(true)
    expect(tid(w, 'fx-store-chat').find('[data-testid="fx-unreadable"]').exists()).toBe(false)
    expect(tid(w, 'fx-store-bundle').find('[data-testid="fx-store-nofolder"]').exists()).toBe(true)
    expect(tid(w, 'fx-store-bundle').find('[data-testid="fx-store-match"]').exists()).toBe(false)
  })

  it('a folder the registry may not read is named as that, not as files gone missing', async () => {
    const unread = { ...SUMMARY.stores.chat, scan_complete: false, unreadable_folders: 2, unreadable_files: 1, missing_files: { count: 0, bytes: 0, named: [] } }
    summaryAnswer = () => ({ ...SUMMARY, stores: { ...SUMMARY.stores, chat: unread, bundle: { ...SUMMARY.stores.bundle, scan_complete: false, unreadable_folders: 1 } } })
    const { w } = await page()
    const chat = tid(w, 'fx-store-chat')
    expect(chat.find('[data-testid="fx-unreadable"]').text()).toBe('The registry may not read 2 folders and 1 file here: the files there are not counted, and no file is called missing.')
    expect(chat.find('[data-testid="fx-scan-partial"]').exists()).toBe(false)
    expect(chat.find('[data-testid="fx-missing"]').exists()).toBe(false)
    expect(tid(w, 'fx-store-bundle').find('[data-testid="fx-unreadable"]').text()).toContain('may not read 1 folder here')
    expect(tid(w, 'fx-store-bundle').find('[data-testid="fx-store-match"]').exists()).toBe(false)
  })

  it('30 days as bars, and the same numbers as a table a screen reader reads', async () => {
    const { w } = await page()
    expect(w.findAll('.fx-day')).toHaveLength(30)
    expect(tid(w, 'fx-day-table').findAll('tbody tr')).toHaveLength(30)
    const bars = w.findAll('.fx-day-bar')
    const last = bars[bars.length - 1]
    expect(last.attributes('style')).toContain('height: 100%')
  })

  it('the quotas: each uploader against the daily chat quota and each developer against their bundle quota', async () => {
    const { w } = await page()
    const chat = tid(w, 'fx-chat-quota-row')
    expect(chat.text()).toContain('45 of 50 files')
    expect(chat.find('.fx-meter').attributes('data-tone')).toBe('warn')
    expect(chat.find('.fx-meter > span').attributes('style')).toContain('width: 90%')
    const bundle = tid(w, 'fx-bundle-quota-row')
    expect(bundle.text()).toContain('2 of 2 bundles')
    expect(bundle.find('.fx-meter').attributes('data-tone')).toBe('bad')
    expect(bundle.find('[data-testid="fx-own-quota"]').exists()).toBe(true)
    expect(tid(w, 'fx-bundle-quota').text()).toContain('by default 100 bundles, 1.0 GB in all, 100 MB a bundle')
  })
})

describe('the list', () => {
  it('reads the newest files first and shows each with its uploader, place and state', async () => {
    const { w } = await page()
    expect(listCalls()[0]).toEqual({ sort: 'created', order: 'desc', limit: 50 })
    expect(w.findAll('[data-testid="fx-row"]')).toHaveLength(6)
    expect(tid(w, 'fx-shown').text()).toBe('1 to 6 of 6 files (7.0 MB)')
    const row = rowOf(w, 'plan.png')
    expect(row.text()).toContain('Ada Admin')
    expect(row.text()).toContain('Ops room')
    expect(row.find('.fx-pill').text()).toBe('stored')
    expect(rowOf(w, 'gone.png').find('[data-testid="fx-row-gone"]').exists()).toBe(true)
    expect(rowOf(w, 'gone.png').text()).toContain('mara @ asia.example')
    expect(rowOf(w, 'binding.pdf').text()).toContain('The registry card')
    expect(rowOf(w, 'binding.pdf').text()).toContain('not recorded')
  })

  it('search asks once, on Enter or the button, never per keystroke, and stays out of the address', async () => {
    const { w, router } = await page()
    const before = listCalls().length
    await tid(w, 'fx-q').setValue('plan')
    await settle()
    expect(listCalls().length).toBe(before)
    await tid(w, 'fx-filters').trigger('submit')
    await settle()
    expect(listCalls().length).toBe(before + 1)
    expect(lastCall()).toMatchObject({ q: 'plan' })
    expect(router.currentRoute.value.query).not.toHaveProperty('q')
  })

  it('the search text stays in the page: never read from the address, never written to it, kept across the other filters', async () => {
    const { w, router } = await page({ kind: 'chat', q: 'ada@example.org' })
    expect(listCalls()[0]).toMatchObject({ kind: 'chat' })
    expect(listCalls()[0]).not.toHaveProperty('q')
    expect((tid(w, 'fx-q').element as HTMLInputElement).value).toBe('')
    expect(router.currentRoute.value.query).toEqual({ kind: 'chat' })            // a search written into a link leaves it
    await tid(w, 'fx-q').setValue('ada@example.org')
    await tid(w, 'fx-filters').trigger('submit')
    await settle()
    expect(lastCall()).toMatchObject({ kind: 'chat', q: 'ada@example.org' })
    expect(router.currentRoute.value.query).toEqual({ kind: 'chat' })
    await tid(w, 'fx-chip-state-relayed').trigger('click')
    await settle()
    expect(lastCall()).toMatchObject({ kind: 'chat', state: 'relayed', q: 'ada@example.org' })
    expect(router.currentRoute.value.query).toEqual({ kind: 'chat', state: 'relayed' })
    await router.push({ name: 'admin-files', query: { place: 'card', q: 'bo@example.org' } })   // a link followed: its view, no search
    await settle()
    expect(lastCall()).toEqual({ place: 'card', sort: 'created', order: 'desc', limit: 50 })
    expect((tid(w, 'fx-q').element as HTMLInputElement).value).toBe('')
    expect(router.currentRoute.value.query).toEqual({ place: 'card' })
  })

  it('the kind and state chips filter, one read each, written to the address', async () => {
    const { w, router } = await page()
    const before = listCalls().length
    await tid(w, 'fx-chip-kind-chat').trigger('click')
    await settle()
    await tid(w, 'fx-chip-kind-bundle').trigger('click')
    await settle()
    await tid(w, 'fx-chip-state-relayed').trigger('click')
    await settle()
    expect(listCalls().length).toBe(before + 3)
    expect(lastCall()).toMatchObject({ kind: 'chat,bundle', state: 'relayed' })
    expect(router.currentRoute.value.query).toMatchObject({ kind: 'chat,bundle', state: 'relayed' })
    expect(tid(w, 'fx-chip-kind-chat').attributes('aria-pressed')).toBe('true')
    await tid(w, 'fx-clear').trigger('click')
    await settle()
    expect(lastCall()).toEqual({ sort: 'created', order: 'desc', limit: 50 })
  })

  it('type, size, dates, sort and order each reach the read', async () => {
    const { w } = await page()
    await tid(w, 'fx-type').setValue('image/')
    await tid(w, 'fx-size').setValue('1m5m')
    await tid(w, 'fx-since').setValue('2026-12-01')
    await tid(w, 'fx-until').setValue('2026-12-15')
    await tid(w, 'fx-sort').setValue('size')
    await tid(w, 'fx-order').trigger('click')
    await settle()
    expect(lastCall()).toMatchObject({ type: 'image/', size_min: 1_048_576, size_max: 5_242_880, sort: 'size', order: 'asc',
      since: new Date(2026, 11, 1).toISOString(), until: new Date(2026, 11, 15).toISOString() })
  })

  it('a day in the address is read as a day where the reader is; anything else is dropped, never sent', async () => {
    const { w, router } = await page({ since: '2026-12-01', until: '2026-12-15T00:00:00Z' })
    expect(listCalls()[0]).toMatchObject({ since: new Date(2026, 11, 1).toISOString() })
    expect(listCalls()[0].until).toBeUndefined()
    expect((tid(w, 'fx-since').element as HTMLInputElement).value).toBe('2026-12-01')
    expect(router.currentRoute.value.query.since).toBe('2026-12-01')
  })

  it('pages by the offset the registry gives, and a filter starts again at the first page', async () => {
    listAnswer = (p) => listOf(ROWS.slice(0, 2), p, 120)
    const { w } = await page()
    expect(tid(w, 'fx-prev').attributes('disabled')).toBeDefined()
    await tid(w, 'fx-next').trigger('click')
    await settle()
    expect(lastCall()).toMatchObject({ offset: 50 })
    expect(tid(w, 'fx-prev').attributes('disabled')).toBeUndefined()
    await tid(w, 'fx-limit').setValue('100')
    await settle()
    expect(lastCall()).toMatchObject({ limit: 100 })
    expect(lastCall().offset).toBeUndefined()
  })

  it('an answer that arrives after a later one is not drawn', async () => {
    let release: (v: unknown) => void = () => {}
    const { w } = await page()
    listAnswer = () => new Promise((r) => { release = r })
    await tid(w, 'fx-chip-kind-chat').trigger('click')
    await settle()
    const slow = release
    listAnswer = (p) => listOf([LOGO], p)
    await tid(w, 'fx-chip-kind-org_logo').trigger('click')
    await settle()
    slow(listOf(ROWS, {}))
    await settle()
    expect(w.findAll('[data-testid="fx-row"]').map((r) => r.text())).toHaveLength(1)
    expect(rowOf(w, 'logo')).toBeTruthy()
  })

  it('says the time as a file manager does: today the time, this year the day, before that the year too; the full time on hover', async () => {
    const now = new Date()
    const at = (d: Date) => d.toISOString()
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 12, 0)
    const thisYear = new Date(now.getFullYear(), now.getMonth() === 0 ? 1 : 0, now.getDate() === 15 ? 16 : 15, 12, 0)
    const lastYear = new Date(now.getFullYear() - 1, 5, 1, 12, 0)
    listAnswer = (p) => listOf([
      { ...CHAT, uid: 'chat:t1', id: 't1', name: 'today.png', created: at(today) },
      { ...CHAT, uid: 'chat:t2', id: 't2', name: 'this-year.png', created: at(thisYear) },
      { ...CHAT, uid: 'chat:t3', id: 't3', name: 'last-year.png', created: at(lastYear) },
    ], p)
    const { w } = await page()
    const cell = (name: string) => rowOf(w, name).find('[data-testid="fx-row-when"]')
    const y = String(now.getFullYear()), y1 = String(now.getFullYear() - 1)
    expect(cell('today.png').text()).toMatch(/\d{1,2}[:.]\d{2}/)
    expect(cell('today.png').text()).not.toContain(y)
    expect(cell('this-year.png').text()).not.toMatch(/\d{1,2}[:.]\d{2}/)
    expect(cell('this-year.png').text()).not.toContain(y)
    expect(cell('last-year.png').text()).toContain(y1)
    for (const n of ['today.png', 'this-year.png', 'last-year.png']) {
      expect(cell(n).attributes('title')).toMatch(/\d{4}/)
      expect(cell(n).attributes('datetime')).toMatch(/^\d{4}-\d{2}-\d{2}T/)
    }
  })

  it('a file not stored carries its state beside its name too, for a list too narrow for the state column; a stored one does not', async () => {
    listAnswer = (p) => listOf([CHAT, RELAYED, { ...AGENT_CHAT, state: 'removed' }], p)
    const { w } = await page()
    expect(rowOf(w, 'plan.png').find('[data-testid="fx-row-state"]').exists()).toBe(false)
    expect(rowOf(w, 'gone.png').find('[data-testid="fx-row-state"]').text()).toBe('from another registry')
    expect(rowOf(w, 'notes.md').find('[data-testid="fx-row-state"]').text()).toBe('removed')
    expect(rowOf(w, 'gone.png').find('[data-testid="fx-row-state"]').attributes('data-tone')).toBe('peer')
  })

  it('says no file matches when filtered, and that none was uploaded when not', async () => {
    listAnswer = (p) => listOf([], p)
    const { w } = await page()
    expect(tid(w, 'fx-empty').text()).toBe('No file has been uploaded here yet.')
    await tid(w, 'fx-chip-kind-bundle').trigger('click')
    await settle()
    expect(tid(w, 'fx-empty').text()).toBe('No file matches these filters.')
  })
})

describe('a conversation with no title', () => {
  it('is named by its kind, in the list, the detail and the tree', async () => {
    const dm = { ...CHAT, uid: 'chat:f9', id: 'f9', name: 'memo.m4a', type: 'audio/mp4',
      place: { conversation: { id: 'c9', title: null, kind: 'dm', host: null }, organization: null, agent: null, card: false } }
    const odd = { ...CHAT, uid: 'chat:f8', id: 'f8', name: 'odd.txt', type: 'text/plain',
      place: { conversation: { id: 'c8', title: null, kind: 'something-new', host: null }, organization: null, agent: null, card: false } }
    listAnswer = (p) => listOf([dm, odd], p)
    summaryAnswer = () => ({ ...SUMMARY, tree: [...SUMMARY.tree,
      { kind: 'chat', uploader: dev14, place: { key: 'conv:c9', kind: 'conversation', label: null, conversation_kind: 'dm' }, files: 1, bytes: 9, last: T }] })
    const { w } = await page()
    expect(rowOf(w, 'memo.m4a').text()).toContain('A direct chat')
    expect(rowOf(w, 'odd.txt').text()).toContain('A conversation without a title')
    await rowOf(w, 'memo.m4a').trigger('click')
    await settle()
    expect(tid(w, 'fx-detail').find('[data-testid="fx-link-room"]').text()).toContain('A direct chat')
    const chat = tid(w, 'fx-tree-kind-chat')
    await chat.find('.fx-node-row > .fx-icon-btn').trigger('click')
    await settle()
    const mine = chat.findAll('[data-testid="fx-tree-uploader"]').find((u) => u.text().includes('Bo'))!
    await mine.find('.fx-node-row > .fx-icon-btn').trigger('click')
    await settle()
    expect(mine.findAll('[data-testid="fx-tree-place"]').map((x) => x.text()).join(' ')).toContain('A direct chat')
    w.unmount()
  })
})

describe('the tree and the links into the list', () => {
  it('kind, then uploader, then place; each level filters the list and is marked as the one shown', async () => {
    const { w, router } = await page()
    expect(w.findAll('[data-testid^="fx-tree-kind-"]')).toHaveLength(5)
    const chat = tid(w, 'fx-tree-kind-chat')
    expect(chat.text()).toContain('3 · 1.9 MB')
    expect(chat.find('.fx-icon-btn').attributes('aria-label')).toBe('Uploaders of Chat files')
    expect(chat.find('.fx-icon-btn').attributes('aria-expanded')).toBe('false')
    await chat.find('.fx-icon-btn').trigger('click')
    expect(chat.find('.fx-icon-btn').attributes('aria-expanded')).toBe('true')
    expect(chat.find('[data-testid="fx-tree-uploader"] .fx-icon-btn').attributes('aria-label')).toBe('Places of Ada Admin')
    const ups = chat.findAll('[data-testid="fx-tree-uploader"]')
    expect(ups.map((u) => u.find('.fx-node-name').text())).toEqual(['Ada Admin', 'mara @ asia.example', 'Scout'])
    await ups[0].find('.fx-icon-btn').trigger('click')
    const place = chat.find('[data-testid="fx-tree-place"] .fx-node')
    expect(place.text()).toContain('Ops room')
    await place.trigger('click')
    await settle()
    expect(lastCall()).toMatchObject({ kind: 'chat', uploader: 'dev:12', place: 'conv:c1' })
    expect(router.currentRoute.value.query).toMatchObject({ uploader: 'dev:12', place: 'conv:c1' })
    expect(Object.keys(router.currentRoute.value.query)).not.toContain('uploader_label')
    expect(Object.keys(router.currentRoute.value.query)).not.toContain('place_label')
    expect(chat.find('[data-testid="fx-tree-place"] .fx-node').attributes('aria-current')).toBe('true')
    expect(tid(w, 'fx-active-uploader').text()).toContain('Ada Admin')
    expect(tid(w, 'fx-active-place').text()).toContain('Ops room')
    await tid(w, 'fx-tree-all').trigger('click')
    await settle()
    expect(lastCall()).toEqual({ sort: 'created', order: 'desc', limit: 50 })
  })

  it('a capped tree says so, and each kind still counts every file of that kind', async () => {
    summaryAnswer = () => ({ ...SUMMARY, tree: SUMMARY.tree.slice(0, 2), tree_total: 6, tree_truncated: true })
    const { w } = await page()
    expect(tid(w, 'fx-tree-kind-chat').text()).toContain('3 · 1.9 MB')       // the kind's own totals, not the two groups drawn
    expect(tid(w, 'fx-tree-kind-bundle').text()).toContain('1 · 5.0 MB')
    expect(tid(w, 'fx-tree-truncated').text()).toBe('The tree shows the 2 largest groups of 6; the list and the search reach every file.')
  })

  it('a top uploader opens their files', async () => {
    const { w } = await page()
    await tid(w, 'fx-top-by_bytes').find('button').trigger('click')
    await settle()
    expect(lastCall()).toMatchObject({ uploader: 'dev:14' })
    expect(tid(w, 'fx-active-uploader').text()).toContain('Bo Builder')
  })

  it('an address with filters opens the list filtered, and a link followed while the page is open reads again', async () => {
    const { w, router } = await page({ uploader: 'dev:12', kind: 'bundle' })
    expect(listCalls()[0]).toMatchObject({ uploader: 'dev:12', kind: 'bundle' })
    expect(tid(w, 'fx-active-uploader').text()).toContain('Ada Admin')
    await router.push({ name: 'admin-files', query: { place: 'card' } })
    await settle()
    expect(lastCall()).toEqual({ place: 'card', sort: 'created', order: 'desc', limit: 50 })
    expect(tid(w, 'fx-active-place').text()).toContain('card')
  })

  it('a name in the address is never shown: the filters are named from the files and the summary the page read', async () => {
    const { w } = await page({ uploader: 'dev:12', uploader_label: 'Someone Else', place: 'conv:c1', place_label: 'Another room' })
    expect(tid(w, 'fx-active-uploader').text()).toContain('Ada Admin')
    expect(tid(w, 'fx-active-place').text()).toContain('Ops room')
    expect(w.text()).not.toContain('Someone Else')
    expect(w.text()).not.toContain('Another room')
    expect(listCalls()[0]).not.toHaveProperty('uploader_label')
  })

  it('a filter on an uploader or a place the page has not read is named by its key', async () => {
    listAnswer = (p) => listOf([], p)
    summaryAnswer = () => ({ ...SUMMARY, tree: [], top_uploaders: { by_bytes: [], by_count: [], unrecorded: { files: 0, bytes: 0 } } })
    const { w } = await page({ uploader: 'dev:99', place: 'org:o9' })
    expect(tid(w, 'fx-active-uploader').text()).toContain('dev:99')
    expect(tid(w, 'fx-active-place').text()).toContain('org:o9')
  })

  it('an agent named in the address in other letters is found all the same', async () => {
    const { w } = await page({ uploader: 'agt:DID:theprotocol:EU:A1' })
    expect(tid(w, 'fx-active-uploader').text()).toContain('Scout')
  })

  it('an unknown kind or state in the address is dropped, never sent', async () => {
    await page({ kind: 'chat,secrets', state: 'gone', limit: '9999', offset: '-5' })
    expect(listCalls()[0]).toEqual({ kind: 'chat', sort: 'created', order: 'desc', limit: 50 })
  })
})

describe('a file\'s detail', () => {
  it('a chat file: every field, who can read it, and no content', async () => {
    const { w } = await page()
    await rowOf(w, 'plan.png').trigger('click')
    const d = tid(w, 'fx-detail')
    expect(d.find('[data-testid="fx-content-room"]').text()).toContain('readable only by the people of its room')
    expect(d.find('[data-testid="fx-readers"]').text()).toBe('only the people of its room')
    expect(d.find('img').exists()).toBe(false)
    expect(d.find('[data-testid="fx-preview-link"]').exists()).toBe(false)
    expect(d.text()).toContain('image/png')
    expect(d.find('[data-testid="fx-sha"]').text()).toBe('a'.repeat(64))
    expect(d.text()).toContain('1,000,000 bytes')
    expect(d.find('[data-testid="fx-on-disk"]').text()).toBe('yes')
    expect(d.find('[data-testid="fx-fetches"]').text()).toContain('2 served, 1 refused, 0 gone')
    expect(d.find('[data-testid="fx-link-developer"]').attributes('href')).toBe('/admin/developers?id=12')
    expect(d.find('[data-testid="fx-link-room"]').attributes('href')).toBe('/desk/ourchat/c1')
    expect(d.find('[data-testid="fx-link-org"]').attributes('href')).toBe('/firms?org=lantern-works')
    expect(d.find('[data-testid="fx-org-listing"]').text()).toBe('Its public page: the organizations listed in public.')
    expect(d.text()).toContain('ada@files.dev')
  })

  it('an organization not listed in public is named, not linked to a page that would not show it', async () => {
    const { w } = await page()
    await rowOf(w, 'logo').trigger('click')
    const d = tid(w, 'fx-detail')
    expect(d.find('[data-testid="fx-link-org"]').exists()).toBe(false)
    expect(d.find('[data-testid="fx-org-name"]').text()).toContain('Lantern Works')
    expect(d.find('[data-testid="fx-org-listing"]').text()).toBe('Not listed in public: its page opens for its members only.')
  })

  it('a stored file the registry could not look at says so, and is not marked as gone', async () => {
    listAnswer = (p) => listOf([{ ...CHAT, on_disk: null }], p)
    const { w } = await page()
    expect(rowOf(w, 'plan.png').find('[data-testid="fx-row-gone"]').exists()).toBe(false)
    await rowOf(w, 'plan.png').trigger('click')
    await settle()
    expect(tid(w, 'fx-on-disk').text()).toBe('could not be checked')
  })

  it('an agent\'s upload links the agent and its developer; a member of another registry is named with their home', async () => {
    const { w } = await page()
    await rowOf(w, 'notes.md').trigger('click')
    let d = tid(w, 'fx-detail')
    expect(d.find('[data-testid="fx-link-agent"]').attributes('href')).toBe('/agent/did:theprotocol:eu:a1')
    expect(d.find('[data-testid="fx-link-agent-developer"]').attributes('href')).toBe('/admin/developers?id=14')
    await rowOf(w, 'gone.png').trigger('click')
    d = tid(w, 'fx-detail')
    expect(d.text()).toContain('mara')
    expect(d.text()).toContain('Their home registry: asia.example')
    expect(d.find('[data-testid="fx-on-disk"]').text()).toBe('no')
    expect(d.find('[data-testid="fx-on-disk"]').attributes('data-ok')).toBe('false')
  })

  it('a removed file is not on disk by design: no alarm in its row or its detail; a stored one missing its bytes is marked', async () => {
    const REMOVED = { ...CHAT, uid: 'chat:r1', id: 'r1', name: 'old.png', state: 'removed', on_disk: false }
    const MISSING = { ...CHAT, uid: 'chat:m1', id: 'm1', name: 'lost.png', state: 'stored', on_disk: false }
    listAnswer = (p) => listOf([REMOVED, MISSING], p)
    const { w } = await page()
    expect(rowOf(w, 'old.png').find('[data-testid="fx-row-gone"]').exists()).toBe(false)
    expect(rowOf(w, 'lost.png').find('[data-testid="fx-row-gone"]').exists()).toBe(true)
    await rowOf(w, 'old.png').trigger('click')
    await settle()
    expect(tid(w, 'fx-on-disk').text()).toBe('no')
    expect(tid(w, 'fx-on-disk').attributes('data-ok')).toBeUndefined()
    await rowOf(w, 'lost.png').trigger('click')
    await settle()
    expect(tid(w, 'fx-on-disk').attributes('data-ok')).toBe('false')
  })

  it('a logo shows its preview, and a preview that does not load says so', async () => {
    const { w } = await page()
    await rowOf(w, 'logo').trigger('click')
    const img = tid(w, 'fx-preview')
    expect(img.attributes('src')).toBe('/api/v1/organizations/o1/logo')
    await img.trigger('error')
    expect(tid(w, 'fx-preview').exists()).toBe(false)
    expect(tid(w, 'fx-no-preview').exists()).toBe(true)
  })

  it('the card\'s regulator document is a link, a bundle names its agent and visibility', async () => {
    const { w } = await page()
    await rowOf(w, 'binding.pdf').trigger('click')
    expect(tid(w, 'fx-preview-link').attributes('href')).toBe('/api/v1/registry/regulator-binding')
    expect(tid(w, 'fx-detail').text()).toContain('regulator')
    await rowOf(w, 'scout-snapshot.tpb').trigger('click')
    const d = tid(w, 'fx-detail')
    expect(d.find('[data-testid="fx-content-bundle"]').exists()).toBe(true)
    expect(d.find('[data-testid="fx-link-bundle-agent"]').attributes('href')).toBe('/agent/did:theprotocol:eu:a1')
    expect(d.find('[data-testid="fx-readers"]').text()).toBe('its developer only')
  })

  it('the detail shows a file of the list: a filter that leaves the file out closes it', async () => {
    const { w } = await page()
    await rowOf(w, 'plan.png').trigger('click')
    await settle()
    expect(tid(w, 'fx-detail').exists()).toBe(true)
    await tid(w, 'fx-refresh').trigger('click')                  // read again: the file is still listed, the detail stays
    await settle()
    expect(tid(w, 'fx-detail').text()).toContain('plan.png')
    listAnswer = (p) => listOf([LOGO], p)
    await tid(w, 'fx-chip-kind-org_logo').trigger('click')
    await settle()
    expect(tid(w, 'fx-detail').exists()).toBe(false)
  })

  it('a chat file no other registry fetched says never', async () => {
    listAnswer = (p) => listOf([{ ...CHAT, fetches: { served: 0, refused: 0, gone: 0, last_at: null } }], p)
    const { w } = await page()
    await rowOf(w, 'plan.png').trigger('click')
    await settle()
    expect(tid(w, 'fx-fetches').text()).toBe('never')
  })

  it('from a file to every file of its uploader or of its place, and closed again', async () => {
    const { w } = await page()
    await rowOf(w, 'plan.png').trigger('click')
    await tid(w, 'fx-filter-place').trigger('click')
    await settle()
    expect(lastCall()).toMatchObject({ place: 'conv:c1' })
    await tid(w, 'fx-filter-uploader').trigger('click')
    await settle()
    expect(lastCall()).toMatchObject({ uploader: 'dev:12' })
    expect(lastCall().place).toBeUndefined()
    await tid(w, 'fx-detail-close').trigger('click')
    expect(tid(w, 'fx-detail').exists()).toBe(false)
  })
  it('on a narrow screen it goes to the detail, smoothly or at once where motion is to be reduced; on a wide one it stays', async () => {
    const asked = (narrow: boolean, still: boolean) => vi.fn((q: string) => ({ matches: q === '(max-width: 1100px)' ? narrow
      : q === '(prefers-reduced-motion: reduce)' ? still : false, media: q, addEventListener() {}, removeEventListener() {} }))
    const went = vi.fn()
    // stubbed as own properties and put back as they were, so the stubs end with this test
    const had = { mm: Object.getOwnPropertyDescriptor(window, 'matchMedia'), siv: Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView') }
    const putBack = (o: object, k: string, d?: PropertyDescriptor) => { if (d) Object.defineProperty(o, k, d); else delete (o as Record<string, unknown>)[k] }
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { value: went, configurable: true, writable: true })
    try {
      for (const [narrow, still, behavior] of [[true, false, 'smooth'], [true, true, 'auto'], [false, false, null], [false, true, null]] as const) {
        Object.defineProperty(window, 'matchMedia', { value: asked(narrow, still), configurable: true, writable: true })
        went.mockClear()
        const { w } = await page()
        await rowOf(w, 'plan.png').trigger('click')
        await settle()
        expect(tid(w, 'fx-detail').exists()).toBe(true)
        if (behavior) {
          expect(went).toHaveBeenCalledTimes(1)
          expect(went.mock.calls[0][0]).toEqual({ block: 'start', behavior })
          expect(went.mock.contexts[0]).toBe(tid(w, 'fx-detail').element)
        } else expect(went).not.toHaveBeenCalled()
        w.unmount()
      }
    } finally {
      putBack(window, 'matchMedia', had.mm)
      putBack(HTMLElement.prototype, 'scrollIntoView', had.siv)
    }
  })
})

describe('a failed read', () => {
  it('says it failed, offers it again, and never says "no files"', async () => {
    summaryAnswer = () => { throw new Error('502') }
    listAnswer = () => { throw new Error('502') }
    const { w } = await page()
    expect(tid(w, 'fx-summary-unread').exists()).toBe(true)
    expect(tid(w, 'fx-list-unread').exists()).toBe(true)
    expect(tid(w, 'fx-empty').exists()).toBe(false)
    expect(tid(w, 'fx-summary').exists()).toBe(false)
    summaryAnswer = () => SUMMARY
    listAnswer = (p) => listOf(ROWS, p)
    await tid(w, 'fx-summary-unread').find('[data-testid="read-failed-retry"]').trigger('click')
    await tid(w, 'fx-list-unread').find('[data-testid="read-failed-retry"]').trigger('click')
    await settle()
    expect(tid(w, 'fx-summary').exists()).toBe(true)
    expect(w.findAll('[data-testid="fx-row"]')).toHaveLength(6)
  })

  it('a read that fails after one that worked keeps the earlier one and says it is the earlier one', async () => {
    const { w } = await page()
    summaryAnswer = () => { throw new Error('502') }
    await tid(w, 'fx-refresh').trigger('click')
    await settle()
    expect(tid(w, 'fx-summary').exists()).toBe(true)
    expect(tid(w, 'fx-summary-stale').exists()).toBe(true)
    expect(summaryCalls()).toHaveLength(2)
  })
})

describe('the page changes nothing and is found where admins look', () => {
  it('its reads are two GETs and nothing else', () => {
    const api = fs.readFileSync(path.join(SRC, 'services/api/adminFiles.ts'), 'utf8')
    expect(api.match(/apiClient\.\w+/g)).toEqual(['apiClient.get', 'apiClient.get'])
    expect(fs.readFileSync(path.join(SRC, 'views/AdminFiles.vue'), 'utf8')).not.toMatch(/apiClient|axios|fetch\(/)
  })
  it('Administration > Files: the route is admin-only behind the platform flag, the nav item follows Switches', () => {
    const router = fs.readFileSync(path.join(SRC, 'router/index.ts'), 'utf8')
    const at = router.indexOf("name: 'admin-files'")
    const block = router.slice(at, router.indexOf('}', router.indexOf('meta:', at)) + 1)
    expect(router.slice(at - 60, at)).toContain("path: 'admin/files'")
    expect(block).toContain("import('@/views/AdminFiles.vue')")
    expect(block).toMatch(/requiresRole: 'admin', requiresAdminFlag: 'platform'/)
    const nav = fs.readFileSync(path.join(SRC, 'services/nav/navTable.ts'), 'utf8')
    expect(nav.indexOf("path: '/admin/files'")).toBeGreaterThan(nav.indexOf("path: '/admin/switches'"))
  })
})

describe('the English bundle says what the page says', () => {
  it('every text the page asks for is in en.json, word for word its fallback, so a translation starts from the page\'s own words', async () => {
    const vue = fs.readFileSync(path.join(SRC, 'views/AdminFiles.vue'), 'utf8')
    const en = JSON.parse(fs.readFileSync(path.join(SRC, 'i18n/locales/en.json'), 'utf8')).adminFiles
    const get = (k: string) => k.split('.').reduce((o: any, p) => (o && typeof o === 'object' ? o[p] : undefined), en)
    const calls = [...vue.matchAll(/\b(?:t|tp)\(\s*'adminFiles\.([\w.]+)'\s*,\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")/g)]
    expect(calls.length).toBeGreaterThan(120)
    for (const m of calls) expect(get(m[1]), m[1]).toBe((m[2] ?? m[3]).replace(/\\'/g, "'"))
    const v = await import('@/services/adminFilesView')
    expect(en.kind).toEqual(v.KIND_FALLBACK)
    expect(en.state).toEqual(v.STATE_FALLBACK)
    expect(en.sort).toEqual(v.SORT_FALLBACK)
    expect(en.convKind).toEqual(v.CONV_KIND_FALLBACK)
    expect(en.subtype).toEqual(v.SUBTYPE_FALLBACK)
    expect(en.readers).toEqual(v.READERS_FALLBACK)
  })
})

describe('a room says what this registry\'s admins see of its files', () => {
  const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
  it('the privacy panel names it, in every bundle', () => {
    const thread = fs.readFileSync(path.join(SRC, 'views/pocket/PocketOurStateThread.vue'), 'utf8')
    expect(thread).toMatch(/data-testid="ost-privacy-files"[\s\S]{0,120}t\('ourstate\.privacy\.files'/)
    // everything the Files page shows of a chat file: its own facts, its conversation and organization, and its fetches
    const SAYS: Record<string, string[]> = {
      en: ['conversation', 'organization', 'listed in public or not', 'fetched'], de: ['Unterhaltung', 'Organisation', 'gelistet', 'abgerufen'],
      es: ['conversación', 'organización', 'listada', 'obtuvieron'], fr: ['conversation', 'organisation', 'listée', 'récupéré'],
      ja: ['会話', '組織', '公開', '取得'], ko: ['대화', '조직', '공개', '가져간'], pt: ['conversa', 'organização', 'listada', 'buscaram'],
      ru: ['беседа', 'организация', 'публичном', 'получали'], zh: ['会话', '组织', '公开', '获取'],
    }
    for (const l of LOCALES) {
      const v = JSON.parse(fs.readFileSync(path.join(SRC, `i18n/locales/${l}.json`), 'utf8')).ourstate?.privacy?.files
      expect(typeof v === 'string' && v.length > 20, l).toBe(true)
      for (const word of SAYS[l]) expect(v, `${l}: ${word}`).toContain(word)
    }
    const en = JSON.parse(fs.readFileSync(path.join(SRC, 'i18n/locales/en.json'), 'utf8')).ourstate.privacy.files
    expect(en).toBe("This registry's admins: each file's name, type, size, uploader, when it was sent or removed, and a fingerprint of its content; the conversation it was sent in (its title and kind) and its organization, listed in public or not; how often other registries fetched it, and when. Never the content itself.")
    expect(thread).toContain(`t('ourstate.privacy.files', "${en}")`)       // the panel's own words are the bundle's
  })
  it('the OurChat page says it beside who can download a file', () => {
    const doc = fs.readFileSync(path.join(SRC, 'assets/docs/oracle/34_ourchat.md'), 'utf8')
    const media = doc.slice(doc.indexOf('## Media'))
    expect(media).toContain("This registry's admins see on the **Files** page (Administration, `#/admin/files`) each file's name, type, size, uploader, when it was sent or removed, and a fingerprint of its content (its SHA-256, which tells whether two files are the same); the conversation it was sent in, with its title and kind, and the conversation's organization, listed in public or not; and how often other registries fetched it, and when. Never its content: a file stays readable only by the people of its thread.")
    expect(media.indexOf('What an admin sees')).toBeGreaterThan(media.indexOf('**Never public.**'))
  })
})
