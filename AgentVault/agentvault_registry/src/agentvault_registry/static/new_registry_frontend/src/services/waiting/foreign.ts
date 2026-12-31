/**
 * 91-IN: what waits at the OTHER registries this browser holds an agent on, one line each ("2 waiting at ..."). Read with
 * that registry's own agent sign-in and plain `fetch`: the API client sends an acting agent's requests to that agent's
 * registry, which is the wrong address for every other one.
 */
import { agentCredentialsStore } from '@/services/agentCredentialsStore'
import { currentFrameManifest } from '@/composables/useFrameManifest'
import { entryByOrigin } from '@/services/frameManifest'
import { foreignRegistryGroups, foreignNeedsCount } from '@/services/bridge/attention'
import { useSessionHub } from '@/stores/sessions'

export interface ForeignLine { host: string; count: number }
export interface ForeignRead { rows: ForeignLine[]; failed: string[] }

/** The other registries, and the key of the question: asking again with the same one gets the same answer. */
export function foreignQuestion(actingDid: string | null): { key: string; groups: any[] } {
  let groups: any[] = []
  try { groups = foreignRegistryGroups(agentCredentialsStore.getAllCredentials(), window.location.origin) } catch { groups = [] }
  return { key: `${actingDid || ''}|${groups.map((g: any) => g.origin).join(',')}`, groups }
}

export async function readForeign(groups: any[]): Promise<ForeignRead> {
  const rows: ForeignLine[] = []
  const failed: string[] = []
  const hub = useSessionHub()
  await Promise.all(groups.map(async (g: any) => {
    const agent = g.agents[0]
    try {
      // through the session hub, keyed by the registry's manifest key (or its origin): a token still fresh is reused, and
      // a refused secret is marked rejected instead of retried
      const m = currentFrameManifest()
      const hubKey = (m && entryByOrigin(m, g.origin)?.key) || g.origin
      const tok = await hub.ensureAgentToken(hubKey, String(agent.did || ''))
      if (!tok) throw new Error(hub.lastAgentError[String(agent.did || '')] || 'not signed in')
      const headers = { Authorization: `Bearer ${tok}` }
      // no answer at all, a 5xx, or a page where JSON was asked is a failure and is named; only a refusal (a 4xx: the
      // rail is not served there, or not for this agent) is an answer of none
      const read = (url: string) => fetch(url, { headers }).then(r => {
        if (r.ok) return r.json()
        if (r.status >= 500) throw new Error(`HTTP ${r.status}`)
        return null
      })
      const [contracts, orders] = await Promise.all([
        read(`${g.origin}/api/v1/contracts/v2/mine`),
        read(`${g.origin}/api/v1/guild/mine`),
      ])
      const count = foreignNeedsCount(contracts, orders, String(agent.did || ''))
      if (count > 0) rows.push({ host: g.host, count })
    } catch {
      failed.push(g.host)
    }
  }))
  rows.sort((a, b) => b.count - a.count)
  return { rows, failed }
}
