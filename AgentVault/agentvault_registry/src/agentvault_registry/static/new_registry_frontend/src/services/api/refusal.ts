/**
 * services/api/refusal.ts (V0683 83-DW): what a refusal says, in words. The registry's error handler sends a refusal's
 * detail as text: a sentence, or an object (error, message and the like) encoded as JSON text. A screen shows the
 * sentence, or the object's message, never the encoded object.
 */

/** V0688 87-FU: the words of a detail that is no sentence: an object, or an object the registry encoded as text. `words` is the object's
 *  own sentence (message, detail, reason, title), else its code read as words ("held_release_unchecked" -> "Held release unchecked");
 *  `object` is the structure itself, for the readers that branch on its fields. null: the detail is a sentence already (or a list, which
 *  has its own reader), or it names nothing that can be said. */
export function detailInWords(detail: unknown): { words: string, object: Record<string, any> } | null {
  let o: unknown = detail
  if (typeof o === 'string') {
    try { o = JSON.parse(o) } catch { return null }
  }
  if (!o || typeof o !== 'object' || Array.isArray(o)) return null
  const obj = o as Record<string, any>
  for (const k of ['message', 'detail', 'reason', 'title']) {
    const v = obj[k]
    if (typeof v === 'string' && v.trim()) return { words: v.trim(), object: obj }
  }
  const code = [obj.error, obj.code].find(v => typeof v === 'string' && v.trim()) as string | undefined
  if (code) {
    const spoken = code.trim().replace(/[_-]+/g, ' ')
    return { words: spoken.charAt(0).toUpperCase() + spoken.slice(1), object: obj }
  }
  return null
}

/** The refusal's detail as an object (empty when it is a plain sentence or absent). The API client keeps the structure it turned into a
 *  sentence under `detailObject` (V0688 87-FU). */
export function serverRefusal(e: any): Record<string, any> {
  const kept = e?.response?.data?.detailObject
  if (kept && typeof kept === 'object' && !Array.isArray(kept)) return kept as Record<string, any>
  const d = e?.response?.data?.detail ?? e?.response?.data?.error?.detail
  if (d && typeof d === 'object') return d as Record<string, any>
  if (typeof d !== 'string' || !d.trim().startsWith('{')) return {}
  try {
    const o = JSON.parse(d)
    return o && typeof o === 'object' ? (o as Record<string, any>) : {}
  } catch { return {} }
}

/** The refusal in words: the detail's message, or its sentence; else the fallback (a request that got no answer at
 *  all says why in its own message). */
export function refusalMessage(e: any, fallback = ''): string {
  const d = serverRefusal(e)
  if (typeof d.message === 'string' && d.message) return d.message
  const raw = e?.response?.data?.detail
  if (typeof raw === 'string' && raw && !raw.trim().startsWith('{')) return raw
  if (e?.response) return fallback || String(e?.message || '')
  return String(e?.message || '') || fallback
}

/** 90-HA: the registry refused because the thing is no longer as it was shown (409): the caller reads it again and keeps the sentence,
 *  so the next press names what is on screen. */
export function isConflict(e: any): boolean {
  return (e?.response?.status ?? e?.status) === 409
}
