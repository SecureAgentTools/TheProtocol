/**
 * This registry's own card name (identity.registry_name on /.well-known/registry-card.json), read once per page (V0681 80-F5). For what names
 * this registry in copy-ready text, such as the MCP snippets' server name. null until the card answers, and where it cannot be read: the reader
 * then uses its plain wording, never another registry's name.
 */
import { ref, type Ref } from 'vue'

const _name = ref<string | null>(null)
let _asked: Promise<void> | null = null

export function useOwnCardName(): Ref<string | null> {
  if (!_asked) {
    _asked = (async () => {
      try {
        const resp = await fetch('/.well-known/registry-card.json', { credentials: 'same-origin' })
        if (!resp.ok) return
        const card = await resp.json()
        const n = card?.identity?.registry_name
        if (typeof n === 'string' && n.trim()) _name.value = n.trim()
      } catch { /* the plain wording stands */ }
    })()
  }
  return _name
}
