/**
 * V0674 74-RF2: a certified frame's admin routes for its regulator: the certificates it holds (routers/regulatory_certificates.py) and its regulator binding
 * (routers/federation_licence.py). The binding document is kept and served byte for byte by the registry, so it is sent exactly as it was given.
 */
import { apiClient } from './client'
import type { BindingStatus, HeldCertificate } from '../regulatory'

export interface HeldAnswer { available: boolean; mode: string; certificates: HeldCertificate[] }

/** The sentence a refusal carries, as the API words it: the route's own `detail`, else the RFC 7807 title; a structured detail is read to its message text; else the fallback. */
export function refusalWords(e: any, fallback: string): string {
  const d = e?.response?.data
  const detail = d?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail) && typeof detail[0]?.msg === 'string') return detail[0].msg
  if (typeof d?.title === 'string' && d.title.trim()) return d.title
  return fallback
}

export const regulatoryAdminApi = {
  /** the certificates this frame holds. A 404 says the rail is off here (REGULATORY_CERTIFICATES_MODE): `available: false`, which is not "none held". Any other failure is thrown. */
  async held(): Promise<HeldAnswer> {
    try {
      const r = (await apiClient.get('/admin/regulatory-certificates/held')).data
      return { available: true, mode: String(r?.mode ?? ''), certificates: Array.isArray(r?.certificates) ? r.certificates : [] }
    } catch (e: any) {
      if (e?.response?.status === 404) return { available: false, mode: 'off', certificates: [] }
      throw e
    }
  },
  async binding(): Promise<BindingStatus> {
    return (await apiClient.get('/admin/federation/regulator-binding')).data
  },
  /** `raw` is the binding document as the regulator gave it (at most 16 KB): the registry hashes and serves these exact bytes */
  async putBinding(raw: string): Promise<{ stored: boolean; sha256?: string; valid_until?: string }> {
    return (await apiClient.put('/admin/federation/regulator-binding', raw, {
      headers: { 'Content-Type': 'application/json' },
      transformRequest: [(d: unknown) => d],
    })).data
  },
  async deleteBinding(): Promise<{ removed: boolean }> {
    return (await apiClient.delete('/admin/federation/regulator-binding')).data
  },
}
