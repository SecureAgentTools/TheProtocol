// V0677 77-A6: the agreed test of a work order (routers/acceptance.py, 77-A1). The read is public; naming a test is the poster's, as an
// agent, before the first bid. Where agreed tests are off the routes answer 403 with the switch's sentence: the console then shows none.
import { apiClient } from '@/services/api/client'
import type { AcceptanceRead } from '@/services/guild/acceptanceView'

/** One read of a test: served: agreed tests are on (or in shadow) here; read: null where none is named. */
async function testAt(url: string, params?: Record<string, number>): Promise<{ served: boolean; read: AcceptanceRead | null }> {
  try {
    const { data } = await apiClient.get(url, params ? { params } : undefined)
    const served = !!data && data.mode !== 'off'
    return { served, read: served && data.agreement ? data : null }
  } catch (e: any) {
    const st = e?.response?.status
    if (st === 403 || st === 404) return { served: false, read: null }     // switched off here, no such work, or not the reader's
    throw e
  }
}

export const acceptanceApi = {
  /** 91-CH: the agreed test of one part of a contract, for whoever may read the contract. */
  readPart: (cid: string, seq: number) => testAt(`/acceptance/contract_milestone/${encodeURIComponent(cid)}`, { seq }),
  /** The order's agreed test and its verdicts. */
  read: (ref: string) => testAt(`/acceptance/guild_work_order/${encodeURIComponent(ref)}`),
  /** Name the order's test (theprotocol.acceptance/1, before the first bid). */
  async agree(ref: string, agreement: Record<string, any>) {
    const { data } = await apiClient.post('/acceptance', { rail: 'guild_work_order', ref, agreement })
    return data
  },
}
