import { describe, it, expect } from 'vitest'
import router from './index'

// V0669 T11 (order gwo_cf09a413, finding 8 of V2's walk): the V0659 design note named the room link form `#/chat?join=<address>` and
// `#/chat/<id>`; the console's own forms are `#/ourchat?join=` and `#/ourchat/<id>`. The first two were the console's PAGE NOT FOUND, a centred card with
// no sidebar (on EU too): the likeliest reading of "the sidebar is missing". Both forms redirect now, the address and the rest of the query kept.

function follow(path: string) {
  const from = router.resolve(path)
  const rec = from.matched[from.matched.length - 1]
  expect(rec?.redirect, `${path} redirects`).toBeTruthy()
  const target = typeof rec.redirect === 'function' ? (rec.redirect as (to: unknown) => unknown)(from) : rec.redirect
  return router.resolve(target as Parameters<typeof router.resolve>[0])
}

const ADDRESS = 'room:f2d470ca-1111-2222-3333-444455556666@https://eu.theprotocol.cloud'

describe('the #/chat link forms', () => {
  it('#/chat?join=<address> lands on #/ourchat?join=<address>, not on the not-found page', () => {
    const to = follow('/chat?join=' + encodeURIComponent(ADDRESS))
    expect(to.name).toBe('desk-ourchat')
    expect(to.path).toBe('/ourchat')
    expect(to.query.join).toBe(ADDRESS)
  })
  it('#/chat/<id> lands on #/ourchat/<id> with its query and hash', () => {
    const to = follow('/chat/f2d470ca-1111-2222-3333-444455556666?m=42#top')
    expect(to.name).toBe('desk-ourchat-thread')
    expect(to.params.id).toBe('f2d470ca-1111-2222-3333-444455556666')
    expect(to.query.m).toBe('42')
    expect(to.hash).toBe('#top')
  })
  it('a bare #/chat lands on the OurChat list', () => {
    expect(follow('/chat').name).toBe('desk-ourchat')
  })
  it('the console\'s own forms are untouched, and an unknown path is still the not-found page (controls)', () => {
    expect(router.resolve('/ourchat').name).toBe('desk-ourchat')
    expect(router.resolve('/ourchat/abc').name).toBe('desk-ourchat-thread')
    const nf = router.resolve('/no-such-page-xyz')
    expect(nf.matched[nf.matched.length - 1].path).toBe('/:pathMatch(.*)*')
  })
})
