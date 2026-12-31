/* 91-CO: a service's answer with parts inside, as a table two levels deep. A third level is a count; the whole answer is
   one press further, as text. */
export const PART_ROWS = 20

export interface PayloadRow { key: string; text?: string; rows?: { key: string; text: string }[]; more?: number }

const isParts = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null
const plain = (v: unknown) => (v === null || v === undefined || v === '' ? '-' : String(v))

export function payloadRows(payload: Record<string, unknown>, inside: (n: number) => string): PayloadRow[] {
  return Object.entries(payload).map(([key, v]) => {
    if (!isParts(v)) return { key, text: plain(v) }
    const all: [string, unknown][] = Array.isArray(v) ? v.map((x, i) => [String(i + 1), x]) : Object.entries(v)
    if (!all.length) return { key, text: '-' }
    const rows = all.slice(0, PART_ROWS).map(([k, x]) => ({ key: k, text: isParts(x) ? inside(Object.keys(x).length) : plain(x) }))
    return { key, rows, more: all.length - rows.length }
  })
}
