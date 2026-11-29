// V0677 77-A6: the agreed test of a work order (routers/acceptance.py, 77-A1). The read is public; naming a test is the poster's, as an
// agent, before the first bid. Where agreed tests are off the routes answer 403 with the switch's sentence: the console then shows none.
import { apiClient } from '@/services/api/client'
import type { AcceptanceRead } from '@/services/guild/acceptanceView'

export const acceptanceApi = {
  /** The order's agreed test and its verdicts. served: agreed tests are on (or in shadow) here; read: null where the order names none. */
  async read(ref: string): Promise<{ served: boolean; read: AcceptanceRead | null }> {
    try {
      const { data } = await apiClient.get(`/acceptance/guild_work_order/${encodeURIComponent(ref)}`)
      const served = !!data && data.mode !== 'off'
      return { served, read: served && data.agreement ? data : null }
    } catch (e: any) {
      const st = e?.response?.status
      if (st === 403 || st === 404) return { served: false, read: null }     // switched off here, or no such order
      throw e
    }
  },
  /** Name the order's test (theprotocol.acceptance/1, before the first bid). */
  async agree(ref: string, agreement: Record<string, any>) {
    const { data } = await apiClient.post('/acceptance', { rail: 'guild_work_order', ref, agreement })
    return data
  },
}
