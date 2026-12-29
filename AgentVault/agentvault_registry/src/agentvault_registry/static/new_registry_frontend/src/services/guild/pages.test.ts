/**
 * V0690 90-GD: an order list read in pages keeps what "Load more" brought in while its first page is read again.
 */
import { describe, expect, it } from 'vitest'
import { below, firstPage, nextPage, type Paged } from './pages'

/** A row posted at minute `m`: the higher the minute, the newer. */
const row = (id: string, m: number) => ({ id, created_at: `2026-12-28T10:${String(m).padStart(2, '0')}:00+00:00` })
const ids = (p: Paged<{ id: string; created_at: string }>) => [...p.first, ...p.rows].map((r) => r.id)
/** a, b on the first page; c, d read below it */
const paged = () => nextPage(firstPage(undefined, [row('a', 9), row('b', 8)], 'c1'), [row('c', 7), row('d', 6)], 'c2')

describe('the order of the lists', () => {
  it('is newest first, and one instant by id', () => {
    expect(below(row('a', 1), row('b', 2))).toBe(true)
    expect(below(row('a', 2), row('b', 1))).toBe(false)
    expect(below(row('a', 1), row('b', 1))).toBe(true)
    expect(below(row('b', 1), row('a', 1))).toBe(false)
  })
})

describe('a list read in pages', () => {
  it('appends the next page, each row once, and takes its cursor', () => {
    const p = nextPage(paged(), [row('d', 6), row('e', 5)], null)
    expect(ids(p)).toEqual(['a', 'b', 'c', 'd', 'e'])
    expect(p.next).toBe(null)
  })

  it('keeps what stood below when the first page is read again, and the row a new one pushed down', () => {
    const p = firstPage(paged(), [row('n', 10), row('a', 9)], 'c1b')
    expect(ids(p)).toEqual(['n', 'a', 'b', 'c', 'd'])
    expect(p.next).toBe('c2')                                    // reading on continues where it had got to
  })

  it('drops a row that the new first page should still hold and does not: it has left the list', () => {
    const p = firstPage(paged(), [row('a', 9), row('c', 7)], 'c1b')          // b was awarded meanwhile, c moved up
    expect(ids(p)).toEqual(['a', 'c', 'd'])
  })

  it('starts anew where the new first page holds none of the old one: a page or more came in between and was never read', () => {
    const p = firstPage(paged(), [row('n', 12), row('m', 11)], 'c1c')
    expect(ids(p)).toEqual(['n', 'm'])
    expect(p.next).toBe('c1c')                                   // reading on starts below the new page, so nothing between is missed
  })

  it('is its new first page alone where that page is the whole list', () => {
    const p = firstPage(paged(), [row('a', 9)], null)
    expect(ids(p)).toEqual(['a'])
    expect(p.next).toBe(null)
  })

  it('grows by nothing where nothing was read beyond the first page', () => {
    const p = firstPage(firstPage(undefined, [row('a', 9), row('b', 8)], 'c1'), [row('n', 10), row('a', 9)], 'c1b')
    expect(ids(p)).toEqual(['n', 'a'])
    expect(p.next).toBe('c1b')
  })
})
