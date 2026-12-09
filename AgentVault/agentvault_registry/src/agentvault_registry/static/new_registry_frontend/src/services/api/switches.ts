// V0682 82-ST, the switch tree: what each switch reads on this registry, and whether what it turns on works, in one
// read: GET /admin/switches (routers/admin_health.py, admin flag admin_platform; services/switch_tree.py builds it from
// config/switches.json). Read-only: the switches live in the env files, and the rows shown here are edited where they
// always were. The page: views/AdminSwitches.vue.
import { apiClient } from './client'

/** ON: on, and everything it needs is in place; OFF; SHADOW: it counts or logs what it would do and refuses nothing;
 *  BLOCKED: switched on, but something it needs is missing, so it does not work; UNKNOWN: this registry cannot tell.
 *  UNKNOWN is never drawn as on. */
export type SwitchState = 'ON' | 'OFF' | 'SHADOW' | 'BLOCKED' | 'UNKNOWN'
/** env: this registry's env file; db: a database row; teg: the TEG's own env, as the TEG states it; probe: a check the
 *  feature's own route makes */
export type Layer = 'env' | 'db' | 'teg' | 'probe'

/** one need of a switch: whether it holds (null: it cannot be read here) and why */
export interface NeedCheck { need: string; ok: boolean | null; reason: string }

export interface SwitchNode {
  name: string
  component?: string | null
  type?: string | null
  layer: Layer
  /** where the value came from. env: set, empty (set to nothing), default, profile (the network profile); db: row,
   *  no_row, null, per_row (a column read per peer or per listing), not_read; the TEG: teg (as it states it),
   *  not_stated (it has not answered), teg_only (it does not state this one) */
  source: string
  /** the switch word or number set here; null for a text or secret, for an empty value, and for any value that is
   *  not a switch word (it may be an address or a secret on the wrong line) */
  value: string | null
  /** the word its reader acts on; null when it cannot be told */
  word: string | null
  state: SwitchState
  /** what decided the state: the switch itself, or the input that blocks it or cannot be read */
  decided_by: string
  missing: string[]
  warnings: string[]
  needs: NeedCheck[]
  env_only: boolean
  env_only_reason?: string
  /** not described by hand yet: read only as far as every reader agrees */
  backfilled: boolean
  note?: string
  refusal?: string
  posture_key?: string
  catalog_key?: string
  scope?: string
  pair?: string
  tree?: string
  retired?: boolean | string
  /** what /public/registry-config states for it, from the registry card's own reader */
  stated?: string | null
  /** whether the card's posture block carries it (otherwise only the public registry configuration does) */
  stated_on_card?: boolean
  profiles?: Record<string, string>
}

export interface TreeInput {
  name: string
  layer: Layer
  state: SwitchState
  type?: string | null
  source?: string
  value?: string | null
  word?: string | null
  warnings?: string[]
  missing?: string[]
  /** the probe's answer, or why the need holds or not */
  reason?: string
  need?: string | null
  /** the head's words that need this input; empty: every word */
  when?: string[]
  /** whether the head's present word needs it */
  applies?: boolean
  /** shown for context: nothing depends on it */
  shown_beside?: boolean
  /** whether the need holds while the head reads its present word; null: it cannot be read here */
  holds?: boolean | null
}

export interface SwitchTreeExample {
  id: string
  title: string
  switch: string
  state: SwitchState
  missing: string[]
  warnings: string[]
  head: SwitchNode
  inputs: TreeInput[]
}

export interface AutoSlashPeer {
  peer: string
  peer_type?: string | null
  status?: string | null
  enabled: boolean
  max_per_request: string
  max_means?: string | null
  daily_cap: string | null
  daily_cap_means?: string | null
  /** on, with a ceiling above 0 and a daily cap that is not 0 */
  works: boolean
}

export interface PolicyLevel {
  level: string
  slash_percent?: number | null
  action_types: string[]
  pause_days?: number | null
  admin_review_required: boolean
}

export interface SwitchRows {
  auto_slash: { read: string; peers: AutoSlashPeer[]; who_changes?: string }
  enforcement_policy: {
    /** "ok", or why the policy could not be read */
    read: string
    version?: number | null
    /** amended: an admin saved a policy; factory_default: the shipped default */
    source?: string
    hash?: string
    modified_by?: string | number | null
    modified_at?: string | null
    levels?: PolicyLevel[]
    policy_change_requires_proposal?: boolean | null
    policy_change_requires_proposal_read?: string
    who_changes?: string
  }
}

/** what a registry states publicly for a switch: from its registry configuration (card) or its env catalog */
export interface Stated { value: string | null; via: 'card' | 'catalog' | string; source?: string | null }
export interface PeerStated { peer: string | null; peer_type?: string | null; read: string; values: Record<string, Stated> }

export interface SwitchView {
  generated_at: string
  /** frame, or operator (a cloud operator: it mints nothing) */
  role: string
  states: Partial<Record<SwitchState, string>>
  parsers: Record<string, string | null>
  trees: SwitchTreeExample[]
  /** the names nobody switches from a console (the env file only) */
  env_only: string[]
  /** the names held in database rows */
  database: string[]
  rows: SwitchRows
  switches: SwitchNode[]
  stated_here: Record<string, Stated>
  summary: {
    switches: number
    database: number
    config: number
    described: number
    states: Partial<Record<SwitchState, number>>
  }
  peers?: PeerStated[]
}

export const switchesApi = {
  async view(includePeers = true): Promise<SwitchView> {
    const r = await apiClient.get('/admin/switches', { params: { include_peers: includePeers } })
    return r.data as SwitchView
  },
}
