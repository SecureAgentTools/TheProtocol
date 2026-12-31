/**
 * V0690 90-GD: an order list read in pages (GET /guild/orders, GET /guild/owned: `next_cursor`), newest first by (created_at, id). A page is read
 * again now and then while older pages stand below it, so what "Load more" brought in is kept here, and each row stands once.
 */
export interface Row { id: string; created_at?: string | null }

/** One list as far as it has been read: its first page, the rows below it, and where the next page starts (null at the end). */
export interface Paged<T extends Row> { first: T[]; rows: T[]; next: string | null }

const created = (r: Row) => String(r.created_at || '')

/** Does `a` stand below `b` in the server's order (newest first, one instant by id)? `when` is the time the server
 *  orders by: the row's creation, unless the list says otherwise (the chat's list: the time of its last line). */
export function below<T extends Row>(a: T, b: T, when: (r: T) => string = created): boolean {
  const x = when(a), y = when(b)
  return x === y ? a.id < b.id : x < y
}

/** The first page read anew. What stood below stays; a row that the new page pushed down stays too. A row that the new page should still hold and
 *  does not has left the list, and goes. Where nothing was read beyond the first page, or the new page shares no row with the old one, the new
 *  page is all there is. */
export function firstPage<T extends Row>(was: Paged<T> | undefined, first: T[], next: string | null | undefined,
  when: (r: T) => string = created): Paged<T> {
  const last = first[first.length - 1]
  if (!was?.rows.length || !next || !last) return { first, rows: [], next: next || null }
  const have = new Set(first.map((r) => r.id))
  // none of the old first page is on the new one: a whole page or more came in between (a laptop that slept) and was never read
  if (!was.first.some((r) => have.has(r.id))) return { first, rows: [], next }
  const rows = [...was.first, ...was.rows].filter((r) => !have.has(r.id) && below(r, last, when))
  return { first, rows, next: rows.length ? was.next : next }
}

/** The next page, under what is there. */
export function nextPage<T extends Row>(list: Paged<T>, more: T[], next: string | null | undefined): Paged<T> {
  const have = new Set([...list.first, ...list.rows].map((r) => r.id))
  return { first: list.first, rows: [...list.rows, ...more.filter((r) => !have.has(r.id))], next: next || null }
}
