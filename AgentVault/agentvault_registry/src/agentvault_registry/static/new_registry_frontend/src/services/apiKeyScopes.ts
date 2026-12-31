/**
 * 90-SM3 (DESIGN_90SM.md C19): the scopes of a key are a list (the registry's security.KEY_SCOPES: *, mcp:tools,
 * mcp:admin, pocket:device, keys:manage), and any other is refused. The forms offer them as choices, each with what it
 * opens. '*' is the forms' "Full authority"; 'pocket:device' is made by the phone's pairing and is never offered here;
 * 'mcp:admin' is offered to administrators only.
 */
export type OfferedScope = 'mcp:tools' | 'keys:manage' | 'mcp:admin'

export interface ScopeChoice {
  scope: OfferedScope
  key: string
  opens: string
  adminOnly: boolean
}

export const SCOPE_CHOICES: readonly ScopeChoice[] = [
  { scope: 'mcp:tools', key: 'apiKeys.scope.mcpTools', adminOnly: false,
    opens: 'Uses the MCP tools as you; presented to the API itself, it opens nothing else.' },
  { scope: 'keys:manage', key: 'apiKeys.scope.keysManage', adminOnly: false,
    opens: 'Lists, makes and revokes your API keys; a key it makes holds no scope it does not hold itself.' },
  { scope: 'mcp:admin', key: 'apiKeys.scope.mcpAdmin', adminOnly: true,
    opens: "Uses the administrators' MCP tools too, with your administrator rights." },
]

export const NONE_CHOSEN = { key: 'apiKeys.scope.noneChosen', text: 'Choose at least one scope, or full authority.' }

/** The choices this person is offered. */
export function offeredScopes(isAdmin: boolean): ScopeChoice[] {
  return SCOPE_CHOICES.filter(c => isAdmin || !c.adminOnly)
}

/** The scopes to send for a narrow key, in the list's order: only offered ones, each once. None chosen: null, never [] (the
 * registry reads an empty list as full authority). */
export function chosenScopes(chosen: readonly string[], isAdmin: boolean): OfferedScope[] | null {
  const out = offeredScopes(isAdmin).map(c => c.scope).filter(s => chosen.includes(s))
  return out.length ? out : null
}
