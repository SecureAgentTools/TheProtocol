/**
 * V0685 85-OP: who licenses whom on this deployment, and what it offers, for the operator page and Frame Commander.
 *
 * Every fact comes from a read the registry already serves to anyone, never from a literal:
 *   this registry, its role   the frame manifest's `self` (registry-config); an operator's issuer is its parent frame
 *   the network's root        registry-config `federation_genesis_trust_domain`, named from the frame manifest
 *   applications, requests    GET /api/v1/federation/info `is_mainframe`: the gate the operator application, the
 *                             cloud provisioning and the frame request routes all check
 *   the frame kit             registry-config `frame_kit_enabled`
 *   the operator licence      GET /.well-known/federation-licence.json: `operator_policy` (plan, days) and `state`
 *   a contact address         GET /api/v1/legal/config: the provider's support address, else its legal address
 * A read that fails leaves its fact unknown (null): a page then keeps its offer as it stands and names no value.
 */
import { computed, shallowRef } from 'vue'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useFrameManifest } from '@/composables/useFrameManifest'
import { useLegalConfig } from '@/services/legal/config'
import type { FrameEntry } from '@/services/frameManifest'

export interface LicenceDocument {
  state?: string
  plan?: string
  operator_policy?: { plan?: string | null; days?: number | null } | null
}

export interface LicenceInputs {
  self: FrameEntry | null
  parent: FrameEntry | null
  root: FrameEntry | null
  rootTrustDomain: string
  trustDomain: string
  isMainframe: boolean | null
  licence: LicenceDocument | null
  contact: string | null
}

export interface LicenceModel {
  role: 'frame' | 'operator' | null
  /** this registry is the network's root: it issues the frame licences */
  isRoot: boolean
  selfName: string
  /** the frame that issues operator licences here: this registry, or an operator's parent */
  frameName: string
  /** that frame's console, when it is not this registry */
  frameUrl: string | null
  /** the network's root by name, else its trust domain; '' where no network is stated */
  rootName: string
  /** applications and frame requests are taken here; null until read */
  takesApplications: boolean | null
  /** this frame's operator licence: its plan and term (days null: no end date); null where unread or not a frame */
  operatorPlan: { plan: string; days: number | null } | null
  contact: string | null
}

const nameOf = (e: FrameEntry | null): string => (e ? e.display_name || e.name || '' : '')

/** The model from the reads. Pure, so it can be tested. */
export function licenceModel(i: LicenceInputs): LicenceModel {
  const role = i.self ? i.self.role : null
  const selfName = nameOf(i.self)
  const rootTd = i.rootTrustDomain.trim().toLowerCase()
  const isRoot = role === 'frame' && (i.licence?.state === 'genesis' || (!!rootTd && rootTd === i.trustDomain.trim().toLowerCase()))
  const policy = i.licence?.operator_policy
  const operatorPlan = role === 'frame' && policy && typeof policy.plan === 'string' && policy.plan
    ? { plan: policy.plan, days: typeof policy.days === 'number' && policy.days > 0 ? policy.days : null }
    : null
  return {
    role,
    isRoot,
    selfName,
    frameName: role === 'operator' ? nameOf(i.parent) : selfName,
    frameUrl: role === 'operator' ? (i.parent?.console_url?.replace(/\/+$/, '') || null) : null,
    rootName: isRoot ? selfName : nameOf(i.root) || rootTd,
    takesApplications: i.isMainframe,
    operatorPlan,
    contact: i.contact,
  }
}

const _isMainframe = shallowRef<boolean | null>(null)
const _licence = shallowRef<LicenceDocument | null>(null)
let _asked = false

async function readJson(url: string): Promise<any> {
  try {
    const res = await fetch(url, { credentials: 'same-origin', cache: 'no-store' })
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}

/** One read of the two documents per page load; a failed read leaves its facts unknown. */
function readOnce(): void {
  if (_asked) return
  _asked = true
  void readJson('/api/v1/federation/info').then((info) => {
    if (info && typeof info.is_mainframe === 'boolean') _isMainframe.value = info.is_mainframe
  })
  void readJson('/.well-known/federation-licence.json').then((doc) => {
    if (doc && typeof doc === 'object') _licence.value = doc as LicenceDocument
  })
}

export function useLicenceModel() {
  readOnce()
  const rc = useRegistryConfig()
  const fm = useFrameManifest()
  const { config: legal } = useLegalConfig()
  const model = computed<LicenceModel>(() => {
    const self = fm.self.value ?? null
    const provider = legal.value?.provider
    return licenceModel({
      self,
      parent: self?.role === 'operator' ? fm.ownFrame.value : null,
      root: fm.byTrustDomain(rc.config.value.federation_genesis_trust_domain || ''),
      rootTrustDomain: rc.config.value.federation_genesis_trust_domain || '',
      trustDomain: rc.trustDomain.value,
      isMainframe: _isMainframe.value,
      licence: _licence.value,
      contact: provider?.support_email || provider?.legal_email || null,
    })
  })
  return { model, frameKit: rc.frameKitEnabled }
}
