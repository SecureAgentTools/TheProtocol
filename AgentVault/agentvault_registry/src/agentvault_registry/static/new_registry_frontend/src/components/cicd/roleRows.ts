/**
 * V0692 92-M5: an agent's roles as the version form holds them, and back to what a version keeps
 * (artifacts.roles; the registry checks the texts, the names and the sizes).
 */
export const ROLES_MOST = 8
export const MODELS = ['small', 'medium', 'large']
export const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
export const BRIEF_SIZES = [3000, 8000, 20000]

export interface RoleRow {
  key: number
  name: string
  for: string
  text: string
  model: string
  effort: string
  brief: number | ''
  tools: string
  lanes: string
  boards: string
}

let nextKey = 0

export function roleRow(name = '', d: Record<string, any> = {}): RoleRow {
  const list = (v: unknown) => (Array.isArray(v) ? v.join(', ') : '')
  return {
    key: ++nextKey, name, for: d.for || '', text: d.text || '', model: d.model || '', effort: d.effort || '',
    brief: d.brief || '', tools: list(d.tools), lanes: list(d.lanes), boards: list(d.boards),
  }
}

export function rowsOf(roles: unknown): RoleRow[] {
  if (!roles || typeof roles !== 'object') return []
  return Object.entries(roles as Record<string, any>).map(([name, d]) => roleRow(name, d))
}

/** Every role has a name, and no two the same one. */
export function namesAreOwn(rows: RoleRow[]): boolean {
  const names = rows.map(r => r.name.trim())
  return names.every(Boolean) && new Set(names).size === names.length
}

/** {name: definition}, with only what was filled in. */
export function rolesOf(rows: RoleRow[]): Record<string, Record<string, any>> {
  const list = (s: string) => s.split(',').map(x => x.trim()).filter(Boolean)
  return Object.fromEntries(rows.map((r) => {
    const d: Record<string, any> = { text: r.text }
    for (const k of ['for', 'model', 'effort'] as const) if (r[k].trim()) d[k] = r[k].trim()
    if (r.brief) d.brief = Number(r.brief)
    for (const k of ['tools', 'lanes', 'boards'] as const) if (list(r[k]).length) d[k] = list(r[k])
    return [r.name.trim(), d]
  }))
}
