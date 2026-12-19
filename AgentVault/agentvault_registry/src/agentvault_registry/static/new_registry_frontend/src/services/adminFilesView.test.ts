/**
 * V0686 86-FX, Administration > Files: the rules the page draws with, each alone. The byte counts in the quotas' binary units,
 * who an uploader is for each kind the registry records, the filter a file's place answers to (the list's `place`), the tree
 * (kind, then uploader, then room or organization, in one fixed order), the console pages each name links to (every route name
 * exists), the query string the list sends, and the bars. RED on 60a86699b: neither file exists.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import {
  KIND_COLOR, KIND_FALLBACK, KIND_ICON, STATE_FALLBACK, STATE_TONE, barWidth, buildTree, fileBytes, hostOf, links, localDayStart, placeKey, placeName,
  shareTone, uploaderFor, uploaderName,
} from './adminFilesView'
import { FILE_KINDS, FILE_STATES, fileParams, type TreeGroup, type Uploader } from './api/adminFiles'

const SRC = path.resolve(__dirname, '..')
const who = { unknown: 'not recorded', developer: (id: number) => `developer ${id}` }
const up = (o: Partial<Uploader>): Uploader => ({ key: null, kind: 'unknown', developer: null, agent: null, remote: null, host: null, ...o })

describe('fileBytes', () => {
  it('counts in binary units, one decimal under ten', () => {
    expect(fileBytes(0, 'en')).toBe('0 B')
    expect(fileBytes(1023, 'en')).toBe('1,023 B')
    expect(fileBytes(1024, 'en')).toBe('1.0 KB')
    expect(fileBytes(1536, 'en')).toBe('1.5 KB')
    expect(fileBytes(104857600, 'en')).toBe('100 MB')
    expect(fileBytes(5 * 1024 ** 3, 'en')).toBe('5.0 GB')
    expect(fileBytes(3 * 1024 ** 5, 'en')).toBe('3,072 TB')
  })
  it('in the reader\'s locale, and nothing for what is not a count', () => {
    expect(fileBytes(1536, 'de')).toBe('1,5 KB')
    expect(fileBytes(-1, 'en')).toBe('')
    expect(fileBytes(Number.NaN, 'en')).toBe('')
    expect(fileBytes(null, 'en')).toBe('0 B')
  })
})

describe('the kinds and the states', () => {
  it('every kind has a colour, an icon and a name; every state a word and a tone', () => {
    for (const k of FILE_KINDS) {
      expect(KIND_COLOR[k], k).toMatch(/^#[0-9a-f]{6}$/)
      expect(KIND_ICON[k], k).toMatch(/^mdi:/)
      expect(KIND_FALLBACK[k], k).toBeTruthy()
    }
    for (const s of FILE_STATES) {
      expect(STATE_FALLBACK[s], s).toBeTruthy()
      expect(['ok', 'off', 'info', 'peer']).toContain(STATE_TONE[s])
    }
    expect(new Set(Object.values(KIND_COLOR)).size).toBe(FILE_KINDS.length)
  })
  it('every icon is in the console\'s own icon map', () => {
    const icons = fs.readFileSync(path.join(SRC, 'components/Icon.vue'), 'utf8')
    for (const i of Object.values(KIND_ICON)) expect(icons, i).toContain(`'${i}'`)
  })
})

describe('uploaderName', () => {
  it('names each kind of uploader', () => {
    expect(uploaderName(up({ key: 'dev:7', kind: 'developer', developer: { id: 7, name: 'Ada', email: 'ada@x.dev' } }), who)).toBe('Ada')
    expect(uploaderName(up({ key: 'dev:7', kind: 'developer', developer: { id: 7, name: null, email: 'ada@x.dev' } }), who)).toBe('ada@x.dev')
    expect(uploaderName(up({ key: 'dev:7', kind: 'developer', developer: { id: 7, name: null, email: null } }), who)).toBe('developer 7')
    expect(uploaderName(up({ key: 'agt:did:x', kind: 'agent', agent: { did: 'did:x', name: 'Scout', developer: null } }), who)).toBe('Scout')
    expect(uploaderName(up({ key: 'agt:did:x', kind: 'agent', agent: { did: 'did:x', name: null, developer: null } }), who)).toBe('did:x')
    expect(uploaderName(up({ key: 'mara@https://asia.example/', kind: 'remote', remote: { address: 'mara', registry: 'https://asia.example/' } }), who))
      .toBe('mara @ asia.example')
    expect(uploaderName(up({ key: 'host:https://eu.example', kind: 'host', host: 'https://eu.example' }), who)).toBe('eu.example')
  })
  it('says the store recorded nobody, rather than inventing a name', () => {
    expect(uploaderName(up({}), who)).toBe('not recorded')
    expect(uploaderName(null, who)).toBe('not recorded')
    expect(uploaderName(up({ key: 'odd-key' }), who)).toBe('odd-key')
  })
  it('hostOf drops the scheme and the trailing slash', () => {
    expect(hostOf('https://asia.theprotocol.cloud/')).toBe('asia.theprotocol.cloud')
    expect(hostOf(null)).toBe('')
  })
})

describe('a file\'s place', () => {
  const conv = { id: 'c1', title: 'Ops', kind: 'org_room', host: null }
  const org = { id: 'o1', name: 'Lantern', slug: 'lantern' }
  it('placeKey is the filter the list takes: conv:, org:, card or none', () => {
    expect(placeKey({ kind: 'chat', place: { conversation: conv, organization: org, agent: null, card: false } })).toBe('conv:c1')
    expect(placeKey({ kind: 'org_logo', place: { conversation: null, organization: org, agent: null, card: false } })).toBe('org:o1')
    expect(placeKey({ kind: 'card_image', place: { conversation: null, organization: null, agent: null, card: true } })).toBe('card')
    expect(placeKey({ kind: 'bundle', place: { conversation: null, organization: null, agent: { did: 'did:a', name: null }, card: false } })).toBe('none')
  })
  it('the service takes exactly those four forms', () => {
    const svc = fs.readFileSync(path.resolve(SRC, '../../../services/admin_files.py'), 'utf8')
    for (const form of ['p.startswith("conv:")', 'p.startswith("org:")', 'p == "card"', 'p == "none"']) expect(svc, form).toContain(form)
  })
  it('placeName is the room\'s title or the organization\'s name', () => {
    expect(placeName({ conversation: conv, organization: org, agent: null, card: false })).toBe('Ops')
    expect(placeName({ conversation: { ...conv, title: null }, organization: null, agent: null, card: false })).toBeNull()
    expect(placeName({ conversation: null, organization: { ...org, name: null }, agent: null, card: false })).toBe('lantern')
    expect(placeName(null)).toBeNull()
  })
})

describe('the links', () => {
  const router = fs.readFileSync(path.join(SRC, 'router/index.ts'), 'utf8')
  it('each names a route the console has, with the parameter it reads', () => {
    expect(links.developer(12)).toEqual({ name: 'admin-developers', query: { id: '12' } })
    expect(links.agent('did:x')).toEqual({ name: 'agent-details', params: { agentId: 'did:x' } })
    expect(links.room('c1')).toEqual({ name: 'desk-ourchat-thread', params: { id: 'c1' } })
    expect(links.organization('lantern')).toEqual({ name: 'public-firms', query: { org: 'lantern' } })
    for (const n of ['admin-developers', 'agent-details', 'desk-ourchat-thread', 'public-firms', 'admin-files']) expect(router, n).toContain(`name: '${n}'`)
    expect(router).toMatch(/path: 'agent\/:agentId',\s*name: 'agent-details'/)
    expect(router).toMatch(/\{ path: ':id', name: 'desk-ourchat-thread'/)
  })
  it('the developers page opens a developer by ?id= and the firms page marks one by ?org=', () => {
    expect(fs.readFileSync(path.join(SRC, 'views/AdminDevelopers.vue'), 'utf8')).toContain('route.query.id')
    expect(fs.readFileSync(path.join(SRC, 'views/PublicFirms.vue'), 'utf8')).toContain('route.query.org')
  })
})

describe('buildTree', () => {
  const ada = up({ key: 'dev:1', kind: 'developer', developer: { id: 1, name: 'Ada', email: null } })
  const bo = up({ key: 'dev:2', kind: 'developer', developer: { id: 2, name: 'Bo', email: null } })
  const g = (kind: TreeGroup['kind'], uploader: Uploader, key: string, files: number, bytes: number): TreeGroup => ({
    kind, uploader, files, bytes, last: null,
    place: { key, kind: key.startsWith('conv:') ? 'conversation' : key.startsWith('org:') ? 'organization' : key === 'card' ? 'card' : 'none', label: key },
  })
  it('groups by kind, then uploader, then place; sums each level; keeps every kind in the given order', () => {
    const t = buildTree([
      g('chat', ada, 'conv:a', 2, 100), g('chat', bo, 'conv:a', 1, 500), g('chat', ada, 'conv:b', 3, 300),
      g('org_logo', bo, 'org:x', 1, 10), g('bundle', up({}), 'none', 1, 7),
    ], FILE_KINDS)
    expect(t.map((k) => k.kind)).toEqual(FILE_KINDS)
    const chat = t[0]
    expect([chat.files, chat.bytes]).toEqual([6, 900])
    expect(chat.uploaders.map((u) => [u.key, u.files, u.bytes])).toEqual([['dev:2', 1, 500], ['dev:1', 5, 400]])
    expect(chat.uploaders[1].places.map((p) => p.key)).toEqual(['conv:b', 'conv:a'])
    expect(t.find((k) => k.kind === 'bundle')!.uploaders[0].key).toBe('none')
    expect(t.find((k) => k.kind === 'room_logo')).toEqual({ kind: 'room_logo', files: 0, bytes: 0, uploaders: [] })
  })
  it('ties fall to files, then the key, so the same groups always draw the same tree', () => {
    const a = buildTree([g('chat', ada, 'conv:b', 1, 100), g('chat', ada, 'conv:a', 1, 100), g('chat', ada, 'conv:c', 2, 100)], ['chat'])
    expect(a[0].uploaders[0].places.map((p) => p.key)).toEqual(['conv:c', 'conv:a', 'conv:b'])
    const b = buildTree([g('chat', ada, 'conv:a', 1, 100), g('chat', ada, 'conv:c', 2, 100), g('chat', ada, 'conv:b', 1, 100)], ['chat'])
    expect(b).toEqual(a)
  })
  it('a kind carries the summary\'s own totals when it has them: a capped tree\'s groups add up to less', () => {
    const capped = buildTree([g('chat', ada, 'conv:a', 2, 200)], ['chat', 'bundle'], { chat: { files: 9, bytes: 900 } })
    expect(capped[0]).toMatchObject({ kind: 'chat', files: 9, bytes: 900 })
    expect(capped[0].uploaders[0]).toMatchObject({ files: 2, bytes: 200 })
    expect(capped[1]).toEqual({ kind: 'bundle', files: 0, bytes: 0, uploaders: [] })
    expect(buildTree([g('chat', ada, 'conv:a', 2, 200)], ['chat'])[0]).toMatchObject({ files: 2, bytes: 200 })
  })
  it('a group of a kind not asked for is left out', () => {
    expect(buildTree([g('chat', ada, 'conv:a', 1, 1)], ['bundle'])).toEqual([{ kind: 'bundle', files: 0, bytes: 0, uploaders: [] }])
  })
})

describe('uploaderFor', () => {
  const ada = up({ key: 'dev:1', kind: 'developer', developer: { id: 1, name: 'Ada', email: null } })
  const scout = up({ key: 'agt:did:theprotocol:eu:A1', kind: 'agent', agent: { did: 'did:theprotocol:eu:A1', name: 'Scout', developer: null } })
  it('finds the uploader a key names among those read, an agent\'s key in any letters', () => {
    expect(uploaderFor('dev:1', [null, scout, ada])).toBe(ada)
    expect(uploaderFor('AGT:DID:THEPROTOCOL:EU:a1', [ada, scout])).toBe(scout)
  })
  it('none read, or no key: nothing (the page then shows the key itself)', () => {
    expect(uploaderFor('dev:9', [ada, scout, undefined, up({})])).toBeNull()
    expect(uploaderFor('', [ada])).toBeNull()
  })
})

describe('localDayStart', () => {
  it('a day starts at the reader\'s own midnight', () => {
    expect(localDayStart('2026-12-14')).toBe(new Date(2026, 11, 14).toISOString())
    expect(localDayStart('2024-02-29')).toBe(new Date(2024, 1, 29).toISOString())
  })
  it('what is not a day is nothing, so nothing is sent', () => {
    for (const x of ['', null, undefined, '2026-12-14T00:00:00Z', '2026-13-01', '2026-02-30', '2026-04-31', '2026-01-00', '0050-06-01',
      '14.12.2026', ' 2026-12-14']) expect(localDayStart(x), String(x)).toBeNull()
  })
})

describe('the bars', () => {
  it('barWidth draws 0 to 100 and nothing for no limit', () => {
    expect([barWidth(null), barWidth(-3), barWidth(0), barWidth(42.5), barWidth(100), barWidth(250)]).toEqual([0, 0, 0, 42.5, 100, 100])
  })
  it('shareTone warns from 80 % and is the limit at 100 %', () => {
    expect([shareTone(null), shareTone(79.9), shareTone(80), shareTone(99.9), shareTone(100), shareTone(140)]).toEqual(['ok', 'ok', 'warn', 'warn', 'bad', 'bad'])
  })
})

describe('fileParams', () => {
  it('sends lists comma-separated, trims text, and leaves out what is empty', () => {
    expect(fileParams({ kind: ['chat', 'bundle'], state: [], uploader: '  dev:3 ', place: '', q: ' logo ', size_min: 0, size_max: null, sort: 'size', order: 'asc', limit: 50, offset: 0 }))
      .toEqual({ kind: 'chat,bundle', uploader: 'dev:3', q: 'logo', size_min: 0, sort: 'size', order: 'asc', limit: 50 })
    expect(fileParams({ size_min: -1, size_max: 1048575.7, offset: 100 })).toEqual({ size_max: 1048575, offset: 100 })
    expect(fileParams({})).toEqual({})
  })
  it('the route reads every name it sends', () => {
    const route = fs.readFileSync(path.resolve(SRC, '../../../routers/admin_files.py'), 'utf8')
    for (const p of ['kind', 'state', 'uploader', 'place', 'type', 'size_min', 'size_max', 'since', 'until', 'q', 'sort', 'order', 'limit', 'offset']) {
      expect(route, p).toMatch(new RegExp(`\\b${p}\\b[^\\n]*(Query|=)`))
    }
  })
})
