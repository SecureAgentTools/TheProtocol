/**
 * V0692 92-SP3: what the owner's own agents' sessions are at (GET /api/v1/agents/mine/sessions, the registry's side of
 * 92-SP2). The owner only, signed in: the registry answers nobody else, and never an API key. The form holds numbers and
 * fixed words, no text of a session.
 */
export type FormState = 'opening' | 'works' | 'idle' | 'waits' | 'closing' | 'closed'
export type Held = 'places' | 'agent' | 'folder' | 'window' | 'hours' | 'starts' | 'rings' | 'usage' | 'unread'
export interface PlanWindow { percent: number; resets?: string | null }

export interface SessionForm {
  state: FormState
  since: string
  opened?: string | null
  hand?: boolean
  by?: string | null
  held?: Held | null
  memory?: number | null
  mark?: number | null
  helpers?: number[]
  used?: number[] | null
  /** counted up since `opened`, helpers included; `weighed` is missing without weights (V0692 92-SP4) */
  weighed?: number[] | null
  helpers_used?: number[] | null
  helpers_weighed?: number[] | null
  keeper: {
    next: number
    windows?: { week?: PlanWindow | null; five_hours?: PlanWindow | null }
    measured?: string | null
    exact?: boolean
    stop?: number | null
    ended?: boolean
  }
}

export interface SessionRole {
  role: string
  received: string
  form: SessionForm
  hours: Array<{ hour: string; used?: number[] | null; weighed?: number[] | null }>
  changes: Array<{ at: string; state?: string; since?: string; held?: string | null; by?: string | null }>
  calls: Array<{ n: number; at: string; by?: string | null }>
}

export interface SessionAgent {
  did: string
  name: string | null
  icon_url?: string | null
  status?: { text: string; set_at?: string; expires_at?: string | null } | null
  roles: SessionRole[]
}

export interface MySessions { now: string; agents: SessionAgent[] }
export interface SessionsChanged { did: string; name?: string | null; icon_url?: string | null; role: SessionRole }

export async function readMySessions(token: string): Promise<MySessions> {
  const r = await fetch('/api/v1/agents/mine/sessions', { headers: { Authorization: `Bearer ${token}` } })
  if (!r.ok) throw new Error(`sessions: HTTP ${r.status}`)
  return (await r.json()) as MySessions
}
