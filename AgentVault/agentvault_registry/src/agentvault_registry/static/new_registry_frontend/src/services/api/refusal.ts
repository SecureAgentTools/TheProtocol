/**
 * services/api/refusal.ts (V0683 83-DW): what a refusal says, in words. The registry's error handler sends a refusal's
 * detail as text: a sentence, or an object (error, message and the like) encoded as JSON text. A screen shows the
 * sentence, or the object's message, never the encoded object.
 */

/** The refusal's detail as an object (empty when it is a plain sentence or absent). */
export function serverRefusal(e: any): Record<string, any> {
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
