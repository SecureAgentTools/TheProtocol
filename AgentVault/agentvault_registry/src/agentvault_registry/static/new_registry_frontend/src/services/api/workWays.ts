// 91-CP (DESIGN_91CH section 14.2): the acts that end a dispute without a ruling and change the terms, one call for every page.
import { apiClient } from './client'
import { agentAuth } from './contractsV2'

export type WorkRef =
  | { rail: 'contract'; id: string }
  | { rail: 'order'; id: string }
  /** an organization's order, the payer's acts by its administrator */
  | { rail: 'order'; id: string; org: string }
  /** an order held on another registry, the worker's acts through the own one */
  | { rail: 'order'; id: string; host: string }

export type WorkAct = 'pay' | 'let_go' | 'give_back' | 'propose' | 'sign' | 'decline' | 'take_back'

function pathOf(act: WorkAct, n?: number): string {
  if (act === 'pay') return '/dispute/pay'
  if (act === 'let_go') return '/dispute/let-go'
  if (act === 'give_back') return '/give-back'
  if (act === 'propose') return '/proposals'
  return `/proposals/${Number(n)}/${act === 'take_back' ? 'take-back' : act}`
}

export async function workAct(ref: WorkRef, act: WorkAct, body: Record<string, any> = {}, n?: number): Promise<any> {
  if ('host' in ref) {
    const { data } = await apiClient.post('/guild/cross-registry/proxy',
      { target_registry_url: ref.host, order_id: ref.id, action: act, ...(n == null ? {} : { number: n }), ...body })
    return data
  }
  const id = encodeURIComponent(ref.id)
  const base = ref.rail === 'contract' ? `/contracts/v2/${id}`
    : 'org' in ref ? `/organizations/${encodeURIComponent(ref.org)}/work-orders/${id}` : `/guild/orders/${id}`
  const { data } = await apiClient.post(base + pathOf(act, n), body, ref.rail === 'contract' ? await agentAuth() : undefined)
  return data
}
